---
name: interview-delivery-sop
description: Standardized 3-gate product and engineering delivery workflow (v1.2.1) with Gate 1 Dual Expert Lenses (Systems/Security + Product/UX), 6 hardened Shift-Left Engineering Invariants, 30s Gate 2 UX check, and automated executable-probe Red-to-Green (original Builder fixes) + lightweight Delta Re-Verify independent QA. Use for building, testing, and auditing timeboxed sprint or interview projects across parallel tasks.
---

# Interview Delivery SOP v1.2.1 (Dual-Lens Shift-Left & Closed-Loop Workflow)

Execute every project as a tight, timeboxed, high-completeness closed loop (target **60–75 minutes** per project). Preserve clear human decision points and verifiable engineering evidence throughout the task transcript and repository.

## Core Evaluation Dimensions (Design Against All 6)
1. **Product Aesthetics & Interaction Judgment** — Visual hierarchy, clarity, responsive/intuitive states, crisp micro-feedback.
2. **Engineering Implementation & Debugging** — Working runnable code, clean modular structure, real bug diagnosis and regression verification.
3. **Technical Design & Architecture** — Clear state/data flow, justified trade-offs (ADR), sound underlying primitives, isolation and extensibility.
4. **AI-Assisted Development & Efficiency** — Smart task decomposition, zero wasted cycles, human critique/overrides preserved.
5. **Time Planning, Prioritization & Scope Control** — Explicit P0/P1/Non-Goals, hard timebox, stopping cleanly instead of half-baked sprawl.
6. **Edge Cases, Security, Privacy & Product Boundaries** — Loading/empty/error/timeout/retry states, safe parsers, async concurrency safety, least privilege, secret/PII protection, honest capability boundaries.

## Mandatory 6 Hardened Shift-Left Engineering Invariants (Apply From Line 1)
- **I1 (Validate Before Side Effects & Atomic Commits)**: Validate full schema, types, permissions, and bounds *before* any I/O, disk/DB write, PTY write, or subprocess spawn. Error responses must leave zero side effects; wrap coupled state updates (e.g., approval + checkpoint) in a single transaction.
- **I2 (Safe Parsers, Headers & Untrusted Input)**: Wrap *every* external parser (`urlsplit`, `json.loads`, Base64, crypto key import) in `try/except` returning clean `4xx`/structured errors (never HTTP 500 or uncaught `pageerror`). Fuzz malformed syntax (e.g., `http://[localhost`, JSON scalars, off-curve keys). Never use `startswith` for Origin/Host/Path checks; never blindly trust `X-Forwarded-Host`; compare secrets as UTF-8 bytes (`compare_digest`).
- **I3 (Extreme, Multi-Byte & Async Concurrency Boundaries)**: Test `""`, negative/huge numbers (`10**12`), 1-byte UTF-8 slices, oversized payloads on *both* sender and receiver, and serialize async security state transitions (e.g., anti-replay queues) to prevent `await` race conditions.
- **I4 (Zero Resource/Process-Tree Leaks & Strict Verification)**: Cleanup covers full child process trees/sessions (`tcgetpgrp` + POSIX `SID`/process group) verified by process ownership (`starttime`/session, not bare PID or command-name grep). `verify.sh` must exit non-zero on any leak or probe failure—never WARN-and-pass.
- **I5 (Zero Doc/Code Drift, Clean Surface & Honest Claims)**: Keep dependency version pins, tool counts, and diagrams synced with code. Strip unused template/scaffold routes (e.g., unused OAuth/tRPC endpoints or oversized JSON limits). Never write "non-bypassable / 100% secure".
- **I6 (Zero-Mock Core Verification & Neutral Audit Prompts)**: Run real end-to-end loops with zero mocks. Frame Gate 3 Subagent instructions in neutral **"software quality, robustness, and boundary testing"** language so upstream safety filters do not false-trigger.

## Mandatory 3-Gate Execution Flow

### Gate 1: Fast Alignment, Dual-Lens Plan Critique & Design Freeze (STOP for User Approval)
1. **Builder Proposal (Objective, No Self-Praise)**: Output a single compact decision packet and **wait for sign-off**:
   - 3–4 Key Decisions in **Default-Approve format** (`Option A [Recommended]`) for 10-second sign-off or targeted overrides.
   - Explicit `P0`, `P1`, `Non-Goals`, and minute-level timebox.
   - Concise architecture/data-flow diagram, tech rationale, and tailored **Edge-Case / Security / Privacy / Product Boundary Checklist**.
   - Test Plan preview (happy paths + ≥3 failure/edge/security cases).
