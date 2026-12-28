export const REDACTED_PLACEHOLDER = '[REDACTED_SENSITIVE]';
export const MAX_PROMPT_CHARS = 4000;
export const MAX_PAYLOAD_BYTES = 131072; // 128 KB
export const MAX_SNAPSHOT_ELEMENTS = 180;
export const MAX_SNAPSHOT_TEXT_CHARS = 4000;

const SENSITIVE_ATTR_REGEX =
  /(password|passwd|secret|token|apikey|api[\s_-]?key|private[\s_-]?key|access[\s_-]?key|cvv|cvc|card|cc[\s_-]?num|ssn|passcode|otp|one[\s_-]?time[\s_-]?code)/i;

const SENSITIVE_AUTOCOMPLETE_REGEX =
  /(current-password|new-password|one-time-code|cc-name|cc-number|cc-exp|cc-csc|cc-type)/i;

export interface FieldSensitivityInput {
  tag?: string;
  type?: string;
  autocomplete?: string;
  name?: string;
  id?: string;
  ariaLabel?: string;
  placeholder?: string;
  role?: string;
  isContentEditable?: boolean;
}

/**
 * Lens A #1: Redacts password inputs, sensitive autocomplete fields, and any input/textarea
 * whose name, id, aria-label, or placeholder matches sensitive patterns.
 */
export function isSensitiveFieldMeta(meta: FieldSensitivityInput): boolean {
  const type = (meta.type ?? '').trim().toLowerCase();
  if (type === 'password') {
    return true;
  }
  const autocomplete = (meta.autocomplete ?? '').trim().toLowerCase();
  if (autocomplete && SENSITIVE_AUTOCOMPLETE_REGEX.test(autocomplete)) {
    return true;
  }
  const tag = (meta.tag ?? '').trim().toLowerCase();
  const role = (meta.role ?? '').trim().toLowerCase();
  const isEditable =
    meta.isContentEditable === true ||
    role === 'textbox' ||
    tag === 'input' ||
    tag === 'textarea' ||
    tag === 'select' ||
    !tag;
  if (isEditable) {
    const combined = [
      meta.name ?? '',
      meta.id ?? '',
      meta.ariaLabel ?? '',
      meta.placeholder ?? '',
    ].join(' ');
    if (combined && SENSITIVE_ATTR_REGEX.test(combined)) {
      return true;
    }
  }
  return false;
}

export function stripControlChars(input: string): string {
  return input
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\u200B-\u200F\u202A-\u202E]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

export function truncateText(input: string, maxChars: number): string {
  const clean = stripControlChars(input);
  if (clean.length <= maxChars) return clean;
  return `${clean.slice(0, Math.max(0, maxChars - 1))}…`;
}

export function generateNonce(): string {
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function wrapUntrustedData(label: string, content: string, nonce: string): string {
  const escaped = content.split(nonce).join('[NONCE_STRIPPED]');
  return `<<<UNTRUSTED_PAGE_DATA_${nonce}:${label}>>>\n${escaped}\n<<<END_UNTRUSTED_PAGE_DATA_${nonce}>>>`;
}

export function utf8ByteLength(text: string): number {
  return new TextEncoder().encode(text).length;
}

export function checkPayloadSize(value: unknown, maxBytes = MAX_PAYLOAD_BYTES): { ok: boolean; bytes: number } {
  try {
    const serialized = typeof value === 'string' ? value : JSON.stringify(value);
    const bytes = utf8ByteLength(serialized);
    return { ok: bytes <= maxBytes, bytes };
  } catch {
    return { ok: false, bytes: maxBytes + 1 };
  }
}

export function validateUserPrompt(raw: unknown): { ok: true; value: string } | { ok: false; error: string } {
  if (typeof raw !== 'string') {
    return { ok: false, error: 'Prompt must be a string.' };
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: false, error: 'Please describe what you want the agent to do.' };
  }
  if (trimmed.length > MAX_PROMPT_CHARS) {
    return { ok: false, error: `Prompt exceeds the ${MAX_PROMPT_CHARS}-character limit.` };
  }
  return { ok: true, value: trimmed };
}

export function maskApiKey(key: string): string {
  const trimmed = key.trim();
  if (!trimmed) return '';
  if (trimmed.length <= 8) return '••••••••';
  return `${trimmed.slice(0, 4)}••••${trimmed.slice(-4)}`;
}
