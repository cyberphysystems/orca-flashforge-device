(() => {
  const el = (id) => document.getElementById(id);
  let lastPreviewFile = "";
  let commandBusy = false;
  let pausePollUntil = 0;
  let cameraStreamUrl = "";
  let cameraLive = false;
  let tickInFlight = false;

  const setBadge = (ok, text) => {
    const badge = el("conn-badge");
    badge.textContent = text;
    badge.className = `badge ${ok ? "badge-ok" : "badge-bad"}`;
  };

  const setControlsEnabled = (enabled) => {
    for (const id of ["btn-pause", "btn-resume", "btn-stop"]) {
      el(id).disabled = !enabled;
    }
  };

  const fmtTemp = (v) => (v == null || Number.isNaN(v) ? "—" : `${Number(v).toFixed(0)}°C`);

  const setCameraOffline = (noteText) => {
    const wrap = el("camera-wrap");
    const img = el("camera");
    const ph = el("camera-placeholder");
    const note = el("camera-note");
    cameraLive = false;
    img.onload = null;
    img.onerror = null;
    img.classList.add("hidden");
    img.removeAttribute("src");
    ph.classList.remove("hidden");
    wrap.classList.remove("hidden");
    note.textContent = noteText || "Camera off";
  };

  const tryCameraStream = () => {
    const note = el("camera-note");
    const img = el("camera");
    const ph = el("camera-placeholder");
    const wrap = el("camera-wrap");
    if (!cameraStreamUrl) {
      setCameraOffline("Camera off");
      return;
    }
    note.textContent = "Connecting…";
    wrap.classList.remove("hidden");
    // Bust cache only on explicit retry so a failed load can be tried again.
    const url = `${cameraStreamUrl}${cameraStreamUrl.includes("?") ? "&" : "?"}t=${Date.now()}`;
    img.onload = () => {
      cameraLive = true;
      ph.classList.add("hidden");
      img.classList.remove("hidden");
      note.textContent = cameraStreamUrl;
    };
    img.onerror = () => {
      setCameraOffline("Camera off");
    };
    img.src = url;
  };

  const refreshPreview = async (fileName) => {
    const wrap = el("preview-wrap");
    const img = el("preview");
    const note = el("preview-note");
    if (!fileName) {
      note.textContent = "No active job";
      wrap.classList.add("hidden");
      img.removeAttribute("src");
      lastPreviewFile = "";
      return;
    }
    if (fileName === lastPreviewFile && img.getAttribute("src")) {
      note.textContent = fileName;
      return;
    }
    try {
      const res = await fetch(`/api/thumbnail?file=${encodeURIComponent(fileName)}`, { cache: "no-store" });
      if (!res.ok) {
        note.textContent = `${fileName} · no preview`;
        wrap.classList.add("hidden");
        img.removeAttribute("src");
        lastPreviewFile = "";
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      if (img.dataset.objectUrl) URL.revokeObjectURL(img.dataset.objectUrl);
      img.dataset.objectUrl = url;
      img.src = url;
      note.textContent = fileName;
      wrap.classList.remove("hidden");
      lastPreviewFile = fileName;
    } catch (err) {
      note.textContent = String(err);
    }
  };

  const readJson = async (res) => {
    const text = await res.text();
    try {
      return JSON.parse(text);
    } catch (err) {
      throw new Error(`Expected JSON from ${res.url}, got HTTP ${res.status}: ${text.slice(0, 80)}`);
    }
  };

  const sendCommand = async (cmd) => {
    if (commandBusy) return;
    const note = el("cmd-note");
    note.textContent = `${cmd}…`;
    commandBusy = true;
    setControlsEnabled(false);
    try {
      let res = await fetch("/api/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cmd }),
      });
      // Older bridges may lack POST; fall back to GET.
      if (res.status === 501 || res.status === 405) {
        res = await fetch(`/api/command?cmd=${encodeURIComponent(cmd)}`, { cache: "no-store" });
      }
      const data = await readJson(res);
      note.textContent = data.ok ? `${cmd} ok` : (data.error || `${cmd} failed`);
    } catch (err) {
      note.textContent = String(err);
    } finally {
      // Give the console a moment before the next status poll.
      pausePollUntil = Date.now() + 4000;
      commandBusy = false;
      setControlsEnabled(true);
    }
  };

  const render = (snap) => {
    const info = snap.info || {};
    const status = snap.status || {};
    const temp = snap.temp || {};
    const progress = snap.progress || {};

    el("printer-name").textContent = info.Name || info.Type || snap.host || "Flashforge";
    el("printer-meta").textContent = [
      info.Type,
      info.Firmware ? `FW ${info.Firmware}` : null,
      info.SN ? `SN ${info.SN}` : null,
    ].filter(Boolean).join(" · ");

    el("machine-status").textContent = status.MachineStatus || status.Status || "—";
    el("move-mode").textContent = status.MoveMode ? `Move mode: ${status.MoveMode}` : "—";

    // M27 only reports percent (or byte counts); do not invent remaining time.
    const pct = Number(progress.PercentageCompleted || 0);
    el("progress-value").textContent = `${pct}%`;
    el("progress-bar").style.width = `${Math.max(0, Math.min(100, pct))}%`;
    const file = status.CurrentFile ? `File: ${status.CurrentFile}` : null;
    const bytes = progress.BytesTotal
      ? `${progress.BytesPrinted} / ${progress.BytesTotal}`
      : null;
    el("progress-bytes").textContent = [file, bytes].filter(Boolean).join(" · ") || "Idle or unknown";

    el("nozzle-temp").textContent = fmtTemp(temp.Temperature);
    el("nozzle-target").textContent = `target ${fmtTemp(temp.TargetTemperature)}`;
    el("bed-temp").textContent = fmtTemp(temp.BedTemperature);
    el("bed-target").textContent = `target ${fmtTemp(temp.BedTargetTemperature)}`;

    el("host-line").textContent = `${snap.host}:${snap.port}`;
    el("updated").textContent = `Updated ${new Date().toLocaleTimeString()}`;

    if (snap.ok) {
      setBadge(true, status.MachineStatus || "Online");
    } else {
      setBadge(false, "Offline");
    }

    refreshPreview((status.CurrentFile || "").trim());

    // Remember the browser URL; only (re)connect when the user clicks Retry.
    cameraStreamUrl = snap.host ? `http://${snap.host}:8080/?action=stream` : "";
    el("btn-camera-retry").disabled = !cameraStreamUrl;
  };

  const tick = async () => {
    if (commandBusy || tickInFlight || Date.now() < pausePollUntil) return;
    tickInFlight = true;
    try {
      const res = await fetch("/api/snapshot", { cache: "no-store" });
      const snap = await res.json();
      if (!res.ok && snap.error) {
        setBadge(false, "Error");
        el("printer-name").textContent = "Printer unreachable";
        el("printer-meta").textContent = snap.error;
        return;
      }
      render(snap);
    } catch (err) {
      setBadge(false, "Bridge error");
      el("printer-meta").textContent = String(err);
    } finally {
      tickInFlight = false;
    }
  };

  el("btn-pause").addEventListener("click", () => sendCommand("pause"));
  el("btn-resume").addEventListener("click", () => sendCommand("resume"));
  el("btn-stop").addEventListener("click", () => {
    if (window.confirm("Stop the current print?")) sendCommand("stop");
  });
  el("btn-camera-retry").addEventListener("click", () => tryCameraStream());

  setCameraOffline("Camera off");
  tick();
  // Slower polls: each snapshot opens a console session on Adventurer firmware.
  setInterval(tick, 8000);
})();
