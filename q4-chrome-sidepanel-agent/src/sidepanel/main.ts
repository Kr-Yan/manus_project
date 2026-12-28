import type { PanelToBackgroundMessage, RedactedSettings, RunState } from '../shared/types';

function byId<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Missing required DOM element #${id}`);
  return el as T;
}

const elStatusPill = byId<HTMLSpanElement>('status-pill');
const elBtnNewRun = byId<HTMLButtonElement>('btn-new-run');
const elBtnSettings = byId<HTMLButtonElement>('btn-settings');
const elTabTitle = byId<HTMLDivElement>('tab-title');
const elTabHost = byId<HTMLDivElement>('tab-host');
const elTabBadge = byId<HTMLSpanElement>('tab-badge');
const elReconnectBanner = byId<HTMLDivElement>('reconnect-banner');
const elBtnReconnect = byId<HTMLButtonElement>('btn-reconnect');

const elSettingsPanel = byId<HTMLElement>('settings-panel');
const elBtnCloseSettings = byId<HTMLButtonElement>('btn-close-settings');
const elSettingsForm = byId<HTMLFormElement>('settings-form');
const elCfgBaseUrl = byId<HTMLInputElement>('cfg-base-url');
const elCfgApiKey = byId<HTMLInputElement>('cfg-api-key');
const elCfgKeyStatus = byId<HTMLSpanElement>('cfg-key-status');
const elCfgModel = byId<HTMLInputElement>('cfg-model');
const elCfgMaxSteps = byId<HTMLInputElement>('cfg-max-steps');
const elSegSession = byId<HTMLButtonElement>('seg-session');
const elSegLocal = byId<HTMLButtonElement>('seg-local');
const elStorageModeNote = byId<HTMLSpanElement>('storage-mode-note');
const elCfgBlockedDomains = byId<HTMLInputElement>('cfg-blocked-domains');
const elCfgConfirmMedium = byId<HTMLInputElement>('cfg-confirm-medium');
const elSettingsFeedback = byId<HTMLDivElement>('settings-feedback');
const elBtnTestConn = byId<HTMLButtonElement>('btn-test-conn');
const elBtnClearKey = byId<HTMLButtonElement>('btn-clear-key');

const elIdleView = byId<HTMLElement>('idle-view');
const elQuickChips = byId<HTMLDivElement>('quick-chips');
const elRestrictedView = byId<HTMLElement>('restricted-view');
const elRestrictedReason = byId<HTMLParagraphElement>('restricted-reason');

const elRunView = byId<HTMLElement>('run-view');
const elRunMeta = byId<HTMLSpanElement>('run-meta');
const elRunPromptText = byId<HTMLDivElement>('run-prompt-text');
const elPlanCard = byId<HTMLDivElement>('plan-card');
const elPlanList = byId<HTMLOListElement>('plan-list');
const elApprovalCard = byId<HTMLDivElement>('approval-card');
const elApprovalReason = byId<HTMLParagraphElement>('approval-reason');
const elApprovalAction = byId<HTMLElement>('approval-action');
const elApprovalTarget = byId<HTMLElement>('approval-target');
const elApprovalHost = byId<HTMLElement>('approval-host');
const elBtnApprove = byId<HTMLButtonElement>('btn-approve');
const elBtnReject = byId<HTMLButtonElement>('btn-reject');

const elOutcomeCard = byId<HTMLDivElement>('outcome-card');
const elOutcomeKicker = byId<HTMLSpanElement>('outcome-kicker');
const elOutcomeBody = byId<HTMLDivElement>('outcome-body');
const elOutcomeActions = byId<HTMLDivElement>('outcome-actions');
const elBtnCopyTrace = byId<HTMLButtonElement>('btn-copy-trace');
const elBtnRetry = byId<HTMLButtonElement>('btn-retry');
const elBtnOpenSettingsErr = byId<HTMLButtonElement>('btn-open-settings-err');

const elStepsCard = byId<HTMLDivElement>('steps-card');
const elStepsCount = byId<HTMLSpanElement>('steps-count');
const elStepsList = byId<HTMLDivElement>('steps-list');

