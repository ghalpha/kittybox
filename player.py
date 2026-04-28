import json
import os
import random
import socket
import subprocess
import threading
import time

MEDIA_DIR = "/opt/cat-tv/media"
IPC_SOCKET = "/tmp/cat-tv.sock"
MPV_LOG = "/tmp/cat-tv-mpv.log"

current_process = None
current_volume = 25
is_muted = False

play_history = []
history_index = -1
state_lock = threading.RLock()


def get_all_videos():
    videos = []
    for root, _, files in os.walk(MEDIA_DIR):
        for f in files:
            if f.lower().endswith((".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v")):
                videos.append(os.path.join(root, f))
    return sorted(videos)


def get_media_list():
    videos = get_all_videos()
    items = []
    for full_path in videos:
        rel_path = os.path.relpath(full_path, MEDIA_DIR)
        items.append({
            "name": rel_path,
            "path": full_path
        })
    return items


def _remove_socket():
    if os.path.exists(IPC_SOCKET):
        try:
            os.remove(IPC_SOCKET)
        except OSError:
            pass


def _ipc_command(command):
    if not os.path.exists(IPC_SOCKET):
        return False, "Player socket not available"

    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(3)
        client.connect(IPC_SOCKET)
        payload = json.dumps({"command": command}) + "\n"
        client.sendall(payload.encode("utf-8"))

        chunks = []
        while True:
            try:
                data = client.recv(4096)
                if not data:
                    break
                chunks.append(data.decode("utf-8", errors="ignore"))
                if "\n" in chunks[-1]:
                    break
            except socket.timeout:
                break

        client.close()
        return True, "".join(chunks).strip()
    except Exception as e:
        return False, str(e)


def is_running():
    with state_lock:
        return current_process is not None and current_process.poll() is None


def stop():
    ok, _ = _ipc_command(["stop"])
    if ok:
        return True, "Playback stopped"
    return False, "Player not available"


def launch_player():
    global current_process, current_volume, is_muted

    with state_lock:
        if current_process is not None and current_process.poll() is None and os.path.exists(IPC_SOCKET):
            return True, "Player already running"

        volume = current_volume
        muted = is_muted

    _remove_socket()

    env = os.environ.copy()

    cmd = [
        "mpv",
        "--fullscreen",
        "--really-quiet",
        "--idle=yes",
        "--force-window=yes",
        "--keep-open=yes",
        "--background=none",
        "--osd-level=0",
        "--no-osc",
        "--image-display-duration=inf",
        "--hwdec=auto-safe",
        "--ao=alsa",
        "--audio-device=alsa/plughw:1,0",
        "--audio-samplerate=48000",
        "--audio-channels=stereo",
        "--audio-format=s16",
        f"--input-ipc-server={IPC_SOCKET}",
        f"--volume={volume}",
        f"--log-file={MPV_LOG}",
    ]

    if muted:
        cmd.append("--mute=yes")
    else:
        cmd.append("--mute=no")

    process = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with state_lock:
        current_process = process

    time.sleep(0.8)

    if process.poll() is not None:
        return False, f"mpv exited immediately with code {process.returncode}. Check {MPV_LOG}"

    for _ in range(25):
        if os.path.exists(IPC_SOCKET):
            return True, "Player started"
        if process.poll() is not None:
            return False, f"mpv exited with code {process.returncode}. Check {MPV_LOG}"
        time.sleep(0.2)

    return False, f"Player socket did not appear. Check {MPV_LOG}"


def ensure_started():
    if is_running() and os.path.exists(IPC_SOCKET):
        return True, "Player already running"
    return launch_player()


def _load_video(video_path):
    ok, resp = _ipc_command(["loadfile", video_path, "replace"])
    if not ok:
        return False, f"Failed to load file: {resp}"

    time.sleep(0.2)
    _ipc_command(["set_property", "pause", False])

    time.sleep(0.4)
    status = get_status()

    if not status.get("running", False):
        return False, "Player is not running after load"

    return True, f"Playing: {os.path.basename(video_path)}"


