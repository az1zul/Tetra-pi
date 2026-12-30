(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = {
    authenticated: false, admin: false, groups: [], users: [], calls: [],
    selectedRecordingIds: new Set(),
    recordingStats: { count: 0, total_bytes: 0 },
    recordings: [], recordingSort: { key: "started_at", direction: "desc" },
    editingRecordingId: null, editingRecordingComment: "",
    slots: [], mccNames: [], overview: null, editingGroup: null, editingGroupInline: false,
    groupSort: { key: "gssi", direction: "asc" },
    waterfallSource: null, waterfallEnabled: false, waterfallRuntimeControls: false,
    waterfallMulti: false, waterfallMinDb: null, waterfallMaxDb: null,
    slotAliasEditor: null,
    editingUser: null, editingUserInline: false, activeTab: "overview", toastTimer: null,
    livePollTimer: null, latestSignallingLoading: false,
    callsLoading: false, tttImportPayload: null
  };
  const MAX_JOIN_RECORDINGS = 10;

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[char]);
  }

  const localDateTimeFormat = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kuala_Lumpur",
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h12"
  });

  function formatLocalDateTime(value) {
    const date = new Date(value || "");
    if (!value || Number.isNaN(date.getTime())) return "—";
    const parts = Object.fromEntries(
      localDateTimeFormat.formatToParts(date).map(part => [part.type, part.value])
    );
    return parts.day + " " + parts.month + " " + parts.year + ", " +
      String(Number(parts.hour)).padStart(2, "0") + ":" + parts.minute + ":" +
      parts.second + " " + String(parts.dayPeriod || "").toLowerCase() + " MYT";
  }

  function showToast(message, isError = false) {
    const toast = $("#toast");
    toast.textContent = message;
    toast.style.borderColor = isError ? "#854452" : "#405575";
    toast.classList.add("show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => toast.classList.remove("show"), 3200);
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      credentials: "same-origin",
      headers: {
        ...(options.body && !(options.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {})
      },
      ...options
    });
    if (response.status === 401) {
      showLogin();
      throw new Error("Sesi telah tamat. Sila log masuk semula.");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "Request gagal (" + response.status + ")");
    return data;
  }

  function showLogin() {
    stopLivePolling();
    stopWaterfall();
    state.authenticated = false;
    state.admin = false;
    $("#app-shell").classList.add("hidden");
    $("#login-screen").classList.remove("hidden");
    $("#login-password").focus();
  }

  function showApp(session) {
    state.authenticated = true;
    state.admin = Boolean(session.admin);
    $("#login-screen").classList.add("hidden");
    $("#app-shell").classList.remove("hidden");
    const mode = $("#access-mode");
    mode.textContent = state.admin ? "LAN · ADMIN" : "REMOTE · READ ONLY";
    mode.style.borderColor = state.admin ? "#285843" : "#5c4c2b";
    mode.style.color = state.admin ? "#8ce0b7" : "#e0bd78";
    $("#footer-state").textContent = state.admin ? "LAN editing enabled" : "Remote session · read only";
    updateWriteControls();
  }

  function updateWriteControls() {
    const disabled = !state.admin;
    ["#add-group-button", "#add-user-button", "#import-ttt-button", "#export-ttt-button", "#run-import",
      "#waterfall-toggle", "#waterfall-apply-frequency", "#waterfall-apply-ppm", "#waterfall-apply-gain"].forEach(selector => {
      const node = $(selector);
      if (node) node.disabled = disabled;
    });
  }

  function setConnection(ok, label = "") {
    const node = $("#connection-state");
    node.innerHTML = '<i style="background:' + (ok ? "#49d39b" : "#ff697d") + '"></i> ' + escapeHtml(label || (ok ? "Connected" : "Disconnected"));
  }

  function waterfallColor(value) {
    const stops = [
      [0.00, [8, 13, 30]],
      [0.28, [28, 55, 112]],
      [0.52, [25, 132, 151]],
      [0.76, [91, 184, 128]],
      [1.00, [245, 220, 114]]
    ];
    const v = Math.max(0, Math.min(1, value));
    let left = stops[0], right = stops[stops.length - 1];
    for (let index = 1; index < stops.length; index += 1) {
      if (v <= stops[index][0]) {
        left = stops[index - 1];
        right = stops[index];
        break;
      }
    }
    const span = right[0] - left[0] || 1;
    const amount = (v - left[0]) / span;
    return left[1].map((component, index) =>
      Math.round(component + (right[1][index] - component) * amount)
    );
  }

  function drawWaterfallRow(psd) {
    const canvas = $("#waterfall-canvas");
    if (!canvas || !Array.isArray(psd) || psd.length < 8) return;

    // Use robust per-frame percentiles instead of a fixed dB window. The
    // upstream PSD level depends on tuner gain and signal amplitude, so a
    // fixed -100..-25 dB range can saturate every pixel to the same colour.
    const finitePowers = psd.map(Number)
      .filter(value => Number.isFinite(value))
      .sort((a, b) => a - b);
    if (finitePowers.length < 8) return;

    const percentile = fraction => {
      const index = Math.max(0, Math.min(
        finitePowers.length - 1,
        Math.round((finitePowers.length - 1) * fraction)
      ));
      return finitePowers[index];
    };

    let targetLow = percentile(0.05);
    let targetHigh = percentile(0.995);
    let targetRange = targetHigh - targetLow;

    // A nearly flat spectrum should sit around the middle of the colour map,
    // not clip to yellow. Keep a useful minimum contrast window.
    if (targetRange < 8) {
      const middle = percentile(0.50);
      targetLow = middle - 10;
      targetHigh = middle + 10;
    } else if (targetRange > 55) {
      targetLow = targetHigh - 55;
    }

    // Smooth changes to the auto scale so adjacent waterfall rows do not
    // flicker when a strong burst or interferer appears.
    if (!Number.isFinite(state.waterfallMinDb) ||
        !Number.isFinite(state.waterfallMaxDb)) {
      state.waterfallMinDb = targetLow;
      state.waterfallMaxDb = targetHigh;
    } else {
      const smoothing = 0.20;
      state.waterfallMinDb += (targetLow - state.waterfallMinDb) * smoothing;
      state.waterfallMaxDb += (targetHigh - state.waterfallMaxDb) * smoothing;
    }

    const low = state.waterfallMinDb;
    const high = Math.max(low + 1, state.waterfallMaxDb);
    const canvasContext = canvas.getContext("2d");
    const width = canvas.width;
    const height = canvas.height;
    canvasContext.drawImage(canvas, 0, 0, width, height - 1, 0, 1, width, height - 1);
    const row = canvasContext.createImageData(width, 1);
    const values = row.data;

    for (let x = 0; x < width; x += 1) {
      const sourceIndex = Math.min(psd.length - 1, Math.floor(x * psd.length / width));
      const power = Number(psd[sourceIndex]);
      const normalized = Number.isFinite(power) ? (power - low) / (high - low) : 0;
      const [red, green, blue] = waterfallColor(normalized);
      const offset = x * 4;
      values[offset] = red;
      values[offset + 1] = green;
      values[offset + 2] = blue;
      values[offset + 3] = 255;
    }
    canvasContext.putImageData(row, 0, 0);

    const scaleLabel = $("#waterfall-scale");
    if (scaleLabel) {
      scaleLabel.textContent = "FFT " + low.toFixed(1) + " to " + high.toFixed(1) + " dB";
    }
  }
  function startWaterfall() {
    if (!state.waterfallEnabled || state.waterfallSource ||
        !$("#waterfall-canvas") || !("EventSource" in window)) return;
    const stateLabel = $("#waterfall-state");
    stateLabel.textContent = "CONNECTING";
    stateLabel.className = "waterfall-state";
    const source = new EventSource("/api/waterfall/stream");
    state.waterfallSource = source;
    state.waterfallMinDb = null;
    state.waterfallMaxDb = null;
    source.onopen = () => {
      stateLabel.textContent = "LIVE";
      stateLabel.className = "waterfall-state connected";
    };
    source.onerror = () => {
      stateLabel.textContent = "RECONNECTING";
      stateLabel.className = "waterfall-state disconnected";
    };
    source.onmessage = event => {
      try {
        const sample = JSON.parse(event.data);
        drawWaterfallRow(sample.psd);
        if (Number.isFinite(Number(sample.center))) {
          const tunedFrequency = Number(sample.center) + Number(sample.offset || 0);
          $("#waterfall-center").textContent = (tunedFrequency / 1e6).toFixed(6) + " MHz";
        }
        if (Number.isFinite(Number(sample.rssi))) {
          $("#waterfall-rssi").textContent = "RSSI " + Number(sample.rssi).toFixed(1) + " dB";
        }
        const center = Number(sample.center);
        const offset = Number(sample.offset || 0);
        const rate = Number(sample.rate);
        if (Number.isFinite(center) && Number.isFinite(rate) && rate > 0) {
          const low = (center + offset - rate / 2) / 1e6;
          const mid = (center + offset) / 1e6;
          const high = (center + offset + rate / 2) / 1e6;
          $("#waterfall-frequency-low").textContent = low.toFixed(3) + " MHz";
          $("#waterfall-frequency-mid").textContent = mid.toFixed(3) + " MHz";
          $("#waterfall-frequency-high").textContent = high.toFixed(3) + " MHz";
        }
        stateLabel.textContent = "LIVE";
        stateLabel.className = "waterfall-state connected";
      } catch (_) {
        stateLabel.textContent = "BAD DATA";
        stateLabel.className = "waterfall-state disconnected";
      }
    };
  }

  function stopWaterfall() {
    if (state.waterfallSource) {
      state.waterfallSource.close();
      state.waterfallSource = null;
    }
    const status = $("#waterfall-state");
    if (status && !state.waterfallEnabled) {
      status.textContent = "OFF";
      status.className = "waterfall-state";
    }
  }

  function updateWaterfallControls(status) {
    const enabled = Boolean(status.waterfall_enabled);
    state.waterfallEnabled = enabled;
    state.waterfallRuntimeControls = Boolean(status.runtime_controls);
    state.waterfallMulti = Boolean(status.multi);
    const toggle = $("#waterfall-toggle");
    toggle.textContent = enabled ? "Disable waterfall" : "Enable waterfall";
    toggle.classList.toggle("quiet-button", enabled);
    toggle.classList.toggle("primary", !enabled);
    toggle.disabled = !state.admin || !state.waterfallRuntimeControls;

    const frequencyApply = $("#waterfall-apply-frequency");
    frequencyApply.disabled = !state.admin || state.waterfallMulti;
    $("#waterfall-frequency").disabled = !state.admin || state.waterfallMulti;
    $("#waterfall-apply-gain").disabled = !state.admin;
    $("#waterfall-gain").disabled = !state.admin;
    $("#waterfall-apply-ppm").disabled = !state.admin || !state.waterfallRuntimeControls;
    $("#waterfall-ppm").disabled = !state.admin || !state.waterfallRuntimeControls;

    if (document.activeElement !== $("#waterfall-frequency") && status.freq) {
      $("#waterfall-frequency").value = (Number(status.freq) / 1e6).toFixed(6);
    }
    if (document.activeElement !== $("#waterfall-gain") && status.gain !== undefined) {
      $("#waterfall-gain").value = Number(status.gain);
      $("#waterfall-gain-label").textContent =
        Number(status.gain) === 0 ? "Auto" : Number(status.gain).toFixed(1) + " dB";
    }
    if (document.activeElement !== $("#waterfall-ppm") && status.ppm !== undefined) {
      $("#waterfall-ppm").value = status.ppm;
    }

    const note = $("#waterfall-note");
    note.className = "waterfall-note";
    if (!state.waterfallRuntimeControls) {
      note.textContent = "Receiver waterfall belum menyokong runtime ON/OFF dan PPM. Rebuild tetra-rtlsdr menggunakan patch Tetra-pi terkini.";
      note.classList.add("warning");
    } else if (state.waterfallMulti) {
      note.textContent = "Multi-channel mode aktif. Frequency tuning dikunci supaya channel TETRA sedia ada tidak terputus. Gain dan PPM masih boleh digunakan.";
      note.classList.add("warning");
    } else {
      note.textContent = "Frequency dan PPM mengawal tuner yang sama dengan decoder. Perubahan boleh menyebabkan kehilangan sync dan audio terputus seketika. Waterfall OFF tidak menghentikan decoder atau audio.";
    }

    if (enabled) {
      startWaterfall();
      const stateLabel = $("#waterfall-state");
      if (!state.waterfallSource) {
        stateLabel.textContent = "STARTING";
        stateLabel.className = "waterfall-state";
      }
    } else {
      stopWaterfall();
      $("#waterfall-canvas").getContext("2d").clearRect(
        0, 0, $("#waterfall-canvas").width, $("#waterfall-canvas").height
      );
      $("#waterfall-rssi").textContent = "FFT paused";
      $("#waterfall-frequency-low").textContent = "— MHz";
      $("#waterfall-frequency-mid").textContent = "— MHz";
      $("#waterfall-frequency-high").textContent = "— MHz";
    }
  }

  function updateWaterfallLock(receiver = {}) {
    const pill = $("#waterfall-lock");
    const label = $("#waterfall-lock-status");
    if (!pill || !label) return;
    const status = receiver.lock_status || "UNKNOWN";
    const stateClass = status.toLowerCase().replace(/\s+/g, "-");
    const dotClass = status === "LOCKED" ? "green" :
      status === "STALE" ? "amber" : status === "NO LOCK" ? "red" : "grey";
    label.textContent = status;
    pill.className = "waterfall-lock " + stateClass;
    pill.querySelector(".status-dot").className = "status-dot " + dotClass;
    let detail = "TETRA synchronization state from receiver-sync.log";
    if (receiver.last_event === "lost") {
      detail = "Receiver melaporkan sync hilang " +
        formatLocalDateTime(receiver.last_lost_at || receiver.last_event_at);
    } else if (receiver.last_sync_at) {
      detail = "Last sync " + formatLocalDateTime(receiver.last_sync_at) +
        " · age " + (receiver.sync_age_seconds ?? "—") + "s";
    } else if (receiver.source_log_available === false) {
      detail = "receiver-sync.log belum tersedia";
    } else if (receiver.source_log_available === true) {
      detail = "Log sync tersedia; belum ada event sync yang direkodkan";
    }
    pill.title = detail;
  }

  async function loadWaterfallLockStatus() {
    try {
      updateWaterfallLock(await api("/api/receiver/status"));
    } catch (error) {
      updateWaterfallLock({});
      $("#waterfall-lock").title = "TETRA lock status unavailable: " + error.message;
    }
  }

  async function loadWaterfallStatus() {
    const lockTask = loadWaterfallLockStatus();
    try {
      const status = await api("/api/waterfall/status");
      updateWaterfallControls(status);
      $("#waterfall-center").textContent = status.freq
        ? (Number(status.freq) / 1e6).toFixed(6) + " MHz" : "— MHz";
    } catch (error) {
      state.waterfallEnabled = false;
      state.waterfallRuntimeControls = false;
      stopWaterfall();
      const stateLabel = $("#waterfall-state");
      stateLabel.textContent = "UNAVAILABLE";
      stateLabel.className = "waterfall-state disconnected";
      $("#waterfall-note").textContent = error.message;
      $("#waterfall-note").className = "waterfall-note error";
      $("#waterfall-toggle").disabled = true;
      ["#waterfall-frequency", "#waterfall-apply-frequency",
        "#waterfall-ppm", "#waterfall-apply-ppm",
        "#waterfall-gain", "#waterfall-apply-gain"]
        .forEach(selector => { $(selector).disabled = true; });
    } finally {
      await lockTask;
    }
  }

  async function setWaterfallEnabled(enabled) {
    if (!state.admin) return showToast("Waterfall control hanya dibenarkan melalui LAN.", true);
    const button = $("#waterfall-toggle");
    button.disabled = true;
    try {
      await api("/api/waterfall/enabled", {
        method: "POST", body: JSON.stringify({ enabled })
      });
      await loadWaterfallStatus();
      showToast(enabled ? "Waterfall enabled." : "Waterfall disabled. Decoder and audio remain active.");
    } catch (error) {
      showToast(error.message, true);
      await loadWaterfallStatus();
    } finally {
      button.disabled = !state.admin || !state.waterfallRuntimeControls;
    }
  }

  async function applyWaterfallFrequency() {
    if (!state.admin) return;
    const mhz = Number($("#waterfall-frequency").value);
    if (!Number.isFinite(mhz) || mhz < 24 || mhz > 1766) {
      return showToast("Frequency mesti antara 24 hingga 1766 MHz.", true);
    }
    try {
      const result = await api("/api/waterfall/frequency", {
        method: "POST",
        body: JSON.stringify({ frequency_hz: Math.round(mhz * 1e6) })
      });
      showToast(result.msg || "Receiver frequency updated.");
      await loadWaterfallStatus();
    } catch (error) { showToast(error.message, true); }
  }

  async function applyWaterfallGain() {
    if (!state.admin) return;
    const gain = Number($("#waterfall-gain").value);
    try {
      await api("/api/waterfall/gain", {
        method: "POST", body: JSON.stringify({ gain_db: gain })
      });
      showToast(gain === 0 ? "RF gain set to Auto." : "RF gain set to " + gain.toFixed(1) + " dB.");
      await loadWaterfallStatus();
    } catch (error) { showToast(error.message, true); }
  }

  async function applyWaterfallPpm() {
    if (!state.admin) return;
    const ppm = Number($("#waterfall-ppm").value);
    if (!Number.isInteger(ppm) || ppm < -200 || ppm > 200) {
      return showToast("PPM mesti nombor bulat antara -200 hingga +200.", true);
    }
    try {
      await api("/api/waterfall/ppm", {
        method: "POST", body: JSON.stringify({ ppm })
      });
      showToast("PPM correction set to " + (ppm > 0 ? "+" : "") + ppm + ".");
      await loadWaterfallStatus();
    } catch (error) { showToast(error.message, true); }
  }

  function statusClass(value) {
    if (["active", "running", "connected"].includes(String(value).toLowerCase())) return "active";
    if (["failed", "error", "inactive", "dead"].includes(String(value).toLowerCase())) return "failed";
    return "unknown";
  }

  function serviceLabel(value) {
    const map = { active: "RUNNING", inactive: "STOPPED", failed: "FAILED", dead: "STOPPED" };
    return map[String(value).toLowerCase()] || String(value || "UNKNOWN").toUpperCase();
  }

  function currentClock() {
    const now = new Date();
    $("#system-time").textContent = now.toLocaleTimeString("en-GB");
    $("#system-date").textContent = now.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short", year: "numeric" });
  }

  function openTab(tab) {
    state.activeTab = tab;
    $$(".tab").forEach(button => button.classList.toggle("active", button.dataset.tab === tab));
    $$(".tab-panel").forEach(panel => panel.classList.toggle("active", panel.id === "tab-" + tab));
    loadTab(tab).catch(error => showToast(error.message, true));
    startLivePolling(tab);
  }

  function stopLivePolling() {
    if (state.livePollTimer !== null) {
      clearInterval(state.livePollTimer);
      state.livePollTimer = null;
    }
  }

  function startLivePolling(tab) {
    stopLivePolling();
    if (!state.authenticated) return;

    const interval = tab === "calls" ? 3000 :
      tab === "overview" || tab === "waterfall" ? 5000 : 0;
    if (!interval) return;

    state.livePollTimer = setInterval(() => {
      if (!state.authenticated || state.activeTab !== tab) return;
      const task = tab === "calls" ? loadCalls() :
        tab === "waterfall" ? loadWaterfallStatus() :
        Promise.all([refreshOverviewTelemetry(), loadTimeslots()]);
      task.catch(error => {
        if (!state.authenticated) return;
        const status = tab === "calls" ? $("#calls-update-status") :
          tab === "waterfall" ? $("#waterfall-note") : $("#lock-note");
        if (status) status.textContent = "Update failed · " + error.message;
      });
    }, interval);
  }

  function renderTimeslots() {
    const activeCount = state.slots.filter(slot => slot.state !== "idle").length;
    $("#timeslot-update-status").textContent =
      activeCount + " / 4 slots active · " + new Date().toLocaleTimeString("en-GB");
    $("#timeslot-grid").innerHTML = state.slots.map(slot => {
      const active = slot.state !== "idle";
      const setup = slot.state === "setup";
      const status = active ? (setup ? "SETUP" : "ACTIVE") : "IDLE";
      const radioId = slot.radio_id || "—";
      const radioLabel = slot.radio_label || (slot.radio_id ? "Unlabelled radio" : "Waiting for signalling identity");
      let secondLabel = "TALK GROUP / TGID";
      let secondId = slot.gssi || "—";
      let secondName = slot.gssi_label || (slot.gssi ? "Unlabelled talkgroup" : "No group call");
      if (!slot.gssi && slot.peer_id) {
        secondLabel = "PEER / ISSI";
        secondId = slot.peer_id;
        secondName = slot.peer_label || "Peer identity";
      } else if (!slot.gssi && active) {
        secondName = "Group not identified";
      }
      const encrypted = active ? (slot.encrypted ? "ENCRYPTED" : "CLEAR") : "ENCRYPTION —";
      const started = active && slot.started_at
        ? frameTimeParts(slot.started_at).time + " MYT"
        : (active ? "CALL IN PROGRESS" : "NO CALL");
      return '<article class="timeslot-card ' + (setup ? "setup" : active ? "active" : "idle") + '">' +
        '<div class="timeslot-card-head"><strong>TS' + escapeHtml(slot.timeslot) +
        '</strong><span class="timeslot-status">' + escapeHtml(status) + '</span></div>' +
        '<div class="timeslot-card-body">' +
        renderTimeslotField(slot, "radio", "RADIO ID / ISSI", radioId, radioLabel, active && Boolean(slot.gssi)) +
        renderTimeslotField(slot, slot.gssi ? "group" : "peer", secondLabel, secondId, secondName, active && Boolean(slot.gssi)) +
        '</div>' +
        '<div class="timeslot-card-foot"><span>' + escapeHtml(encrypted) + '</span><span>' +
        escapeHtml(started) + '</span></div></article>';
    }).join("");
  }

  function renderTimeslotField(slot, kind, title, value, alias, editable) {
    const id = value || "—";
    const canEdit = state.admin && editable && id !== "—";
    const editor = state.slotAliasEditor;
    const isEditing = editor && editor.timeslot === Number(slot.timeslot) && editor.kind === kind;
    const action = canEdit
      ? '<button type="button" class="slot-edit-button" data-slot-action="edit" data-kind="' + kind +
        '" data-timeslot="' + escapeHtml(slot.timeslot) + '" aria-label="Edit ' + escapeHtml(title) +
        ' alias">Edit</button>'
      : "";
    const contents = isEditing
      ? '<form class="slot-inline-form" data-slot-alias-form data-kind="' + kind + '">' +
        '<input name="label" data-slot-alias-input maxlength="30" value="' + escapeHtml(editor.draft) +
        '" aria-label="' + escapeHtml(title) + ' alias">' +
        '<div class="slot-inline-actions"><button type="submit" class="primary">Save</button>' +
        '<button type="button" class="quiet-button" data-slot-action="cancel">Cancel</button></div></form>'
      : '<div class="timeslot-value-row"><strong class="' + (id === "—" ? "slot-empty" : "") + '">' +
        escapeHtml(id) + '</strong><small class="timeslot-alias">' + escapeHtml(alias || "—") + '</small></div>';
    return '<div class="timeslot-field"><div class="timeslot-field-head"><span>' + escapeHtml(title) +
      '</span>' + action + '</div>' + contents + '</div>';
  }

  function openTimeslotAliasEditor(slot, kind) {
    if (!state.admin) return showToast("Edit hanya dibenarkan melalui LAN.", true);
    const identity = kind === "radio" ? slot.radio_id : slot.gssi;
    if (!identity || !slot.gssi) return showToast("Alias hanya boleh diedit untuk panggilan kumpulan.", true);
    state.slotAliasEditor = {
      timeslot: Number(slot.timeslot),
      kind,
      radioId: String(slot.radio_id || ""),
      gssi: String(slot.gssi),
      mcc: slot.mcc == null ? "" : String(slot.mcc),
      mnc: slot.mnc == null ? "" : String(slot.mnc),
      draft: kind === "radio" ? (slot.radio_label || "") : (slot.gssi_label || "")
    };
    renderTimeslots();
    $("#timeslot-grid [data-slot-alias-input]")?.focus();
  }

  function cancelTimeslotAliasEdit() {
    state.slotAliasEditor = null;
    renderTimeslots();
  }

  async function saveTimeslotAlias(event) {
    event.preventDefault();
    if (!state.admin || !state.slotAliasEditor) return;
    const editor = state.slotAliasEditor;
    const form = event.target.closest("form");
    if (!form) return;
    const label = form.elements.label.value.trim();
    try {
      const groups = await api("/api/groups");
      const group = groups.find(item => item.gssi === editor.gssi &&
        (!editor.mcc || item.mcc === editor.mcc) && (!editor.mnc || item.mnc === editor.mnc));
      const mcc = editor.mcc || group?.mcc || "502";
      const mnc = editor.mnc || group?.mnc || "321";
      if (editor.kind === "group") {
        await api("/api/groups", {
          method: "POST",
          body: JSON.stringify({
            gssi: editor.gssi, mcc, mnc, label,
            priority: group?.priority ?? 0,
            lockout_skip: Boolean(group?.lockout_skip)
          })
        });
      } else {
        const users = await api("/api/users");
        const user = users.find(item => item.issi === editor.radioId && item.gssi === editor.gssi &&
          item.mcc === mcc && item.mnc === mnc);
        await api("/api/users", {
          method: "POST",
          body: JSON.stringify({
            issi: editor.radioId, gssi: editor.gssi, mcc, mnc, label,
            last_seen: user?.last_seen || ""
          })
        });
      }
      state.slotAliasEditor = null;
      showToast(editor.kind === "radio" ? "Radio alias saved." : "Talkgroup alias saved.");
      await loadTimeslots();
    } catch (error) {
      showToast(error.message, true);
    }
  }

  async function loadTimeslots() {
    try {
      state.slots = await api("/api/slots");
      if (!state.slotAliasEditor) renderTimeslots();
    } catch (error) {
      $("#timeslot-update-status").textContent = "Timeslot data unavailable";
      if (!state.slotAliasEditor) {
        $("#timeslot-grid").innerHTML = [1, 2, 3, 4].map(number =>
          '<article class="timeslot-card idle"><div class="timeslot-card-head"><strong>TS' +
          number + '</strong><span class="timeslot-status">NO DATA</span></div>' +
          '<div class="timeslot-card-body"><div class="timeslot-field"><div class="timeslot-field-head">' +
          '<span>RADIO ID / ISSI</span></div><div class="timeslot-value-row"><strong class="slot-empty">—</strong>' +
          '<small class="timeslot-alias">Waiting for decoder metadata</small></div></div><div class="timeslot-field">' +
          '<div class="timeslot-field-head"><span>TALK GROUP / TGID</span></div><div class="timeslot-value-row">' +
          '<strong class="slot-empty">—</strong><small class="timeslot-alias">' + escapeHtml(error.message) +
          '</small></div></div></div><div class="timeslot-card-foot"><span>NO DATA</span><span>—</span></div></article>'
        ).join("");
      }
    }
  }

  function renderOverviewTelemetry(data) {
    const receiver = String(data.services?.["tetra-pi.service"] || "").toLowerCase();
    const icecast = String(data.services?.["icecast25.service"] || "").toLowerCase();
    $("#receiver-status").textContent = String(data.services?.["tetra-pi.service"] || "UNKNOWN").toUpperCase();
    $("#icecast-status").textContent = String(data.services?.["icecast25.service"] || "UNKNOWN").toUpperCase();
    $("#receiver-status").previousElementSibling.className = "status-dot " + (receiver === "active" ? "green" : receiver === "failed" ? "red" : "grey");
    $("#icecast-status").previousElementSibling.className = "status-dot " + (icecast === "active" ? "green" : icecast === "failed" ? "red" : "grey");
    const receiverMonitor = data.receiver || {};
    const lockStatus = receiverMonitor.lock_status || "UNKNOWN";
    $("#lock-status").textContent = lockStatus;
    if (receiverMonitor.last_event === "lost") {
      $("#lock-note").textContent = "Receiver melaporkan sync hilang " +
        formatLocalDateTime(receiverMonitor.last_lost_at || receiverMonitor.last_event_at) +
        (receiverMonitor.event_age_seconds != null
          ? " · age " + receiverMonitor.event_age_seconds + "s" : "");
    } else if (receiverMonitor.last_sync_at) {
      const syncStamp = formatLocalDateTime(receiverMonitor.last_sync_at);
      const parts = syncStamp.split(", ");
      $("#lock-note").textContent = "Last sync " + parts[0] + (parts[1] ? "," : "") +
        (parts[1] ? "\n" + parts[1] + " - age " + (receiverMonitor.sync_age_seconds ?? "—") + "s"
          : " - age " + (receiverMonitor.sync_age_seconds ?? "—") + "s");
    } else if (receiverMonitor.source_log_available === false) {
      $("#lock-note").textContent = "Menunggu receiver-sync.log daripada pipeline tetra-rx.";
    } else {
      $("#lock-note").textContent = "Log sync tersedia; menunggu TMB-SAP SYNC / BSCH SYNC daripada tetra-rx.";
    }
    $("#lock-status").previousElementSibling.className = "status-dot " +
      (lockStatus === "LOCKED" ? "green" : lockStatus === "NO LOCK" ? "red" : lockStatus === "STALE" ? "amber" : "grey");

    const radioContext = data.radio_context || {};
    const network = radioContext.network || {};
    const mhz = value => {
      const numeric = Number(value);
      return value !== null && value !== undefined && Number.isFinite(numeric) && numeric > 0
        ? (numeric / 1e6).toFixed(6) + " MHz" : "— MHz";
    };
    $("#overview-downlink").textContent = mhz(network.downlink_frequency);
    $("#overview-uplink").textContent = mhz(network.uplink_frequency);
    const frequencyNote = [];
    if (network.mcc) frequencyNote.push("MCC " + network.mcc);
    if (network.mnc) frequencyNote.push("MNC " + network.mnc);
    if (network.air_encryption && network.air_encryption !== "UNKNOWN") {
      frequencyNote.push("network flag " + network.air_encryption);
    }
    $("#frequency-note").textContent = frequencyNote.length
      ? frequencyNote.join(" · ") : "Waiting for NETINFO1 frequency context";

    const latestCall = radioContext.latest_call;
    const encryptionStatus = network.air_encryption || "UNKNOWN";
    const encryptionDot = encryptionStatus === "ENCRYPTED" ? "red" :
      encryptionStatus === "CLEAR" ? "green" : "grey";
    let encryptionNote = "Network air-encryption flag from NETINFO1";
    if (latestCall) {
      const callTime = formatLocalDateTime(latestCall.ended_at || latestCall.started_at);
      const callEncryption = latestCall.encrypted ? "ENCRYPTED" : "CLEAR";
      encryptionNote = "Network flag · latest call " + callEncryption + " at " + callTime;
    }
    $("#encryption-status").textContent = encryptionStatus;
    $("#encryption-status").previousElementSibling.className = "status-dot " + encryptionDot;
    $("#encryption-note").textContent = encryptionNote;
  }

  async function refreshOverviewTelemetry() {
    const data = await api("/api/overview");
    state.overview = data;
    renderOverviewTelemetry(data);
    return data;
  }

  async function loadOverview() {
    const data = await refreshOverviewTelemetry();
    state.groups = await api("/api/groups");
    state.users = await api("/api/users");
    state.mccNames = await api("/api/mcc");
    $("#group-count").textContent = state.groups.length;
    $("#user-count").textContent = state.users.length;
    $("#rec-count").textContent = state.groups.filter(group => group.rec).length;
    const recordingArchive = data.recording_archive || {};
    $("#overview-recording-count").textContent = recordingArchive.count ?? 0;
    $("#overview-recording-size").textContent = formatMegabytes(recordingArchive.total_bytes ?? 0);
    await loadTimeslots();
    renderServices({ ...(data.services || {}), ...(data.processes || {}) });
    setConnection(true, "Backend connected");
    updateCallFilters();
  }

  function renderServices(services) {
    const rows = Object.entries(services);
    $("#service-list").innerHTML = rows.map(([name, value]) =>
      '<div class="service-row"><span class="service-name"><span class="status-dot ' +
      (statusClass(value) === "active" ? "green" : statusClass(value) === "failed" ? "red" : "grey") +
      '"></span>' + escapeHtml(name) + '</span><span class="service-state ' +
      statusClass(value) + '">' + escapeHtml(serviceLabel(value)) + '</span></div>'
    ).join("") || '<div class="empty-state compact">No service status returned.</div>';
  }

  async function loadGroups() {
    state.groups = await api("/api/groups");
    renderGroups();
    $("#group-count").textContent = state.groups.length;
    $("#rec-count").textContent = state.groups.filter(group => group.rec).length;
    updateCallFilters();
  }

  function countryForMcc(mcc) {
    return state.mccNames
      .filter(item => item.mcc === String(mcc))
      .map(item => item.label)
      .filter(Boolean)
      .join(" / ");
  }

  function groupFromElement(element) {
    return state.groups.find(item => item.gssi === element.dataset.gssi &&
      item.mcc === element.dataset.mcc && item.mnc === element.dataset.mnc);
  }

  function groupLastSeenTimestamp(value) {
    const parsed = Date.parse(String(value || ""));
    return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
  }

  function formatGroupLastSeen(value) {
    if (!value) return "—";
    return String(value).replace("T", " ").slice(0, 19);
  }

  function visibleGroups() {
    const query = $("#group-search").value.trim().toLowerCase();
    const filtered = state.groups.filter(group =>
      (group.gssi + " " + group.label + " " + group.mcc + " " + group.mnc).toLowerCase().includes(query)
    );
    const { key, direction } = state.groupSort;
    const factor = direction === "desc" ? -1 : 1;
    filtered.sort((a, b) => {
      let comparison = 0;
      if (key === "last_seen") {
        const aValue = groupLastSeenTimestamp(a.last_seen);
        const bValue = groupLastSeenTimestamp(b.last_seen);
        if (aValue === Number.NEGATIVE_INFINITY && bValue !== Number.NEGATIVE_INFINITY) return 1;
        if (bValue === Number.NEGATIVE_INFINITY && aValue !== Number.NEGATIVE_INFINITY) return -1;
        comparison = aValue - bValue;
      } else if (key === "label") {
        const aLabel = String(a.label || "").trim();
        const bLabel = String(b.label || "").trim();
        if (!aLabel && bLabel) return 1;
        if (!bLabel && aLabel) return -1;
        comparison = aLabel.localeCompare(bLabel, "en", { sensitivity: "base", numeric: true });
      } else {
        comparison = Number(a.gssi) - Number(b.gssi);
      }
      if (comparison) return comparison * factor;
      return Number(a.gssi) - Number(b.gssi) || Number(a.mcc) - Number(b.mcc) || Number(a.mnc) - Number(b.mnc);
    });
    return filtered;
  }

  function sameGroupIdentity(left, right) {
    return Boolean(left && right &&
      left.gssi === right.gssi && left.mcc === right.mcc && left.mnc === right.mnc);
  }

  function renderInlineGroupEditor(group) {
    const priorityOptions = Array.from({ length: 10 }, (_, value) =>
      '<option value="' + value + '"' + (Number(group.priority) === value ? " selected" : "") + '>' + value + '</option>'
    ).join("");
    return '<tr class="inline-editor-row group-inline-editor-row"><td colspan="7"><div class="inline-editor">' +
      '<div class="inline-editor-heading"><strong>Edit GSSI ' + escapeHtml(group.gssi) +
      '</strong><button type="button" class="quiet-button" data-action="cancel-group-edit">Cancel</button></div>' +
      '<form class="form-grid group-inline-form" data-inline-group-form>' +
      '<label>GSSI<input name="gssi" required inputmode="numeric" value="' + escapeHtml(group.gssi) + '"></label>' +
      '<label>MCC<input name="mcc" required inputmode="numeric" value="' + escapeHtml(group.mcc) + '"></label>' +
      '<label>MNC<input name="mnc" required inputmode="numeric" value="' + escapeHtml(group.mnc) + '"></label>' +
      '<label>Alias<input name="label" maxlength="30" value="' + escapeHtml(group.label || "") + '"></label>' +
      '<label title="TTT metadata 0-9; not used by the audio mixer">Priority<select name="priority">' + priorityOptions + '</select></label>' +
      '<label class="check-label form-check"><input name="lockout_skip" type="checkbox"' + (group.lockout_skip ? " checked" : "") + '> Lockout skip</label>' +
      '<label class="check-label form-check"><input name="rec" type="checkbox"' + (group.rec ? " checked" : "") + '> REC enabled</label>' +
      '<div class="form-actions"><button type="submit" class="primary">Save changes</button>' +
      '<span class="muted small" data-group-form-message></span></div></form></div></td></tr>';
  }

  function renderGroups() {
    const filtered = visibleGroups();
    document.querySelectorAll("#groups-table .sort-button").forEach(button => {
      const active = button.dataset.sort === state.groupSort.key;
      button.querySelector(".sort-indicator").textContent = active
        ? (state.groupSort.direction === "asc" ? "▲" : "▼") : "";
      button.closest("th").setAttribute("aria-sort", active
        ? (state.groupSort.direction === "asc" ? "ascending" : "descending") : "none");
    });
    const disabled = state.admin ? "" : "disabled ";
    const groupKey = group => 'data-gssi="' + escapeHtml(group.gssi) + '" data-mcc="' +
      escapeHtml(group.mcc) + '" data-mnc="' + escapeHtml(group.mnc) + '"';
    $("#groups-body").innerHTML = filtered.map(group => {
      const row = '<tr><td><div class="gssi-cell"><span class="id-cell">' + escapeHtml(group.gssi) + '</span>' +
      (group.is_new ? '<span class="badge new">NEW</span>' : '') + '</div></td>' +
      '<td title="' + escapeHtml(group.last_seen || "Never observed") + '">' + escapeHtml(formatGroupLastSeen(group.last_seen)) + '</td>' +
      '<td>' + escapeHtml(group.mcc) + '</td><td>' + escapeHtml(group.mnc) + '</td>' +
      '<td><input class="inline-number" type="number" min="0" max="9" step="1" value="' + escapeHtml(group.priority) +
      '" data-action="priority" ' + groupKey(group) + ' ' + disabled + 'title="TTT metadata 0-9; not used by the audio mixer" aria-label="Priority for GSSI ' + escapeHtml(group.gssi) + '"></td>' +
      '<td class="group-alias">' + escapeHtml(group.label || "—") + '</td>' +
      '<td><div class="row-actions"><button class="small-action" data-action="edit-group" data-gssi="' + escapeHtml(group.gssi) +
      '" data-mcc="' + escapeHtml(group.mcc) + '" data-mnc="' + escapeHtml(group.mnc) + '">Edit</button>' +
      '<button class="small-action" data-action="delete-group" data-gssi="' + escapeHtml(group.gssi) +
      '" data-mcc="' + escapeHtml(group.mcc) + '" data-mnc="' + escapeHtml(group.mnc) + '" ' +
      (state.admin ? "" : "disabled") + '>Delete</button></div></td></tr>';
      return row + (state.editingGroupInline && sameGroupIdentity(state.editingGroup, group)
        ? renderInlineGroupEditor(group) : "");
    }).join("");
    $("#groups-empty").classList.toggle("hidden", filtered.length > 0);
    $("#groups-empty").textContent = state.groups.length ? "Tiada group untuk filter ini." : "Belum ada group. Import TETRA_GSSI.txt atau tambah TG baharu.";
  }

  function openGroupEditor(group = null) {
    if (!state.admin) return showToast("Edit hanya dibenarkan melalui LAN.", true);
    if (group) {
      state.editingGroup = { ...group };
      state.editingGroupInline = true;
      $("#group-editor").classList.add("hidden");
      renderGroups();
      const inlineForm = $("#groups-body [data-inline-group-form]");
      inlineForm?.closest("tr")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      inlineForm?.elements.label.focus();
      return;
    }

    state.editingGroup = null;
    state.editingGroupInline = false;
    renderGroups();
    const form = $("#group-form");
    form.reset();
    form.elements.mcc.value = "502";
    form.elements.mnc.value = "321";
    form.elements.gssi.value = "";
    form.elements.label.value = "";
    form.elements.priority.value = "0";
    form.elements.lockout_skip.checked = false;
    form.elements.rec.checked = false;
    form.elements.gssi.readOnly = false;
    $("#group-editor-title").textContent = "Add group";
    $("#group-form-message").textContent = "";
    $("#group-editor").classList.remove("hidden");
    $("#group-editor").scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function cancelGroupEdit() {
    state.editingGroup = null;
    state.editingGroupInline = false;
    renderGroups();
  }

  async function saveGroup(event) {
    event.preventDefault();
    if (!state.admin) return;
    const form = event.target.closest("form");
    if (!form) return;
    const inline = form.matches("[data-inline-group-form]");
    const formMessage = form.querySelector("[data-group-form-message]") || $("#group-form-message");
    const payload = {
      gssi: form.elements.gssi.value.trim(), mcc: form.elements.mcc.value.trim(),
      mnc: form.elements.mnc.value.trim(), label: form.elements.label.value.trim(),
      priority: Number(form.elements.priority.value), lockout_skip: form.elements.lockout_skip.checked,
      rec: form.elements.rec.checked
    };
    try {
      await api("/api/groups", { method: "POST", body: JSON.stringify(payload) });
      const old = state.editingGroup;
      if (old && (old.gssi !== payload.gssi || old.mcc !== payload.mcc || old.mnc !== payload.mnc)) {
        await api("/api/groups", {
          method: "DELETE",
          body: JSON.stringify({ gssi: old.gssi, mcc: old.mcc, mnc: old.mnc })
        });
      }
      await api("/api/groups/" + encodeURIComponent(payload.gssi) + "/record", {
        method: "POST", body: JSON.stringify({ enabled: payload.rec })
      });
      state.editingGroup = null;
      state.editingGroupInline = false;
      showToast("Group saved.");
      await loadGroups();
      if (!inline) {
        $("#group-form-message").textContent = "Saved.";
        setTimeout(() => $("#group-editor").classList.add("hidden"), 350);
      }
    } catch (error) {
      formMessage.textContent = error.message;
      showToast(error.message, true);
    }
  }

  async function updateGroupField(group, changes, message) {
    if (!state.admin || !group) {
      renderGroups();
      return;
    }
    try {
      await api("/api/groups", {
        method: "POST",
        body: JSON.stringify({
          gssi: group.gssi,
          mcc: group.mcc,
          mnc: group.mnc,
          label: group.label || "",
          priority: group.priority,
          lockout_skip: Boolean(group.lockout_skip),
          ...changes
        })
      });
      showToast(message);
      await loadGroups();
    } catch (error) {
      showToast(error.message, true);
      renderGroups();
    }
  }

  async function removeGroup(button) {
    if (!state.admin) return;
    const payload = { gssi: button.dataset.gssi, mcc: button.dataset.mcc, mnc: button.dataset.mnc };
    if (!confirm("Padam GSSI " + payload.gssi + " dari database dashboard?")) return;
    try {
      await api("/api/groups", { method: "DELETE", body: JSON.stringify(payload) });
      showToast("Group deleted.");
      await loadGroups();
    } catch (error) { showToast(error.message, true); }
  }

  async function loadUsers() {
    state.users = await api("/api/users");
    renderUsers();
    $("#user-count").textContent = state.users.length;
  }

  function userLastSeenTimestamp(value) {
    const raw = String(value || "").trim();
    if (!raw) return Number.NEGATIVE_INFINITY;
    const match = raw.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})\s*(AM|PM)?$/i);
    if (match) {
      const day = Number(match[1]);
      const month = Number(match[2]) - 1;
      const year = Number(match[3]);
      let hour = Number(match[4]);
      const minute = Number(match[5]);
      const second = Number(match[6]);
      const meridiem = (match[7] || "").toUpperCase();
      if (meridiem === "PM" && hour < 12) hour += 12;
      if (meridiem === "AM" && hour === 12) hour = 0;
      const date = new Date(year, month, day, hour, minute, second);
      return Number.isNaN(date.getTime()) ? Number.NEGATIVE_INFINITY : date.getTime();
    }
    const parsed = Date.parse(raw);
    return Number.isNaN(parsed) ? Number.NEGATIVE_INFINITY : parsed;
  }

  function sameUserIdentity(left, right) {
    return Boolean(left && right &&
      left.issi === right.issi && left.gssi === right.gssi &&
      left.mcc === right.mcc && left.mnc === right.mnc);
  }

  function renderInlineUserEditor(user) {
    return '<tr class="inline-editor-row"><td colspan="7"><div class="inline-editor">' +
      '<div class="inline-editor-heading"><strong>Edit ISSI ' + escapeHtml(user.issi) +
      '</strong><button type="button" class="quiet-button" data-action="cancel-user-edit">Cancel</button></div>' +
      '<form class="form-grid user-inline-form" data-inline-user-form>' +
      '<label>ISSI<input name="issi" required inputmode="numeric" value="' + escapeHtml(user.issi) + '"></label>' +
      '<label>GSSI<input name="gssi" required inputmode="numeric" value="' + escapeHtml(user.gssi) + '"></label>' +
      '<label>MCC<input name="mcc" required inputmode="numeric" value="' + escapeHtml(user.mcc) + '"></label>' +
      '<label>MNC<input name="mnc" required inputmode="numeric" value="' + escapeHtml(user.mnc) + '"></label>' +
      '<label>Name / Label<input name="label" maxlength="30" value="' + escapeHtml(user.label || "") + '"></label>' +
      '<label>Last seen<input name="last_seen" placeholder="DD/MM/YYYY hh:mm:ss AM" value="' + escapeHtml(user.last_seen || "") + '"></label>' +
      '<div class="form-actions"><button type="submit" class="primary">Save changes</button>' +
      '<span class="muted small" data-user-form-message></span></div></form></div></td></tr>';
  }

  function renderUsers() {
    const query = $("#user-search").value.trim().toLowerCase();
    const filtered = state.users
      .filter(user =>
        (user.issi + " " + user.gssi + " " + user.label + " " + user.mcc + " " + user.mnc).toLowerCase().includes(query)
      )
      .sort((a, b) => {
        const byLastSeen = userLastSeenTimestamp(b.last_seen) - userLastSeenTimestamp(a.last_seen);
        if (byLastSeen) return byLastSeen;
        return Number(b.issi) - Number(a.issi);
      });
    $("#users-body").innerHTML = filtered.map(user => {
      const row = '<tr><td class="id-cell">' + escapeHtml(user.issi) + '</td><td>' + escapeHtml(user.last_seen || "—") +
        '</td><td class="id-cell">' + escapeHtml(user.gssi) + '</td><td>' + escapeHtml(user.mcc) +
        '</td><td>' + escapeHtml(user.mnc) + '</td><td>' +
        escapeHtml([user.label, countryForMcc(user.mcc)].filter(Boolean).join(" · ") || "—") +
        '</td><td><div class="row-actions"><button class="small-action" data-action="edit-user" data-issi="' + escapeHtml(user.issi) +
        '" data-gssi="' + escapeHtml(user.gssi) + '" data-mcc="' + escapeHtml(user.mcc) +
        '" data-mnc="' + escapeHtml(user.mnc) + '">Edit</button><button class="small-action" data-action="delete-user" data-issi="' +
        escapeHtml(user.issi) + '" data-gssi="' + escapeHtml(user.gssi) + '" data-mcc="' + escapeHtml(user.mcc) +
        '" data-mnc="' + escapeHtml(user.mnc) + '" ' + (state.admin ? "" : "disabled") + '>Delete</button></div></td></tr>';
      return row + (state.editingUserInline && sameUserIdentity(state.editingUser, user)
        ? renderInlineUserEditor(user) : "");
    }).join("");
    $("#users-empty").classList.toggle("hidden", filtered.length > 0);
    $("#users-empty").textContent = state.users.length ? "Tiada user untuk filter ini." : "Belum ada user. Import TETRA_SSI.txt atau tambah radio ID baharu.";
  }

  function openUserEditor(user = null) {
    if (!state.admin) return showToast("Edit hanya dibenarkan melalui LAN.", true);
    if (user) {
      state.editingUser = { ...user };
      state.editingUserInline = true;
      $("#user-editor").classList.add("hidden");
      renderUsers();
      const inlineForm = $("#users-body [data-inline-user-form]");
      inlineForm?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      inlineForm?.elements.issi.focus();
      return;
    }

    state.editingUser = null;
    state.editingUserInline = false;
    renderUsers();
    const form = $("#user-form");
    form.reset();
    form.elements.issi.value = "";
    form.elements.gssi.value = "";
    form.elements.mcc.value = "502";
    form.elements.mnc.value = "321";
    form.elements.label.value = "";
    form.elements.last_seen.value = "";
    form.elements.issi.readOnly = false;
    $("#user-editor-title").textContent = "Add user";
    $("#user-form-message").textContent = "";
    $("#user-editor").classList.remove("hidden");
    $("#user-editor").scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function cancelUserEdit() {
    state.editingUser = null;
    state.editingUserInline = false;
    renderUsers();
  }

  async function saveUser(event) {
    event.preventDefault();
    if (!state.admin) return;
    const form = event.target.closest("form");
    if (!form) return;
    const formMessage = form.querySelector("[data-user-form-message]") || $("#user-form-message");
    const payload = {
      issi: form.elements.issi.value.trim(), gssi: form.elements.gssi.value.trim(),
      mcc: form.elements.mcc.value.trim(), mnc: form.elements.mnc.value.trim(),
      label: form.elements.label.value.trim(), last_seen: form.elements.last_seen.value.trim()
    };
    try {
      await api("/api/users", { method: "POST", body: JSON.stringify(payload) });
      const old = state.editingUser;
      if (old && (old.issi !== payload.issi || old.gssi !== payload.gssi ||
          old.mcc !== payload.mcc || old.mnc !== payload.mnc)) {
        await api("/api/users", {
          method: "DELETE",
          body: JSON.stringify({ issi: old.issi, gssi: old.gssi, mcc: old.mcc, mnc: old.mnc })
        });
      }
      state.editingUser = null;
      state.editingUserInline = false;
      showToast("Radio ID saved.");
      await loadUsers();
      $("#user-form-message").textContent = "Saved.";
      setTimeout(() => $("#user-editor").classList.add("hidden"), 350);
    } catch (error) {
      formMessage.textContent = error.message;
      showToast(error.message, true);
    }
  }

  async function removeUser(button) {
    if (!state.admin) return;
    const payload = {
      issi: button.dataset.issi, gssi: button.dataset.gssi,
      mcc: button.dataset.mcc, mnc: button.dataset.mnc
    };
    if (!confirm("Padam ISSI " + payload.issi + " dari database dashboard?")) return;
    try {
      await api("/api/users", { method: "DELETE", body: JSON.stringify(payload) });
      showToast("Radio ID deleted.");
      await loadUsers();
    } catch (error) { showToast(error.message, true); }
  }

  function updateCallFilters() {
    const select = $("#call-group-filter");
    const current = select.value;
    select.innerHTML = '<option value="">All groups</option>' + state.groups.map(group =>
      '<option value="' + escapeHtml(group.gssi) + '">' + escapeHtml(group.label || group.gssi) +
      " (" + escapeHtml(group.gssi) + ")</option>"
    ).join("");
    select.value = current;
  }

  function teliveCollectorMessage(context = "signalling") {
    const info = state.overview?.collectors?.calls;
    if (!info) return context === "calls"
      ? "Status call collector belum tersedia."
      : "Frame mentah tidak disimpan.";
    if (!info.enabled) return "Call collector dinyahaktifkan.";
    if (!info.running) return "Call collector tidak berjalan.";
    if (!info.log_exists) return "telive.log belum ditemui: " + info.log_file;
    return context === "calls"
      ? "Call collector aktif; hanya rekod panggilan disimpan."
      : "Frame mentah tidak disimpan; data panggilan sahaja dikekalkan.";
  }

  async function loadCalls() {
    if (state.callsLoading) return;
    state.callsLoading = true;
    try {
      state.calls = await api("/api/calls?limit=500");
      renderCalls();
      const updateState = $("#calls-update-status");
      if (updateState) {
        updateState.textContent = "Updated " + new Date().toLocaleTimeString("en-GB");
      }
    } finally {
      state.callsLoading = false;
    }
  }

  function renderCalls() {
    const group = $("#call-group-filter").value;
    const type = $("#call-type-filter").value;
    const filtered = state.calls
      .filter(call =>
        (!group || call.gssi === group) && (!type || call.call_type === type)
      )
      .sort((a, b) => String(b.started_at || "").localeCompare(String(a.started_at || "")));
    const ssiText = (id, label) => {
      if (!id) return "—";
      return label && label !== id ? id + " (" + label + ")" : id;
    };
    const carrierText = value => {
      if (value === null || value === undefined || value === "") return "—";
      const numeric = Number(value);
      return Number.isFinite(numeric) && numeric > 1000000
        ? (numeric / 1000000).toFixed(6) + " MHz"
        : String(value);
    };
    let lastDateKey = "";
    $("#calls-body").innerHTML = filtered.map(call => {
      const stamp = frameTimeParts(call.started_at);
      const dateDivider = stamp.dateKey && stamp.dateKey !== lastDateKey
        ? '<tr class="date-divider"><td colspan="13">' + escapeHtml(stamp.dateLabel) + '</td></tr>'
        : "";
      if (stamp.dateKey) lastDateKey = stamp.dateKey;
      return dateDivider +
        '<tr><td><time class="frame-time" datetime="' + escapeHtml(call.started_at || "") +
        '" title="' + escapeHtml(stamp.tooltip) + '" aria-label="' + escapeHtml(stamp.tooltip) + '">' +
        escapeHtml(stamp.time) + '</time></td><td>' + escapeHtml(carrierText(call.main_carrier)) +
        '</td><td>' + escapeHtml(call.carrier ?? "—") + '</td><td>' + escapeHtml(call.timeslot ?? "—") +
        '</td><td class="id-cell">' + escapeHtml(call.source_call_id ?? "—") + '</td><td>' +
        (call.priority ? '<span class="badge">P' + escapeHtml(call.priority) + '</span>' : "—") +
        '</td><td>' + escapeHtml(call.call_type || "unknown") + '</td><td class="id-cell">' + escapeHtml(ssiText(call.raw_ssi_1, call.raw_ssi_1_label)) +
        '</td><td class="id-cell">' + escapeHtml(ssiText(call.raw_ssi_2, call.raw_ssi_2_label)) + '</td><td>' +
        escapeHtml(call.usage_id || "—") + '</td><td>' + escapeHtml(call.address_type || "—") +
        '</td><td>' + escapeHtml(call.receiver_id || "—") + '</td><td>' + escapeHtml(call.state || "—") + '</td></tr>';
    }).join("");
    const emptyNode = $("#calls-empty");
    if (!filtered.length) {
      emptyNode.textContent = state.calls.length
        ? "Tiada panggilan sepadan dengan filter yang dipilih."
        : teliveCollectorMessage("calls");
    }
    emptyNode.classList.toggle("hidden", filtered.length > 0);
  }

  function frameTimeParts(timestamp) {
    const raw = String(timestamp || "");
    const match = raw.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2}:\d{2})/);
    if (!match) {
      return { time: raw || "—", dateKey: "", dateLabel: "", tooltip: raw || "Unknown date" };
    }
    const [, year, month, day, time] = match;
    const monthNames = [
      "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE",
      "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"
    ];
    const shortMonths = [
      "Jan", "Feb", "Mar", "Apr", "May", "Jun",
      "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
    ];
    const monthIndex = Number(month) - 1;
    const dateLabel = day + " " + (monthNames[monthIndex] || month) + " " + year;
    const tooltip = day + " " + (shortMonths[monthIndex] || month) + " " + year +
      ", " + time + " MYT";
    return {
      time,
      dateKey: year + "-" + month + "-" + day,
      dateLabel,
      tooltip
    };
  }

  async function loadStatistics() {
    const [groups, users, recordings] = await Promise.all([
      api("/api/groups"), api("/api/users"), api("/api/recordings?limit=1000")
    ]);
    $("#stat-groups").textContent = groups.length;
    $("#stat-users").textContent = users.length;
    $("#stat-rec").textContent = groups.filter(group => group.rec).length;
    $("#stat-recordings").textContent = recordings.length;
    $("#group-count").textContent = groups.length;
    $("#user-count").textContent = users.length;
    $("#rec-count").textContent = groups.filter(group => group.rec).length;
  }

  function recordingFileLabel(fileName) {
    const raw = String(fileName || "");
    const current = raw.match(/^\d{14}-(\d+)-(\d+)-(\d+)_(\d+)\.mp3$/i);
    if (current) return {
      label: raw || "—", title: raw, radioId: current[1], gssi: current[2],
      mcc: current[3], mnc: current[4]
    };
    const legacy = raw.match(/^(\d+)_gssi-(\d+)_cid-(\d+)_usage-(\d+)\.mp3$/i);
    if (!legacy) return { label: raw || "—", title: raw, radioId: "" };
    return {
      label: "GSSI " + legacy[2] + " · CID " + legacy[3] + " · Usage " + legacy[4] + ".mp3",
      title: raw,
      radioId: ""
    };
  }

  function recordingIdentityCell(id, alias) {
    const text = String(id || "—");
    return '<td class="recording-identity"><span class="id-cell">' + escapeHtml(text) + '</span>' +
      (alias ? '<small class="recording-alias">' + escapeHtml(alias) + '</small>' : "") + '</td>';
  }

  function formatAudioTime(value) {
    if (value === null || value === undefined || value === "") return "—";
    const seconds = Number(value);
    if (!Number.isFinite(seconds) || seconds < 0) return "—";
    const whole = Math.floor(seconds);
    const hours = Math.floor(whole / 3600);
    const minutes = Math.floor((whole % 3600) / 60);
    const remainder = String(whole % 60).padStart(2, "0");
    return hours
      ? hours + ":" + String(minutes).padStart(2, "0") + ":" + remainder
      : minutes + ":" + remainder;
  }

  let recordingProgressFrame = 0;

  function updateRecordingPlayer(audio, playingOverride = null) {
    const row = audio.closest("tr");
    if (!row) return;
    const button = row.querySelector("[data-recording-play]");
    const seek = row.querySelector("[data-recording-seek]");
    const time = row.querySelector("[data-recording-time]");
    const playing = playingOverride === null ? (!audio.paused && !audio.ended) : playingOverride;
    const duration = Number.isFinite(audio.duration) && audio.duration > 0
      ? audio.duration
      : Number(audio.dataset.duration);
    if (button) {
      button.classList.toggle("is-playing", playing);
      button.setAttribute("aria-label", playing ? "Pause recording" : "Play recording");
      button.title = playing ? "Pause recording" : "Play recording";
      const icon = button.querySelector("span");
      if (icon) icon.textContent = playing ? "Ⅱ" : "▶";
    }
    if (time) time.textContent = formatAudioTime(audio.currentTime || 0) + " / " +
      formatAudioTime(Number.isFinite(duration) && duration > 0 ? duration : null);
    const durationCell = row.querySelector("[data-recording-duration]");
    if (durationCell && Number.isFinite(audio.duration) && audio.duration > 0) {
      durationCell.textContent = formatAudioTime(audio.duration);
    }
    if (seek) {
      const ready = Number.isFinite(audio.duration) && audio.duration > 0;
      seek.disabled = !ready;
      seek.value = ready ? String(Math.round((audio.currentTime / audio.duration) * 1000)) : "0";
    }
  }

  function syncRecordingProgress() {
    const body = $("#recordings-body");
    const active = $$(".recording-audio", body).find(audio => !audio.paused && !audio.ended);
    if (!active) {
      recordingProgressFrame = 0;
      return;
    }
    updateRecordingPlayer(active, true);
    recordingProgressFrame = window.requestAnimationFrame(syncRecordingProgress);
  }

  function prepareRecordingAudio(audio) {
    if (audio.getAttribute("src") && !audio.error) return true;
    const source = audio.dataset.recordingSource;
    if (!source) return false;
    audio.src = source;
    audio.load();
    return true;
  }

  function wireRecordingPlayers() {
    const body = $("#recordings-body");
    $$(".recording-audio", body).forEach(audio => {
      ["loadedmetadata", "durationchange", "timeupdate", "play", "pause", "ended", "seeking", "seeked"].forEach(name =>
        audio.addEventListener(name, () => updateRecordingPlayer(audio))
      );
      audio.addEventListener("play", () => {
        $$(".recording-audio", body).forEach(other => {
          if (other !== audio) other.pause();
        });
        updateRecordingPlayer(audio, true);
        if (!recordingProgressFrame) recordingProgressFrame = window.requestAnimationFrame(syncRecordingProgress);
      });
      audio.addEventListener("pause", () => updateRecordingPlayer(audio, false));
      audio.addEventListener("ended", () => updateRecordingPlayer(audio, false));
      updateRecordingPlayer(audio);
    });
  }

  function recordingIdentity(recording) {
    const file = recordingFileLabel(recording.file_name);
    return {
      file,
      gssi: String(recording.gssi || file.gssi || ""),
      issi: String(recording.from_issi || file.radioId || "")
    };
  }

  function visibleRecordings() {
    const query = $("#recordings-search").value.trim().toLowerCase();
    const filtered = state.recordings.filter(recording => {
      const identity = recordingIdentity(recording);
      return !query || (identity.gssi + " " + identity.issi).toLowerCase().includes(query);
    });
    const { key, direction } = state.recordingSort;
    const factor = direction === "desc" ? -1 : 1;
    filtered.sort((a, b) => {
      let comparison;
      if (key === "size_bytes") {
        comparison = Number(a.size_bytes || 0) - Number(b.size_bytes || 0);
      } else {
        comparison = Date.parse(String(a.started_at || "")) - Date.parse(String(b.started_at || ""));
        if (!Number.isFinite(comparison)) comparison = String(a.started_at || "").localeCompare(String(b.started_at || ""));
      }
      if (comparison) return comparison * factor;
      return Number(b.id) - Number(a.id);
    });
    return filtered;
  }

  function updateRecordingSelectionUi() {
    const visible = visibleRecordings();
    const selectable = visible.filter(recording =>
      String(recording.state || "complete").toLowerCase() === "complete" && !recording.starred
    );
    const selectedCount = state.selectedRecordingIds.size;
    const selectedVisible = selectable.filter(recording => state.selectedRecordingIds.has(Number(recording.id))).length;
    const selectAll = $("#recordings-select-all");
    selectAll.checked = selectable.length > 0 && selectable.every(recording => state.selectedRecordingIds.has(Number(recording.id)));
    selectAll.disabled = selectable.length === 0;
    selectAll.indeterminate = selectedVisible > 0 && !selectAll.checked;
    $("#recordings-selection-count").textContent = selectedCount + " selected";
    $("#recordings-download").disabled = selectedCount === 0;
    const joinDisabled = selectedCount === 0 || selectedCount > MAX_JOIN_RECORDINGS;
    $("#recordings-join").disabled = joinDisabled;
    $("#recordings-join").title = selectedCount > MAX_JOIN_RECORDINGS
      ? "Join is limited to " + MAX_JOIN_RECORDINGS + " recordings; " + selectedCount + " are selected."
      : "Join at most " + MAX_JOIN_RECORDINGS + " recordings";
    $("#recordings-delete").disabled = selectedCount === 0 || !state.admin;
    $("#recordings-delete-unstarred").disabled = !state.admin || !state.recordings.some(recording => !recording.starred);
  }

  function formatMegabytes(bytes) {
    const numeric = Number(bytes);
    if (!Number.isFinite(numeric) || numeric < 0) return "—";
    return (numeric / (1024 * 1024)).toFixed(2) + " MB";
  }

  function setAllRecordingSelections(checked) {
    state.selectedRecordingIds.clear();
    if (checked) {
      visibleRecordings().forEach(recording => {
        if (String(recording.state || "complete").toLowerCase() === "complete" && !recording.starred) {
          state.selectedRecordingIds.add(Number(recording.id));
        }
      });
    }
    $$("#recordings-body [data-recording-select]").forEach(input => {
      input.checked = checked && !input.disabled;
    });
    updateRecordingSelectionUi();
  }

  function selectRecordingsOlderThanDays() {
    const input = $("#recordings-age-days");
    const raw = input.value.trim();
    const days = Number(raw);
    if (!/^[0-9]+$/.test(raw) || days < 1 || days > 3650) {
      showToast("Umur mesti integer antara 1 hingga 3650 hari.", true);
      input.focus();
      return;
    }
    const cutoff = Date.now() - days * 86400000;
    state.selectedRecordingIds.clear();
    visibleRecordings().forEach(recording => {
      if (String(recording.state || "complete").toLowerCase() !== "complete" || recording.starred) return;
      const started = Date.parse(String(recording.started_at || ""));
      if (Number.isFinite(started) && started < cutoff) {
        state.selectedRecordingIds.add(Number(recording.id));
      }
    });
    $$("#recordings-body [data-recording-select]").forEach(box => {
      box.checked = !box.disabled && state.selectedRecordingIds.has(Number(box.value));
    });
    updateRecordingSelectionUi();
    showToast(state.selectedRecordingIds.size
      ? state.selectedRecordingIds.size + " rakaman lebih lama daripada " + days + " hari dipilih."
      : "Tiada rakaman lebih lama daripada " + days + " hari.");
  }

  async function downloadRecordingBatch(endpoint, filename, successMessage) {
    const ids = [...state.selectedRecordingIds];
    if (!ids.length) return;
    if (endpoint.endsWith("/join") && ids.length > MAX_JOIN_RECORDINGS) {
      showToast("Join dihadkan kepada " + MAX_JOIN_RECORDINGS + " rakaman sahaja.", true);
      return;
    }
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids })
      });
      if (response.status === 401) {
        showLogin();
        throw new Error("Sesi telah tamat. Sila log masuk semula.");
      }
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || "Permintaan gagal (" + response.status + ").");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast(successMessage);
    } catch (error) {
      showToast(error.message, true);
    }
  }

  async function deleteSelectedRecordings() {
    const ids = [...state.selectedRecordingIds];
    if (!ids.length || !state.admin) return;
    if (!confirm("Padam " + ids.length + " rakaman terpilih? Fail audio ini tidak boleh dipulihkan.")) return;
    try {
      const result = await api("/api/recordings", {
        method: "DELETE",
        body: JSON.stringify({ ids })
      });
      state.selectedRecordingIds.clear();
      showToast(result.deleted + " rakaman dipadam.");
      await loadRecordings();
    } catch (error) {
      showToast(error.message, true);
    }
  }

  async function toggleRecordingStar(recording) {
    if (!state.admin) return;
    const starred = !Boolean(recording.starred);
    try {
      await api("/api/recordings/" + encodeURIComponent(recording.id) + "/metadata", {
        method: "PUT", body: JSON.stringify({ starred })
      });
      if (starred) state.selectedRecordingIds.delete(Number(recording.id));
      showToast(starred ? "Rakaman ditanda bintang." : "Bintang rakaman dibuang.");
      await loadRecordings();
    } catch (error) {
      showToast(error.message, true);
    }
  }

  function openRecordingCommentEditor(recording) {
    if (!state.admin) return;
    state.editingRecordingId = Number(recording.id);
    state.editingRecordingComment = String(recording.comment || "");
    renderRecordings();
    const textarea = $("#recordings-body [data-recording-comment-input]");
    textarea?.closest("tr")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    textarea?.focus();
  }

  function cancelRecordingCommentEditor() {
    state.editingRecordingId = null;
    state.editingRecordingComment = "";
    renderRecordings();
  }

  async function saveRecordingComment(event) {
    event.preventDefault();
    if (!state.admin) return;
    const form = event.target.closest("[data-recording-comment-form]");
    if (!form) return;
    const textarea = form.querySelector("[data-recording-comment-input]");
    const comment = textarea.value.trim();
    if (comment.length > 500) {
      showToast("Komen dihadkan kepada 500 aksara.", true);
      return;
    }
    try {
      await api("/api/recordings/" + encodeURIComponent(state.editingRecordingId) + "/metadata", {
        method: "PUT", body: JSON.stringify({ comment })
      });
      state.editingRecordingId = null;
      state.editingRecordingComment = "";
      showToast(comment ? "Komen rakaman disimpan." : "Komen rakaman dikosongkan.");
      await loadRecordings();
    } catch (error) {
      showToast(error.message, true);
    }
  }

  async function deleteUnstarredRecordings() {
    if (!state.admin) return;
    const unstarred = state.recordings.filter(recording => !recording.starred);
    if (!unstarred.length) return showToast("Tiada rakaman tanpa bintang untuk dipadam.");
    const totalBytes = unstarred.reduce((sum, recording) => sum + Number(recording.size_bytes || 0), 0);
    if (!confirm("Padam " + unstarred.length + " rakaman tanpa bintang (" +
        formatMegabytes(totalBytes) + ")? Rakaman berbintang akan dikekalkan.")) return;
    try {
      const result = await api("/api/recordings/unstarred", { method: "DELETE" });
      state.selectedRecordingIds.clear();
      state.editingRecordingId = null;
      showToast(result.deleted + " rakaman dipadam · " +
        formatMegabytes(result.bytes_deleted) + " dibebaskan.");
      await loadRecordings();
    } catch (error) {
      showToast(error.message, true);
    }
  }

  async function loadRecordings() {
    const [recordings, stats] = await Promise.all([
      api("/api/recordings?limit=5000"),
      api("/api/recordings/stats")
    ]);
    state.recordings = recordings;
    state.recordingStats = stats;
    $("#recordings-total-size").textContent = "Total " +
      formatMegabytes(stats.total_bytes) + " · " + stats.count + " files · " +
      (stats.starred_count ?? state.recordings.filter(recording => recording.starred).length) + " starred";
    const availableIds = new Set(state.recordings.filter(recording =>
      String(recording.state || "complete").toLowerCase() === "complete" && !recording.starred
    ).map(recording => Number(recording.id)));
    state.selectedRecordingIds = new Set(
      [...state.selectedRecordingIds].filter(id => availableIds.has(Number(id)))
    );
    renderRecordings();
  }

  function renderRecordingCommentEditor(recording) {
    return '<tr class="inline-editor-row recording-comment-row"><td colspan="10">' +
      '<form class="recording-comment-form" data-recording-comment-form>' +
      '<div class="recording-comment-heading"><strong>Comment for ' +
      escapeHtml(recording.file_name || "recording " + recording.id) +
      '</strong><button type="button" class="quiet-button" data-action="cancel-recording-comment">Cancel</button></div>' +
      '<textarea data-recording-comment-input maxlength="500" rows="3" placeholder="What is this conversation about?">' +
      escapeHtml(state.editingRecordingComment || "") + '</textarea>' +
      '<div class="recording-comment-footer"><span class="muted small" data-recording-comment-count>' +
      String((state.editingRecordingComment || "").length) +
      ' / 500</span><button type="submit" class="primary">Save comment</button></div></form></td></tr>';
  }

  function renderRecordings() {
    const filtered = visibleRecordings();
    $$("#tab-recordings .recording-sort-button").forEach(button => {
      const active = button.dataset.recordingSort === state.recordingSort.key;
      button.querySelector(".sort-indicator").textContent = active
        ? (state.recordingSort.direction === "asc" ? "▲" : "▼") : "";
    });
    const sortedByTime = state.recordingSort.key === "started_at";
    let lastDateKey = "";
    $("#recordings-body").innerHTML = filtered.map(recording => {
      const stamp = frameTimeParts(recording.started_at);
      const dateDivider = sortedByTime && stamp.dateKey && stamp.dateKey !== lastDateKey
        ? '<tr class="date-divider"><td colspan="10">' + escapeHtml(stamp.dateLabel) + '</td></tr>'
        : "";
      if (sortedByTime && stamp.dateKey) lastDateKey = stamp.dateKey;
      const identity = recordingIdentity(recording);
      const file = identity.file;
      const gssi = identity.gssi;
      const issi = identity.issi;
      const user = state.users.find(item =>
        String(item.issi) === issi &&
        (!item.gssi || String(item.gssi) === gssi) &&
        (!file.mcc || String(item.mcc) === file.mcc) &&
        (!file.mnc || String(item.mnc) === file.mnc)
      );
      const group = state.groups.find(item =>
        String(item.gssi) === gssi &&
        (!file.mcc || String(item.mcc) === file.mcc) &&
        (!file.mnc || String(item.mnc) === file.mnc)
      );
      const starred = Boolean(recording.starred);
      const selectable = String(recording.state || "complete").toLowerCase() === "complete" && !starred;
      const checked = state.selectedRecordingIds.has(Number(recording.id)) ? " checked" : "";
      const comment = String(recording.comment || "").trim();
      const commentPreview = comment.replace(/\s+/g, " ");
      const adminDisabled = state.admin ? "" : " disabled";
      const row = dateDivider +
        '<tr class="' + (starred ? "recording-starred" : "") + '"><td class="recording-select-cell"><input type="checkbox" data-recording-select value="' +
        escapeHtml(recording.id) + '"' + checked + (selectable ? "" : " disabled") +
        (starred ? ' title="Remove the star before selecting this recording"' : "") +
        ' aria-label="Select recording ' + escapeHtml(file.title) + '"></td>' +
        '<td class="recording-star-cell"><button type="button" class="recording-star-button ' + (starred ? "active" : "") +
        '" data-action="toggle-recording-star" data-recording-id="' + escapeHtml(recording.id) + '" ' + (state.admin ? "" : "disabled ") +
        'aria-pressed="' + (starred ? "true" : "false") + '" title="' + (starred ? "Remove star" : "Star recording") +
        '">' + (starred ? "★" : "☆") + '</button></td><td><time class="frame-time" datetime="' +
        escapeHtml(recording.started_at || "") + '" title="' + escapeHtml(stamp.tooltip) +
        '" aria-label="' + escapeHtml(stamp.tooltip) + '">' + escapeHtml(stamp.time) + '</time></td>' +
        recordingIdentityCell(issi, user?.label) +
        recordingIdentityCell(gssi, group?.label) +
        '<td data-recording-duration>' + escapeHtml(formatAudioTime(recording.duration_seconds)) +
        '</td><td class="recording-size">' + escapeHtml(formatMegabytes(recording.size_bytes)) +
        '</td><td><span class="recording-file-name" title="' + escapeHtml(file.title) + '">' +
        escapeHtml(file.label) + '</span></td><td class="recording-comment-cell">' +
        '<button type="button" class="recording-comment-button ' + (comment ? "has-comment" : "") +
        '" data-action="edit-recording-comment" data-recording-id="' + escapeHtml(recording.id) + '"' + adminDisabled + ' title="' +
        escapeHtml(comment || "Click to add a comment") + '">' +
        escapeHtml(commentPreview || "Add comment") + '</button></td><td>' +
        '<div class="recording-player"><button type="button" class="recording-play-button" data-recording-play ' +
        'aria-label="Play recording" title="Play recording"><span aria-hidden="true">▶</span></button>' +
        '<div class="recording-player-track"><input class="recording-seek" data-recording-seek type="range" ' +
        'min="0" max="1000" step="1" value="0" disabled aria-label="Seek in recording">' +
        '<small class="recording-player-time" data-recording-time>0:00 / ' +
        escapeHtml(formatAudioTime(recording.duration_seconds)) + '</small></div>' +
        '<audio class="recording-audio" preload="none" playsinline data-duration="' +
        escapeHtml(recording.duration_seconds ?? "") + '" data-recording-src="/api/recordings/' +
        encodeURIComponent(recording.id) + '/audio"></audio></div></td></tr>';
      return row + (state.editingRecordingId === Number(recording.id)
        ? renderRecordingCommentEditor(recording) : "");
    }).join("");
    wireRecordingPlayers();
    updateRecordingSelectionUi();
    $("#recordings-empty").classList.toggle("hidden", filtered.length > 0);
    $("#recordings-empty").textContent = state.recordings.length
      ? "Tiada rakaman sepadan dengan carian ISSI / GSSI."
      : "Belum ada rakaman MP3. Pilihan REC boleh ditukar melalui Edit pada tab Groups.";
  }

  async function loadTab(tab) {
    switch (tab) {
      case "overview": await loadOverview(); break;
      case "waterfall": await loadWaterfallStatus(); break;
      case "groups": await loadGroups(); break;
      case "users": await loadUsers(); break;
      case "calls": await loadGroups(); await loadCalls(); break;
      case "statistics": await loadStatistics(); break;
      case "recordings": await loadRecordings(); break;
    }
  }

  function clearTttImportPreview(message = "Fail berubah. Sila sahkan semula sebelum import.") {
    state.tttImportPayload = null;
    $("#run-import").disabled = true;
    $("#import-message").textContent = message;
  }

  async function readSelectedTttFiles() {
    const readFile = async selector => {
      const file = $(selector).files[0];
      return file ? await file.text() : null;
    };
    const payload = {
      gssi_text: await readFile("#import-gssi"),
      ssi_text: await readFile("#import-ssi"),
      rec_gssi_text: await readFile("#import-rec"),
      mcc_text: await readFile("#import-mcc"),
      status_codes_text: await readFile("#import-status"),
      unknown_protocols_text: await readFile("#import-sds")
    };
    if (Object.values(payload).every(value => value === null)) {
      throw new Error("Pilih sekurang-kurangnya satu fail TTT.");
    }
    return payload;
  }

  async function previewSelectedFiles() {
    if (!state.admin) return;
    $("#run-import").disabled = true;
    state.tttImportPayload = null;
    try {
      const payload = await readSelectedTttFiles();
      const result = await api("/api/ttt/validate", {
        method: "POST", body: JSON.stringify(payload)
      });
      state.tttImportPayload = payload;
      $("#run-import").disabled = false;
      const summary = [
        result.groups + " GSSI",
        result.users + " SSI",
        result.recording_groups + " REC GSSI",
        result.mcc + " MCC",
        result.status_codes + " status codes",
        result.unknown_protocols + " SDS protocols"
      ];
      $("#import-message").textContent = "Validation OK · " + summary.join(" · ");
      showToast("TTT files validated. Semak jumlah sebelum import.");
    } catch (error) {
      $("#import-message").textContent = error.message;
      showToast(error.message, true);
    }
  }

  async function importSelectedFiles() {
    if (!state.admin || !state.tttImportPayload) return;
    $("#run-import").disabled = true;
    try {
      const result = await api("/api/ttt/import", {
        method: "POST", body: JSON.stringify(state.tttImportPayload)
      });
      state.tttImportPayload = null;
      $("#import-message").textContent = "Imported: " + result.groups + " GSSI, " +
        result.users + " SSI, " + result.recording_groups + " REC, " +
        result.mcc + " MCC, " + result.status_codes + " status codes, " +
        result.unknown_protocols + " SDS protocols.";
      showToast("TTT import completed.");
      await loadGroups();
      await loadUsers();
      state.mccNames = await api("/api/mcc");
    } catch (error) {
      $("#import-message").textContent = error.message;
      showToast(error.message, true);
    } finally {
      $("#run-import").disabled = true;
    }
  }

  function downloadText(filename, content) {
    const url = URL.createObjectURL(new Blob([content], { type: "text/plain;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function exportTtt() {
    if (!state.admin) return;
    try {
      const filename = $("#export-ttt-file").value;
      const result = await api("/api/ttt/export");
      if (!(filename in result)) throw new Error("Fail TTT yang dipilih tidak tersedia.");
      downloadText(filename, result[filename]);
      showToast(filename + " prepared for download.");
    } catch (error) { showToast(error.message, true); }
  }

  async function exportTttAll() {
    if (!state.admin) return;
    try {
      const response = await fetch("/api/ttt/export.zip", {
        credentials: "same-origin",
        headers: { "Accept": "application/zip" }
      });
      if (response.status === 401) {
        showLogin();
        throw new Error("Sesi telah tamat. Sila log masuk semula.");
      }
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || "TTT export failed (" + response.status + ").");
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "tetra-pi-ttt-export.zip";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast("Full TTT export ZIP prepared.");
    } catch (error) { showToast(error.message, true); }
  }

  function wireEvents() {
    $("#login-form").addEventListener("submit", async event => {
      event.preventDefault();
      $("#login-error").textContent = "";
      try {
        await api("/api/login", { method: "POST", body: JSON.stringify({ password: $("#login-password").value }) });
        $("#login-password").value = "";
        const session = await api("/api/session");
        showApp(session);
        await loadOverview();
        startLivePolling("overview");
      } catch (error) { $("#login-error").textContent = error.message; }
    });

    $("#logout-button").addEventListener("click", async () => {
      try { await api("/api/logout", { method: "POST" }); } catch (_) {}
      showLogin();
    });

    $("#tabbar").addEventListener("click", event => {
      const button = event.target.closest("[data-tab]");
      if (button) openTab(button.dataset.tab);
    });

    $("#refresh-overview").addEventListener("click", () => loadOverview().catch(error => showToast(error.message, true)));
    $("#waterfall-toggle").addEventListener("click", () => setWaterfallEnabled(!state.waterfallEnabled));
    $("#waterfall-apply-frequency").addEventListener("click", applyWaterfallFrequency);
    $("#waterfall-frequency").addEventListener("keydown", event => {
      if (event.key === "Enter") applyWaterfallFrequency();
    });
    $("#waterfall-apply-gain").addEventListener("click", applyWaterfallGain);
    $("#waterfall-gain").addEventListener("input", event => {
      const gain = Number(event.currentTarget.value);
      $("#waterfall-gain-label").textContent = gain === 0 ? "Auto" : gain.toFixed(1) + " dB";
    });
    $("#waterfall-apply-ppm").addEventListener("click", applyWaterfallPpm);
    $("#waterfall-ppm").addEventListener("keydown", event => {
      if (event.key === "Enter") applyWaterfallPpm();
    });
    $("#add-group-button").addEventListener("click", () => openGroupEditor());
    $("#close-group-editor").addEventListener("click", () => $("#group-editor").classList.add("hidden"));
    $("#group-form").addEventListener("submit", saveGroup);
    $("#group-search").addEventListener("input", renderGroups);
    $("#groups-table thead").addEventListener("click", event => {
      const button = event.target.closest("[data-sort]");
      if (!button) return;
      const key = button.dataset.sort;
      if (state.groupSort.key === key) {
        state.groupSort.direction = state.groupSort.direction === "asc" ? "desc" : "asc";
      } else {
        state.groupSort = { key, direction: key === "last_seen" ? "desc" : "asc" };
      }
      renderGroups();
    });
    $("#groups-body").addEventListener("click", event => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      if (button.dataset.action === "cancel-group-edit") {
        cancelGroupEdit();
        return;
      }
      const group = state.groups.find(item => item.gssi === button.dataset.gssi && item.mcc === button.dataset.mcc && item.mnc === button.dataset.mnc);
      if (button.dataset.action === "edit-group") openGroupEditor(group);
      if (button.dataset.action === "delete-group") removeGroup(button);
    });
    $("#groups-body").addEventListener("submit", event => {
      if (event.target.matches("[data-inline-group-form]")) saveGroup(event);
    });
    $("#groups-body").addEventListener("change", event => {
      const control = event.target.closest("[data-action]");
      if (!control) return;
      const group = groupFromElement(control);
      if (control.dataset.action === "priority") {
        const raw = control.value.trim();
        const value = Number(raw);
        if (!/^[0-9]+$/.test(raw) || value < 0 || value > 9) {
          showToast("Priority mesti integer 0 hingga 9.", true);
          renderGroups();
          return;
        }
        updateGroupField(group, { priority: value }, "Priority updated for " + control.dataset.gssi + ".");
      }
    });

    $("#add-user-button").addEventListener("click", () => openUserEditor());
    $("#close-user-editor").addEventListener("click", () => $("#user-editor").classList.add("hidden"));
    $("#user-form").addEventListener("submit", saveUser);
    $("#user-search").addEventListener("input", renderUsers);
    $("#users-body").addEventListener("submit", event => {
      if (event.target.matches("[data-inline-user-form]")) saveUser(event);
    });
    $("#users-body").addEventListener("click", event => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      if (button.dataset.action === "cancel-user-edit") {
        cancelUserEdit();
        return;
      }
      const user = state.users.find(item => item.issi === button.dataset.issi && item.gssi === button.dataset.gssi && item.mcc === button.dataset.mcc && item.mnc === button.dataset.mnc);
      if (button.dataset.action === "edit-user") openUserEditor(user);
      if (button.dataset.action === "delete-user") removeUser(button);
    });

    $("#timeslot-grid").addEventListener("click", event => {
      const button = event.target.closest("[data-slot-action]");
      if (!button) return;
      if (button.dataset.slotAction === "cancel") {
        cancelTimeslotAliasEdit();
        return;
      }
      const slot = state.slots.find(item => Number(item.timeslot) === Number(button.dataset.timeslot));
      if (slot) openTimeslotAliasEditor(slot, button.dataset.kind);
    });
    $("#timeslot-grid").addEventListener("submit", event => {
      if (event.target.matches("[data-slot-alias-form]")) saveTimeslotAlias(event);
    });

    $("#call-group-filter").addEventListener("change", renderCalls);
    $("#call-type-filter").addEventListener("change", renderCalls);
    $("#refresh-calls").addEventListener("click", () => loadCalls().catch(error => showToast(error.message, true)));
    $("#refresh-stats").addEventListener("click", () => loadStatistics().catch(error => showToast(error.message, true)));
    $("#recordings-search").addEventListener("input", renderRecordings);
    $("#tab-recordings thead").addEventListener("click", event => {
      const button = event.target.closest("[data-recording-sort]");
      if (!button) return;
      const key = button.dataset.recordingSort;
      if (state.recordingSort.key === key) {
        state.recordingSort.direction = state.recordingSort.direction === "asc" ? "desc" : "asc";
      } else {
        state.recordingSort = { key, direction: key === "started_at" ? "desc" : "asc" };
      }
      renderRecordings();
    });
    $("#recordings-body").addEventListener("click", event => {
      const actionButton = event.target.closest("[data-action]");
      if (actionButton) {
        const id = Number(actionButton.dataset.recordingId);
        const recording = state.recordings.find(item => Number(item.id) === id);
        if (actionButton.dataset.action === "toggle-recording-star" && recording) {
          toggleRecordingStar(recording);
        } else if (actionButton.dataset.action === "edit-recording-comment" && recording) {
          openRecordingCommentEditor(recording);
        } else if (actionButton.dataset.action === "cancel-recording-comment") {
          cancelRecordingCommentEditor();
        }
        return;
      }
      const button = event.target.closest("[data-recording-play]");
      if (!button) return;
      const audio = button.closest("tr")?.querySelector(".recording-audio");
      if (!audio) return;
      if (audio.paused) {
        if (!prepareRecordingAudio(audio)) {
          showToast("Sumber audio rakaman tidak tersedia.", true);
          return;
        }
        $$(".recording-audio", $("#recordings-body")).forEach(other => {
          if (other !== audio) other.pause();
        });
        if (audio.ended) audio.currentTime = 0;
        const playback = audio.play();
        updateRecordingPlayer(audio, true);
        if (playback && typeof playback.then === "function") {
          playback.then(() => {
            updateRecordingPlayer(audio, true);
            if (!recordingProgressFrame) recordingProgressFrame = window.requestAnimationFrame(syncRecordingProgress);
          }).catch(error => {
            updateRecordingPlayer(audio, false);
            showToast(error.message || "Audio tidak dapat dimainkan.", true);
          });
        }
      } else {
        audio.pause();
      }
    });
    $("#recordings-body").addEventListener("submit", event => {
      if (event.target.matches("[data-recording-comment-form]")) saveRecordingComment(event);
    });
    $("#recordings-body").addEventListener("input", event => {
      const comment = event.target.closest("[data-recording-comment-input]");
      if (comment) {
        state.editingRecordingComment = comment.value;
        const counter = comment.closest("form")?.querySelector("[data-recording-comment-count]");
        if (counter) counter.textContent = comment.value.length + " / 500";
        return;
      }
      const seek = event.target.closest("[data-recording-seek]");
      if (!seek) return;
      const audio = seek.closest("tr")?.querySelector(".recording-audio");
      if (!audio || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
      audio.currentTime = (Number(seek.value) / 1000) * audio.duration;
      updateRecordingPlayer(audio);
    });
    $("#recordings-select-all").addEventListener("change", event => setAllRecordingSelections(event.currentTarget.checked));
    $("#recordings-body").addEventListener("change", event => {
      const checkbox = event.target.closest("[data-recording-select]");
      if (!checkbox) return;
      const id = Number(checkbox.value);
      if (checkbox.checked) state.selectedRecordingIds.add(id);
      else state.selectedRecordingIds.delete(id);
      updateRecordingSelectionUi();
    });
    $("#recordings-download").addEventListener("click", () =>
      downloadRecordingBatch("/api/recordings/download", "tetra-pi-recordings.zip", "Rakaman terpilih dimuat turun."));
    $("#recordings-join").addEventListener("click", () =>
      downloadRecordingBatch("/api/recordings/join", "tetra-pi-joined.mp3", "Audio gabungan dimuat turun (rakaman lama dahulu)."));
    $("#recordings-delete").addEventListener("click", deleteSelectedRecordings);
    $("#recordings-delete-unstarred").addEventListener("click", deleteUnstarredRecordings);
    $("#recordings-select-older").addEventListener("click", selectRecordingsOlderThanDays);
    $("#refresh-recordings").addEventListener("click", () => loadRecordings().catch(error => showToast(error.message, true)));

    $("#import-ttt-button").addEventListener("click", () => {
      $("#ttt-import-panel").classList.remove("hidden");
      $("#ttt-import-panel").scrollIntoView({ behavior: "smooth", block: "center" });
    });
    $("#close-import-panel").addEventListener("click", () => $("#ttt-import-panel").classList.add("hidden"));
    $("#preview-import").addEventListener("click", previewSelectedFiles);
    $("#run-import").addEventListener("click", importSelectedFiles);
    [
      "#import-gssi", "#import-ssi", "#import-rec",
      "#import-mcc", "#import-status", "#import-sds"
    ].forEach(selector => {
      $(selector).addEventListener("change", () => clearTttImportPreview());
    });
    $("#export-ttt-button").addEventListener("click", exportTtt);
    $("#export-ttt-all-button").addEventListener("click", exportTttAll);
  }

  async function start() {
    wireEvents();
    currentClock();
    setInterval(currentClock, 1000);
    try {
      const session = await api("/api/session");
      if (session.authenticated) {
        showApp(session);
        await loadOverview();
        startLivePolling("overview");
      } else showLogin();
    } catch (error) {
      showLogin();
      $("#login-error").textContent = error.message;
      setConnection(false, "Backend unavailable");
    }
  }

  document.addEventListener("DOMContentLoaded", start);
})();
