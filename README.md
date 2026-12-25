# Video Downloader (Flask + HTML/CSS/JS)

Simple web UI that downloads videos using a Flask backend powered by `yt-dlp`.

Use this only for content you own or have permission to download, and comply with the terms of service of the sites you access.

## Setup

1. Create a virtual environment (recommended)
2. Install dependencies:
   - `pip install -r requirements.txt`

## Run (dev)

- `python app.py`
- Open `http://127.0.0.1:5000`

## Run (production)

- `waitress-serve --listen=0.0.0.0:8000 app:app`

## Deploy to Render

This repository includes `render.yaml`, which configures a Python web service,
installs the dependencies, starts the app with Gunicorn, and checks
`/api/health` before routing traffic.

1. Push the repository to GitHub or another Git provider supported by Render.
2. In Render, choose **New → Blueprint** and connect the repository.
3. Review and apply the `yt-video-downloader` web service.

The app keeps active jobs and downloaded files in process memory and the local
`downloads/` directory. Render's local filesystem is temporary, so downloads
can disappear when an instance restarts or redeploys. Keep the configured
single instance for reliable job polling; scaling to multiple instances needs
shared job state and file storage. `imageio-ffmpeg` is installed as the FFmpeg
fallback for merging video streams and extracting MP3 audio.

For a manual setup instead of a Blueprint, use `pip install -r requirements.txt`
as the build command and `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 app:app`
as the start command. Set `YTDLP_COOKIE_FILE` only if you have a cookie file
available inside the service; a local file path on your computer won't be
available to Render.

### YouTube sign-in or bot check

YouTube may require a signed-in browser session for requests from a hosted
server. Export your own YouTube browser cookies in Netscape `cookies.txt`
format. The Blueprint already sets `YTDLP_COOKIE_FILE` to
`/etc/secrets/youtube-cookies.txt`. In Render, open the service's **Environment**
page and add your cookie file under **Secret Files** with the filename
`youtube-cookies.txt`; paste the exported file contents into the Secret File.
Render makes it available at `/etc/secrets/youtube-cookies.txt`.

Save the changes and redeploy. The cookie file must be valid and current. The
health endpoint reports whether the configured file exists without exposing its
contents. If YouTube rejects it, export a fresh file from a browser where you
are signed in. Cookies grant access to your account, so never commit the file
or share it.

## Notes

- For best-quality video (separate streams) and MP3 extraction, `ffmpeg` is required.
  - If you don't want to install ffmpeg system-wide, this project can also use `imageio-ffmpeg` (included in `requirements.txt`) as a fallback provider.
- Some Instagram or YouTube links may require cookies (for logged-in content):
  - Export cookies to a `cookies.txt` file (Netscape format)
  - Set: `YTDLP_COOKIE_FILE=/path/to/cookies.txt`
- Downloads are stored temporarily under `./downloads/` and cleaned up automatically after `JOB_TTL_SECONDS` (default: 1 hour).
