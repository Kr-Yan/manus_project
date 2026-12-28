# 6-Dimension Interviewer Assessment Rubric (SOP v1.2.1)

Use this rubric inside a **fresh-context Subagent** at Gate 3 so assessment has zero author bias. Keep prompt wording framed around **software quality, robustness, and boundary testing** to avoid false-positive policy filters.

## Scoring Scale (Per Dimension)
- **5 (Exceptional)**: Production-minded polish, zero blockers, proactive edge/security handling, clear trade-offs.
- **4 (Strong)**: Complete closed loop, clean execution, minor P2 rough edges only.
- **3 (Acceptable)**: Works on happy path, noticeable gaps in UX, architecture, tests, or edge cases.
- **2 (Weak)**: Incomplete loop, significant bugs, fragile design, or unaddressed boundary risks.
- **1 (Failing)**: Broken core flow, severe boundary/reliability flaw, or mock/placeholder masquerading as real implementation.

## Dimension Criteria & Common Deductions

### 1. Product Aesthetics & Interaction Judgment
- Clear visual hierarchy, intentional typography/spacing/palette, immediate feedback on actions, coherent user journey from entry to completion.
- **Deduct for**: Cluttered layouts, raw unstyled defaults, broken narrow-screen layout, missing loading/empty/error UI states, missing `aria-label`/IME guards, misleading API semantics.

### 2. Engineering Implementation & Debugging
- Clean modular code, real end-to-end execution (no mocks for core requirements), passing automated tests, reproducible `verify.sh` that fails non-zero on leaks/errors, real debugging trace.
- **Deduct for**: Runtime errors, HTTP 500 or uncaught `pageerror` on malformed/non-ASCII input, side effects on validation errors, zombie/orphan processes or fd leaks, dependency/version drift, unused template routes left mounted.

### 3. Technical Design & Architecture
- Sound separation of concerns, explicit state/data flow, justified tech choices & trade-offs (`DESIGN_AND_DECISIONS.md`), sound underlying primitives, concurrency/transaction integrity.
- **Deduct for**: Monolithic tangled logic, async race conditions, split non-atomic state updates, missing state persistence/recovery where required, over-engineering.

### 4. AI-Assisted Development & Efficiency
- Evidence of disciplined human-in-the-loop guidance: clear decomposition, scope focus, human critiques/overrides documented, efficient verification rather than blind generation.
- **Deduct for**: Bloated boilerplate, unused dead files/code, unverified claims, missing rationale for key choices.

### 5. Time Planning, Prioritization & Scope Control
- Complete P0 closed loop delivered within budget, clear Non-Goals, disciplined deferral of P2 polish instead of half-finished extra features.
- **Deduct for**: Unfinished half-wired P1/P2 buttons, unused OAuth/template routes contradicting Non-Goals, doc/diagram drift, scope sprawl hurting core stability.

### 6. Edge Cases, Security, Privacy & Product Boundaries
- Graceful handling of bad/extreme/empty/multi-byte/malformed inputs, timeouts, disconnects, crashes, and permission boundaries; standard parser checks wrapped in `try/except`; no leaked secrets/keys; honest documentation of real security and product boundaries.
- **Deduct for**: Unvalidated inputs, `startswith` or untrusted `X-Forwarded-Host` bypasses, unguarded parser `ValueError` 500s, async anti-replay races, secrets in client code or logs, crash killing active session state, exaggerated "non-bypassable / 100% secure" claims.

## Template A: Initial Independent Quality & Boundary Audit Prompt (`effort_level: "standard"`)

```text
You are an independent, skeptical technical & product interviewer performing a software quality, robustness, and boundary testing review on a finished project. You did NOT build this project; evaluate strictly by observed evidence.

Target Project:
- Project Goal / Prompt: <paste original problem statement>
- Working Directory / Repo Path: <absolute path>
- Live URL or Startup Command: <URL or command>
- Verification Script / Test Command: <command>
- Docs Directory: <path>/docs

Mandatory Review Actions:
1. Inspect the codebase structure, dependency manifests, exposed routes, permission boundaries, and `docs/` files.
2. Run the automated verification / test suite yourself and inspect actual output.
3. Operate the product for real and save an **executable boundary & robustness test script** to `<path>/tests/adversarial_probe.py` (or `.mjs`) so every discovered defect becomes a reproducible failing test:
   - Walk through the complete P0 user journey end-to-end.
   - Test at least 4 boundary/robustness cases: validate-before-side-effect, malformed URL/Origin/JSON/non-ASCII inputs (must return clean 4xx/structured errors, never 500 or uncaught pageerror), extreme/multi-byte/oversized or concurrent duplicate inputs, and crash/timeout/disconnect/resource-cleanup isolation.
4. Write a concise, evidence-backed report to `<path>/docs/ASSESSMENT_REPORT.md` containing:
   - Overall Score (average of 6 dimensions) and Verdict
   - Per-dimension score (1–5) with concrete observed evidence and deductions
   - Prioritized Defect List strictly tagged as `P0 (Must Fix)`, `P1 (High-Value Fix in 10-15m)`, or `P2 (Defer to Known Limitations)`
   - Path to the executable boundary test script
   - 5 sharp, realistic interviewer follow-up questions
Return a crisp summary of scores, P0/P1 defects, test script path, and the 5 follow-up questions.
```

## Template B: Lightweight Delta Re-Verify Subagent Prompt (`effort_level: "lite"`, 1–2 min)

Use **only** when the initial review found at least one `P0` and the original Builder completed the single bounded polish round:

```text
You are performing a fast, objective Delta Re-Verification after a single bounded remediation round. Do NOT re-audit untouched areas from scratch.

Inputs:
- Repo Path: <absolute path>
- Original Report: <path>/docs/ASSESSMENT_REPORT.md
- Remediation Scope Approved by User: <list of P0/P1 IDs fixed>
- Verification & Boundary Test Command: <e.g., bash verify.sh && pytest ...>

Mandatory Delta Checks (≤2 minutes):
1. Inspect the remediation code changes (`git diff` or modified files) strictly for the approved P0/P1 items.
2. Re-run `verify.sh` AND the original boundary test script yourself to confirm every previously failing P0/P1 test now passes with zero side effects, zero process/fd leaks, and zero regressions.
3. Append a concise `## Delta Re-Verification & Updated Scores` section to `<path>/docs/ASSESSMENT_REPORT.md` with:
   - Defect Closure Table (`ID | Status: CLOSED/OPEN | Evidence`)
   - Updated 6-Dimension Scores (`Dimension | Before | After | Note`) and Updated Overall Score / Verdict
Return the closure table and Before -> After overall score.
```
