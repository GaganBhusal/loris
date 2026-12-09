(() => {
  const state = {
    phases: [],
    mode: "queue",
    expanded: new Set(),
    drawerPreferences: new Map(),
    rawLiveLogs: new Map(),
    liveLogs: new Map(),
    recording: false,
    recordingPhase: null,
  };

  const els = {
    projectName: document.getElementById("project-name"),
    wsStatus: document.getElementById("ws-status"),
    runForm: document.getElementById("run-form"),
    cmdInput: document.getElementById("cmd-input"),
    condaSelect: document.getElementById("conda-select"),
    modeQueue: document.getElementById("mode-queue"),
    modeParallel: document.getElementById("mode-parallel"),
    btnRecordToggle: document.getElementById("btn-record-toggle"),
    btnBundle: document.getElementById("btn-bundle"),
    toast: document.getElementById("toast"),
    timelineFeed: document.getElementById("timeline-feed"),
    compareA: document.getElementById("compare-a"),
    compareB: document.getElementById("compare-b"),
    compareOutput: document.getElementById("compare-output"),
  };

  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.classList.remove("hidden");
    setTimeout(() => els.toast.classList.add("hidden"), 5000);
  }

  function cleanTerminalText(raw) {
    const noAnsi = String(raw).replace(/\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])/g, "");
    return noAnsi
      .split("\n")
      .map((line) => {
        if (!line.includes("\r")) return line;
        const parts = line.split("\r").filter(Boolean);
        return parts.length ? parts[parts.length - 1] : "";
      })
      .join("\n");
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatDuration(p) {
    if (p.status === "RUNNING" && p.started_at) {
      const sec = Math.max(0, (Date.now() - Date.parse(p.started_at)) / 1000);
      return `${sec.toFixed(1)}s`;
    }
    if (p.duration_sec !== null && p.duration_sec !== undefined) {
      return `${Number(p.duration_sec).toFixed(2)}s`;
    }
    return "—";
  }

  function formatDiffSummary(ds) {
    if (!ds) return "";
    const mod = ds.files_modified || 0;
    const add = ds.files_added || 0;
    const del = ds.files_deleted || 0;
    const ins = ds.insertions || 0;
    const dels = ds.deletions || 0;
    const total = mod + add + del;
    if (!total) return "";
    return `${total} ${total === 1 ? "file" : "files"} (+${ins}/-${dels})`;
  }

  function colorizeDiff(patch) {
    if (!patch) return '<span class="muted">No code diff captured.</span>';
    return patch
      .split("\n")
      .map((line) => {
        const esc = escapeHtml(line);
        if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${esc}</span>`;
        if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-del">${esc}</span>`;
        if (line.startsWith("@@")) return `<span class="diff-hunk">${esc}</span>`;
        return esc;
      })
      .join("\n");
  }

  function upsertPhase(phase) {
    const idx = state.phases.findIndex((p) => p.phase_num === phase.phase_num);
    if (idx >= 0) state.phases[idx] = phase;
    else state.phases.push(phase);
    state.phases.sort((a, b) => a.phase_num - b.phase_num);
  }

  async function loadDrawerDetails(phaseNum, drawerEl) {
    const logPre = drawerEl.querySelector(".log-pre");
    const diffPre = drawerEl.querySelector(".diff-pre");
    const searchInput = drawerEl.querySelector(".log-search");

    const [logRes, diffRes] = await Promise.all([
      fetch(`/api/phases/${phaseNum}/log`),
      fetch(`/api/phases/${phaseNum}/diff`),
    ]);
    if (logRes.ok) {
      const data = await logRes.json();
      const text = state.liveLogs.get(phaseNum) || data.log || "";
      state.liveLogs.set(phaseNum, text);
      renderFilteredLog(logPre, text, searchInput.value);
    }
    if (diffRes.ok) {
      const patch = await diffRes.text();
      diffPre.innerHTML = colorizeDiff(patch);
    }
  }

  function renderFilteredLog(preEl, text, query) {
    if (!text) {
      preEl.textContent = "(no output)";
      return;
    }
    if (!query) {
      preEl.textContent = text;
      preEl.scrollTop = preEl.scrollHeight;
      return;
    }
    const q = query.toLowerCase();
    const filtered = text
      .split("\n")
      .filter((ln) => ln.toLowerCase().includes(q))
      .join("\n");
    preEl.textContent = filtered || "(no matching lines)";
  }

  function renderTimeline() {
    const ordered = [...state.phases].reverse();
    els.timelineFeed.innerHTML = "";
    if (!ordered.length) {
      els.timelineFeed.innerHTML = '<p class="empty-state">Run a command to start your timeline.</p>';
    }
    for (const p of ordered) {
      const card = document.createElement("div");
      card.className = "phase-card";
      card.dataset.phase = p.phase_num;
      const isOpen = state.expanded.has(p.phase_num);

      const metricsEntries = Object.entries(p.metrics || {});
      const metricsHtml = metricsEntries
        .map(([key, value]) => `<span>${escapeHtml(key)} <strong>${escapeHtml(value)}</strong></span>`)
        .join("");
      const diffText = formatDiffSummary(p.diff_stats);
      const metadata = [
        p.classification === "BASELINE" ? null : p.classification.replaceAll("_", " ").toLowerCase(),
        p.conda_env === "system" ? null : p.conda_env,
        diffText,
      ].filter(Boolean).join(" · ");

      card.innerHTML = `
        <button type="button" class="phase-header" aria-expanded="${isOpen}"
                aria-controls="phase-details-${p.phase_num}">
          <span class="phase-heading">
            <span class="phase-num">#${p.phase_num}</span>
            <span class="phase-cmd">${escapeHtml(p.command)}</span>
            <span class="phase-status st-${escapeHtml(p.status)}">${escapeHtml(p.status.toLowerCase())}</span>
            <span class="disclosure" aria-hidden="true"></span>
          </span>
          <span class="phase-submeta">
            <span class="stopwatch" data-phase="${p.phase_num}">${formatDuration(p)}</span>
            ${metadata ? `<span>${escapeHtml(metadata)}</span>` : ""}
            ${!isOpen && metricsEntries.length ? `<span>${metricsEntries.slice(0, 3).map(([key, value]) => `${escapeHtml(key)} ${escapeHtml(value)}`).join(" · ")}</span>` : ""}
          </span>
        </button>
      `;

      const header = card.querySelector(".phase-header");
      header.addEventListener("click", () => {
        if (state.expanded.has(p.phase_num)) state.expanded.delete(p.phase_num);
        else state.expanded.add(p.phase_num);
        renderTimeline();
        els.timelineFeed.querySelector(`[data-phase="${p.phase_num}"] .phase-header`).focus();
      });

      if (isOpen) {
        const drawer = document.createElement("div");
        drawer.className = "phase-drawer";
        drawer.id = `phase-details-${p.phase_num}`;
        const preferences = state.drawerPreferences.get(p.phase_num) || { filter: "", diffOpen: false };
        state.drawerPreferences.set(p.phase_num, preferences);
        drawer.innerHTML = `
          ${metricsHtml ? `<div class="run-metrics" aria-label="Metrics">${metricsHtml}</div>` : ""}
          <div class="drawer-toolbar">
            <strong>Terminal log</strong>
            <input type="search" class="log-search" aria-label="Filter terminal log" placeholder="Filter log" />
          </div>
          <pre class="code-box log-pre">Loading…</pre>
          <details class="run-diff" ${preferences.diffOpen ? "open" : ""}>
            <summary>Code diff</summary>
            <pre class="code-box diff-pre">Loading…</pre>
          </details>
          ${p.classification !== "BASELINE" ? `
            <div class="drawer-actions">
              <button type="button" class="btn btn-sm btn-rec-phase"
                ${state.recording && state.recordingPhase !== p.phase_num ? "disabled" : ""}>
                ${state.recording && state.recordingPhase === p.phase_num ? "Stop recording" : "Record clip"}
              </button>
              <button type="button" class="btn btn-sm btn-rerun">Run again</button>
            </div>
          ` : ""}
          ${
            p.snapshot_path || p.clip_path
              ? `<div class="media-grid">
                  ${p.snapshot_path ? `<img src="/media/${escapeHtml(p.snapshot_path.replace(/^media\//, ""))}" alt="Phase #${p.phase_num} snapshot" />` : ""}
                  ${p.clip_path ? `<video controls src="/media/${escapeHtml(p.clip_path.replace(/^media\//, ""))}"></video>` : ""}
                 </div>`
              : ""
          }
        `;

        const searchInput = drawer.querySelector(".log-search");
        const logPre = drawer.querySelector(".log-pre");
        const diff = drawer.querySelector(".run-diff");
        diff.addEventListener("toggle", () => { preferences.diffOpen = diff.open; });
        searchInput.value = preferences.filter;
        searchInput.addEventListener("input", () => {
          preferences.filter = searchInput.value;
          renderFilteredLog(logPre, state.liveLogs.get(p.phase_num) || "", searchInput.value);
        });

        const recPhaseBtn = drawer.querySelector(".btn-rec-phase");
        if (recPhaseBtn) {
          recPhaseBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            if (state.recording) {
              await stopRecording();
            } else {
              await startRecording(p.phase_num);
            }
          });
        }

        const rerunBtn = drawer.querySelector(".btn-rerun");
        if (rerunBtn) {
          rerunBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            const res = await fetch(`/api/phases/${p.phase_num}/rerun`, { method: "POST" });
            if (res.ok) showToast(`Queued re-run of Phase #${p.phase_num}`);
          });
        }

        card.appendChild(drawer);
        loadDrawerDetails(p.phase_num, drawer);
      }

      els.timelineFeed.appendChild(card);
    }
    populateCompareSelects();
  }

  function populateCompareSelects() {
    const prevA = els.compareA.value;
    const prevB = els.compareB.value;
    const opts = state.phases
      .map((p) => `<option value="${p.phase_num}">#${p.phase_num} [${p.classification}] ${escapeHtml(p.command.slice(0, 32))}</option>`)
      .join("");
    els.compareA.innerHTML = opts;
    els.compareB.innerHTML = opts;

    if (prevA) els.compareA.value = prevA;
    else if (state.phases.length >= 2) els.compareA.value = state.phases[state.phases.length - 2].phase_num;

    if (prevB) els.compareB.value = prevB;
    else if (state.phases.length >= 1) els.compareB.value = state.phases[state.phases.length - 1].phase_num;

    renderCompare();
  }

  async function renderCompare() {
    if (!document.getElementById("tab-compare").classList.contains("active")) return;
    const aNum = Number(els.compareA.value);
    const bNum = Number(els.compareB.value);
    const a = state.phases.find((p) => p.phase_num === aNum);
    const b = state.phases.find((p) => p.phase_num === bNum);
    if (!a || !b) {
      els.compareOutput.innerHTML = "<p>Select two phases to compare.</p>";
      return;
    }

    let compareData = null;
    try {
      const res = await fetch(`/api/compare?a=${aNum}&b=${bNum}`);
      if (res.ok) compareData = await res.json();
    } catch (_) {}

    if (aNum !== Number(els.compareA.value) || bNum !== Number(els.compareB.value)) return;
    const allMetricKeys = Array.from(
      new Set([...Object.keys(a.metrics || {}), ...Object.keys(b.metrics || {})])
    );
    const renderCol = (p, other) => {
      const metricsRows = allMetricKeys
        .map((k) => {
          const val = (p.metrics || {})[k];
          const oval = (other.metrics || {})[k];
          let delta = "";
          if (typeof val === "number" && typeof oval === "number" && p === b) {
            const d = val - oval;
            delta = ` (${d >= 0 ? "+" : ""}${d.toFixed(4)})`;
          }
          return `<div><code>${escapeHtml(k)}</code>: ${val !== undefined ? escapeHtml(val) : "—"}${escapeHtml(delta)}</div>`;
        })
        .join("");

      return `
        <div class="compare-col">
          <div><strong>Phase #${p.phase_num}</strong> <span class="badge cls-${escapeHtml(p.classification)}">${escapeHtml(p.classification)}</span></div>
          <div class="phase-cmd">${escapeHtml(p.command)}</div>
          <div class="phase-submeta">
            <span class="pill">${escapeHtml(p.conda_env || "system")}</span>
            <span class="pill">${formatDuration(p)}</span>
            ${formatDiffSummary(p.diff_stats) ? `<span>${escapeHtml(formatDiffSummary(p.diff_stats))}</span>` : ""}
          </div>
          <div><strong>Metrics</strong>${metricsRows || "<div>—</div>"}</div>
          ${p.snapshot_path ? `<img style="width:100%;border-radius:6px" src="/media/${escapeHtml(p.snapshot_path.replace(/^media\//, ""))}" />` : ""}
        </div>
      `;
    };

    const cmdDiffHtml = compareData && compareData.command_diff
      ? `<div class="compare-col" style="margin-top:10px"><strong>Command &amp; Flag Diff</strong><pre class="code-box">${colorizeDiff(compareData.command_diff)}</pre></div>`
      : "";
    const codeDiffHtml = compareData && compareData.code_diff
      ? `<div class="compare-col" style="margin-top:10px"><strong>Code Diff (Phase #${aNum} → #${bNum})</strong><pre class="code-box">${colorizeDiff(compareData.code_diff)}</pre></div>`
      : `<div class="compare-col" style="margin-top:10px"><strong>Code Diff (Phase #${aNum} → #${bNum})</strong><pre class="code-box"><span class="muted">No code differences between these phases.</span></pre></div>`;

    els.compareOutput.innerHTML = `<div class="compare-grid">${renderCol(a, b)}${renderCol(b, a)}</div>${cmdDiffHtml}${codeDiffHtml}`;
  }

  function setModeUI(mode) {
    state.mode = mode;
    els.modeQueue.classList.toggle("active", mode === "queue");
    els.modeParallel.classList.toggle("active", mode === "parallel");
    els.modeQueue.setAttribute("aria-pressed", mode === "queue");
    els.modeParallel.setAttribute("aria-pressed", mode === "parallel");
  }

  function setRecordingUI(recording, phaseNum) {
    state.recording = recording;
    state.recordingPhase = phaseNum;
    if (recording) {
      els.btnRecordToggle.textContent = `Stop #${phaseNum}`;
      els.btnRecordToggle.classList.remove("btn-secondary");
      els.btnRecordToggle.classList.add("btn-danger");
    } else {
      els.btnRecordToggle.textContent = "Record";
      els.btnRecordToggle.classList.remove("btn-danger");
      els.btnRecordToggle.classList.add("btn-secondary");
    }
  }

  async function startRecording(phaseNum = null) {
    const res = await fetch("/api/record/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phase_num: phaseNum }),
    });
    if (res.ok) {
      const data = await res.json();
      setRecordingUI(true, data.phase_num);
      showToast(data.message || `Recording Phase #${data.phase_num}`);
    } else {
      const err = await res.json().catch(() => ({}));
      showToast(err.detail || "Failed to start recording");
    }
  }

  async function stopRecording() {
    const res = await fetch("/api/record/stop", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      setRecordingUI(false, null);
      if (data.clip_path) {
        showToast(`Saved clip for Phase #${data.phase_num}: ${data.clip_path}`);
      } else {
        showToast("Recording stopped.");
      }
    }
  }

  async function init() {
    const res = await fetch("/api/state");
    const data = await res.json();
    els.projectName.textContent = data.project_name;
    setModeUI(data.mode);
    setRecordingUI(Boolean(data.recording), data.recording_phase ?? null);

    for (const env of data.conda_envs || []) {
      const opt = document.createElement("option");
      opt.value = env.name;
      opt.textContent = env.active ? `${env.name} (active)` : env.name;
      if (env.active) opt.selected = true;
      els.condaSelect.appendChild(opt);
    }

    state.phases = data.phases || [];
    renderTimeline();
    connectWS();

    setInterval(() => {
      document.querySelectorAll(".stopwatch").forEach((el) => {
        const num = Number(el.dataset.phase);
        const p = state.phases.find((x) => x.phase_num === num);
        if (p && p.status === "RUNNING") el.textContent = formatDuration(p);
      });
    }, 250);
  }

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.onopen = () => {
      els.wsStatus.className = "ws-dot online";
      els.wsStatus.title = "Live updates connected";
      els.wsStatus.setAttribute("aria-label", els.wsStatus.title);
    };
    ws.onclose = () => {
      els.wsStatus.className = "ws-dot offline";
      els.wsStatus.title = "Live updates disconnected";
      els.wsStatus.setAttribute("aria-label", els.wsStatus.title);
      setTimeout(connectWS, 2000);
    };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      const { event, data } = msg;
      if (event === "phase_queued" || event === "phase_started" || event === "phase_updated" || event === "phase_finished") {
        upsertPhase(data);
        if (event === "phase_started") state.expanded.add(data.phase_num);
        renderTimeline();
      } else if (event === "log_chunk") {
        const rawPrev = state.rawLiveLogs.get(data.phase_num) || "";
        const rawNext = rawPrev + data.chunk;
        state.rawLiveLogs.set(data.phase_num, rawNext);
        const cleaned = cleanTerminalText(rawNext);
        state.liveLogs.set(data.phase_num, cleaned);
        const card = document.querySelector(`.phase-card[data-phase="${data.phase_num}"]`);
        if (card) {
          const pre = card.querySelector(".log-pre");
          const search = card.querySelector(".log-search");
          if (pre) renderFilteredLog(pre, cleaned, search ? search.value : "");
        }
      } else if (event === "mode_changed") {
        setModeUI(data.mode);
      } else if (event === "recording_state") {
        setRecordingUI(Boolean(data.recording), data.phase_num ?? null);
        renderTimeline();
      }
    };
  }

  els.runForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const cmd = els.cmdInput.value.trim();
    if (!cmd) return;
    const condaEnv = els.condaSelect.value || null;
    els.cmdInput.value = "";
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ command: cmd, conda_env: condaEnv }),
    });
    if (!res.ok) showToast("Failed to submit task");
  });

  els.modeQueue.addEventListener("click", async () => {
    await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "queue" }),
    });
  });

  els.modeParallel.addEventListener("click", async () => {
    await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "parallel" }),
    });
  });

  els.btnBundle.addEventListener("click", async () => {
    const res = await fetch("/api/bundle", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (res.ok) {
      const data = await res.json();
      showToast(`Markdown report saved to ${data.bundle_path}`);
    }
  });

  els.btnRecordToggle.addEventListener("click", async () => {
    if (state.recording) {
      await stopRecording();
    } else {
      await startRecording(null);
    }
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-pressed", b === btn);
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "compare") renderCompare();
    });
  });

  els.compareA.addEventListener("change", renderCompare);
  els.compareB.addEventListener("change", renderCompare);

  init();
})();
