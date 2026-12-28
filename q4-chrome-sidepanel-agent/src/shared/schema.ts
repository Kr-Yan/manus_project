import { parseSafeHttpUrl, validateDomainList } from './policy';
import type { AgentAction, AgentSettings, PlannerResponse, ReasoningEffort } from './types';

const ALLOWED_ACTIONS = new Set([
  'read_page',
  'find_text',
  'scroll',
  'click',
  'fill',
  'select_option',
  'press_key',
  'tab_list',
  'tab_switch',
  'tab_open',
  'tab_close',
  'finish',
]);

const ALLOWED_SCROLL_DIRECTIONS = new Set(['up', 'down', 'top', 'bottom']);
const ALLOWED_EFFORTS = new Set<ReasoningEffort>(['none', 'low', 'medium', 'high']);

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

function extractJsonObjectString(raw: string): string {
  const trimmed = raw.trim();
  if (trimmed.startsWith('{') && trimmed.endsWith('}')) {
    return trimmed;
  }
  const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)```/i);
  if (fenced && fenced[1]) {
    return fenced[1].trim();
  }
  const firstBrace = trimmed.indexOf('{');
  const lastBrace = trimmed.lastIndexOf('}');
  if (firstBrace !== -1 && lastBrace > firstBrace) {
    return trimmed.slice(firstBrace, lastBrace + 1);
  }
  return trimmed;
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function validateTargetId(raw: unknown): ParseResult<string> {
  if (typeof raw !== 'string') return { ok: false, error: 'targetId must be a string.' };
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 64) {
    return { ok: false, error: 'targetId must be a non-empty string (<=64 chars).' };
  }
  return { ok: true, value: trimmed };
}

function validateTabId(raw: unknown): ParseResult<number> {
  if (typeof raw !== 'number' || !Number.isInteger(raw) || raw <= 0 || raw > 2_147_483_647) {
    return { ok: false, error: 'tabId must be a positive integer.' };
  }
  return { ok: true, value: raw };
}

export function validateAction(raw: unknown): ParseResult<AgentAction> {
  if (!isPlainObject(raw)) {
    return { ok: false, error: 'Action must be a JSON object.' };
  }
  const type = raw.type;
  if (typeof type !== 'string' || !ALLOWED_ACTIONS.has(type)) {
    return { ok: false, error: `Unsupported action type "${String(type)}".` };
  }

  switch (type) {
    case 'read_page':
      return { ok: true, value: { type: 'read_page' } };

    case 'tab_list':
      return { ok: true, value: { type: 'tab_list' } };

    case 'find_text': {
      if (typeof raw.query !== 'string' || !raw.query.trim() || raw.query.length > 200) {
        return { ok: false, error: 'find_text requires a non-empty query (<=200 chars).' };
      }
      return { ok: true, value: { type: 'find_text', query: raw.query.trim() } };
    }

    case 'scroll': {
      if (typeof raw.direction !== 'string' || !ALLOWED_SCROLL_DIRECTIONS.has(raw.direction)) {
        return { ok: false, error: 'scroll.direction must be up, down, top, or bottom.' };
      }
      let amount: number | undefined;
      if (raw.amount !== undefined) {
        if (typeof raw.amount !== 'number' || !Number.isFinite(raw.amount) || raw.amount < 50 || raw.amount > 5000) {
          return { ok: false, error: 'scroll.amount must be between 50 and 5000.' };
        }
        amount = Math.round(raw.amount);
      }
      return {
        ok: true,
        value: {
          type: 'scroll',
          direction: raw.direction as 'up' | 'down' | 'top' | 'bottom',
          ...(amount !== undefined ? { amount } : {}),
        },
      };
    }

    case 'click': {
      const target = validateTargetId(raw.targetId);
      if (!target.ok) return target;
      return { ok: true, value: { type: 'click', targetId: target.value } };
    }

    case 'fill': {
      const target = validateTargetId(raw.targetId);
      if (!target.ok) return target;
      if (typeof raw.value !== 'string' || raw.value.length > 2000) {
        return { ok: false, error: 'fill.value must be a string (<=2000 chars).' };
      }
      return { ok: true, value: { type: 'fill', targetId: target.value, value: raw.value } };
    }

    case 'select_option': {
      const target = validateTargetId(raw.targetId);
      if (!target.ok) return target;
      if (typeof raw.value !== 'string' || !raw.value.trim() || raw.value.length > 200) {
        return { ok: false, error: 'select_option.value must be a non-empty string (<=200 chars).' };
      }
      return { ok: true, value: { type: 'select_option', targetId: target.value, value: raw.value.trim() } };
    }

    case 'press_key': {
      if (typeof raw.key !== 'string' || !raw.key.trim() || raw.key.length > 32) {
        return { ok: false, error: 'press_key.key must be a non-empty string (<=32 chars).' };
      }
      let targetId: string | undefined;
      if (raw.targetId !== undefined && raw.targetId !== null && raw.targetId !== '') {
        const target = validateTargetId(raw.targetId);
        if (!target.ok) return target;
        targetId = target.value;
      }
      return {
        ok: true,
        value: { type: 'press_key', key: raw.key.trim(), ...(targetId ? { targetId } : {}) },
      };
    }

    case 'tab_switch': {
      const tab = validateTabId(raw.tabId);
      if (!tab.ok) return tab;
      return { ok: true, value: { type: 'tab_switch', tabId: tab.value } };
    }

    case 'tab_close': {
      const tab = validateTabId(raw.tabId);
      if (!tab.ok) return tab;
      return { ok: true, value: { type: 'tab_close', tabId: tab.value } };
    }

    case 'tab_open': {
      const urlCheck = parseSafeHttpUrl(raw.url);
      if (!urlCheck.ok) {
        return { ok: false, error: `tab_open.url invalid: ${urlCheck.error}` };
      }
      return { ok: true, value: { type: 'tab_open', url: urlCheck.url.href } };
    }

    case 'finish': {
      if (typeof raw.summary !== 'string' || !raw.summary.trim() || raw.summary.length > 3000) {
        return { ok: false, error: 'finish.summary must be a non-empty string (<=3000 chars).' };
      }
      return { ok: true, value: { type: 'finish', summary: raw.summary.trim() } };
    }

    default:
      return { ok: false, error: `Unsupported action type "${type}".` };
  }
}

export function parsePlannerResponse(rawText: unknown): ParseResult<PlannerResponse> {
  if (typeof rawText !== 'string' || !rawText.trim()) {
    return { ok: false, error: 'Empty model response.' };
  }
  const candidate = extractJsonObjectString(rawText);
  let parsed: unknown;
  try {
    parsed = JSON.parse(candidate);
  } catch {
    return { ok: false, error: 'Model output is not valid JSON.' };
  }
  if (!isPlainObject(parsed)) {
    return { ok: false, error: 'Model output JSON must be an object, not a scalar or array.' };
  }

  const thought = typeof parsed.thought === 'string' ? parsed.thought.trim().slice(0, 600) : '';
  const actionRes = validateAction(parsed.action);
  if (!actionRes.ok) {
    return { ok: false, error: actionRes.error };
  }

  let plan: string[] | undefined;
  if (parsed.plan !== undefined) {
    if (!Array.isArray(parsed.plan)) {
      return { ok: false, error: 'plan must be an array of step descriptions.' };
    }
    plan = parsed.plan
      .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
      .map((item) => item.trim().slice(0, 160))
      .slice(0, 12);
  }

  return {
    ok: true,
    value: {
      thought,
      ...(plan && plan.length > 0 ? { plan } : {}),
      action: actionRes.value,
    },
  };
}

export function validateSettingsPatch(
  patch: unknown,
  current: AgentSettings
): ParseResult<AgentSettings> {
  if (!isPlainObject(patch)) {
    return { ok: false, error: 'Settings payload must be an object.' };
  }

  let baseUrl = current.baseUrl;
  if (patch.baseUrl !== undefined) {
    const parsedUrl = parseSafeHttpUrl(patch.baseUrl);
    if (!parsedUrl.ok) {
      return { ok: false, error: `Invalid API Base URL: ${parsedUrl.error}` };
    }
    baseUrl = parsedUrl.url.href.replace(/\/+$/, '');
  }

  let apiKey = current.apiKey;
  if (patch.apiKey !== undefined) {
    if (typeof patch.apiKey !== 'string') {
      return { ok: false, error: 'API key must be a string.' };
    }
    const trimmed = patch.apiKey.trim();
    if (trimmed.length > 512) {
      return { ok: false, error: 'API key exceeds maximum allowed length.' };
    }
    // Preserve existing key if UI submits empty string when editing other fields
    if (trimmed.length > 0) {
      apiKey = trimmed;
    }
  }

  let model = current.model;
  if (patch.model !== undefined) {
    if (typeof patch.model !== 'string' || !patch.model.trim() || patch.model.trim().length > 120) {
      return { ok: false, error: 'Model ID must be a non-empty string (<=120 chars).' };
    }
    model = patch.model.trim();
  }

  let reasoningEffort = current.reasoningEffort;
  if (patch.reasoningEffort !== undefined) {
    if (typeof patch.reasoningEffort !== 'string' || !ALLOWED_EFFORTS.has(patch.reasoningEffort as ReasoningEffort)) {
      return { ok: false, error: 'reasoningEffort must be none, low, medium, or high.' };
    }
    reasoningEffort = patch.reasoningEffort as ReasoningEffort;
  }

  let storageMode = current.storageMode;
  if (patch.storageMode !== undefined) {
    if (patch.storageMode !== 'session' && patch.storageMode !== 'local') {
      return { ok: false, error: 'storageMode must be "session" or "local".' };
    }
    storageMode = patch.storageMode;
  }

  let maxSteps = current.maxSteps;
  if (patch.maxSteps !== undefined) {
    if (typeof patch.maxSteps !== 'number' || !Number.isInteger(patch.maxSteps) || patch.maxSteps < 1 || patch.maxSteps > 20) {
      return { ok: false, error: 'maxSteps must be an integer between 1 and 20.' };
    }
    maxSteps = patch.maxSteps;
  }

  let blockedDomains = current.blockedDomains;
  if (patch.blockedDomains !== undefined) {
    const domainRes = validateDomainList(patch.blockedDomains);
    if (!domainRes.ok) {
      return domainRes;
    }
    blockedDomains = domainRes.value;
  }

  let confirmMedium = current.confirmMedium;
  if (patch.confirmMedium !== undefined) {
    if (typeof patch.confirmMedium !== 'boolean') {
      return { ok: false, error: 'confirmMedium must be a boolean.' };
    }
    confirmMedium = patch.confirmMedium;
  }

  return {
    ok: true,
    value: {
      baseUrl,
      apiKey,
      model,
      reasoningEffort,
      storageMode,
      maxSteps,
      blockedDomains,
      confirmMedium,
    },
  };
}
