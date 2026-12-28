"""
Delta Re-Verify diff engine (Before run_a -> After run_b) and Markdown audit report exporter.
"""

from __future__ import annotations

from datetime import datetime, timezone


def compute_delta(before_run: dict, after_run: dict) -> dict:
    """Align two independent run_ids probe-by-probe and compute Before -> After diffs."""
    b_map = {p["probe_id"]: p for p in before_run.get("probes", [])}
    a_map = {p["probe_id"]: p for p in after_run.get("probes", [])}

    ordered_ids: list[str] = []
    for p in after_run.get("probes", []):
        ordered_ids.append(p["probe_id"])
    for pid in b_map:
        if pid not in a_map:
            ordered_ids.append(pid)

    probe_diffs: list[dict] = []
    flipped_green = 0
    regressed = 0
    still_failing = 0

    for pid in ordered_ids:
        bp = b_map.get(pid)
        ap = a_map.get(pid)
        b_st = bp["status"] if bp else "UNTESTED"
        a_st = ap["status"] if ap else "UNTESTED"
        if b_st in ("FAIL", "TIMEOUT") and a_st == "PASS":
            transition = "FIXED"
            flipped_green += 1
        elif b_st == "PASS" and a_st in ("FAIL", "TIMEOUT"):
            transition = "REGRESSED"
            regressed += 1
        elif a_st in ("FAIL", "TIMEOUT"):
            transition = "STILL_FAILING"
            still_failing += 1
        else:
            transition = "UNCHANGED"

        probe_diffs.append({
            "probe_id": pid,
            "name": (ap or bp)["name"],
            "invariant": (ap or bp)["invariant"],
            "before_status": b_st,
            "after_status": a_st,
            "transition": transition,
        })

    b_scores = before_run.get("scores", {})
    a_scores = after_run.get("scores", {})
    b_overall = b_scores.get("overall", 0.0)
    a_overall = a_scores.get("overall", 0.0)

    b_dims = {d["key"]: d for d in b_scores.get("dimensions", [])}
    a_dims = {d["key"]: d for d in a_scores.get("dimensions", [])}
    dim_diffs = []
    for key, ad in a_dims.items():
        bd = b_dims.get(key, {})
        bs = bd.get("score")
        as_ = ad.get("score")
        delta = round(as_ - bs, 2) if (bs is not None and as_ is not None) else None
        dim_diffs.append({
            "key": key,
            "label": ad["label"],
            "before": bs,
            "after": as_,
            "delta": delta,
        })

    return {
        "before_run_id": before_run["run_id"],
        "after_run_id": after_run["run_id"],
        "before_label": before_run["target_label"],
        "after_label": after_run["target_label"],
        "before_overall": b_overall,
        "after_overall": a_overall,
        "overall_delta": round(a_overall - b_overall, 2),
        "flipped_green": flipped_green,
        "regressed": regressed,
        "still_failing": still_failing,
        "dimension_diffs": dim_diffs,
        "probe_diffs": probe_diffs,
    }


def render_markdown_report(run: dict, before_run: dict | None = None) -> str:
    """Render a clean, verifiable Markdown audit report for a run (with optional Delta Re-Verify)."""
    scores = run.get("scores") or {}
    profile = scores.get("capability_profile") or {}
    cov_pct = int(round((scores.get("profile_coverage_ratio", scores.get("coverage_ratio", 0.0))) * 100))
    exec_score = scores.get("executed_score", scores.get("overall", 0.0))
    lines = [
        f"# ShipGate MCP Pre-Ship Adversarial Audit Report",
        "",
        f"- **Run ID**: `{run['run_id']}`",
        f"- **Target**: {run['target_label']} (`{run['mode']}`)",
        f"- **Gate Verdict**: **{scores.get('gate_verdict', 'UNKNOWN')}** (Overall `{scores.get('overall', 0.0)} / 5.00`, Executed Subset `{exec_score} / 5.00`, Profile Coverage `{cov_pct}%`)",
        f"- **Capability Profile**: `{profile.get('profile_name', 'unknown')}` (applicable `{profile.get('applicable_total', 12)}`, executed `{scores.get('executed_count', 0)}`, not_applicable `{scores.get('not_applicable_count', 0)}`, unverified `{scores.get('unverified_count', 0)}`)",
        f"- **Probe Summary**: PASS `{scores.get('pass_count', 0)}` | FAIL `{scores.get('fail_count', 0)}` | TIMEOUT `{scores.get('timeout_count', 0)}` | UNTESTED `{scores.get('untested_count', 0)}`",
        f"- **Teardown Verification**: {run.get('teardown_note', 'N/A')}",
        f"- **Generated (UTC)**: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        "",
        "> **Honest Capability Boundary**: ShipGate MCP deterministically tests 12 known protocol, parsing, filesystem, auth, concurrency, and process-hygiene failure classes. Passing all executed probes does not guarantee absence of unknown vulnerabilities.",
        "",
    ]

    if before_run:
        delta = compute_delta(before_run, run)
        lines.extend([
            "## Delta Re-Verify Summary (Before → After)",
            f"- **Before (`{delta['before_run_id']}`)**: {delta['before_label']} — **{delta['before_overall']} / 5.00**",
            f"- **After (`{delta['after_run_id']}`)**: {delta['after_label']} — **{delta['after_overall']} / 5.00** (Δ `{delta['overall_delta']:+.2f}`)",
            f"- **Flipped Red → Green**: `{delta['flipped_green']}` | **Regressed**: `{delta['regressed']}` | **Still Failing**: `{delta['still_failing']}`",
            "",
            "| Dimension | Before | After | Delta |",
            "| :--- | :---: | :---: | :---: |",
        ])
        for d in delta["dimension_diffs"]:
            b_str = f"{d['before']:.2f}" if d["before"] is not None else "N/A"
            a_str = f"{d['after']:.2f}" if d["after"] is not None else "N/A"
            dl_str = f"{d['delta']:+.2f}" if d["delta"] is not None else "N/A"
            lines.append(f"| {d['label']} | {b_str} | {a_str} | {dl_str} |")
        lines.append("")

    lines.extend([
        "## Deterministic Probe Evidence",
        "| Probe ID | Invariant | Status | HTTP | Assertion & Evidence |",
        "| :--- | :---: | :---: | :---: | :--- |",
    ])
    for p in run.get("probes", []):
        code = str(p["status_code"]) if p["status_code"] is not None else "-"
        detail = str(p["assertion_detail"]).replace("|", "\\|")
        lines.append(f"| `{p['probe_id']}` | {p['invariant']} | **{p['status']}** | {code} | {detail} |")

    llm = run.get("llm_review")
    if llm and isinstance(llm.get("review"), dict):
        rev = llm["review"]
        la = rev.get("lens_a_system_security", {})
        lb = rev.get("lens_b_contract_dx", {})
        lines.extend([
            "",
            f"## Dual-Lens AI Review (`{llm.get('model', 'gpt-6-luna')}`)",
            f"*{llm.get('deterministic_authority_note', '')}*",
            "",
            "### Lens A — System & Security Primitives",
            la.get("summary", ""),
            "",
            "### Lens B — Tool Contract & Developer Experience",
            lb.get("summary", ""),
            "",
            "### Actionable Fix Instruction Pack",
            rev.get("fix_instruction_pack_md", ""),
        ])

    lines.append("")
    return "\n".join(lines)
