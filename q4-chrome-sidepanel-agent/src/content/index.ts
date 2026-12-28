import { truncateText } from '../shared/sanitizer';
import type { AgentAction, BackgroundToContentMessage, ContentActionResult, TargetFingerprint } from '../shared/types';
import {
  capturePageSnapshot,
  collectSensitiveRawValues,
  extractSafeSubtreeText,
  findElementByAgentId,
  getDocumentInstanceId,
  isDomElementSensitive,
  isInsideSensitiveOrFormValueNode,
  OVERLAY_ATTR,
  scrubDeepStrings,
  verifyElementFingerprint,
} from './dom-snapshot';
import { clearHighlight, highlightElement } from './highlighter';

declare global {
  interface Window {
    __SIDEPILOT_CONTENT_READY__?: boolean;
  }
}

function summarizeElement(el: HTMLElement): string {
  const tag = el.tagName.toLowerCase();
  if (isDomElementSensitive(el)) {
    const safeLabel = truncateText(
      el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || 'sensitive field',
      60
    );
    return `<${tag}> "${safeLabel}" [REDACTED]`;
  }
  const label = truncateText(
    el.getAttribute('aria-label') ||
      (el instanceof HTMLInputElement
        ? el.placeholder || el.name || el.type
        : extractSafeSubtreeText(el, 60)),
    60
  );
  return label ? `<${tag}> "${label}"` : `<${tag}>`;
}

function setNativeInputValue(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
  if (descriptor && descriptor.set) {
    descriptor.set.call(el, value);
  } else {
    el.value = value;
  }
  el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
  el.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function runFindText(query: string, stepNumber: number): Promise<ContentActionResult> {
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return { ok: false, errorCode: 'INVALID_INPUT', summary: 'Empty search query.' };
  }
  const matches: Array<{ el: HTMLElement; snippet: string }> = [];
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  let node = walker.nextNode();
  while (node && matches.length < 8) {
    const parent = node.parentElement;
    if (
      parent &&
      !parent.closest(`[${OVERLAY_ATTR}]`) &&
      !['script', 'style', 'noscript', 'textarea', 'select', 'option'].includes(parent.tagName.toLowerCase()) &&
      !isInsideSensitiveOrFormValueNode(parent)
    ) {
      const text = (node.nodeValue ?? '').trim();
      if (text.toLowerCase().includes(needle)) {
        const style = window.getComputedStyle(parent);
        if (style.display !== 'none' && style.visibility !== 'hidden') {
          matches.push({ el: parent, snippet: truncateText(text, 140) });
        }
      }
    }
    node = walker.nextNode();
  }

  if (matches.length === 0) {
    return {
      ok: false,
      errorCode: 'ELEMENT_NOT_FOUND',
      summary: `Text "${query}" was not found on the current page.`,
      snapshot: capturePageSnapshot(),
    };
  }

  const first = matches[0];
  highlightElement(first.el, stepNumber, `Found "${truncateText(query, 28)}"`);
  await sleep(140);
  const summaryLines = matches.map((m, i) => `${i + 1}. ${m.snippet}`).join(' | ');
  return {
    ok: true,
    summary: `Found ${matches.length} match(es) for "${query}" and scrolled to the first match: ${summaryLines}`,
    elementSummary: summarizeElement(first.el),
    snapshot: capturePageSnapshot(),
  };
}

interface ExecutionGuardOptions {
  approved?: boolean;
  expectedFingerprint?: TargetFingerprint;
}

function verifyApprovalTarget(expected: TargetFingerprint | undefined): ContentActionResult | null {
  if (!expected) return null;
  if (expected.documentId !== getDocumentInstanceId() || expected.url !== window.location.href) {
    clearHighlight();
    return {
      ok: false,
      errorCode: 'TARGET_CHANGED',
      summary: 'Document navigated or reloaded while waiting for approval. Action aborted with zero side effects.',
    };
  }
  const el = findElementByAgentId(expected.targetId);
  if (!el || !verifyElementFingerprint(el, expected)) {
    clearHighlight();
    return {
      ok: false,
      errorCode: 'TARGET_CHANGED',
      summary: `Approved target (${expected.targetId}) was replaced or mutated before execution. Action aborted safely.`,
    };
  }
  return null;
}

