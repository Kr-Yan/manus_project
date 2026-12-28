import { isHighRiskLabel } from '../shared/policy';
import {
  generateNonce,
  isSensitiveFieldMeta,
  MAX_SNAPSHOT_ELEMENTS,
  MAX_SNAPSHOT_TEXT_CHARS,
  REDACTED_PLACEHOLDER,
  stripControlChars,
  truncateText,
} from '../shared/sanitizer';
import type { PageSnapshot, SnapshotElement, SnapshotOption, TargetFingerprint } from '../shared/types';

export const AGENT_ID_ATTR = 'data-agent-id';
export const OVERLAY_ATTR = 'data-sidepilot-overlay';

const INTERACTIVE_SELECTOR = [
  'a[href]',
  'button',
  'input',
  'textarea',
  'select',
  'summary',
  '[role="button"]',
  '[role="link"]',
  '[role="tab"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="menuitem"]',
  '[role="option"]',
  '[contenteditable="true"]',
].join(',');

// Isolated-World authoritative element identity (unreachable by page JS)
const DOCUMENT_INSTANCE_ID = `doc_${generateNonce()}`;
const elementToId = new WeakMap<HTMLElement, string>();
const idToElement = new Map<string, HTMLElement>();
let nextElementSeq = 1;

export function getDocumentInstanceId(): string {
  return DOCUMENT_INSTANCE_ID;
}

function isElementVisible(el: HTMLElement): boolean {
  if (el.hasAttribute(OVERLAY_ATTR) || el.closest(`[${OVERLAY_ATTR}]`)) {
    return false;
  }
  if (el.hidden) return false;
  const style = window.getComputedStyle(el);
  if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
    return false;
  }
  const rect = el.getBoundingClientRect();
  if (rect.width <= 0 && rect.height <= 0) {
    return false;
  }
  return true;
}

function isInViewport(rect: DOMRect): boolean {
  const vh = window.innerHeight || document.documentElement.clientHeight || 800;
  const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
  return rect.bottom >= 0 && rect.top <= vh && rect.right >= 0 && rect.left <= vw;
}

/**
 * Assigns a guaranteed-unique ID strictly tracked inside the Content Script's
 * Isolated World WeakMap/Map. Never trusts webpage-supplied data-agent-id attributes.
 */
function assignStableAgentId(el: HTMLElement): string {
  const existing = elementToId.get(el);
  if (existing && idToElement.get(existing) === el) {
    if (el.getAttribute(AGENT_ID_ATTR) !== existing) {
      el.setAttribute(AGENT_ID_ATTR, existing);
    }
    return existing;
  }
  const id = `ag-${nextElementSeq++}`;
  elementToId.set(el, id);
  idToElement.set(id, el);
  el.setAttribute(AGENT_ID_ATTR, id);
  return id;
}

export function isDomElementSensitive(el: HTMLElement): boolean {
  const tag = el.tagName.toLowerCase();
  const type = el instanceof HTMLInputElement ? el.type : el.getAttribute('type') ?? '';
  const autocomplete = el.getAttribute('autocomplete') ?? '';
  const name = el.getAttribute('name') ?? '';
  const id = el.id ?? '';
  const role = el.getAttribute('role') ?? '';
  const ariaLabel = el.getAttribute('aria-label') ?? '';
  const placeholder = el.getAttribute('placeholder') ?? '';
  const labelText = getElementLabel(el);

  return isSensitiveFieldMeta({
    tag,
    type,
    autocomplete,
    name,
    id,
    role,
    isContentEditable: el.isContentEditable,
    ariaLabel: `${ariaLabel} ${labelText}`.trim(),
    placeholder,
  });
}

export function isInsideSensitiveOrFormValueNode(el: HTMLElement): boolean {
  let cur: HTMLElement | null = el;
  let depth = 0;
  while (cur && depth < 10) {
    const tag = cur.tagName.toLowerCase();
    // Never dump raw <textarea>, <select>, or <option> text into readable page textSummary
    if (tag === 'textarea' || tag === 'select' || tag === 'option') {
      return true;
    }
    if (isDomElementSensitive(cur)) {
      return true;
    }
    cur = cur.parentElement;
    depth += 1;
  }
  return false;
}

