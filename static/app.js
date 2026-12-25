const els = {
  url: document.getElementById("url"),
  btnInfo: document.getElementById("btnInfo"),
  btnVideo: document.getElementById("btnVideo"),
  btnAudio: document.getElementById("btnAudio"),
  quality: document.getElementById("quality"),
  info: document.getElementById("info"),
  thumb: document.getElementById("thumb"),
  title: document.getElementById("title"),
  meta: document.getElementById("meta"),
  openLink: document.getElementById("openLink"),
  status: document.getElementById("status"),
  barFill: document.getElementById("barFill"),
  statusText: document.getElementById("statusText"),
};

function setStatus(visible, text, percent) {
  els.status.classList.toggle("hidden", !visible);
  if (typeof percent === "number") {
    const p = Math.max(0, Math.min(100, percent));
    els.barFill.style.width = `${p}%`;
  }
  if (text) els.statusText.textContent = text;
}

function setBusy(isBusy) {
  els.btnInfo.disabled = isBusy;
  els.btnVideo.disabled = isBusy;
  els.btnAudio.disabled = isBusy;
}

async function postJson(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `Request failed: ${res.status}`);
  }
  return data;
}

function fmtDuration(seconds) {
  if (!seconds || typeof seconds !== "number") return "";
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h) return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  return `${m}:${String(sec).padStart(2, "0")}`;
}

async function getInfo() {
  const url = els.url.value.trim();
  setBusy(true);
  setStatus(true, "Fetching info…", 0);
  try {
    const res = await postJson("/api/info", { url });
    const info = res.data;
    els.info.classList.remove("hidden");
    els.title.textContent = info.title || "Untitled";
    const parts = [];
    if (info.extractor) parts.push(info.extractor);
    if (info.uploader) parts.push(info.uploader);
    const dur = fmtDuration(info.duration);
    if (dur) parts.push(dur);
    els.meta.textContent = parts.join(" • ");

    if (info.thumbnail) {
      els.thumb.src = info.thumbnail;
      els.thumb.alt = info.title || "";
      els.thumb.classList.remove("hidden");
    } else {
      els.thumb.classList.add("hidden");
    }

    els.openLink.href = info.webpage_url || url;
    setStatus(false, "", 0);
  } catch (e) {
    setStatus(true, e.message || "Failed to fetch info.", 0);
  } finally {
    setBusy(false);
  }
}

async function startDownload(kind) {
  const url = els.url.value.trim();
  setBusy(true);
  setStatus(true, "Starting download…", 0);
  try {
    const quality = kind === "video" ? (els.quality?.value || "best") : null;
    const res = await postJson("/api/start", { url, kind, quality });
    await pollJob(res.job_id);
  } catch (e) {
    setStatus(true, e.message || "Failed to start download.", 0);
    setBusy(false);
  }
}

async function pollJob(jobId) {
  let tries = 0;
  while (tries < 600) {
    tries += 1;
    const res = await fetch(`/api/status/${jobId}`);
    const payload = await res.json().catch(() => ({}));
    if (!res.ok || payload.ok === false) {
      throw new Error(payload.error || `Status failed: ${res.status}`);
    }
    const job = payload.data;
    const pct = job.progress?.percent ?? 0;
    const state = job.state;
    if (state === "ready") {
      const note = job.note ? ` (${job.note})` : "";
      setStatus(true, `Ready. Downloading file…${note}`, 100);
      window.location.href = `/api/file/${jobId}`;
      setTimeout(() => setStatus(false, "", 0), 1500);
      setBusy(false);
      return;
    }
    if (state === "error") {
      throw new Error(job.error || "Download failed.");
    }
    const label =
      state === "queued"
        ? "Queued…"
        : state === "starting"
        ? "Starting…"
        : state === "downloading"
        ? `Downloading… ${pct}%`
        : state === "processing"
        ? "Processing…"
        : `${state}…`;
    setStatus(true, label, pct);
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error("Timed out waiting for download to finish.");
}

els.btnInfo.addEventListener("click", getInfo);
els.btnVideo.addEventListener("click", () => startDownload("video"));
els.btnAudio.addEventListener("click", () => startDownload("audio"));

els.url.addEventListener("keydown", (event) => {
  if (event.key === "Enter") getInfo();
});