const elComposerError = byId<HTMLDivElement>('composer-error');
const elPromptInput = byId<HTMLTextAreaElement>('prompt-input');
const elCharCount = byId<HTMLSpanElement>('char-count');
const elBtnRun = byId<HTMLButtonElement>('btn-run');
const elBtnStop = byId<HTMLButtonElement>('btn-stop');

let currentState: RunState | null = null;
let currentSettings: RedactedSettings | null = null;
let settingsOpen = false;
let selectedStorageMode: 'session' | 'local' = 'session';
let port: chrome.runtime.Port | null = null;
let heartbeatTimer: number | null = null;
let reconnectTimer: number | null = null;
let isStartingRun = false;

function getPreferredTabIdFromQuery(): number | undefined {
  try {
    const params = new URLSearchParams(window.location.search);
    const raw = params.get('tabId');
    if (!raw) return undefined;
    const num = Number(raw);
    return Number.isInteger(num) && num > 0 ? num : undefined;
  } catch {
    return undefined;
  }
}

const preferredTabId = getPreferredTabIdFromQuery();

async function sendMessage<T = Record<string, unknown>>(msg: PanelToBackgroundMessage): Promise<T> {
  return chrome.runtime.sendMessage(msg) as Promise<T>;
}

function setComposerError(text: string | null): void {
  if (!text) {
    elComposerError.textContent = '';
    elComposerError.classList.add('hidden');
  } else {
    elComposerError.textContent = text;
    elComposerError.classList.remove('hidden');
  }
}

function setSettingsFeedback(kind: 'ok' | 'err' | null, text = ''): void {
  elSettingsFeedback.className = 'inline-feedback';
  if (!kind) {
    elSettingsFeedback.classList.add('hidden');
    elSettingsFeedback.textContent = '';
    return;
  }
  elSettingsFeedback.classList.add(kind === 'ok' ? 'feedback-ok' : 'feedback-err');
  elSettingsFeedback.textContent = text;
}

function setStorageModeUi(mode: 'session' | 'local'): void {
  selectedStorageMode = mode;
  elSegSession.classList.toggle('active', mode === 'session');
  elSegLocal.classList.toggle('active', mode === 'local');
  elStorageModeNote.textContent =
    mode === 'session'
      ? 'Cleared automatically when Chrome closes (recommended).'
      : 'Persisted in Chrome local extension storage on this machine until cleared.';
}

function populateSettingsForm(settings: RedactedSettings): void {
  currentSettings = settings;
  elCfgBaseUrl.value = settings.baseUrl;
  elCfgApiKey.value = '';
  elCfgModel.value = settings.model;
  elCfgMaxSteps.value = String(settings.maxSteps);
  elCfgBlockedDomains.value = settings.blockedDomains.join(', ');
  elCfgConfirmMedium.checked = settings.confirmMedium;
  setStorageModeUi(settings.storageMode);

  if (settings.hasApiKey) {
    elCfgKeyStatus.textContent = `Saved (${settings.apiKeyPreview})`;
    elCfgApiKey.placeholder = 'Leave blank to keep saved key';
    elBtnClearKey.classList.remove('hidden');
    elBtnCloseSettings.classList.remove('hidden');
  } else {
    elCfgKeyStatus.textContent = 'Required';
    elCfgApiKey.placeholder = 'sk-...';
    elBtnClearKey.classList.add('hidden');
    elBtnCloseSettings.classList.add('hidden');
  }
}

function statusLabel(status: RunState['status']): string {
  switch (status) {
    case 'idle':
      return 'Idle';
    case 'planning':
      return 'Planning';
    case 'running':
      return 'Running';
    case 'awaiting_approval':
      return 'Approval';
    case 'completed':
      return 'Done';
    case 'failed':
      return 'Failed';
    case 'stopped':
      return 'Stopped';
  }
}