2. **Gate 1 Dual Expert Lenses (Builder/Critic Separation)**:
   - Audit every Gate 1 proposal through **2 specialist lenses** (performed by the Control Tower in batch parallel waves, or by 1 lightweight fresh-context `Design Critic Subagent` (`effort_level: "lite"`) in standalone tasks):
     - **Lens A (Systems & Security Primitives — D2/D3/D6)**: Challenge underlying primitive ceilings (OS permissions, process ownership, async/network races, crypto key ordering/validation, parser error handling, unused scaffold surface) and downgrade overclaims to honest boundaries.
     - **Lens B (Product Aesthetics & UX — D1)**: Challenge 5-second first-screen comprehension, visual restraint, four UI states (empty/loading/error/disconnect), and direct visual verifiability of core highlights.
3. After user sign-off, immediately record the confirmed design and **actual human overrides** in `docs/DESIGN_AND_DECISIONS.md` (see `references/doc-templates.md`).

### Gate 2: Core Vertical Slice + 30-Second UX & Demo Readiness Check
Pause once the core vertical slice runs and present live preview / screenshot / runnable output. Self-check and ask the user to critique against **4 fixed criteria**:
1. **5-Second Clarity**: Can a first-time evaluator immediately tell what to click/run to experience core value without reading docs?
2. **State Completeness**: Are empty, loading, error, and disconnect/timeout states clean and actionable?
3. **Visual Hierarchy & Restraint**: Is the primary action prominent with intentional spacing/typography (not cluttered defaults)?
4. **Verifiable Proof Visibility**: Are core technical highlights directly observable in the UI/output?

### Gate 3: Independent Quality & Boundary Audit -> Builder Red-to-Green -> Conditional Delta Re-Verify
1. **Pre-Audit Verification**: Build and run reproducible `verify.sh` covering happy paths + all 6 hardened Shift-Left Invariants; log real root causes in `docs/TEST_AND_DEBUG.md`.
2. **Fresh-Context Independent Interviewer Subagent (Executable Boundary Probes)**:
   - Spawn **1 fresh-context subagent** (`agent` create, `effort_level: "standard"`) using `references/rubric.md` with neutral **software quality, robustness, and boundary testing** framing.
   - Require it to save its boundary probes as an **executable script** (e.g., `tests/adversarial_probe.py` or `.mjs`) alongside writing `docs/ASSESSMENT_REPORT.md` (6-dimension 1–5 scores, P0/P1/P2 defects, 5 sharp follow-up questions).
3. **User Triage & Original Builder Red-to-Green Polish (Max 1 Round, ≤10–15 min Circuit Breaker)**:
   - **Remediation Ownership**: Always have the **original running Builder Agent** perform the fixes (it holds full codebase/state-machine context and avoids regressions); do NOT add a separate context-blind Fixer Agent layer. Independence is enforced by the executable red probe tests + Delta Re-Verify.
   - Merge the executable probe script permanently into `verify.sh` / test suite and fix approved P0/P1 items until 100% Red-to-Green (hard stop at 1 round / 15 min). Defer remaining P2 items to `Known Limitations & Next Steps`.
4. **Conditional Delta Re-Verify (Fast Closure Without Full Re-Audit Waste)**:
   - **If initial audit had ANY P0**: Spawn 1 lightweight fresh-context **Delta Re-Verify Subagent** (`effort_level: "lite"`, 1–2 min) given only original `ASSESSMENT_REPORT.md`, remediation diff, and live re-run output of `verify.sh` + probes. Confirm P0/P1 closure with zero regressions and append updated **Before → After 6-dimension scores** to `docs/ASSESSMENT_REPORT.md`.
   - **If initial audit had 0 P0 and avg ≥ 4.2**: Re-run `verify.sh` green and proceed directly to freeze.
5. **15-Second Delivery Card + 3-Line SOP Retro**:
   - Append `## SOP Retro` (Keep / Fix / Next Rule) to `docs/ASSESSMENT_REPORT.md` and end the task with the standardized **15-Second Delivery Card** (`references/doc-templates.md`).

## Bundled References
- Read `references/rubric.md` before spawning the Gate 3 Independent Interviewer or Delta Re-Verify Subagent.
- Read `references/doc-templates.md` when initializing `docs/` files and formatting the final 15-Second Delivery Card.
