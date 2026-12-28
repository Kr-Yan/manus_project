import type { AgentAction, RiskLevel, SnapshotElement } from './types';

export const MAX_URL_LENGTH = 2048;

const BUILTIN_RESTRICTED_HOSTS = [
  'chromewebstore.google.com',
];

const HIGH_RISK_LABEL_REGEX =
  /(submit|confirm|delete|remove|destroy|erase|pay|payment|purchase|checkout|place\s*order|buy\s*now|transfer|wire|send\s*money|close\s*account|deactivate|revoke|提交|确认|删除|移除|销毁|支付|付款|结算|下单|购买|转账|注销)/i;

export interface ParsedUrlResult {
  ok: true;
  url: URL;
  origin: string;
  hostname: string;
}

export interface ParsedUrlFailure {
  ok: false;
  error: string;
}

/**
 * Safely parses an HTTP(S) URL without ever throwing or using naive startsWith.
 */
export function parseSafeHttpUrl(raw: unknown): ParsedUrlResult | ParsedUrlFailure {
  if (typeof raw !== 'string') {
    return { ok: false, error: 'URL must be a string.' };
  }
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > MAX_URL_LENGTH) {
    return { ok: false, error: 'URL is empty or exceeds maximum length.' };
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return { ok: false, error: 'Malformed URL syntax.' };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, error: `Unsupported protocol "${parsed.protocol}". Only http/https are allowed.` };
  }
  if (!parsed.hostname) {
    return { ok: false, error: 'URL is missing a hostname.' };
  }
  return {
    ok: true,
    url: parsed,
    origin: parsed.origin,
    hostname: normalizeHostname(parsed.hostname),
  };
}

