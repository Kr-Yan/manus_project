# Design & Key Decisions — Chrome Side Panel Browser Agent (MV3)

## 1. Goal & Scope Control
- **Core User Loop**: Users describe a browser task in natural language inside the Chrome Side Panel; the MV3 Agent inspects a redacted interactive DOM snapshot of the active tab, previews its execution plan, highlights each target element on the live page while executing multi-step actions (read, find, scroll, click, fill, select, press key, tab management), pauses at a deterministic confirmation gate for high-risk actions, and reports verifiable outcomes.
- **Timebox**: 70 minutes total (Wave 2A sprint).
- **P0 (Must Ship)**:
  - Standard unpacked Manifest V3 Chrome Extension (`dist/manifest.json`, Background Service Worker, Content Script, Side Panel UI).
  - Viewport-prioritized interactive DOM snapshot engine (≤180 elements, ≤4,000 chars body text) backed by an Isolated-World `WeakMap`/`Map` element registry (immune to webpage attribute spoofing) with all-channel sensitive redaction (`textSummary`, `value`, `text`, `selectedText`, `options`) and ephemeral `#2563EB` page highlight overlay (`#N · Action`).
  - 12 real browser action tools (`read_page`, `find_text`, `scroll`, `click`, `fill`, `select_option`, `press_key`, `tab_list`, `tab_switch`, `tab_open`, `tab_close`, `finish`) with local DOM/scroll/URL post-action checks.
  - Real LLM Plan-First + Step-by-Step ReAct loop (zero mock), synchronous pre-`await` concurrency reservation + epoch-owned loop lock, `chrome.storage.session` persistence + Port heartbeat, and idempotent Content Script re-injection across navigations.
  - Deterministic 3-tier risk policy (`Safe` / `Medium` / `High-Risk`, including untargeted `Enter`) with one-time `(runId, stepId, approvalToken)` confirmation cards bound to `tabId`, `documentId`, URL, Isolated-World element identity, and target attribute/text fingerprint.
  - Complete 4-state 360px-first Side Panel UI (No-Key inline setup + connection test + Session-only/Local toggle, Idle/Quick-Chips, Plan Preview + Live Step Timeline + Approval Card, Error/Restricted/Reconnect recovery).
  - Zero-mock `verify.sh` loading real unpacked `dist/` into Chromium 156 under `xvfb-run` + Playwright with unit tests, multi-step/multi-tab E2E, privacy/prompt-injection checks, and process-tree zero-leak verification.
- **P1 (Stretch)**:
  - Sanitized execution trace copy (Markdown/JSON).
  - Custom restricted domain blocklist in Settings.
  - Quick task template chips in Side Panel idle state.
- **Non-Goals (Explicitly Excluded & Why)**:
  - Cross-origin `iframe` and Closed Shadow DOM deep traversal (browser same-origin/encapsulation boundaries; adding `all_frames` expands attack surface within the 70-min timebox).
  - CAPTCHA solving, login bypass, or automated financial checkout submission (security & compliance boundary requiring human takeover).
  - Vision/screenshot coordinate clicking (active catalog model `gpt-6-luna` has no vision capability; DOM snapshot enables deterministic targeting and field-level redaction).
  - Unattended background scraping or cloud sync (outside interactive Side Panel assistant scope).

## 2. Architecture Overview

