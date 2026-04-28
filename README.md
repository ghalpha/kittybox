# Kittybox (Cat TV)

A lightweight Flask app for running an always-on "Cat TV" player on a Raspberry Pi.

It provides:
- A web UI to control playback and volume
- Random and specific video playback via `mpv`
- Previous/next history navigation
- Device actions (reboot/shutdown)
- Live system stats (CPU, temp, memory, storage, uptime, throttling)

## How It Works

The app has two main parts:
- `app.py`: Flask API + background workers
- `player.py`: `mpv` process management and IPC commands

The frontend is a single static page:
- `static/index.html`

### Playback model

- `mpv` is launched in fullscreen idle mode with an IPC socket at `/tmp/cat-tv.sock`.
- Playback commands are sent through that IPC socket.
- A background idle monitor in `app.py` auto-advances to a random new video near EOF/end-idle conditions.
- Playback history is tracked to support "Previous" behavior.

### Media location

Videos are discovered recursively from:
- `/opt/cat-tv/media`

Supported extensions:
- `.mp4`, `.mkv`, `.avi`, `.mov`, `.webm`, `.m4v`

## Requirements

- Python 3.10+
- Flask (see `requirements.txt`)
- `mpv` installed and available on PATH
- Raspberry Pi/Linux environment (uses `/proc`, `/sys`, `vcgencmd`, and Unix sockets)

Optional but expected in this setup:
- Audio output matching the configured `mpv` flags in `player.py`

## Setup

1. Clone the repo to the Pi.
2. Create and activate a virtual environment.
3. Install Python dependencies.
4. Ensure `mpv` is installed.
5. Place videos in `/opt/cat-tv/media`.
6. Run the app.

Example:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

The server starts on:
- `http://0.0.0.0:5000`

Open in a browser on your LAN:
- `http://<pi-ip>:5000`

## Run As A Service (Auto-start On Boot)

Use the provided setup script to create a `systemd` service that starts Kittybox at boot.

From the repo root on the Pi:

```bash
chmod +x scripts/setup_service.sh
sudo bash scripts/setup_service.sh
```

The script will:
- Create `/etc/systemd/system/kittybox.service`
- Use `.venv/bin/python` if available, otherwise `python3`
- Enable the service at boot and start it immediately

Useful commands:

```bash
sudo systemctl status kittybox
sudo systemctl restart kittybox
sudo journalctl -u kittybox -f
```

Optional arguments:

```bash
sudo bash scripts/setup_service.sh --service-name kittybox --app-dir /opt/cat-tv --user pi --python /opt/cat-tv/.venv/bin/python
```

## API Endpoints

### UI + status
- `GET /` -> Serves the control page
- `GET /status` -> Current playback/player state
- `GET /media_list` -> List of available media
- `GET /system_stats` -> CPU/temp/memory/storage/uptime/throttle data

### Playback controls
- `POST /play_random`
- `POST /play_specific` with JSON body: `{ "path": "/opt/cat-tv/media/..." }`
- `POST /pause`
- `POST /next`
- `POST /previous`
- `POST /stop`

### Audio controls
- `POST /mute`
- `POST /volume` with JSON body: `{ "volume": 0-100 }`

### Device controls
- `POST /reboot`
- `POST /shutdown`

### Debug endpoints
- `GET /debug_status`
- `GET /debug_mpv_log`

## Operational Notes

- This project is designed for a trusted local Raspberry Pi environment.
- Endpoints are intentionally unauthenticated in the current design.
- `media/` in this repo is kept for structure only; actual media is expected at `/opt/cat-tv/media` on-device.
- The app starts `mpv` at launch and immediately tries to start random playback.

## Project Structure

- `app.py` - Flask routes, system stats, idle/keepalive worker threads
- `player.py` - `mpv` launch, IPC commands, playback history/state
- `static/index.html` - Web control dashboard
- `media/.gitkeep` - Keeps media folder in git
- `requirements.txt` - Python dependency list

## Troubleshooting

- If playback does not start:
  - Check `mpv` is installed and executable.
  - Check `/tmp/cat-tv-mpv.log` via `GET /debug_mpv_log`.
  - Confirm media files exist under `/opt/cat-tv/media`.

- If controls fail intermittently:
  - Verify the app is running.
  - Confirm IPC socket exists at `/tmp/cat-tv.sock`.

- If system stats are blank:
  - Ensure running on Linux/Raspberry Pi with `/proc` and `/sys` available.
  - Ensure `vcgencmd` is present for throttle flags.
