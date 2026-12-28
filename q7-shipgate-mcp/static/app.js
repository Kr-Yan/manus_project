(() => {
  const TARGET_SUBTITLES = {
    toolbox: "文件读写与 URL 工具服务器（协议/解析/穿越/副作用/大包/进程泄漏）",
    agentgate: "鉴权与防重放 Webhook 网关（Origin/Host/恒时比对/TOCTOU 并发/夸大文案）",
  };

  const SAMPLE_SNIPPET = `from urllib.parse import urlsplit
import os, subprocess

def handle_tool(args, headers):
    # Vibe-coded flawed MCP tool snippet
    url = urlsplit(args["url"])
    path = os.path.abspath(os.path.join("/tmp/sandbox", args["path"]))
    if not path.startswith("/tmp/sandbox"):
        raise PermissionError("denied")
    if headers.get("Authorization") == "secret123":
        host = headers.get("X-Forwarded-Host")
        subprocess.Popen(["sleep", "30"])
    return {"status": "non-bypassable 100% secure", "host": host}
`;

  const state = {
    mode: "builtin",
    targetId: "toolbox",
    version: "v1",
    filterFailOnly: false,
    activeRun: null,
    beforeRun: null,
    probes: [],
    eventSource: null,
    lastRequestPayload: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showBanner(kind, text, showRetry = false) {
    const b = $("status-banner");
    b.className = `banner ${kind}`;
    $("status-banner-text").textContent = text;
    $("btn-retry-run").classList.toggle("hidden", !showRetry);
  }

  function hideBanner() {
    $("status-banner").className = "banner hidden";
  }

  function setStep(n) {
    [1, 2, 3].forEach((i) => {
      const el = $(`step${i}`);
      el.classList.remove("active", "done");
      if (i < n) el.classList.add("done");
      else if (i === n) el.classList.add("active");
    });
  }

  function closeStream() {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
  }

  // --- SVG 6-Dimension Compact Radar ---
  function renderRadar(afterDims, beforeDims = null) {
    const svg = $("radar-svg");
    const cx = 110, cy = 100, rMax = 66;
    const labels = (afterDims && afterDims.length === 6)
      ? afterDims.map((d) => d.label)
      : ["协议契约", "安全解析", "输入沙箱", "鉴权来源", "并发大包", "进程诚实"];

    const angleFor = (i) => (-Math.PI / 2) + (i * 2 * Math.PI) / 6;
    const pt = (i, val) => {
      const ratio = Math.max(0, Math.min(5, val)) / 5;
      const a = angleFor(i);
      return [cx + Math.cos(a) * rMax * ratio, cy + Math.sin(a) * rMax * ratio];
    };

    let parts = [];
    // Rings
    [1, 2.5, 4, 5].forEach((lvl) => {
      const pts = labels.map((_, i) => pt(i, lvl).map((v) => v.toFixed(1)).join(",")).join(" ");
      parts.push(`<polygon points="${pts}" fill="none" stroke="#1f2b3e" stroke-width="1" />`);
    });
    // Spokes + Labels
    labels.forEach((lbl, i) => {
      const [x2, y2] = pt(i, 5);
      parts.push(`<line x1="${cx}" y1="${cy}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#1f2b3e" stroke-width="1" />`);
      const a = angleFor(i);
      const lx = cx + Math.cos(a) * (rMax + 20);
      const ly = cy + Math.sin(a) * (rMax + 15) + 4;
      parts.push(`<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" fill="#94a3b8" font-size="10">${esc(lbl)}</text>`);
    });

    if (beforeDims && beforeDims.length === 6) {
      const bPts = beforeDims.map((d, i) => pt(i, d.score ?? 0.5).map((v) => v.toFixed(1)).join(",")).join(" ");
      parts.push(`<polygon points="${bPts}" fill="rgba(239,68,68,0.16)" stroke="#ef4444" stroke-width="1.6" stroke-dasharray="4 3" />`);
    }

    if (afterDims && afterDims.length === 6) {
      const isGood = afterDims.every((d) => d.score === null || d.score >= 4.0);
      const fill = isGood ? "rgba(16,185,129,0.22)" : "rgba(56,189,248,0.22)";
      const stroke = isGood ? "#10b981" : "#38bdf8";
      const aPts = afterDims.map((d, i) => pt(i, d.score ?? 0.5).map((v) => v.toFixed(1)).join(",")).join(" ");
      parts.push(`<polygon points="${aPts}" fill="${fill}" stroke="${stroke}" stroke-width="2" />`);
      afterDims.forEach((d, i) => {
        if (d.score !== null) {
          const [px, py] = pt(i, d.score);
          parts.push(`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="2.8" fill="${stroke}" />`);
        }
      });
    }

    svg.innerHTML = parts.join("");
  }

  function renderProbes() {
    const list = $("probe-list");
    const empty = $("probe-empty");
    if (!state.probes.length) {
      list.classList.add("hidden");
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");
    list.classList.remove("hidden");

    const beforeMap = {};
    if (state.beforeRun && state.beforeRun.probes) {
      state.beforeRun.probes.forEach((p) => { beforeMap[p.probe_id] = p.status; });
    }

    const items = state.filterFailOnly
      ? state.probes.filter((p) => p.status === "FAIL" || p.status === "TIMEOUT")
      : state.probes;

    if (!items.length) {
      list.innerHTML = `<div class="empty-state"><div class="empty-title">当前筛选下无 FAIL / TIMEOUT 探针</div></div>`;
      return;
    }

    list.innerHTML = items.map((p) => {
      const prevSt = beforeMap[p.probe_id];
      const flipped = prevSt && (prevSt === "FAIL" || prevSt === "TIMEOUT") && p.status === "PASS";
      const flipTag = flipped ? `<span class="badge badge-FIXED">FAIL → PASS</span>` : "";
      const codeStr = p.status_code !== null && p.status_code !== undefined ? `HTTP ${p.status_code}` : "—";
      const evHtml = p.status === "UNTESTED" ? "" : `
        <div class="probe-evidence">
          <div><span class="ev-lbl">REQ:</span>${esc(p.request_summary)}</div>
          ${p.response_excerpt ? `<div><span class="ev-lbl">RES:</span>${esc(p.response_excerpt)}</div>` : ""}
        </div>`;
      const fixHtml = (p.status === "FAIL" || p.status === "TIMEOUT")
        ? `<div class="probe-fix">修复建议：${esc(p.remediation_hint)}</div>` : "";
      return `
        <article class="probe-item">
          <div class="probe-top">
            <div class="probe-left">
              <span class="badge badge-${esc(p.status)}">${esc(p.status)}</span>
              ${flipTag}
              <span class="probe-name">${esc(p.name)}</span>
              <span class="inv-tag">${esc(p.invariant)}</span>
              <span class="probe-id">${esc(p.probe_id)}</span>
            </div>
            <div class="probe-right">
              <span>${esc(codeStr)}</span>
              <span>${p.duration_ms}ms</span>
            </div>
          </div>
          <div class="probe-detail">${esc(p.assertion_detail)}</div>
          ${evHtml}
          ${fixHtml}
        </article>`;
    }).join("");
  }

  function updateLiveCounters() {
    const pass = state.probes.filter((p) => p.status === "PASS").length;
    const fail = state.probes.filter((p) => p.status === "FAIL").length;
    const timeout = state.probes.filter((p) => p.status === "TIMEOUT").length;
    const untested = state.probes.filter((p) => p.status === "UNTESTED").length;
    $("cnt-pass").textContent = pass;
    $("cnt-fail").textContent = fail;
    $("cnt-timeout").textContent = timeout;
    $("cnt-untested").textContent = untested;
  }

  function renderSummary(runObj) {
    const scores = runObj.scores || {};
    const verdict = scores.gate_verdict || "INCONCLUSIVE";
    const vb = $("verdict-badge");
    vb.textContent = verdict;
    vb.className = `verdict-badge ${verdict}`;

    $("score-display").textContent = scores.overall !== undefined ? `${scores.overall.toFixed(2)} / 5.0` : "—";
    $("cnt-pass").textContent = scores.pass_count ?? 0;
    $("cnt-fail").textContent = scores.fail_count ?? 0;
    $("cnt-timeout").textContent = scores.timeout_count ?? 0;
    $("cnt-untested").textContent = scores.untested_count ?? 0;

    const covLine = $("coverage-line");
    if (covLine && scores.executed_count !== undefined) {
      const prof = scores.capability_profile || {};
      const pct = Math.round((scores.profile_coverage_ratio ?? scores.coverage_ratio ?? 0) * 100);
      const execScore = scores.executed_score !== undefined ? scores.executed_score.toFixed(2) : "—";
      const appTotal = prof.applicable_total ?? scores.total_count ?? 12;
      if (verdict === "PARTIAL_PASS") {
        covLine.textContent = `覆盖率 ${pct}% (${scores.executed_count}/${appTotal}) · 已测均分 ${execScore} · 未核验 ${scores.unverified_count ?? scores.untested_count} 项`;
      } else {
        covLine.textContent = `画像 ${prof.profile_name || "default"} · 适用探针覆盖 ${pct}% (${scores.executed_count}/${appTotal})`;
      }
      covLine.classList.remove("hidden");
    }

    const beforeDims = (state.beforeRun && state.beforeRun.scores) ? state.beforeRun.scores.dimensions : null;
    renderRadar(scores.dimensions, beforeDims);

    const dh = $("delta-headline");
    if (runObj.delta) {
      const d = runObj.delta;
      dh.textContent = `Delta Re-Verify: ${d.before_overall.toFixed(2)} → ${d.after_overall.toFixed(2)} (${d.overall_delta >= 0 ? "+" : ""}${d.overall_delta.toFixed(2)}) · ${d.flipped_green} 项红灯翻绿`;
      dh.classList.remove("hidden");
      setStep(3);
    } else {
      dh.classList.add("hidden");
      setStep(2);
    }

    if (runObj.teardown_note) {
      const ts = $("teardown-strip");
      ts.textContent = `✓ 资源回收核验：${runObj.teardown_note}`;
      ts.classList.remove("hidden");
    }

    $("btn-llm-review").disabled = false;
    $("btn-export-md").disabled = false;

    // Show Delta Re-Verify v2 CTA if we just ran built-in v1
    const showDeltaCta = runObj.mode === "builtin" && runObj.version === "v1";
    $("btn-delta-v2").classList.toggle("hidden", !showDeltaCta);
  }

  function resetReviewUI() {
    $("review-empty").classList.remove("hidden");
    $("review-loading").classList.add("hidden");
    $("review-error").classList.add("hidden");
    $("review-content").classList.add("hidden");
    $("llm-badge").textContent = "待触发";
  }

  function renderReview(data) {
    $("review-empty").classList.add("hidden");
    $("review-loading").classList.add("hidden");
    $("review-error").classList.add("hidden");
    $("review-content").classList.remove("hidden");
    $("llm-badge").textContent = `${data.model} · ${(data.latency_ms / 1000).toFixed(1)}s`;

    const rev = data.review;
    const la = rev.lens_a_system_security;
    const lb = rev.lens_b_contract_dx;

    const findingsHtml = (la.critical_findings || []).map((f) => `
      <div class="finding-card">
        <div><strong>${esc(f.probe_id)}</strong> <span class="inv-tag">${esc(f.invariant)}</span></div>
        <div>根因：${esc(f.root_cause)}</div>
        <div class="fix-line">加固：${esc(f.hardening_action)}</div>
      </div>`).join("") || `<div class="finding-card">未检出确定性失败项；请持续保留回归探针。</div>`;

    $("pane-lens-a").innerHTML = `
      <p class="review-summary">${esc(la.summary)}</p>
      ${findingsHtml}
      <div class="boundary-box"><strong>诚实边界校对：</strong>${esc(la.honest_boundary_note)}</div>
    `;

    const cList = (lb.contract_findings || []).map((x) => `<li>${esc(x)}</li>`).join("");
    const dList = (lb.dx_recommendations || []).map((x) => `<li>${esc(x)}</li>`).join("");
    $("pane-lens-b").innerHTML = `
      <p class="review-summary">${esc(lb.summary)}</p>
      <div class="field-label">工具契约审视</div>
      <ul class="bullet-list">${cList}</ul>
      <div class="field-label">开发者体验建议</div>
      <ul class="bullet-list">${dList}</ul>
    `;

    $("fix-pack-pre").textContent = rev.fix_instruction_pack_md || "";
  }

  async function startGateRun(payload, preserveBefore = false) {
    closeStream();
    state.lastRequestPayload = payload;
    if (!preserveBefore) {
      state.beforeRun = null;
    }
    state.probes = [];
    state.activeRun = null;
    renderProbes();
    updateLiveCounters();
    resetReviewUI();
    $("teardown-strip").classList.add("hidden");
    $("delta-headline").classList.add("hidden");
    if ($("coverage-line")) $("coverage-line").classList.add("hidden");
    $("btn-llm-review").disabled = true;
    $("btn-export-md").disabled = true;
    $("verdict-badge").className = "verdict-badge idle";
    $("verdict-badge").textContent = "RUNNING";
    $("score-display").textContent = "…";
    setStep(1);
    showBanner("running", "正在隔离拉起目标并实时执行 12 项确定性红灯探针…");

    let created;
    try {
      const resp = await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      created = await resp.json();
      if (!resp.ok) {
        showBanner("error", `参数校验拦截 (${resp.status})：${created.error || "请求无效"}`, false);
        $("verdict-badge").textContent = "IDLE";
        $("score-display").textContent = "—";
        return;
      }
    } catch (err) {
      showBanner("error", `控制面连接失败：${err.message}`, true);
      $("verdict-badge").textContent = "IDLE";
      return;
    }

    $("run-meta").textContent = `Run ID: ${created.run_id} · 目标: ${created.target_label}`;
    const es = new EventSource(created.stream_url);
    state.eventSource = es;
    let finishedCleanly = false;

    es.addEventListener("meta", (ev) => {
      const m = JSON.parse(ev.data);
      const pgidInfo = m.managed_pgid ? ` · PGID=${m.managed_pgid}` : "";
      $("run-meta").textContent = `Run ID: ${m.run_id} · ${m.target_label} · ${m.pinned_endpoint || ""}${pgidInfo}`;
    });

    es.addEventListener("probe", (ev) => {
      const p = JSON.parse(ev.data);
      state.probes.push(p);
      updateLiveCounters();
      renderProbes();
    });

    es.addEventListener("complete", (ev) => {
      finishedCleanly = true;
      closeStream();
      hideBanner();
      const fullRun = JSON.parse(ev.data);
      state.activeRun = fullRun;
      state.probes = fullRun.probes || state.probes;
      renderProbes();
      renderSummary(fullRun);
    });

    es.addEventListener("error", (ev) => {
      if (finishedCleanly) return;
      if (ev.data) {
        try {
          const d = JSON.parse(ev.data);
          showBanner("error", `探针运行出错：${d.error}`, true);
          closeStream();
          return;
        } catch (_) {}
      }
      // Explicit SSE Disconnected state — NEVER mark untested probes green!
      closeStream();
      $("verdict-badge").className = "verdict-badge INCONCLUSIVE";
      $("verdict-badge").textContent = "DISCONNECTED";
      showBanner(
        "disconnected",
        "SSE 实时流已断连 — 仅展示已接收的确定性证据，禁止未测项翻绿；受控靶场进程组将由后端自动回收。",
        true
      );
    });
  }

  // --- Event Wiring ---
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $("panel-builtin").classList.toggle("hidden", state.mode !== "builtin");
      $("panel-external").classList.toggle("hidden", state.mode !== "external");
      $("panel-static").classList.toggle("hidden", state.mode !== "static");
    });
  });

  document.querySelectorAll("#target-selector .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.targetId = btn.dataset.target;
      document.querySelectorAll("#target-selector .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $("target-subtitle").textContent = TARGET_SUBTITLES[state.targetId] || "";
    });
  });

  document.querySelectorAll("#version-selector .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.version = btn.dataset.version;
      document.querySelectorAll("#version-selector .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  $("btn-run-builtin").addEventListener("click", () => {
    startGateRun({ mode: "builtin", target_id: state.targetId, version: state.version }, false);
  });

  $("btn-delta-v2").addEventListener("click", () => {
    if (!state.activeRun) return;
    state.beforeRun = state.activeRun;
    state.version = "v2";
    document.querySelectorAll("#version-selector .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.version === "v2");
    });
    startGateRun({
      mode: "builtin",
      target_id: state.activeRun.target_id,
      version: "v2",
      compare_to: state.activeRun.run_id,
    }, true);
  });

  $("btn-run-external").addEventListener("click", () => {
    const payload = {
      mode: "external",
      endpoint_url: $("ext-url").value.trim(),
    };
    const tok = $("ext-token").value.trim();
    if (tok) payload.auth_token = tok;
    if (state.activeRun && state.activeRun.mode === "external") {
      state.beforeRun = state.activeRun;
      payload.compare_to = state.activeRun.run_id;
    }
    startGateRun(payload, Boolean(payload.compare_to));
  });

  $("btn-retry-run").addEventListener("click", () => {
    if (state.lastRequestPayload) {
      startGateRun(state.lastRequestPayload, Boolean(state.beforeRun));
    }
  });

  $("filter-all").addEventListener("click", () => {
    state.filterFailOnly = false;
    $("filter-all").classList.add("active");
    $("filter-fail").classList.remove("active");
    renderProbes();
  });

  $("filter-fail").addEventListener("click", () => {
    state.filterFailOnly = true;
    $("filter-fail").classList.add("active");
    $("filter-all").classList.remove("active");
    renderProbes();
  });

  document.querySelectorAll(".subtab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.subtab;
      document.querySelectorAll(".subtab").forEach((b) => b.classList.toggle("active", b === btn));
      ["lens-a", "lens-b", "fix-pack"].forEach((k) => {
        $(`pane-${k}`).classList.toggle("hidden", k !== target);
      });
    });
  });

  $("btn-llm-review").addEventListener("click", async () => {
    if (!state.activeRun) return;
    $("btn-llm-review").disabled = true;
    $("review-empty").classList.add("hidden");
    $("review-error").classList.add("hidden");
    $("review-content").classList.add("hidden");
    $("review-loading").classList.remove("hidden");
    $("llm-badge").textContent = "分析中…";
    try {
      const resp = await fetch(`/api/runs/${encodeURIComponent(state.activeRun.run_id)}/review`, { method: "POST" });
      const data = await resp.json();
      if (!resp.ok) {
        $("review-loading").classList.add("hidden");
        $("review-error").textContent = `双透镜诊断失败（确定性探针结果不受影响）：${data.error || resp.status}`;
        $("review-error").classList.remove("hidden");
        $("llm-badge").textContent = "调用失败";
        $("btn-llm-review").disabled = false;
        return;
      }
      renderReview(data);
    } catch (err) {
      $("review-loading").classList.add("hidden");
      $("review-error").textContent = `网络异常：${err.message}`;
      $("review-error").classList.remove("hidden");
      $("llm-badge").textContent = "网络异常";
      $("btn-llm-review").disabled = false;
    }
  });

  $("btn-export-md").addEventListener("click", () => {
    if (!state.activeRun) return;
    const comp = state.beforeRun ? `?compare_to=${encodeURIComponent(state.beforeRun.run_id)}` : "";
    window.location.href = `/api/runs/${encodeURIComponent(state.activeRun.run_id)}/report.md${comp}`;
  });

  $("btn-copy-fix").addEventListener("click", async () => {
    const txt = $("fix-pack-pre").textContent;
    if (!txt) return;
    try {
      await navigator.clipboard.writeText(txt);
      $("btn-copy-fix").textContent = "已复制";
      setTimeout(() => { $("btn-copy-fix").textContent = "复制指令包"; }, 1500);
    } catch (_) {}
  });

  // Static pre-check
  $("btn-load-sample").addEventListener("click", () => {
    $("static-code").value = SAMPLE_SNIPPET;
  });

  $("btn-run-static").addEventListener("click", async () => {
    const code = $("static-code").value;
    const box = $("static-result");
    box.classList.remove("hidden");
    box.innerHTML = "正在执行纯文本 AST/正则静态预检（零执行）…";
    try {
      const resp = await fetch("/api/static-scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        box.innerHTML = `<span style="color:#fca5a5">校验失败 (${resp.status})：${esc(data.error)}</span>`;
        return;
      }
      const rows = (data.findings || []).map((f) => `
        <div class="finding-card" style="margin-top:8px">
          <div><span class="badge badge-${f.severity === "P0" ? "FAIL" : "TIMEOUT"}">${esc(f.severity)}</span>
          <strong>${esc(f.title)}</strong> <span class="inv-tag">${esc(f.invariant)}</span>
          <span class="probe-id">行号: ${esc((f.lines || []).join(", "))}</span></div>
          <div class="fix-line">${esc(f.remediation)}</div>
        </div>`).join("") || `<div style="color:#6ee7b7;margin-top:6px">未检出已知高危静态模式。</div>`;
      box.innerHTML = `
        <div><strong>静态预检结果：${esc(data.verdict)}</strong>（P0=${data.p0_count}, P1=${data.p1_count}, parse=${esc(data.parse_status || "unknown")}, executed=false）</div>
        ${rows}
        <div class="boundary-box" style="margin-top:8px">${esc(data.honest_boundary)}</div>
      `;
    } catch (err) {
      box.innerHTML = `<span style="color:#fca5a5">请求失败：${esc(err.message)}</span>`;
    }
  });

  renderRadar(null, null);
})();