function isSubmitLikeElement(el: HTMLElement, text: string, ariaLabel: string): boolean {
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') ?? '').toLowerCase();
  if (type === 'submit') return true;
  if (tag === 'button' && el.closest('form') && (!type || type === 'submit')) {
    return true;
  }
  if (isHighRiskLabel(`${text} ${ariaLabel}`)) {
    return true;
  }
  return false;
}

function isValueBearingOrSensitiveDescendant(el: HTMLElement): boolean {
  const tag = el.tagName.toLowerCase();
  if (
    tag === 'input' ||
    tag === 'textarea' ||
    tag === 'select' ||
    tag === 'option' ||
    tag === 'script' ||
    tag === 'style' ||
    tag === 'noscript' ||
    el.isContentEditable ||
    (el.getAttribute('role') ?? '').toLowerCase() === 'textbox'
  ) {
    return true;
  }
  return isSensitiveFieldMeta({
    tag,
    type: el.getAttribute('type') ?? undefined,
    autocomplete: el.getAttribute('autocomplete') ?? undefined,
    name: el.getAttribute('name') ?? undefined,
    id: el.id || undefined,
    ariaLabel: el.getAttribute('aria-label') ?? undefined,
    placeholder: el.getAttribute('placeholder') ?? undefined,
    isContentEditable: el.isContentEditable,
  });
}

export function extractSafeSubtreeText(root: Element, maxLen: number): string {
  // Never read text from a root that is itself a value-bearing or sensitive control (e.g. direct aria-labelledby -> textarea)
  if (root instanceof HTMLElement && isValueBearingOrSensitiveDescendant(root)) {
    return '';
  }
  const parts: string[] = [];
  let totalLen = 0;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node: Node): number {
      let cur: HTMLElement | null = node.parentElement;
      while (cur && cur !== root) {
        if (isValueBearingOrSensitiveDescendant(cur)) {
          return NodeFilter.FILTER_REJECT;
        }
        cur = cur.parentElement;
      }
      const txt = (node.textContent ?? '').replace(/\s+/g, ' ').trim();
      return txt ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
    },
  });
  let current: Node | null = walker.nextNode();
  while (current && totalLen < maxLen + 20) {
    const txt = (current.textContent ?? '').replace(/\s+/g, ' ').trim();
    if (txt) {
      parts.push(txt);
      totalLen += txt.length + 1;
    }
    current = walker.nextNode();
  }
  return truncateText(parts.join(' '), maxLen);
}

const MIN_EGRESS_SCRUB_LEN = 4;

/**
 * Defense-in-depth Layer 2: collect non-trivial raw values (>=4 chars) from all
 * sensitive or hidden form/editable controls so no outbound string can leak them
 * through any unforeseen ARIA/label/summary channel.
 */
export function collectSensitiveRawValues(): string[] {
  const found = new Set<string>();
  const nodes = document.querySelectorAll<HTMLElement>(
    'input, textarea, select, [contenteditable=""], [contenteditable="true"], [role="textbox"]'
  );
  for (const el of nodes) {
    const isHiddenInput = el instanceof HTMLInputElement && el.type.toLowerCase() === 'hidden';
    if (!isHiddenInput && !isDomElementSensitive(el)) {
      continue;
    }
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      const v = el.value.trim();
      if (v.length >= MIN_EGRESS_SCRUB_LEN) found.add(v);
    } else if (el instanceof HTMLSelectElement) {
      const v = el.value.trim();
      if (v.length >= MIN_EGRESS_SCRUB_LEN) found.add(v);
      for (const opt of Array.from(el.options)) {
        const ov = opt.value.trim();
        const ot = opt.text.trim();
        if (ov.length >= MIN_EGRESS_SCRUB_LEN) found.add(ov);
        if (ot.length >= MIN_EGRESS_SCRUB_LEN) found.add(ot);
      }
    } else if (el.isContentEditable || (el.getAttribute('role') ?? '').toLowerCase() === 'textbox') {
      const t = (el.textContent ?? '').trim();
      if (t.length >= MIN_EGRESS_SCRUB_LEN) found.add(t);
    }
  }
  return Array.from(found).sort((a, b) => b.length - a.length);
}