function render(): void {
  const state = currentState;
  const settings = currentSettings;
  if (!state || !settings) return;

  // Top status pill
  elStatusPill.textContent = statusLabel(state.status);
  elStatusPill.className = `status-pill status-${state.status}`;

  // Context bar
  elTabTitle.textContent = state.activeTab.title || 'No active web tab';
  elTabHost.textContent = state.activeTab.hostname || state.activeTab.url || '—';
  if (state.activeTab.allowed) {
    elTabBadge.textContent = 'Ready';
    elTabBadge.className = 'tab-badge badge-ok';
    elTabBadge.title = state.activeTab.url;
  } else {
    elTabBadge.textContent = 'Restricted';
    elTabBadge.className = 'tab-badge badge-restricted';
    elTabBadge.title = state.activeTab.reason || 'Restricted tab';
  }

  // Determine whether settings card must be visible (mandatory inline onboarding if no key)
  const mustConfigure = !settings.hasApiKey;
  const showSettings = mustConfigure || settingsOpen;
  elSettingsPanel.classList.toggle('hidden', !showSettings);

  // Restricted page warning when idle/no run active
  const showRestricted = !showSettings && !state.activeTab.allowed && state.status === 'idle';
  elRestrictedView.classList.toggle('hidden', !showRestricted);
  if (showRestricted) {
    elRestrictedReason.textContent =
      state.activeTab.reason || 'This page cannot be automated. Switch to an http:// or https:// tab.';
  }

  // Idle vs Run views
  const isIdle = state.status === 'idle';
  elIdleView.classList.toggle('hidden', showSettings || !isIdle);
  elRunView.classList.toggle('hidden', showSettings || isIdle);

  // Composer buttons
  const activeRun =
    state.status === 'planning' || state.status === 'running' || state.status === 'awaiting_approval';
  elBtnRun.classList.toggle('hidden', activeRun);
  elBtnStop.classList.toggle('hidden', !activeRun);
  elBtnRun.disabled = !settings.hasApiKey || !state.activeTab.allowed;

  if (!isIdle) {
    elRunPromptText.textContent = state.prompt;
    const elapsedSec =
      state.startedAt !== null
        ? Math.max(0, Math.round(((state.finishedAt ?? Date.now()) - state.startedAt) / 1000))
        : 0;
    elRunMeta.textContent = `Step ${state.steps.length} / ${state.maxSteps} · ${elapsedSec}s`;

    // Plan preview
    if (state.plan.length > 0) {
      elPlanCard.classList.remove('hidden');
      elPlanList.innerHTML = '';
      for (const p of state.plan) {
        const li = document.createElement('li');
        li.className = `plan-item is-${p.status}`;
        const dot = document.createElement('span');
        dot.className = 'plan-dot';
        dot.textContent = p.status === 'done' ? '✓' : String(p.index);
        const text = document.createElement('span');
        text.className = 'plan-text';
        text.textContent = p.description;
        li.append(dot, text);
        elPlanList.appendChild(li);
      }
    } else {
      elPlanCard.classList.add('hidden');
    }

    // Approval card
    if (state.status === 'awaiting_approval' && state.pendingApproval) {
      const a = state.pendingApproval;
      elApprovalCard.classList.remove('hidden');
      elApprovalReason.textContent = a.riskReason;
      elApprovalAction.textContent = a.action.type;
      elApprovalTarget.textContent = a.targetSummary;
      elApprovalHost.textContent = a.targetHost || a.targetUrl;
      elBtnApprove.disabled = false;
      elBtnReject.disabled = false;
    } else {
      elApprovalCard.classList.add('hidden');
    }

    // Outcome / Error card
    if (state.status === 'completed') {
      elOutcomeCard.className = 'card outcome-card outcome-ok';
      elOutcomeKicker.textContent = 'Completed';
      elOutcomeBody.textContent = state.finalAnswer || 'Task finished successfully.';
      elOutcomeActions.classList.add('hidden');
    } else if (state.status === 'failed' && state.error?.code === 'TARGET_CHANGED') {
      elOutcomeCard.className = 'card outcome-card outcome-security';
      elOutcomeKicker.textContent = 'Security Block · Target Changed';
      elOutcomeBody.textContent =
        `[TARGET_CHANGED] ${state.error.message} Re-scan the page before approving again.`;
      elBtnRetry.textContent = 'Re-scan & Retry';
      elOutcomeActions.classList.remove('hidden');
    } else if (state.status === 'failed' || state.status === 'stopped') {
      elOutcomeCard.className = 'card outcome-card outcome-err';
      elOutcomeKicker.textContent = state.status === 'stopped' ? 'Stopped' : 'Error';
      elOutcomeBody.textContent = state.error
        ? `[${state.error.code}] ${state.error.message}`
        : 'Execution did not complete.';
      elBtnRetry.textContent = 'Retry';
      elOutcomeActions.classList.remove('hidden');
    } else {
      elOutcomeCard.classList.add('hidden');
    }

    // Live steps timeline
    if (state.steps.length > 0) {
      elStepsCard.classList.remove('hidden');
      elStepsCount.textContent = `${state.steps.length} step${state.steps.length === 1 ? '' : 's'}`;
      elStepsList.innerHTML = '';
      for (const s of state.steps) {
        const row = document.createElement('div');
        row.className = `step-row step-${s.status}`;

        const top = document.createElement('div');
        top.className = 'step-top';

        const title = document.createElement('div');
        title.className = 'step-title';
        title.textContent = `#${s.stepNumber} · ${s.action.type}`;

        const tags = document.createElement('div');
        tags.className = 'step-tags';
        const riskTag = document.createElement('span');
        riskTag.className = `risk-tag risk-${s.risk}`;
        riskTag.textContent = s.risk;
        tags.appendChild(riskTag);

        top.append(title, tags);
        row.appendChild(top);

        if (s.targetSummary) {
          const target = document.createElement('div');
          target.className = 'step-target';
          target.textContent = s.targetSummary;
          row.appendChild(target);
        }

        if (s.resultSummary) {
          const result = document.createElement('div');
          result.className = 'step-result';
          result.textContent = s.resultSummary;
          row.appendChild(result);
        }

        elStepsList.appendChild(row);
      }
    } else {
      elStepsCard.classList.add('hidden');
    }
  }
}