function assertTargetSafeForSideEffect(
  el: HTMLElement,
  expectedFingerprint: TargetFingerprint | undefined,
  opts: {
    forbidSensitive?: boolean;
    requireEnabled?: boolean;
    expectedForm?: HTMLFormElement | null;
    expectedFormAction?: string;
  } = {}
): ContentActionResult | null {
  const fpFailure = verifyApprovalTarget(expectedFingerprint);
  if (fpFailure) {
    return fpFailure;
  }
  if (!document.contains(el)) {
    clearHighlight();
    return {
      ok: false,
      errorCode: 'TARGET_CHANGED',
      summary: 'Target element became disconnected before side effect. Action aborted safely.',
    };
  }
  if (opts.forbidSensitive && isDomElementSensitive(el)) {
    clearHighlight();
    return {
      ok: false,
      errorCode: 'SENSITIVE_FIELD_BLOCKED',
      summary: 'Blocked automatic write because target element became a sensitive field.',
    };
  }
  if (
    opts.requireEnabled &&
    ((el as HTMLButtonElement | HTMLInputElement).disabled === true ||
      el.getAttribute('aria-disabled') === 'true')
  ) {
    clearHighlight();
    return {
      ok: false,
      errorCode: 'TARGET_CHANGED',
      summary: 'Target element became disabled before execution. Action aborted safely.',
    };
  }
  if (opts.expectedForm !== undefined) {
    const curForm = el.closest('form');
    const curAction = curForm?.getAttribute('action') ?? '';
    if (curForm !== opts.expectedForm || curAction !== (opts.expectedFormAction ?? '')) {
      clearHighlight();
      return {
        ok: false,
        errorCode: 'TARGET_CHANGED',
        summary: 'Target form or form action changed before submission. Action aborted safely.',
      };
    }
  }
  return null;
}

function scrubActionResult(res: ContentActionResult): ContentActionResult {
  const secrets = collectSensitiveRawValues();
  if (secrets.length === 0) return res;
  return scrubDeepStrings(res, secrets);
}