export function scrubSensitiveText(text: string, secrets?: string[]): string {
  if (!text) return text;
  const list = secrets ?? collectSensitiveRawValues();
  if (list.length === 0) return text;
  let out = text;
  for (const secret of list) {
    if (out.includes(secret)) {
      out = out.split(secret).join(REDACTED_PLACEHOLDER);
    }
  }
  return out;
}

const STRUCTURAL_KEYS_NO_SCRUB = new Set(['id', 'documentId', 'tag', 'type', 'errorCode']);

/**
 * Recursively scrubs every outbound string property at any depth in an object/array tree,
 * guaranteeing no snapshot or action field (including name, href, formAction, title, summary, etc.)
 * can ever be forgotten.
 */
export function scrubDeepStrings<T>(value: T, secrets: string[], parentKey?: string): T {
  if (secrets.length === 0 || value === null || value === undefined) {
    return value;
  }
  if (typeof value === 'string') {
    if (parentKey && STRUCTURAL_KEYS_NO_SCRUB.has(parentKey)) {
      return value;
    }
    return scrubSensitiveText(value, secrets) as T;
  }
  if (Array.isArray(value)) {
    return value.map((item) => scrubDeepStrings(item, secrets)) as T;
  }
  if (typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = scrubDeepStrings(v, secrets, k);
    }
    return out as T;
  }
  return value;
}

export function scrubPageSnapshot(snap: PageSnapshot): PageSnapshot {
  const secrets = collectSensitiveRawValues();
  if (secrets.length === 0) return snap;
  return scrubDeepStrings(snap, secrets);
}

function getElementLabel(el: HTMLElement): string {
  const labelledBy = el.getAttribute('aria-labelledby');
  if (labelledBy) {
    const chunks: string[] = [];
    for (const refId of labelledBy.trim().split(/\s+/)) {
      if (!refId) continue;
      const refEl = document.getElementById(refId);
      if (refEl) {
        const safe = extractSafeSubtreeText(refEl, 80);
        if (safe) chunks.push(safe);
      }
    }
    if (chunks.length > 0) {
      return truncateText(chunks.join(' '), 80);
    }
  }
  const id = el.id;
  if (id) {
    try {
      const label = document.querySelector(`label[for="${CSS.escape(id)}"]`);
      if (label) {
        const safe = extractSafeSubtreeText(label, 80);
        if (safe) return safe;
      }
    } catch {
      // ignore
    }
  }
  const parentLabel = el.closest('label');
  if (parentLabel) {
    const safe = extractSafeSubtreeText(parentLabel, 80);
    if (safe) return safe;
  }
  return '';
}

function getSafeElementText(el: HTMLElement, sensitive: boolean): string {
  const tag = el.tagName.toLowerCase();
  const type = el instanceof HTMLInputElement ? el.type.toLowerCase() : el.getAttribute('type')?.toLowerCase();
  const ariaLabel = el.getAttribute('aria-label') || getElementLabel(el);
  const placeholder = el.getAttribute('placeholder') ?? '';
  const name = el.getAttribute('name') ?? '';

  if (sensitive) {
    // Outbound invariant: NEVER read innerText/textContent/value of a sensitive node
    return truncateText(ariaLabel || placeholder || name || '', 100);
  }
  if (tag === 'input' && (type === 'submit' || type === 'button' || type === 'reset')) {
    return truncateText((el as HTMLInputElement).value || ariaLabel || '', 100);
  }
  if (tag !== 'input' && tag !== 'textarea' && tag !== 'select' && !el.isContentEditable) {
    return extractSafeSubtreeText(el, 120);
  }
  return truncateText(ariaLabel || placeholder || name || '', 100);
}

export function computeElementFingerprint(el: HTMLElement, targetId: string): TargetFingerprint {
  const tag = el.tagName.toLowerCase();
  const type = el instanceof HTMLInputElement ? el.type.toLowerCase() : (el.getAttribute('type') ?? '').toLowerCase();
  const sensitive = isDomElementSensitive(el);
  const ariaLabelRaw = el.getAttribute('aria-label') || getElementLabel(el);
  const href =
    el instanceof HTMLAnchorElement && el.getAttribute('href')
      ? truncateText(el.href || el.getAttribute('href') || '', 240)
      : '';
  const formActionRaw =
    el.getAttribute('formaction') || el.closest('form')?.getAttribute('action') || '';
  return {
    documentId: DOCUMENT_INSTANCE_ID,
    url: window.location.href,
    targetId,
    tag,
    type,
    text: getSafeElementText(el, sensitive),
    ariaLabel: ariaLabelRaw ? truncateText(ariaLabelRaw, 80) : '',
    href,
    name: el.getAttribute('name') ? truncateText(el.getAttribute('name') ?? '', 60) : '',
    formAction: formActionRaw ? truncateText(formActionRaw, 240) : '',
  };
}