function connectPort(): void {
  if (reconnectTimer !== null) {
    window.clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (heartbeatTimer !== null) {
    window.clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }

  try {
    port = chrome.runtime.connect({ name: 'sidepanel' });
  } catch {
    elReconnectBanner.classList.remove('hidden');
    reconnectTimer = window.setTimeout(connectPort, 1000);
    return;
  }

  elReconnectBanner.classList.add('hidden');

  port.onMessage.addListener((msg: { type?: string; state?: RunState }) => {
    if (msg?.type === 'STATE_UPDATE' && msg.state) {
      currentState = msg.state;
      render();
    }
  });

  port.onDisconnect.addListener(() => {
    port = null;
    if (heartbeatTimer !== null) {
      window.clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
    elReconnectBanner.classList.remove('hidden');
    reconnectTimer = window.setTimeout(connectPort, 800);
  });

  // Lens A #3: Heartbeat keeps MV3 Service Worker awake while Side Panel is open
  heartbeatTimer = window.setInterval(() => {
    try {
      port?.postMessage({ type: 'PING' });
    } catch {
      // handled by onDisconnect
    }
  }, 18_000);
}

async function bootstrap(): Promise<void> {
  connectPort();
  const [settingsRes, stateRes] = await Promise.all([
    sendMessage<{ ok: boolean; settings?: RedactedSettings }>({ type: 'GET_SETTINGS' }),
    sendMessage<{ ok: boolean; state?: RunState }>({ type: 'GET_STATE', preferredTabId }),
  ]);

  if (settingsRes?.ok && settingsRes.settings) {
    populateSettingsForm(settingsRes.settings);
    if (!settingsRes.settings.hasApiKey) {
      settingsOpen = true;
    }
  }
  if (stateRes?.ok && stateRes.state) {
    currentState = stateRes.state;
  }
  render();
}

async function startTask(): Promise<void> {
  if (isStartingRun) return;
  setComposerError(null);
  const prompt = elPromptInput.value.trim();
  if (!prompt) {
    setComposerError('Please enter a task description before clicking Run.');
    return;
  }
  isStartingRun = true;
  elBtnRun.disabled = true;
  try {
    const res = await sendMessage<{ ok: boolean; state?: RunState; error?: { code: string; message: string } }>({
      type: 'START_RUN',
      prompt,
      preferredTabId,
    });
    if (!res?.ok) {
      setComposerError(res?.error ? `[${res.error.code}] ${res.error.message}` : 'Failed to start task.');
      return;
    }
    if (res.state) {
      currentState = res.state;
      settingsOpen = false;
      render();
    }
  } finally {
    isStartingRun = false;
    render();
  }
}

// Event bindings
elBtnSettings.addEventListener('click', () => {
  settingsOpen = !settingsOpen;
  setSettingsFeedback(null);
  render();
});

elBtnCloseSettings.addEventListener('click', () => {
  settingsOpen = false;
  setSettingsFeedback(null);
  render();
});

elBtnOpenSettingsErr.addEventListener('click', () => {
  settingsOpen = true;
  setSettingsFeedback(null);
  render();
});

elBtnNewRun.addEventListener('click', async () => {
  setComposerError(null);
  const res = await sendMessage<{ ok: boolean; state?: RunState }>({ type: 'RESET_RUN' });
  if (res?.ok && res.state) {
    currentState = res.state;
    settingsOpen = false;
    render();
  }
});

elBtnReconnect.addEventListener('click', () => {
  connectPort();
  void bootstrap();
});

elSegSession.addEventListener('click', () => setStorageModeUi('session'));
elSegLocal.addEventListener('click', () => setStorageModeUi('local'));

elSettingsForm.addEventListener('submit', async (ev) => {
  ev.preventDefault();
  setSettingsFeedback(null);

  const blockedDomains = elCfgBlockedDomains.value
    .split(',')
    .map((d) => d.trim())
    .filter(Boolean);

  const maxSteps = Number(elCfgMaxSteps.value);
  const res = await sendMessage<{
    ok: boolean;
    settings?: RedactedSettings;
    error?: { code: string; message: string };
  }>({
    type: 'SAVE_SETTINGS',
    settings: {
      baseUrl: elCfgBaseUrl.value.trim(),
      apiKey: elCfgApiKey.value.trim(),
      model: elCfgModel.value.trim(),
      maxSteps,
      storageMode: selectedStorageMode,
      blockedDomains,
      confirmMedium: elCfgConfirmMedium.checked,
    },
  });

  if (!res?.ok || !res.settings) {
    setSettingsFeedback('err', res?.error?.message || 'Invalid settings.');
    return;
  }

  populateSettingsForm(res.settings);
  setSettingsFeedback('ok', 'Settings saved.');
  const stateRes = await sendMessage<{ ok: boolean; state?: RunState }>({ type: 'GET_STATE', preferredTabId });
  if (stateRes?.ok && stateRes.state) {
    currentState = stateRes.state;
  }
  if (res.settings.hasApiKey) {
    settingsOpen = false;
  }
  render();
});

elBtnTestConn.addEventListener('click', async () => {
  setSettingsFeedback(null);
  elBtnTestConn.disabled = true;
  elBtnTestConn.textContent = 'Testing…';
  try {
    const res = await sendMessage<{
      ok: boolean;
      latencyMs?: number;
      reply?: string;
      error?: { code: string; message: string };
    }>({
      type: 'TEST_CONNECTION',
      baseUrl: elCfgBaseUrl.value.trim(),
      apiKey: elCfgApiKey.value.trim(),
      model: elCfgModel.value.trim(),
    });
    if (res?.ok) {
      setSettingsFeedback('ok', `Connected (${res.latencyMs}ms · reply: "${res.reply}")`);
    } else {
      setSettingsFeedback('err', res?.error ? `[${res.error.code}] ${res.error.message}` : 'Connection failed.');
    }
  } finally {
    elBtnTestConn.disabled = false;
    elBtnTestConn.textContent = 'Test Connection';
  }
});

elBtnClearKey.addEventListener('click', async () => {
  const res = await sendMessage<{ ok: boolean; settings?: RedactedSettings }>({ type: 'CLEAR_API_KEY' });
  if (res?.ok && res.settings) {
    populateSettingsForm(res.settings);
    settingsOpen = true;
    setSettingsFeedback('ok', 'Stored API key removed.');
    render();
  }
});

elQuickChips.addEventListener('click', (ev) => {
  const target = (ev.target as HTMLElement).closest<HTMLButtonElement>('.chip');
  if (!target?.dataset.prompt) return;
  elPromptInput.value = target.dataset.prompt;
  elCharCount.textContent = `${elPromptInput.value.length} / 4000`;
  elPromptInput.focus();
});

elPromptInput.addEventListener('input', () => {
  elCharCount.textContent = `${elPromptInput.value.length} / 4000`;
  if (elPromptInput.value.trim()) setComposerError(null);
});

elPromptInput.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter' && !ev.shiftKey) {
    ev.preventDefault();
    if (!elBtnRun.classList.contains('hidden') && !elBtnRun.disabled) {
      void startTask();
    }
  }
});