async function executeDomAction(
  action: AgentAction,
  stepNumber: number,
  options: ExecutionGuardOptions = {}
): Promise<ContentActionResult> {
  const guardFailure = verifyApprovalTarget(options.expectedFingerprint);
  if (guardFailure) {
    return guardFailure;
  }

  switch (action.type) {
    case 'read_page': {
      const snap = capturePageSnapshot();
      return {
        ok: true,
        summary: `Captured "${snap.title}" (${snap.elements.length} interactive elements, ${snap.redactedCount} redacted).`,
        snapshot: snap,
      };
    }

    case 'find_text':
      return runFindText(action.query, stepNumber);

    case 'scroll': {
      const beforeY = Math.round(window.scrollY || document.documentElement.scrollTop || 0);
      const amount = action.amount ?? Math.round((window.innerHeight || 700) * 0.78);
      if (action.direction === 'top') {
        window.scrollTo({ top: 0, behavior: 'instant' });
      } else if (action.direction === 'bottom') {
        window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' });
      } else if (action.direction === 'down') {
        window.scrollBy({ top: amount, behavior: 'instant' });
      } else {
        window.scrollBy({ top: -amount, behavior: 'instant' });
      }
      await sleep(120);
      const afterY = Math.round(window.scrollY || document.documentElement.scrollTop || 0);
      const snap = capturePageSnapshot();
      const moved = afterY !== beforeY;
      return {
        ok: true,
        summary: moved
          ? `Scrolled ${action.direction} from y=${beforeY} to y=${afterY} (page height ${snap.scrollHeight}).`
          : `Scroll ${action.direction} reached boundary at y=${afterY} (page height ${snap.scrollHeight}).`,
        snapshot: snap,
      };
    }

    case 'click': {
      const el = findElementByAgentId(action.targetId);
      if (!el || !document.contains(el)) {
        return {
          ok: false,
          errorCode: 'ELEMENT_NOT_FOUND',
          summary: `Element ${action.targetId} is not present in the current DOM.`,
          snapshot: capturePageSnapshot(),
        };
      }
      if ((el as HTMLButtonElement).disabled || el.getAttribute('aria-disabled') === 'true') {
        return {
          ok: false,
          errorCode: 'ACTION_FAILED',
          summary: `Element ${action.targetId} (${summarizeElement(el)}) is disabled.`,
          snapshot: capturePageSnapshot(),
        };
      }

      const desc = summarizeElement(el);
      highlightElement(el, stepNumber, `Clicking ${truncateText(desc, 32)}`);
      // Approved actions were already highlighted during human review: 0ms async window
      if (!options.approved) {
        await sleep(160);
      }

      const postSleepGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
        requireEnabled: true,
      });
      if (postSleepGuard) {
        return postSleepGuard;
      }

      const urlBefore = window.location.href;
      el.focus({ preventScroll: true });
      // Re-verify immediately after synchronous focus handler and right before click (zero await)
      const preClickGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
        requireEnabled: true,
      });
      if (preClickGuard) {
        return preClickGuard;
      }
      const finalDesc = summarizeElement(el);
      el.click();
      await sleep(220);

      const urlAfter = window.location.href;
      const navigated = urlAfter !== urlBefore;
      return {
        ok: true,
        navigated,
        elementSummary: finalDesc,
        summary: navigated
          ? `Clicked ${finalDesc} (${action.targetId}) and navigated to ${urlAfter}.`
          : `Clicked ${finalDesc} (${action.targetId}).`,
        snapshot: capturePageSnapshot(),
      };
    }

    case 'fill': {
      const el = findElementByAgentId(action.targetId);
      if (!el || !document.contains(el)) {
        return {
          ok: false,
          errorCode: 'ELEMENT_NOT_FOUND',
          summary: `Input element ${action.targetId} not found.`,
          snapshot: capturePageSnapshot(),
        };
      }
      // Defense in depth (Lens A #1): refuse sensitive fields right in Content Script too
      if (isDomElementSensitive(el)) {
        return {
          ok: false,
          errorCode: 'SENSITIVE_FIELD_BLOCKED',
          summary: `Blocked automatic fill on sensitive field ${action.targetId}.`,
        };
      }

      const desc = summarizeElement(el);
      highlightElement(el, stepNumber, `Filling ${truncateText(desc, 32)}`);
      if (!options.approved) {
        await sleep(140);
      }

      const postSleepFillGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
        forbidSensitive: true,
        requireEnabled: true,
      });
      if (postSleepFillGuard) {
        return postSleepFillGuard;
      }

      if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
        if (el.disabled || el.readOnly) {
          return {
            ok: false,
            errorCode: 'ACTION_FAILED',
            summary: `Input ${desc} is disabled or read-only.`,
            snapshot: capturePageSnapshot(),
          };
        }
        el.focus({ preventScroll: true });
        // Re-verify immediately after synchronous onfocus handler and right before write (zero await)
        const preWriteGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
          forbidSensitive: true,
          requireEnabled: true,
        });
        if (preWriteGuard) {
          return preWriteGuard;
        }
        if (el.readOnly) {
          clearHighlight();
          return {
            ok: false,
            errorCode: 'TARGET_CHANGED',
            summary: `Input ${desc} became read-only during focus.`,
          };
        }
        setNativeInputValue(el, action.value);
        await sleep(80);
        const verified = el.value === action.value;
        return {
          ok: verified,
          ...(verified ? {} : { errorCode: 'ACTION_FAILED' as const }),
          elementSummary: desc,
          summary: verified
            ? `Filled ${desc} (${action.targetId}) with "${truncateText(action.value, 60)}" (verified).`
            : `Attempted to fill ${desc}, but field value became "${truncateText(el.value, 60)}".`,
          snapshot: capturePageSnapshot(),
        };
      }

      if (el.isContentEditable) {
        el.focus({ preventScroll: true });
        const preEditableWriteGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
          forbidSensitive: true,
        });
        if (preEditableWriteGuard) {
          return preEditableWriteGuard;
        }
        el.textContent = action.value;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        await sleep(80);
        return {
          ok: true,
          elementSummary: desc,
          summary: `Filled editable area ${desc} (${action.targetId}).`,
          snapshot: capturePageSnapshot(),
        };
      }

      return {
        ok: false,
        errorCode: 'ACTION_FAILED',
        summary: `Element ${desc} (${action.targetId}) is not a text input or textarea.`,
        snapshot: capturePageSnapshot(),
      };
    }

    case 'select_option': {
      const el = findElementByAgentId(action.targetId);
      if (!el || !(el instanceof HTMLSelectElement)) {
        return {
          ok: false,
          errorCode: 'ELEMENT_NOT_FOUND',
          summary: `Dropdown element ${action.targetId} not found.`,
          snapshot: capturePageSnapshot(),
        };
      }
      const desc = summarizeElement(el);
      highlightElement(el, stepNumber, `Selecting "${truncateText(action.value, 24)}"`);
      if (!options.approved) {
        await sleep(140);
      }

      const postSleepSelectGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
        forbidSensitive: true,
        requireEnabled: true,
      });
      if (postSleepSelectGuard) {
        return postSleepSelectGuard;
      }
      el.focus({ preventScroll: true });
      const preSelectGuard = assertTargetSafeForSideEffect(el, options.expectedFingerprint, {
        forbidSensitive: true,
        requireEnabled: true,
      });
      if (preSelectGuard) {
        return preSelectGuard;
      }
      const needle = action.value.trim().toLowerCase();
      const matched = Array.from(el.options).find(
        (o) => o.value.toLowerCase() === needle || o.text.trim().toLowerCase() === needle
      );
      if (!matched) {
        return {
          ok: false,
          errorCode: 'ACTION_FAILED',
          summary: `Option "${action.value}" not found in ${desc}.`,
          snapshot: capturePageSnapshot(),
        };
      }
      el.value = matched.value;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      await sleep(80);
      return {
        ok: true,
        elementSummary: desc,
        summary: `Selected "${matched.text.trim()}" in ${desc} (${action.targetId}).`,
        snapshot: capturePageSnapshot(),
      };
    }

    case 'press_key': {
      let target: HTMLElement = (document.activeElement as HTMLElement) || document.body;
      if (action.targetId) {
        const found = findElementByAgentId(action.targetId);
        if (!found) {
          return {
            ok: false,
            errorCode: 'ELEMENT_NOT_FOUND',
            summary: `Element ${action.targetId} not found for press_key.`,
            snapshot: capturePageSnapshot(),
          };
        }
        target = found;
        highlightElement(target, stepNumber, `Key "${action.key}"`);
        target.focus({ preventScroll: true });
        if (!options.approved) {
          await sleep(120);
        }
      }

      const initialForm = target.closest('form');
      const initialFormAction = initialForm?.getAttribute('action') ?? '';
      const postSleepKeyGuard = assertTargetSafeForSideEffect(target, options.expectedFingerprint, {
        expectedForm: initialForm,
        expectedFormAction: initialFormAction,
      });
      if (postSleepKeyGuard) {
        return postSleepKeyGuard;
      }

      const isEnterInForm = action.key.toLowerCase() === 'enter' && Boolean(initialForm);
      if (isEnterInForm && !options.approved) {
        return {
          ok: false,
          errorCode: 'ACTION_FAILED',
          summary: 'Blocked unapproved Enter key submission inside a form.',
          snapshot: capturePageSnapshot(),
        };
      }

      const init: KeyboardEventInit = { key: action.key, bubbles: true, cancelable: true };
      target.dispatchEvent(new KeyboardEvent('keydown', init));
      target.dispatchEvent(new KeyboardEvent('keypress', init));
      target.dispatchEvent(new KeyboardEvent('keyup', init));
      if (isEnterInForm && options.approved) {
        // Re-verify immediately after synchronous key handlers before form.requestSubmit()
        const preSubmitGuard = assertTargetSafeForSideEffect(target, options.expectedFingerprint, {
          expectedForm: initialForm,
          expectedFormAction: initialFormAction,
        });
        if (preSubmitGuard) {
          return preSubmitGuard;
        }
        const form = target.closest('form');
        if (form && typeof form.requestSubmit === 'function') {
          form.requestSubmit();
        }
      }
      await sleep(180);
      return {
        ok: true,
        elementSummary: summarizeElement(target),
        summary: `Pressed "${action.key}" on ${summarizeElement(target)}.`,
        snapshot: capturePageSnapshot(),
      };
    }

    default:
      return {
        ok: false,
        errorCode: 'INVALID_INPUT',
        summary: `Action "${action.type}" is not a DOM content action.`,
      };
  }
}