export function normalizeHostname(host: string): string {
  const stripped = host.trim().replace(/^\*\./, '').replace(/\.+$/, '');
  if (!stripped || stripped.length > 253) {
    return '';
  }
  // Allow bracketed IPv6 literal from URL.hostname
  if (stripped.startsWith('[') && stripped.endsWith(']')) {
    try {
      return new URL(`http://${stripped}/`).hostname.toLowerCase();
    } catch {
      return '';
    }
  }
  // Reject whitespace, paths, ports, schemes, or userinfo in bare domain patterns
  if (/[\s/?#@:\\]/.test(stripped)) {
    return '';
  }
  try {
    // Unifies ASCII, case, trailing dot, and Unicode IDN -> Punycode via WHATWG URL parser
    const parsed = new URL(`http://${stripped}/`);
    return parsed.hostname.toLowerCase().replace(/\.+$/, '');
  } catch {
    return '';
  }
}

/**
 * Exact or dot-boundary domain match. Never uses startsWith.
 * e.g. matchesDomain('sub.bank.local', 'bank.local') === true
 *      matchesDomain('bank.local.evil.com', 'bank.local') === false
 *      matchesDomain('evilbank.local', 'bank.local') === false
 */
export function matchesDomain(hostname: string, pattern: string): boolean {
  const cleanHost = normalizeHostname(hostname);
  const cleanPattern = normalizeHostname(pattern);
  if (!cleanHost || !cleanPattern) {
    return false;
  }
  if (cleanHost === cleanPattern) {
    return true;
  }
  return cleanHost.endsWith(`.${cleanPattern}`);
}

export function normalizeDomainList(domains: unknown): string[] {
  if (!Array.isArray(domains)) {
    return [];
  }
  const out = new Set<string>();
  for (const item of domains) {
    if (typeof item !== 'string') continue;
    const cleaned = normalizeHostname(item);
    if (!cleaned) continue;
    out.add(cleaned);
  }
  return Array.from(out).slice(0, 50);
}

export function validateDomainList(
  domains: unknown
): { ok: true; value: string[] } | { ok: false; error: string } {
  if (!Array.isArray(domains)) {
    return { ok: false, error: 'blockedDomains must be an array of hostnames.' };
  }
  const out = new Set<string>();
  for (const item of domains) {
    if (typeof item !== 'string') {
      return { ok: false, error: 'Each blocked domain must be a string.' };
    }
    const trimmed = item.trim();
    if (!trimmed) continue;
    const cleaned = normalizeHostname(trimmed);
    if (!cleaned) {
      return { ok: false, error: `Invalid blocked domain "${trimmed}". Use a bare hostname like example.com.` };
    }
    out.add(cleaned);
  }
  return { ok: true, value: Array.from(out).slice(0, 50) };
}

export interface UrlAccessCheck {
  allowed: boolean;
  hostname: string;
  origin: string;
  reason?: string;
}

export function checkUrlAccess(rawUrl: unknown, blockedDomains: string[] = []): UrlAccessCheck {
  const parsed = parseSafeHttpUrl(rawUrl);
  if (!parsed.ok) {
    return {
      allowed: false,
      hostname: '',
      origin: '',
      reason: parsed.error,
    };
  }

  const { hostname, url, origin } = parsed;

  for (const builtin of BUILTIN_RESTRICTED_HOSTS) {
    if (matchesDomain(hostname, builtin)) {
      return {
        allowed: false,
        hostname,
        origin,
        reason: `Browser store domain "${hostname}" is restricted.`,
      };
    }
  }

  if (matchesDomain(hostname, 'chrome.google.com') && url.pathname.startsWith('/webstore')) {
    return {
      allowed: false,
      hostname,
      origin,
      reason: 'Chrome Web Store pages are restricted.',
    };
  }

  for (const blocked of normalizeDomainList(blockedDomains)) {
    if (matchesDomain(hostname, blocked)) {
      return {
        allowed: false,
        hostname,
        origin,
        reason: `Domain "${hostname}" is blocked by your privacy policy ("${blocked}").`,
      };
    }
  }

  return { allowed: true, hostname, origin };
}

export interface RiskAssessment {
  level: RiskLevel;
  requiresApproval: boolean;
  blocked?: boolean;
  reason: string;
}

export function resolveHrefOrigin(href: string | undefined, baseUrl: string): string | null {
  if (!href) return null;
  try {
    const resolved = new URL(href, baseUrl);
    if (resolved.protocol !== 'http:' && resolved.protocol !== 'https:') {
      return 'non-http';
    }
    return resolved.origin;
  } catch {
    return null;
  }
}

export function classifyActionRisk(
  action: AgentAction,
  targetElement: SnapshotElement | undefined,
  currentUrl: string,
  confirmMedium: boolean
): RiskAssessment {
  switch (action.type) {
    case 'read_page':
    case 'find_text':
    case 'scroll':
    case 'tab_list':
    case 'tab_switch':
    case 'finish':
      return {
        level: 'safe',
        requiresApproval: false,
        reason: 'Read-only or navigation-view operation.',
      };

    case 'tab_close':
      return {
        level: 'high',
        requiresApproval: true,
        reason: `Closing browser tab #${action.tabId} may discard unsaved page state.`,
      };

    case 'tab_open': {
      const currentParsed = parseSafeHttpUrl(currentUrl);
      const nextParsed = parseSafeHttpUrl(action.url);
      if (!nextParsed.ok) {
        return {
          level: 'high',
          requiresApproval: true,
          blocked: true,
          reason: `Invalid target URL: ${nextParsed.error}`,
        };
      }
      if (!currentParsed.ok || currentParsed.origin !== nextParsed.origin) {
        return {
          level: 'high',
          requiresApproval: true,
          reason: `Cross-origin navigation to "${nextParsed.hostname}" requires explicit approval.`,
        };
      }
      return {
        level: 'medium',
        requiresApproval: confirmMedium,
        reason: `Opening same-origin page on "${nextParsed.hostname}".`,
      };
    }

    case 'fill': {
      if (targetElement?.sensitive) {
        return {
          level: 'high',
          requiresApproval: true,
          blocked: true,
          reason: 'Automatic filling of password, payment, or secret fields is blocked for privacy.',
        };
      }
      return {
        level: 'medium',
        requiresApproval: confirmMedium,
        reason: 'Filling a non-sensitive form field.',
      };
    }

    case 'select_option':
      return {
        level: 'medium',
        requiresApproval: confirmMedium,
        reason: 'Selecting a dropdown option.',
      };

    case 'press_key': {
      if (action.key.toLowerCase() === 'enter') {
        if (!action.targetId || !targetElement || targetElement.inForm || targetElement.isSubmitLike) {
          return {
            level: 'high',
            requiresApproval: true,
            reason: !action.targetId
              ? 'Pressing Enter without an explicit verified non-form target can submit the active form.'
              : 'Pressing Enter inside a form or on a submit control can submit data.',
          };
        }
      }
      return {
        level: 'medium',
        requiresApproval: confirmMedium,
        reason: `Pressing key "${action.key}".`,
      };
    }

    case 'click': {
      if (targetElement?.sensitive) {
        return {
          level: 'high',
          requiresApproval: true,
          reason: 'Interacting with a sensitive field requires confirmation.',
        };
      }
      if (targetElement?.isSubmitLike) {
        return {
          level: 'high',
          requiresApproval: true,
          reason: 'Submitting a form or clicking a confirm/destructive action requires approval.',
        };
      }
      const labelCombined = [
        targetElement?.text ?? '',
        targetElement?.ariaLabel ?? '',
        targetElement?.name ?? '',
      ].join(' ');
      if (HIGH_RISK_LABEL_REGEX.test(labelCombined)) {
        return {
          level: 'high',
          requiresApproval: true,
          reason: `Control "${(targetElement?.text || targetElement?.ariaLabel || action.targetId).slice(0, 60)}" indicates a high-impact submission or destructive action.`,
        };
      }
      if (targetElement?.href) {
        const currentParsed = parseSafeHttpUrl(currentUrl);
        const destOrigin = resolveHrefOrigin(targetElement.href, currentUrl);
        if (destOrigin === 'non-http') {
          return {
            level: 'high',
            requiresApproval: true,
            blocked: true,
            reason: 'Clicking non-HTTP(S) protocol links (e.g. javascript:/data:) is blocked.',
          };
        }
        if (destOrigin && currentParsed.ok && destOrigin !== currentParsed.origin) {
          return {
            level: 'high',
            requiresApproval: true,
            reason: `Link navigates cross-origin to "${destOrigin}".`,
          };
        }
      }
      return {
        level: 'medium',
        requiresApproval: confirmMedium,
        reason: 'Clicking an in-page interactive element.',
      };
    }
  }
}

export function isHighRiskLabel(text: string): boolean {
  return HIGH_RISK_LABEL_REGEX.test(text);
}