```text
Side Panel UI (sidepanel.html / main.ts)
   │  chrome.runtime.connect('sidepanel') [Port heartbeat + live snapshots]
   │  chrome.runtime.sendMessage [validated commands / approval / settings]
   ▼
Background Service Worker (background/index.ts + coordinator.ts + llm-client.ts)
   │  [Trust Root]
   │  1. Sender Guard: sender.id === chrome.runtime.id + tabId binding check
   │  2. RunCoordinator: pre-await epoch reservation lock + chrome.storage.session state snapshots
   │  3. PolicyGuard: parsed URL protocol/hostname check + 3-tier risk + one-time approvalToken
   │  4. PromptBuilder: per-run random nonce wrapping UNTRUSTED_PAGE_DATA
   │  5. LLMClient: SW-only HTTPS fetch (OpenAI-compatible; key never leaves SW/storage)
   ├──► chrome.tabs / chrome.scripting (navigation wait + idempotent reinjection)
   │       ▼
   │    Content Script (content/index.ts + dom-snapshot.ts + highlighter.ts)
   │       - Isolated world; zero access to API key; never reads document.cookie / localStorage
   │       - In-place redaction -> [REDACTED_SENSITIVE]
   │       - Ephemeral #2563EB highlight overlay destroyed on finish/stop/unload
   └──► OpenAI-Compatible LLM Endpoint (e.g. gpt-6-luna with reasoning.effort='low')
```

The Background Service Worker acts as the sole policy enforcement point and LLM egress gateway. Every step transition persists run state to `chrome.storage.session` so Side Panel reconnects recover current UI state; forced Service Worker crash recovery during long approval pauses remains a manual/future test item (P2).

## 3. Key Decisions & Trade-offs (ADR)

| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Lens Note |
| :--- | :--- | :--- | :--- | :--- |
| **D1. Stack & Bundler** | TypeScript + `esbuild` multi-entry single-file MV3 bundler (`dist/`) + Vitest + zero-framework modular UI & CSS | React + Tailwind + CRXJS | Sub-second builds, zero `unsafe-eval` CSP friction, single-file IIFE `content.js` works reliably with `chrome.scripting.executeScript`, lightweight <30ms Side Panel startup. | Approved (Option A). `esbuild` replaces heavier Vite plugin wiring to guarantee zero MV3 chunk-import failures and strict I5 doc/build alignment. |
| **D2. Perception & Loop** | Plan-First + Step-by-Step ReAct + Interactive DOM Snapshot (`<=180` nodes, `<=4KB` text, Isolated-World `WeakMap`/`Map` element registry) + local post-action checks | Vision-only coordinate clicking | Deterministic element targeting immune to webpage attribute spoofing, low token budget, all-channel field redaction, and local DOM result checks mitigating `gpt-6-luna`'s documented missed tool-failure limit. | Approved (Option A) + Gate 3 isolated-world registry upgrade. |
| **D3. Safety & Credentials** | 3-tier code-enforced risk gate (`Safe`/`Medium`/`High-Risk`) + in-place redaction + SW-only LLM fetch + `storage.session` default (opt-in `storage.local`) | Auto-execute all actions / Content Script LLM calls | Prevents silent form submits or cross-origin jumps under prompt injection; keeps API key isolated from untrusted web pages. | Approved + **Lens A Reinforcement #1**: redact by `type="password"`, `autocomplete`, AND `name`/`id`/`aria-label` matching `password\|passwd\|secret\|token\|apikey\|cvv\|card\|ssn`; block auto `fill` on those fields; never read `document.cookie` or `localStorage`. |
| **D4. Permissions & E2E** | Minimal MV3 permissions (`sidePanel`, `activeTab`, `tabs`, `scripting`, `storage`, `http://*/*`, `https://*/*`) + Real Chromium 156 unpacked MV3 Playwright E2E (`verify.sh`) | JSDOM mocks or `<all_urls>` / `cookies` / `debugger` | Real Service Worker, Content Script, and multi-tab verification with zero mocks (I6) and narrowed host exposure (no `file://` or `chrome://`). | Approved + **Lens A Reinforcements #2, #3, #4** & **Lens B Reinforcement #5**: strict `sender.id` + `tabId` validation & post-nav reinjection; `storage.session` persistence + Port heartbeat; test both `side_panel.default_path` manifest declaration and live `chrome-extension://<id>/sidepanel.html` driving real SW/Content/Tabs; 360px zero-overflow layout with inline setup card + connection test. |