if (!window.__SIDEPILOT_CONTENT_READY__) {
  window.__SIDEPILOT_CONTENT_READY__ = true;

  chrome.runtime.onMessage.addListener(
    (msg: BackgroundToContentMessage, sender, sendResponse): boolean | void => {
      // Strict sender validation (I2): reject anything not originating from our extension
      if (sender.id !== chrome.runtime.id) {
        return;
      }
      if (!msg || typeof msg !== 'object' || typeof msg.type !== 'string') {
        return;
      }

      if (msg.type === 'PING') {
        sendResponse({ ok: true, ready: true });
        return;
      }

      if (msg.type === 'CAPTURE_SNAPSHOT') {
        try {
          sendResponse({ ok: true, snapshot: capturePageSnapshot() });
        } catch (err) {
          sendResponse({
            ok: false,
            errorCode: 'ACTION_FAILED',
            summary: err instanceof Error ? err.message : 'Failed to capture snapshot.',
          });
        }
        return;
      }

      if (msg.type === 'HIGHLIGHT_ELEMENT') {
        const el = findElementByAgentId(msg.targetId);
        if (el) {
          highlightElement(el, msg.stepNumber, msg.label);
          sendResponse({ ok: true });
        } else {
          sendResponse({ ok: false, errorCode: 'ELEMENT_NOT_FOUND' });
        }
        return;
      }

      if (msg.type === 'CLEAR_HIGHLIGHT') {
        clearHighlight();
        sendResponse({ ok: true });
        return;
      }

      if (msg.type === 'EXECUTE_ACTION') {
        executeDomAction(msg.action, msg.stepNumber, {
          approved: msg.approved,
          expectedFingerprint: msg.expectedFingerprint,
        })
          .then((res) => sendResponse(scrubActionResult(res)))
          .catch((err) =>
            sendResponse({
              ok: false,
              errorCode: 'ACTION_FAILED',
              summary: err instanceof Error ? err.message : 'Unexpected DOM execution error.',
            })
          );
        return true; // async response
      }
    }
  );
}