elBtnRun.addEventListener('click', () => {
  void startTask();
});

elBtnStop.addEventListener('click', async () => {
  const res = await sendMessage<{ ok: boolean; state?: RunState }>({ type: 'STOP_RUN' });
  if (res?.ok && res.state) {
    currentState = res.state;
    render();
  }
});

elBtnRetry.addEventListener('click', async () => {
  setComposerError(null);
  const res = await sendMessage<{ ok: boolean; state?: RunState; error?: { code: string; message: string } }>({
    type: 'RETRY_RUN',
    preferredTabId,
  });
  if (!res?.ok) {
    setComposerError(res?.error?.message || 'Unable to retry.');
    return;
  }
  if (res.state) {
    currentState = res.state;
    render();
  }
});

elBtnApprove.addEventListener('click', async () => {
  const pending = currentState?.pendingApproval;
  if (!pending) return;
  elBtnApprove.disabled = true;
  elBtnReject.disabled = true;
  const res = await sendMessage<{ ok: boolean; state?: RunState; error?: { code: string; message: string } }>({
    type: 'RESOLVE_APPROVAL',
    runId: pending.runId,
    stepId: pending.stepId,
    token: pending.token,
    approved: true,
  });
  if (res?.ok && res.state) {
    currentState = res.state;
    render();
  } else if (res?.error) {
    setComposerError(`[${res.error.code}] ${res.error.message}`);
  }
});