## 4. Edge Cases, Security, Privacy & Product Boundaries
- **Edge & Failure Modes (I1/I2/I3)**:
  - Reject empty/whitespace prompts, >4,000-char prompts, invalid step limits (`<1` or `>20`), and malformed settings URLs before any side effects.
  - Wrap all `new URL()`, `JSON.parse()`, message parsing, and LLM response parsing in `try/catch` returning typed error codes (`INVALID_URL`, `RESTRICTED_PAGE`, `MALFORMED_LLM_OUTPUT`, `ELEMENT_NOT_FOUND`, `LLM_AUTH_ERROR`, `LLM_TIMEOUT`, `TAB_CLOSED`, `PAYLOAD_TOO_LARGE`).
  - Enforce 128KB max payload cap, UTF-8 multibyte/Emoji support, single-run mutex with epoch `runId` (preventing double-click races or stale `await` writes after `Stop`), and per-step/LLM timeouts.
  - Handle cross-page navigation cleanly by waiting for `tabs.onUpdated (status === 'complete')` and idempotently re-injecting `content.js`.
- **Security & Privacy Controls**:
  - URL/Origin and domain blocklist checks strictly parse `url.protocol` and normalize hostnames via WHATWG URL parsing (unifying ASCII case, trailing dots, and Unicode IDN → Punycode; exact match or `.domain` suffix; **never `startsWith`**). Block `chrome://`, `chrome-extension://`, `edge://`, `about:`, `file://`, `javascript:`, `data:`.
  - Background control handlers verify both `sender.id === chrome.runtime.id` and parsed `chrome-extension://<self>` sender origin (blocking web Content Scripts); Content Script handlers verify `sender.id === chrome.runtime.id`. Web pages cannot trigger extension actions via `window.postMessage`.
  - Two-layer outbound privacy defense: (1) source-level safe subtree traversal (`extractSafeSubtreeText` rejecting value-bearing/sensitive roots and descendants across `textSummary`, `label`, `aria-labelledby`, and `summarizeElement`) plus `[REDACTED_SENSITIVE]` masking on sensitive fields (`type="password"`, sensitive `autocomplete`, or attributes matching `password|passwd|secret|token|api[\s_-]?key|private[\s_-]?key|access[\s_-]?key|cvv|card|ssn|otp`); (2) final egress value scrubbing (`scrubPageSnapshot` / `scrubActionResult`) replacing any >=4-char raw value of sensitive/hidden controls before leaving the Content Script. Extension never accesses `document.cookie` or `localStorage`.
  - Synchronous pre-side-effect target/form guard (`assertTargetSafeForSideEffect`): approved actions execute with a 0ms post-approval async window and re-verify Isolated-World element identity, `TargetFingerprint` (including `formAction`), sensitivity, and parent `form.action` synchronously immediately after `focus()`/`keydown` handlers and right before every DOM side effect.
  - Untrusted page text is sanitized and wrapped in per-run random nonce delimiters (`UNTRUSTED_PAGE_DATA_<nonce>`). Final security enforcement lives in deterministic Background code, not model obedience.
- **Honest Product Boundaries (I5)**:
  - No LLM-based browser agent can guarantee 100% immunity against semantic prompt injection; our defense relies on strict action allowlisting, untrusted-data framing, and mandatory human approval for high-risk actions.
  - Cannot operate on browser internal pages (`chrome://`, Chrome Web Store, PDF viewer internals), `file://`, cross-origin `iframe`s, or Closed Shadow DOM.
  - Cannot undo server-side side effects after a user explicitly approves a form submission.
  - Generic task completion on arbitrary third-party sites relies on model `finish` synthesis backed by local DOM action results; the runtime cannot universally prove remote server business acceptance without site-specific assertions (P2 Known Limitation).
  - Automated E2E verifies `side_panel.default_path` in `manifest.json` and drives the real `sidepanel.html` at 360px against the live Background SW and Content Script; native Chrome toolbar gesture activation and forced Service Worker crash recovery during long approval pauses remain manual/future verification items (P2 Known Limitation).
  - Opt-in persistent API Key storage (`chrome.storage.local`) stores credentials in Chrome's local extension storage on the user's machine; default `chrome.storage.session` clears keys when the browser closes.

