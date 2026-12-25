import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file

try:
    from yt_dlp import YoutubeDL
except Exception as exc:  # pragma: no cover
    raise SystemExit(
        "yt-dlp is required. Install dependencies with: pip install -r requirements.txt"
    ) from exc


APP_ROOT = Path(__file__).resolve().parent
DOWNLOAD_ROOT = APP_ROOT / "downloads"
DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)

COOKIE_FILE = os.environ.get("YTDLP_COOKIE_FILE", "").strip()
MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", str(1_500_000_000)))  # 1.5GB
JOB_TTL_SECONDS = int(os.environ.get("JOB_TTL_SECONDS", str(60 * 60)))  # 1 hour

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)

app = Flask(__name__)

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="downloader")
_jobs_lock = threading.Lock()
_jobs: dict[str, dict] = {}


def _now() -> float:
    return time.time()


def _system_ffmpeg_location() -> str | None:
    return shutil.which("ffmpeg")


def _ffmpeg_location_for_job() -> str | None:
    system_ffmpeg = _system_ffmpeg_location()
    if system_ffmpeg:
        return system_ffmpeg

    # Optional fallback: imageio-ffmpeg can provide an ffmpeg binary path.
    # Keep it lazy: don't trigger downloads unless we're actually starting a job.
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _safe_request_json() -> dict:
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def _format_ytdlp_error(exc: Exception) -> str:
    message = str(exc)
    lowered = message.lower()
    if "sign in to confirm" in lowered and "bot" in lowered:
        if not COOKIE_FILE:
            return (
                "YouTube requires authentication for this request, but no cookie "
                "file is configured. Add a private Netscape-format cookies.txt "
                "file to the server and set YTDLP_COOKIE_FILE to its path."
            )
        if not Path(COOKIE_FILE).is_file():
            return (
                "YouTube requires authentication, but the cookie file configured "
                "by YTDLP_COOKIE_FILE is missing on the server. Add the Render "
                "Secret File at that exact path, then redeploy."
            )
        return (
            "The configured cookie file was found, but YouTube rejected its "
            "authentication. Export a fresh Netscape-format cookies.txt file "
            "from a signed-in browser and replace the private Render Secret File."
        )
    return message


def _validate_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url or not _URL_RE.match(url):
        raise ValueError("Enter a valid http(s) URL.")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Enter a valid http(s) URL.")
    return url


def _job_set(job_id: str, **updates) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job.update(updates)
        job["updated_at"] = _now()


def _progress_hook(job_id: str):
    def hook(d: dict) -> None:
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            percent = 0.0
            if total:
                percent = max(0.0, min(100.0, (downloaded / total) * 100))
            _job_set(
                job_id,
                state="downloading",
                progress={
                    "percent": round(percent, 2),
                    "speed": d.get("speed"),
                    "eta": d.get("eta"),
                },
            )
        elif status == "finished":
            _job_set(job_id, state="processing", progress={"percent": 100.0})

    return hook


def _format_for_quality(quality: str) -> str:
    q = (quality or "best").strip().lower()
    if q in {"best", "max"}:
        return "bestvideo*+bestaudio/best"
    if q in {"1080", "1080p"}:
        return "bestvideo*[height<=1080]+bestaudio/best[height<=1080]/best"
    if q in {"720", "720p"}:
        return "bestvideo*[height<=720]+bestaudio/best[height<=720]/best"
    if q in {"480", "480p"}:
        return "bestvideo*[height<=480]+bestaudio/best[height<=480]/best"
    raise ValueError("quality must be one of: best, 1080, 720, 480.")


def _progressive_format_for_quality(quality: str) -> str:
    q = (quality or "best").strip().lower()
    if q in {"best", "max"}:
        return "best"
    if q in {"1080", "1080p"}:
        return "best[height<=1080]/best"
    if q in {"720", "720p"}:
        return "best[height<=720]/best"
    if q in {"480", "480p"}:
        return "best[height<=480]/best"
    raise ValueError("quality must be one of: best, 1080, 720, 480.")