export function verifyElementFingerprint(el: HTMLElement, expected: TargetFingerprint): boolean {
  const current = computeElementFingerprint(el, expected.targetId);
  return (
    current.documentId === expected.documentId &&
    current.url === expected.url &&
    current.targetId === expected.targetId &&
    current.tag === expected.tag &&
    current.type === expected.type &&
    current.text === expected.text &&
    current.ariaLabel === expected.ariaLabel &&
    current.href === expected.href &&
    current.name === expected.name &&
    current.formAction === expected.formAction
  );
}

function extractReadableTextSummary(): string {
  const parts: string[] = [];
  let totalLen = 0;

  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT, {
    acceptNode(node: Node): number {
      const parent = node.parentElement;
      if (!parent) return NodeFilter.FILTER_REJECT;
      const tag = parent.tagName.toLowerCase();
      if (
        tag === 'script' ||
        tag === 'style' ||
        tag === 'noscript' ||
        tag === 'svg' ||
        tag === 'template' ||
        tag === 'textarea' ||
        tag === 'select' ||
        tag === 'option' ||
        parent.closest(`[${OVERLAY_ATTR}]`)
      ) {
        return NodeFilter.FILTER_REJECT;
      }
      if (!isElementVisible(parent) || isInsideSensitiveOrFormValueNode(parent)) {
        return NodeFilter.FILTER_REJECT;
      }
      const val = stripControlChars(node.nodeValue ?? '');
      if (!val) return NodeFilter.FILTER_SKIP;
      return NodeFilter.FILTER_ACCEPT;
    },
  });

  let current: Node | null = walker.nextNode();
  while (current && totalLen < MAX_SNAPSHOT_TEXT_CHARS) {
    const chunk = stripControlChars(current.nodeValue ?? '');
    if (chunk) {
      const remaining = MAX_SNAPSHOT_TEXT_CHARS - totalLen;
      const piece = chunk.length > remaining ? `${chunk.slice(0, Math.max(0, remaining - 1))}…` : chunk;
      parts.push(piece);
      totalLen += piece.length + 1;
    }
    current = walker.nextNode();
  }

  return parts.join(' ').trim();
}

