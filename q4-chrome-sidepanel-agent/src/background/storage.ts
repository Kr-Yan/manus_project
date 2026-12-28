import { maskApiKey } from '../shared/sanitizer';
import type { AgentSettings, RedactedSettings, RunState } from '../shared/types';

const PREFS_KEY = 'sidepilot_prefs_v1';
const LOCAL_KEY_SECRET = 'sidepilot_api_key_local_v1';
const SESSION_KEY_SECRET = 'sidepilot_api_key_session_v1';
const SESSION_RUN_STATE = 'sidepilot_run_state_v1';

export const DEFAULT_SETTINGS: AgentSettings = {
  baseUrl: 'https://api.openai.com/v1',
  apiKey: '',
  model: 'gpt-6-luna',
  reasoningEffort: 'low',
  storageMode: 'session',
  maxSteps: 12,
  blockedDomains: [],
  confirmMedium: false,
};

export async function loadSettings(): Promise<AgentSettings> {
  const [localData, sessionData] = await Promise.all([
    chrome.storage.local.get([PREFS_KEY, LOCAL_KEY_SECRET]),
    chrome.storage.session.get([SESSION_KEY_SECRET]),
  ]);

  const savedPrefs = (localData[PREFS_KEY] ?? {}) as Partial<AgentSettings>;
  const storageMode: 'session' | 'local' = savedPrefs.storageMode === 'local' ? 'local' : 'session';
  const apiKey =
    storageMode === 'local'
      ? typeof localData[LOCAL_KEY_SECRET] === 'string'
        ? localData[LOCAL_KEY_SECRET]
        : ''
      : typeof sessionData[SESSION_KEY_SECRET] === 'string'
        ? sessionData[SESSION_KEY_SECRET]
        : '';

  return {
    baseUrl: typeof savedPrefs.baseUrl === 'string' && savedPrefs.baseUrl ? savedPrefs.baseUrl : DEFAULT_SETTINGS.baseUrl,
    apiKey,
    model: typeof savedPrefs.model === 'string' && savedPrefs.model ? savedPrefs.model : DEFAULT_SETTINGS.model,
    reasoningEffort:
      savedPrefs.reasoningEffort === 'none' ||
      savedPrefs.reasoningEffort === 'low' ||
      savedPrefs.reasoningEffort === 'medium' ||
      savedPrefs.reasoningEffort === 'high'
        ? savedPrefs.reasoningEffort
        : DEFAULT_SETTINGS.reasoningEffort,
    storageMode,
    maxSteps:
      typeof savedPrefs.maxSteps === 'number' && savedPrefs.maxSteps >= 1 && savedPrefs.maxSteps <= 20
        ? savedPrefs.maxSteps
        : DEFAULT_SETTINGS.maxSteps,
    blockedDomains: Array.isArray(savedPrefs.blockedDomains) ? savedPrefs.blockedDomains : [],
    confirmMedium: Boolean(savedPrefs.confirmMedium),
  };
}

export async function saveSettings(next: AgentSettings): Promise<void> {
  const prefsOnly = {
    baseUrl: next.baseUrl,
    model: next.model,
    reasoningEffort: next.reasoningEffort,
    storageMode: next.storageMode,
    maxSteps: next.maxSteps,
    blockedDomains: next.blockedDomains,
    confirmMedium: next.confirmMedium,
  };

  if (next.storageMode === 'local') {
    await Promise.all([
      chrome.storage.local.set({
        [PREFS_KEY]: prefsOnly,
        [LOCAL_KEY_SECRET]: next.apiKey,
      }),
      chrome.storage.session.remove(SESSION_KEY_SECRET),
    ]);
  } else {
    // Session-only mode: explicitly scrub any prior local API key so none remains on disk
    await Promise.all([
      chrome.storage.local.set({ [PREFS_KEY]: prefsOnly }),
      chrome.storage.local.remove(LOCAL_KEY_SECRET),
      chrome.storage.session.set({ [SESSION_KEY_SECRET]: next.apiKey }),
    ]);
  }
}

export async function clearStoredApiKey(): Promise<void> {
  await Promise.all([
    chrome.storage.local.remove(LOCAL_KEY_SECRET),
    chrome.storage.session.remove(SESSION_KEY_SECRET),
  ]);
}

export function redactSettingsForUi(settings: AgentSettings): RedactedSettings {
  return {
    baseUrl: settings.baseUrl,
    hasApiKey: settings.apiKey.trim().length > 0,
    apiKeyPreview: maskApiKey(settings.apiKey),
    model: settings.model,
    reasoningEffort: settings.reasoningEffort,
    storageMode: settings.storageMode,
    maxSteps: settings.maxSteps,
    blockedDomains: settings.blockedDomains,
    confirmMedium: settings.confirmMedium,
  };
}

export async function saveRunState(state: RunState): Promise<void> {
  await chrome.storage.session.set({ [SESSION_RUN_STATE]: state });
}

export async function loadRunState(): Promise<RunState | null> {
  const data = await chrome.storage.session.get(SESSION_RUN_STATE);
  const saved = data[SESSION_RUN_STATE] as RunState | undefined;
  return saved && typeof saved === 'object' ? saved : null;
}