def _build_ydl_opts(job_id: str, kind: str, quality: str) -> dict:
    job_dir = DOWNLOAD_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_location = _ffmpeg_location_for_job()
    ffmpeg_ok = bool(ffmpeg_location)
    opts: dict = {
        "quiet": True,
        "noplaylist": True,
        "retries": 3,
        "nocheckcertificate": False,
        "progress_hooks": [_progress_hook(job_id)],
        "outtmpl": str(job_dir / "%(title).150s.%(ext)s"),
        "overwrites": True,
        "consoletitle": False,
        "cachedir": False,
        "cookiefile": COOKIE_FILE or None,
        "max_filesize": MAX_FILE_BYTES,
    }

    if ffmpeg_location:
        opts["ffmpeg_location"] = ffmpeg_location

    if kind == "audio":
        if not ffmpeg_ok:
            raise RuntimeError(
                "ffmpeg is required for MP3 extraction. Install ffmpeg and ensure it is on PATH."
            )
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320",
            }
        ]
    else:
        # Highest quality is often bestvideo+bestaudio (requires ffmpeg to merge).
        # If ffmpeg isn't available, fall back to a single-file progressive format.
        if ffmpeg_ok:
            opts["format"] = _format_for_quality(quality)
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = _progressive_format_for_quality(quality)

    return opts


def _pick_final_file(job_dir: Path, kind: str) -> Path | None:
    candidates: list[Path] = []
    for p in job_dir.glob("*"):
        if not p.is_file():
            continue
        lower_name = p.name.lower()
        if lower_name.endswith((".part", ".ytdl", ".tmp", ".temp")):
            continue
        if p.suffix.lower() in {".json", ".webp", ".jpg", ".jpeg", ".png"}:
            continue
        candidates.append(p)

    if not candidates:
        return None

    kind = (kind or "video").strip().lower()
    if kind == "audio":
        allowed = {".mp3", ".m4a", ".opus", ".aac", ".flac", ".wav", ".ogg"}
        priority = {".mp3": 0, ".m4a": 1, ".opus": 2, ".aac": 3, ".flac": 4, ".wav": 5, ".ogg": 6}
    else:
        allowed = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv", ".3gp"}
        priority = {".mp4": 0, ".mkv": 1, ".webm": 2, ".mov": 3, ".m4v": 4, ".avi": 5, ".flv": 6, ".3gp": 7}

    deliverables = [p for p in candidates if p.suffix.lower() in allowed]
    if deliverables:
        candidates = deliverables

    candidates.sort(
        key=lambda p: (priority.get(p.suffix.lower(), 99), -p.stat().st_size),
        reverse=False,
    )
    return candidates[0]


def _download_worker(job_id: str, url: str, kind: str, quality: str) -> None:
    _job_set(job_id, state="starting", error=None)
    try:
        opts = _build_ydl_opts(job_id, kind, quality)
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        job_dir = DOWNLOAD_ROOT / job_id
        final_path = _pick_final_file(job_dir, kind)
        if not final_path:
            raise RuntimeError("Download finished but no output file was found.")
        filename = final_path.name
        note = None
        if kind == "video" and not opts.get("ffmpeg_location"):
            note = "ffmpeg not found; quality may be limited. Install ffmpeg (or use imageio-ffmpeg) for best quality."
        _job_set(
            job_id,
            state="ready",
            filename=filename,
            filepath=str(final_path),
            note=note,
            info={
                "title": info.get("title"),
                "extractor": info.get("extractor"),
                "webpage_url": info.get("webpage_url"),
            },
            progress={"percent": 100.0},
        )
    except Exception as exc:
        _job_set(job_id, state="error", error=_format_ytdlp_error(exc))