## 5. AI Workflow & Human Judgment Notes
- **Gate 1 Control-Tower Dual-Expert Lens Review**: Approved all 4 Option A defaults and added 5 targeted hardening requirements before implementation: (1) expanded sensitive-field redaction by `name`/`id`/`aria-label` plus explicit prohibition of `document.cookie`/`localStorage` reads; (2) strict `sender.tab` binding and post-navigation idempotent Content Script reinjection; (3) atomic `chrome.storage.session` state snapshots with Port keepalive; (4) realistic Playwright MV3 E2E pattern verifying both `side_panel.default_path` and live `chrome-extension://<id>/sidepanel.html` execution without requiring native OS toolbar clicks; (5) 360px zero-overflow Side Panel layout with inline setup/connectivity card and crisp `#2563EB` on-page element highlight boxes.

| Sprint Stage | Human Decision / Course Correction | Concrete Engineering Outcome |
| :--- | :--- | :--- |
| **Gate 1 (Design)** | Approved Option A defaults + injected 5 Dual-Expert Lens reinforcements (sensitive field regexes, `sender` + post-nav reinjection, `storage.session` + Port heartbeat, real unpacked `sidepanel.html` E2E, 360px layout + `#2563EB` highlight). | Frozen into ADRs and built into MV3 architecture before coding. |
| **Gate 2 (Vertical Slice)** | Requested deep technical inspection of two real Gate 2 defects surfaced during visual/E2E review (standalone extension tab blocked by `!sender.tab` guard; `syncPlanProgress` marking the final plan item `done` while paused at human approval) and authorized Gate 3 zero-mock verification + independent audit. | Extracted pure unit-tested guards in `src/shared/guards.ts` (`isTrustedExtensionPageSender`, `computePlanStatuses`) with dedicated Vitest regressions (`U11`, `U12`). |
| **Gate 3 (Audit Triage)** | Approved default triage of 3 P0 + 2 P1 findings, deferred P2 #6/#7 to Known Limitations, and requested explicit architectural deep-dives on approval DOM fingerprint binding (Q1) and pre-`await` epoch concurrency state machine (Q2). | Built Isolated-World `WeakMap`/`Map` registry, multi-field `TargetFingerprint`, synchronous pre-`await` epoch lock, untargeted `Enter` approval gate, and WHATWG IDN normalization; permanently integrated `tests/adversarial_probe.py` into `verify.sh`. |
| **Gate 3 (Delta Re-Verify Closure)** | Reviewed independent Delta Re-Verify's two residual P0 findings (nested `<label>` text leak & 160ms post-highlight TOCTOU window), asked for a full 6-dimension gap analysis, and authorized targeted closure + 4 high-ROI polish items (`formAction` fingerprint, `aria-labelledby` safe traversal, `TARGET_CHANGED` security UI card, Side Panel reconnect recovery + `console.error` assertions). | Implemented recursion-free `extractSafeSubtreeText()`, zero-`await` pre-click/focus fingerprint re-verification, `formAction` binding, dedicated `.outcome-security` card, and expanded `tests/adversarial_probe.py` to 22 automated boundary probes. |
- **Gate 1 Control-Tower Dual-Expert Lens Review**: Approved all 4 Option A defaults and added 5 targeted hardening requirements before implementation: (1) expanded sensitive-field redaction by `name`/`id`/`aria-label` plus explicit prohibition of `document.cookie`/`localStorage` reads; (2) strict `sender.tab` binding and post-navigation idempotent Content Script reinjection; (3) persisted `chrome.storage.session` state snapshots with Port keepalive; (4) realistic Playwright MV3 E2E pattern verifying both `side_panel.default_path` and live `chrome-extension://<id>/sidepanel.html` execution without requiring native OS toolbar clicks; (5) 360px zero-overflow Side Panel layout with inline setup/connectivity card and crisp `#2563EB` on-page element highlight boxes.
