import { isTrustedExtensionPageSender } from '../shared/guards';
import { validateSettingsPatch } from '../shared/schema';
import type { PanelToBackgroundMessage, RunState } from '../shared/types';
import { RunCoordinator } from './coordinator';
import { testLlmConnection } from './llm-client';
import { clearStoredApiKey, loadSettings, redactSettingsForUi, saveSettings } from './storage';

const coordinator = new RunCoordinator();
const panelPorts = new Set<chrome.runtime.Port>();

// Enable opening Side Panel when clicking the extension toolbar icon
chrome.sidePanel?.setPanelBehavior?.({ openPanelOnActionClick: true }).catch(() => {
  // Ignore on browsers where sidePanel behavior is pre-set
});

coordinator.subscribe((state: RunState) => {
  for (const port of panelPorts) {
    try {
      port.postMessage({ type: 'STATE_UPDATE', state });
    } catch {
      panelPorts.delete(port);
    }
  }
});

chrome.runtime.onConnect.addListener((port) => {
  // Strict sender check (Lens A #2): allow only trusted chrome-extension://<self> pages, never web content scripts
  if (!isTrustedExtensionPageSender(port.sender, chrome.runtime.id)) {
    port.disconnect();
    return;
  }
  if (port.name !== 'sidepanel') {
    port.disconnect();
    return;
  }

  panelPorts.add(port);

  port.onMessage.addListener((msg: unknown) => {
    // Port heartbeat keeps MV3 Service Worker alive during active runs (Lens A #3)
    if (msg && typeof msg === 'object' && (msg as { type?: string }).type === 'PING') {
      try {
        port.postMessage({ type: 'PONG', ts: Date.now() });
      } catch {
        panelPorts.delete(port);
      }
    }
  });

  port.onDisconnect.addListener(() => {
    panelPorts.delete(port);
  });

  void coordinator.getState().then((state) => {
    try {
      port.postMessage({ type: 'STATE_UPDATE', state });
    } catch {
      panelPorts.delete(port);
    }
  });
});

chrome.tabs.onActivated.addListener((activeInfo) => {
  void coordinator.refreshActiveTabContext(activeInfo.tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (tab.active && (changeInfo.status === 'complete' || changeInfo.url)) {
    void coordinator.refreshActiveTabContext(tabId);
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  void coordinator.handleTabRemoved(tabId);
});

async function handlePanelMessage(msg: PanelToBackgroundMessage): Promise<unknown> {
  switch (msg.type) {
    case 'GET_STATE': {
      const state = await coordinator.getState(msg.preferredTabId);
      return { ok: true, state };
    }

    case 'START_RUN': {
      return coordinator.startRun(msg.prompt, msg.preferredTabId);
    }

    case 'STOP_RUN': {
      const state = await coordinator.stopRun();
      return { ok: true, state };
    }

    case 'RESOLVE_APPROVAL': {
      if (
        typeof msg.runId !== 'string' ||
        typeof msg.stepId !== 'string' ||
        typeof msg.token !== 'string' ||
        typeof msg.approved !== 'boolean'
      ) {
        return {
          ok: false,
          error: { code: 'INVALID_APPROVAL', message: 'Malformed approval payload.' },
        };
      }
      return coordinator.resolveApproval({
        runId: msg.runId,
        stepId: msg.stepId,
        token: msg.token,
        approved: msg.approved,
      });
    }

    case 'RETRY_RUN': {
      const current = await coordinator.getState(msg.preferredTabId);
      if (!current.prompt) {
        return {
          ok: false,
          error: { code: 'INVALID_INPUT', message: 'No previous task prompt to retry.' },
        };
      }
      return coordinator.startRun(current.prompt, msg.preferredTabId ?? current.boundTabId ?? undefined);
    }

    case 'RESET_RUN': {
      const state = await coordinator.resetRun();
      return { ok: true, state };
    }

    case 'GET_SETTINGS': {
      const settings = await loadSettings();
      return { ok: true, settings: redactSettingsForUi(settings) };
    }

    case 'SAVE_SETTINGS': {
      const current = await loadSettings();
      const validated = validateSettingsPatch(msg.settings, current);
      if (!validated.ok) {
        return {
          ok: false,
          error: { code: 'INVALID_INPUT', message: validated.error },
        };
      }
      await saveSettings(validated.value);
      return { ok: true, settings: redactSettingsForUi(validated.value) };
    }

    case 'CLEAR_API_KEY': {
      await clearStoredApiKey();
      const settings = await loadSettings();
      return { ok: true, settings: redactSettingsForUi(settings) };
    }

    case 'TEST_CONNECTION': {
      const current = await loadSettings();
      const patchCheck = validateSettingsPatch(
        {
          ...(msg.baseUrl !== undefined ? { baseUrl: msg.baseUrl } : {}),
          ...(msg.apiKey !== undefined ? { apiKey: msg.apiKey } : {}),
          ...(msg.model !== undefined ? { model: msg.model } : {}),
        },
        current
      );
      if (!patchCheck.ok) {
        return {
          ok: false,
          error: { code: 'INVALID_INPUT', message: patchCheck.error },
        };
      }
      const res = await testLlmConnection(patchCheck.value);
      if (!res.ok) {
        return { ok: false, error: { code: res.errorCode, message: res.message } };
      }
      return { ok: true, latencyMs: res.latencyMs, reply: res.reply };
    }

    default:
      return {
        ok: false,
        error: { code: 'INVALID_INPUT', message: 'Unknown message type.' },
      };
  }
}

chrome.runtime.onMessage.addListener((msg: unknown, sender, sendResponse): boolean | void => {
  // Lens A #2: Strict sender.id + chrome-extension://<self> origin guard (blocks web content scripts)
  if (!isTrustedExtensionPageSender(sender, chrome.runtime.id)) {
    sendResponse({
      ok: false,
      error: { code: 'UNAUTHORIZED_SENDER', message: 'Content scripts cannot invoke agent control APIs.' },
    });
    return;
  }

  if (!msg || typeof msg !== 'object' || typeof (msg as { type?: unknown }).type !== 'string') {
    sendResponse({
      ok: false,
      error: { code: 'INVALID_INPUT', message: 'Malformed runtime message.' },
    });
    return;
  }

  handlePanelMessage(msg as PanelToBackgroundMessage)
    .then((res) => sendResponse(res))
    .catch((err) =>
      sendResponse({
        ok: false,
        error: {
          code: 'ACTION_FAILED',
          message: err instanceof Error ? err.message : 'Unexpected background error.',
        },
      })
    );
  return true;
});
