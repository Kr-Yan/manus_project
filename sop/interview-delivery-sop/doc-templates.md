# Project Evidence Pack Templates (SOP v1.2)

Keep each document crisp, high-signal, and honest (no filler prose). Create these under `<project_root>/docs/`.

## 1. `docs/DESIGN_AND_DECISIONS.md`
```markdown
# Design & Key Decisions — <Project Name>

## 1. Goal & Scope Control
- **Core User Loop**: <1–2 sentences>
- **Timebox**: <e.g., 65 min total>
- **P0 (Must Ship)**: <bullet list>
- **P1 (Stretch)**: <bullet list>
- **Non-Goals (Explicitly Excluded & Why)**: <bullet list>

## 2. Architecture Overview
<Simple ASCII or Mermaid diagram + 3–5 sentences on modules, data flow, and state lifecycle>

## 3. Key Decisions & Trade-offs (ADR)
| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Note |
| :--- | :--- | :--- | :--- | :--- |
| ... | ... | ... | ... | ... |

## 4. Edge Cases, Security, Privacy & Product Boundaries
- **Edge & Failure Modes**: <handling for empty/invalid/timeout/disconnect/crash>
- **Security & Privacy Controls**: <parser-based checks, isolation, secret/PII policy>
- **Honest Product Boundaries**: <what this system intentionally does NOT guarantee — no absolute claims>

## 5. AI Workflow & Human Judgment Notes
- Key places where human direction or independent plan critique corrected design, UX, scope, or risk.
```

## 2. `docs/TEST_AND_DEBUG.md`
```markdown
# Test Plan, Verification & Debug Log — <Project Name>

## 1. Reproducible Verification Command
`<exact command, e.g., bash verify.sh>`

## 2. Test Matrix & Observed Results (Happy + 6 Shift-Left Invariants)
| ID | Category (Happy / Edge / Failure / Security) | Scenario | Expected | Actual Status |
| :--- | :--- | :--- | :--- | :--- |
| T1 | Happy | ... | ... | PASS |

## 3. Real Debugging Log
- **Issue**: <symptom>
- **Root Cause**: <actual cause>
- **Fix & Regression Check**: <what changed and how verified>
```

## 3. `docs/ASSESSMENT_REPORT.md` Additions (Post-Polish Closure)
Appended after bounded polish + conditional Delta Re-Verify:
```markdown
## Post-Assessment Human Triage & Polish Log
- **Fixed in Bounded Polish Round**: <list of P0/P1 items fixed + merged adversarial probe test status>
- **Intentionally Deferred (Known Limitations & Next Steps)**: <list of P2 items and rationale>

## Delta Re-Verification & Updated Scores
<Populated by Delta Re-Verify Subagent when initial audit had P0s: Closure Table + Before -> After 6-dimension scores>

## SOP Retro (3 Bullets Max)
- **Best Accelerator (Keep)**: <1 sentence>
- **Biggest Friction / Deduction (Fix)**: <1 sentence>
- **Proposed Rule for Next SOP Version**: <1 concrete rule>
```

## 4. Final Message Format: 15-Second Delivery Card
End every frozen task with this exact compact card so evaluators immediately see everything in 15 seconds:
```markdown
## 成品交付卡 — <Project Name>
- **一句话价值**：<what it does & why it works end-to-end>
- **运行入口 / 演示地址**：<live URL or exact one-line startup command>
- **一键验证命令与结果**：`<verify command>` -> `<X/X PASS, 0 leaks>`
- **独立面试官六维评分**：初评 `<X.XX>/5.0` → 复评 `<Y.YY>/5.0`（P0/P1 关闭 `<m>/<n>`）
- **核心架构与安全边界**：<2–3 concise sentences, honest boundaries>
- **已知限制（Known Limitations）**：<deferred P2 items>
- **SOP Retro（3 条）**：Keep / Fix / Next Rule
```