def play_specific(video_path):
    global play_history, history_index

    ok, msg = ensure_started()
    if not ok:
        return False, msg

    if not video_path:
        return False, "No video path provided"

    real_media_dir = os.path.realpath(MEDIA_DIR)
    real_video_path = os.path.realpath(video_path)

    if not real_video_path.startswith(real_media_dir + os.sep):
        return False, "Invalid media path"

    if not os.path.isfile(real_video_path):
        return False, "Selected file does not exist"

    ok, msg = _load_video(real_video_path)
    if not ok:
        return False, msg

    with state_lock:
        if history_index < len(play_history) - 1:
            play_history = play_history[:history_index + 1]

        play_history.append(real_video_path)
        history_index = len(play_history) - 1

    return True, msg


def play_random():
    global play_history, history_index

    ok, msg = ensure_started()
    if not ok:
        return False, msg

    videos = get_all_videos()
    if not videos:
        return False, "No videos found"

    current_path = get_status().get("path", "")
    choices = [v for v in videos if v != current_path] if len(videos) > 1 else videos
    selected = random.choice(choices)

    ok, msg = _load_video(selected)
    if not ok:
        return False, msg

    with state_lock:
        if history_index < len(play_history) - 1:
            play_history = play_history[:history_index + 1]

        play_history.append(selected)
        history_index = len(play_history) - 1

    return True, msg


def next_track():
    ok, msg = play_random()
    if ok:
        _ipc_command(["set_property", "pause", False])
    return ok, msg


def previous_track():
    global history_index

    ok, msg = ensure_started()
    if not ok:
        return False, msg

    with state_lock:
        if history_index <= 0 or not play_history:
            return False, "No previous video"

        history_index -= 1
        selected = play_history[history_index]

    ok, msg = _load_video(selected)
    if ok:
        _ipc_command(["set_property", "pause", False])

    return ok, msg


def pause_toggle():
    ok, _ = ensure_started()
    if not ok:
        return False, "Could not start player"
    return _ipc_command(["cycle", "pause"])


def set_volume(value):
    global current_volume
    try:
        value = int(value)
    except (TypeError, ValueError):
        return False, "Invalid volume"

    value = max(0, min(100, value))
    with state_lock:
        current_volume = value

    if not is_running() or not os.path.exists(IPC_SOCKET):
        return True, f"Volume saved at {value}%"

    ok, resp = _ipc_command(["set_property", "volume", value])
    if not ok:
        return False, f"Failed to set volume: {resp}"

    return True, f"Volume set to {value}%"


def mute_toggle():
    global is_muted

    ok, _ = ensure_started()
    if not ok:
        return False, "Could not start player"

    with state_lock:
        target_muted = not is_muted

    ok, resp = _ipc_command(["set_property", "mute", target_muted])
    if not ok:
        return False, resp

    with state_lock:
        is_muted = target_muted

    return True, resp


def get_status():
    if not is_running():
        with state_lock:
            volume = current_volume
            muted = is_muted
        return {
            "running": False,
            "volume": volume,
            "muted": muted,
            "paused": False,
            "idle": True,
            "eof_reached": False,
            "playback_time": None,
            "duration": None,
            "filename": "",
            "path": "",
        }

    def get_prop(prop, default=None):
        ok, resp = _ipc_command(["get_property", prop])
        if not ok:
            return default
        try:
            data = json.loads(resp)
            return data.get("data", default)
        except Exception:
            return default

    paused = bool(get_prop("pause", False))
    path = get_prop("path", "") or ""
    with state_lock:
        fallback_volume = current_volume
        fallback_muted = is_muted
    volume = get_prop("volume", fallback_volume)
    muted = bool(get_prop("mute", fallback_muted))
    idle_active = bool(get_prop("idle-active", False))
    eof_reached = bool(get_prop("eof-reached", False))
    playback_time = get_prop("playback-time", None)
    duration = get_prop("duration", None)

    with state_lock:
        if volume is not None:
            try:
                current_volume = int(volume)
            except (TypeError, ValueError):
                pass
        is_muted = muted

    status_volume = int(volume) if volume is not None else fallback_volume

    return {
        "running": True,
        "paused": paused,
        "idle": idle_active,
        "eof_reached": eof_reached,
        "playback_time": playback_time,
        "duration": duration,
        "path": path,
        "filename": os.path.basename(path) if path else "",
        "volume": status_volume,
        "muted": muted,
    }