export function capturePageSnapshot(): PageSnapshot {
  // Prune detached elements from Isolated-World map so stale nodes cannot accumulate
  for (const [id, node] of idToElement.entries()) {
    if (!document.contains(node)) {
      idToElement.delete(id);
    }
  }

  const rawNodes = Array.from(document.querySelectorAll<HTMLElement>(INTERACTIVE_SELECTOR));
  const candidates: Array<{ el: HTMLElement; rect: DOMRect; inView: boolean }> = [];

  for (const el of rawNodes) {
    if (el instanceof HTMLInputElement && el.type.toLowerCase() === 'hidden') {
      continue;
    }
    if (!isElementVisible(el)) {
      continue;
    }
    const rect = el.getBoundingClientRect();
    candidates.push({ el, rect, inView: isInViewport(rect) });
  }

  candidates.sort((a, b) => {
    if (a.inView !== b.inView) return a.inView ? -1 : 1;
    if (Math.abs(a.rect.top - b.rect.top) > 12) return a.rect.top - b.rect.top;
    return a.rect.left - b.rect.left;
  });

  const selected = candidates.slice(0, MAX_SNAPSHOT_ELEMENTS);
  let redactedCount = 0;
  const elements: SnapshotElement[] = [];

  for (const { el, inView } of selected) {
    const id = assignStableAgentId(el);
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') ?? undefined;
    const type = el instanceof HTMLInputElement ? el.type.toLowerCase() : el.getAttribute('type')?.toLowerCase();
    const sensitive = isDomElementSensitive(el);
    if (sensitive) {
      redactedCount += 1;
    }

    const ariaLabelRaw = el.getAttribute('aria-label') || getElementLabel(el);
    const ariaLabel = ariaLabelRaw ? truncateText(ariaLabelRaw, 80) : undefined;
    const placeholder = el.getAttribute('placeholder') ? truncateText(el.getAttribute('placeholder') ?? '', 60) : undefined;
    const name = el.getAttribute('name') ? truncateText(el.getAttribute('name') ?? '', 60) : undefined;
    const text = getSafeElementText(el, sensitive);

    let value: string | undefined;
    let checked: boolean | undefined;
    let selectedText: string | undefined;
    let options: SnapshotOption[] | undefined;

    if (el instanceof HTMLInputElement) {
      if (type === 'checkbox' || type === 'radio') {
        checked = el.checked;
      } else if (sensitive) {
        value = REDACTED_PLACEHOLDER;
      } else if (el.value) {
        value = truncateText(el.value, 120);
      }
    } else if (el instanceof HTMLTextAreaElement) {
      value = sensitive ? REDACTED_PLACEHOLDER : el.value ? truncateText(el.value, 160) : undefined;
    } else if (el instanceof HTMLSelectElement) {
      if (sensitive) {
        value = REDACTED_PLACEHOLDER;
        selectedText = REDACTED_PLACEHOLDER;
        options = undefined; // Never expose sensitive option values or texts
      } else {
        const opt = el.options[el.selectedIndex];
        selectedText = opt ? truncateText(opt.text, 60) : undefined;
        value = truncateText(el.value, 60);
        options = Array.from(el.options)
          .slice(0, 15)
          .map((o) => ({ value: truncateText(o.value, 60), text: truncateText(o.text, 60) }));
      }
    } else if (el.isContentEditable) {
      value = sensitive ? REDACTED_PLACEHOLDER : truncateText(el.textContent ?? '', 120);
    }

    const href =
      el instanceof HTMLAnchorElement && el.getAttribute('href')
        ? truncateText(el.href || el.getAttribute('href') || '', 240)
        : undefined;
    const formActionRaw =
      el.getAttribute('formaction') || el.closest('form')?.getAttribute('action') || '';
    const formAction = formActionRaw ? truncateText(formActionRaw, 240) : undefined;

    const disabled =
      (el as HTMLButtonElement | HTMLInputElement).disabled === true ||
      el.getAttribute('aria-disabled') === 'true';

    const inForm = Boolean(el.closest('form'));
    const isSubmitLike = isSubmitLikeElement(el, text, ariaLabel ?? '');

    elements.push({
      id,
      tag,
      ...(role ? { role } : {}),
      ...(type ? { type } : {}),
      text,
      ...(placeholder ? { placeholder } : {}),
      ...(ariaLabel ? { ariaLabel } : {}),
      ...(name ? { name } : {}),
      ...(value !== undefined ? { value } : {}),
      ...(href ? { href } : {}),
      ...(formAction ? { formAction } : {}),
      ...(disabled ? { disabled } : {}),
      ...(checked !== undefined ? { checked } : {}),
      ...(selectedText ? { selectedText } : {}),
      ...(options ? { options } : {}),
      inViewport: inView,
      sensitive,
      isSubmitLike,
      inForm,
    });
  }

  return scrubPageSnapshot({
    url: window.location.href,
    title: truncateText(document.title || '(Untitled)', 160),
    hostname: window.location.hostname.toLowerCase(),
    documentId: DOCUMENT_INSTANCE_ID,
    scrollY: Math.round(window.scrollY || document.documentElement.scrollTop || 0),
    scrollHeight: Math.round(document.documentElement.scrollHeight || document.body?.scrollHeight || 0),
    viewportHeight: Math.round(window.innerHeight || document.documentElement.clientHeight || 0),
    textSummary: extractReadableTextSummary(),
    elements,
    totalInteractiveFound: candidates.length,
    redactedCount,
    capturedAt: Date.now(),
  });
}

/**
 * Resolves a target strictly from the Isolated-World registry.
 * Immune to webpage attribute spoofing or post-approval DOM node replacement.
 */
export function findElementByAgentId(targetId: string): HTMLElement | null {
  if (!/^ag-\d+$/.test(targetId)) {
    return null;
  }
  const el = idToElement.get(targetId);
  if (!el || !document.contains(el) || elementToId.get(el) !== targetId) {
    idToElement.delete(targetId);
    return null;
  }
  return el;
}