def _cleanup_loop() -> None:
    while True:
        time.sleep(30)
        cutoff = _now() - JOB_TTL_SECONDS
        to_delete: list[str] = []
        with _jobs_lock:
            for job_id, job in list(_jobs.items()):
                updated_at = float(job.get("updated_at") or 0)
                if updated_at and updated_at < cutoff:
                    to_delete.append(job_id)
        for job_id in to_delete:
            try:
                shutil.rmtree(DOWNLOAD_ROOT / job_id, ignore_errors=True)
            finally:
                with _jobs_lock:
                    _jobs.pop(job_id, None)


threading.Thread(target=_cleanup_loop, name="job-cleaner", daemon=True).start()


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/info")
def api_info():
    payload = _safe_request_json()
    try:
        url = _validate_url(payload.get("url", ""))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    opts = {
        "quiet": True,
        "noplaylist": True,
        "skip_download": True,
        "cachedir": False,
        "cookiefile": COOKIE_FILE or None,
    }
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return jsonify(
            {
                "ok": True,
                "data": {
                    "title": info.get("title"),
                    "uploader": info.get("uploader") or info.get("channel"),
                    "duration": info.get("duration"),
                    "thumbnail": info.get("thumbnail"),
                    "extractor": info.get("extractor"),
                    "webpage_url": info.get("webpage_url") or url,
                },
            }
        )
    except Exception as exc:
        return jsonify({"ok": False, "error": _format_ytdlp_error(exc)}), 500


@app.post("/api/start")
def api_start():
    payload = _safe_request_json()
    try:
        url = _validate_url(payload.get("url", ""))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    kind = (payload.get("kind") or "video").strip().lower()
    if kind not in {"video", "audio"}:
        return jsonify({"ok": False, "error": "kind must be 'video' or 'audio'."}), 400

    quality = (payload.get("quality") or "best").strip().lower()
    if kind == "video":
        try:
            _format_for_quality(quality)
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    job_id = uuid.uuid4().hex
    with _jobs_lock:
        _jobs[job_id] = {
            "id": job_id,
            "state": "queued",
            "progress": {"percent": 0.0},
            "created_at": _now(),
            "updated_at": _now(),
            "filename": None,
            "filepath": None,
            "error": None,
            "note": None,
            "kind": kind,
            "quality": quality if kind == "video" else None,
            "url": url,
        }

    _executor.submit(_download_worker, job_id, url, kind, quality)
    return jsonify({"ok": True, "job_id": job_id})


@app.get("/api/status/<job_id>")
def api_status(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return jsonify({"ok": False, "error": "Job not found."}), 404
        # shallow copy for safe JSON response
        data = dict(job)
    return jsonify({"ok": True, "data": data})


@app.get("/api/file/<job_id>")
def api_file(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return jsonify({"ok": False, "error": "Job not found."}), 404
        if job.get("state") != "ready":
            return jsonify({"ok": False, "error": f"Job is not ready (state={job.get('state')})."}), 409
        filepath = job.get("filepath")
        filename = job.get("filename") or "download"

    if not filepath or not Path(filepath).exists():
        return jsonify({"ok": False, "error": "File missing on server."}), 410

    return send_file(filepath, as_attachment=True, download_name=filename)


@app.get("/api/health")
def api_health():
    imageio_installed = False
    try:
        import imageio_ffmpeg  # type: ignore

        imageio_installed = bool(imageio_ffmpeg)
    except Exception:
        imageio_installed = False

    return jsonify(
        {
            "ok": True,
            "ffmpeg_on_path": bool(_system_ffmpeg_location()),
            "imageio_ffmpeg_installed": imageio_installed,
            "cookie_file_set": bool(COOKIE_FILE),
            "cookie_file_exists": bool(COOKIE_FILE and Path(COOKIE_FILE).is_file()),
        }
    )


if __name__ == "__main__":
    # Local development only. Render starts the app with Gunicorn.
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
    )