elBtnReject.addEventListener('click', async () => {
  const pending = currentState?.pendingApproval;
  if (!pending) return;
  elBtnApprove.disabled = true;
  elBtnReject.disabled = true;
  const res = await sendMessage<{ ok: boolean; state?: RunState }>({
    type: 'RESOLVE_APPROVAL',
    runId: pending.runId,
    stepId: pending.stepId,
    token: pending.token,
    approved: false,
  });
  if (res?.ok && res.state) {
    currentState = res.state;
    render();
  }
});

elBtnCopyTrace.addEventListener('click', async () => {
  if (!currentState) return;
  const lines = [
    `# SidePilot Execution Trace`,
    `- Prompt: ${currentState.prompt}`,
    `- Status: ${currentState.status}`,
    `- Steps (${currentState.steps.length}):`,
    ...currentState.steps.map(
      (s) => `  ${s.stepNumber}. [${s.status}/${s.risk}] ${s.action.type} — ${s.targetSummary ?? ''} => ${s.resultSummary ?? ''}`
    ),
    currentState.finalAnswer ? `\n## Final Answer\n${currentState.finalAnswer}` : '',
  ].filter(Boolean);

  try {
    await navigator.clipboard.writeText(lines.join('\n'));
    elBtnCopyTrace.textContent = 'Copied';
    window.setTimeout(() => {
      elBtnCopyTrace.textContent = 'Copy trace';
    }, 1500);
  } catch {
    elBtnCopyTrace.textContent = 'Copy failed';
  }
});

void bootstrap();
