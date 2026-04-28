from flask import Flask, jsonify, request, send_from_directory
import shutil
import subprocess
import threading
import time
import player

app = Flask(__name__, static_folder="static")

_prev_total = None
_prev_idle = None
state_lock = threading.RLock()

last_auto_play_time = 0
last_finished_path = ""
last_path = ""
last_progress_time = 0.0
last_progress_value = -1.0

# Network keepalive settings
KEEPALIVE_TARGET = "192.168.113.1"   # change to your gateway IP if different
KEEPALIVE_INTERVAL = 300           # 5 minutes


def network_keepalive_worker():
    while True:
        try:
            result = subprocess.run(
                ["ping", "-c", "1", "-W", "2", KEEPALIVE_TARGET],
                capture_output=True,
                text=True,
                timeout=10
            )
            if result.returncode == 0:
                print(f"Network keepalive OK: {KEEPALIVE_TARGET}")
            else:
                print(f"Network keepalive failed: {KEEPALIVE_TARGET} rc={result.returncode}")
        except Exception as e:
            print(f"network_keepalive_worker error: {e}")

        time.sleep(KEEPALIVE_INTERVAL)


def idle_monitor_worker():
    global last_auto_play_time, last_finished_path, last_path, last_progress_time, last_progress_value

    while True:
        try:
            status = player.get_status()

            if status.get("running", False):
                paused = status.get("paused", False)
                idle = status.get("idle", False)
                eof_reached = status.get("eof_reached", False)
                path = status.get("path", "") or ""
                playback_time = status.get("playback_time", None)
                duration = status.get("duration", None)

                with state_lock:
                    if path != last_path:
                        last_path = path
                        last_progress_value = -1.0
                        last_progress_time = time.time()

                if playback_time is not None:
                    with state_lock:
                        if playback_time != last_progress_value:
                            last_progress_value = playback_time
                            last_progress_time = time.time()

                with state_lock:
                    local_last_progress_time = last_progress_time
                    local_last_finished_path = last_finished_path
                    local_last_auto_play_time = last_auto_play_time

                near_end = (
                    duration is not None and
                    playback_time is not None and
                    duration > 0 and
                    playback_time >= max(0, duration - 1.0)
                )

                stalled_near_end = (
                    duration is not None and
                    playback_time is not None and
                    duration > 0 and
                    playback_time >= max(0, duration - 1.5) and
                    (time.time() - local_last_progress_time) >= 4
                )

                should_advance = (
                    not paused and
                    path and
                    path != local_last_finished_path and
                    (
                        eof_reached or
                        (idle and path) or
                        near_end or
                        stalled_near_end
                    )
                )

                if should_advance:
                    now = time.time()
                    if now - local_last_auto_play_time >= 3:
                        ok, msg = player.play_random()
                        if ok:
                            print(f"Auto-advanced: {msg}")
                            with state_lock:
                                last_auto_play_time = now
                                last_finished_path = path
                            time.sleep(2)
                            continue

                if path and path != local_last_finished_path and not idle:
                    with state_lock:
                        last_finished_path = ""

        except Exception as e:
            print(f"idle_monitor_worker error: {e}")

        time.sleep(1)


def get_cpu_temp_f():
    thermal_path = "/sys/class/thermal/thermal_zone0/temp"
    try:
        with open(thermal_path, "r") as f:
            temp_millic = int(f.read().strip())
        temp_c = temp_millic / 1000.0
        temp_f = (temp_c * 9 / 5) + 32
        return round(temp_f, 1)
    except Exception:
        return None


def get_memory_info():
    meminfo = {}
    try:
        with open("/proc/meminfo", "r") as f:
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    value = parts[1].strip().split()[0]
                    meminfo[key] = int(value)

        total_kb = meminfo.get("MemTotal", 0)
        available_kb = meminfo.get("MemAvailable", 0)
        used_kb = total_kb - available_kb

        return {
            "total_mb": round(total_kb / 1024, 1),
            "used_mb": round(used_kb / 1024, 1),
            "available_mb": round(available_kb / 1024, 1),
            "percent_used": round((used_kb / total_kb) * 100, 1) if total_kb else 0
        }
    except Exception:
        return None


def get_cpu_percent():
    global _prev_total, _prev_idle
    try:
        with open("/proc/stat", "r") as f:
            first = f.readline().strip()

        parts = first.split()
        if parts[0] != "cpu":
            return None

        values = list(map(int, parts[1:]))
        idle = values[3] + values[4]
        total = sum(values)

        if _prev_total is None or _prev_idle is None:
            _prev_total = total
            _prev_idle = idle
            return 0.0

        delta_total = total - _prev_total
        delta_idle = idle - _prev_idle

        _prev_total = total
        _prev_idle = idle

        if delta_total <= 0:
            return 0.0

        cpu_percent = 100.0 * (1.0 - (delta_idle / delta_total))
        return round(max(0.0, min(100.0, cpu_percent)), 1)
    except Exception:
        return None


def get_storage_info(path="/opt/cat-tv"):
    try:
        total, used, free = shutil.disk_usage(path)
        return {
            "total_gb": round(total / (1024 ** 3), 2),
            "used_gb": round(used / (1024 ** 3), 2),
            "free_gb": round(free / (1024 ** 3), 2),
            "percent_used": round((used / total) * 100, 1) if total else 0
        }
    except Exception:
        return None


def get_uptime():
    try:
        with open("/proc/uptime", "r") as f:
            seconds = float(f.read().split()[0])

        seconds = int(seconds)
        days = seconds // 86400
        hours = (seconds % 86400) // 3600
        minutes = (seconds % 3600) // 60

        if days > 0:
            return f"{days}d {hours}h {minutes}m"
        if hours > 0:
            return f"{hours}h {minutes}m"
        return f"{minutes}m"
    except Exception:
        return None


def get_throttled_flags():
    try:
        result = subprocess.run(
            ["vcgencmd", "get_throttled"],
            capture_output=True,
            text=True,
            timeout=2
        )
        raw = result.stdout.strip()

        if "throttled=" not in raw:
            return None

        hex_value = raw.split("=")[1]
        value = int(hex_value, 16)

        return {
            "raw": hex_value,
            "under_voltage_now": bool(value & 0x1),
            "arm_freq_capped_now": bool(value & 0x2),
            "currently_throttled": bool(value & 0x4),
            "soft_temp_limit_now": bool(value & 0x8),
            "under_voltage_has_occurred": bool(value & 0x10000),
            "arm_freq_capped_has_occurred": bool(value & 0x20000),
            "throttling_has_occurred": bool(value & 0x40000),
            "soft_temp_limit_has_occurred": bool(value & 0x80000),
        }
    except Exception:
        return None


def get_temp_status(temp_f):
    if temp_f is None:
        return {"label": "Unknown", "level": "normal"}
    if temp_f >= 185.0:
        return {"label": "Critical - throttling range", "level": "critical"}
    if temp_f >= 176.0:
        return {"label": "Warning - throttle point", "level": "warning"}
    return {"label": "Normal", "level": "normal"}


def get_system_stats():
    cpu_percent = get_cpu_percent()
    cpu_temp_f = get_cpu_temp_f()
    memory = get_memory_info()
    storage = get_storage_info("/opt/cat-tv")
    throttled = get_throttled_flags()
    temp_status = get_temp_status(cpu_temp_f)

    return {
        "cpu_percent": cpu_percent,
        "cpu_temp_f": cpu_temp_f,
        "temp_status": temp_status,
        "memory": memory,
        "storage": storage,
        "uptime": get_uptime(),
        "throttled": throttled,
        "timestamp": int(time.time()),
    }


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/status", methods=["GET"])
def status():
    return jsonify(player.get_status())


@app.route("/system_stats", methods=["GET"])
def system_stats():
    return jsonify(get_system_stats())


@app.route("/media_list", methods=["GET"])
def media_list():
    return jsonify(player.get_media_list())


@app.route("/debug_status", methods=["GET"])
def debug_status():
    return jsonify(player.get_status())


@app.route("/debug_mpv_log", methods=["GET"])
def debug_mpv_log():
    log_path = "/tmp/cat-tv-mpv.log"
    try:
        with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(), 200, {"Content-Type": "text/plain; charset=utf-8"}
    except FileNotFoundError:
        return "mpv log file not found", 404


@app.route("/play_random", methods=["POST"])
def play_random():
    global last_auto_play_time
    ok, msg = player.play_random()
    if ok:
        with state_lock:
            last_auto_play_time = time.time()
    return msg, 200 if ok else 400


@app.route("/play_specific", methods=["POST"])
def play_specific():
    global last_auto_play_time
    data = request.get_json(silent=True) or {}
    video_path = data.get("path", "")
    ok, msg = player.play_specific(video_path)
    if ok:
        with state_lock:
            last_auto_play_time = time.time()
    return msg, 200 if ok else 400


@app.route("/pause", methods=["POST"])
def pause():
    ok, msg = player.pause_toggle()
    return msg, 200 if ok else 400


@app.route("/next", methods=["POST"])
def next_track():
    global last_auto_play_time
    ok, msg = player.next_track()
    if ok:
        with state_lock:
            last_auto_play_time = time.time()
    return msg, 200 if ok else 400


@app.route("/previous", methods=["POST"])
def previous_track():
    global last_auto_play_time
    ok, msg = player.previous_track()
    if ok:
        with state_lock:
            last_auto_play_time = time.time()
    return msg, 200 if ok else 400


@app.route("/stop", methods=["POST"])
def stop():
    ok, msg = player.stop()
    return msg, 200 if ok else 400


@app.route("/mute", methods=["POST"])
def mute():
    ok, msg = player.mute_toggle()
    return msg, 200 if ok else 400


@app.route("/volume", methods=["POST"])
def volume():
    data = request.get_json(silent=True) or {}
    volume_value = data.get("volume", 25)
    ok, msg = player.set_volume(volume_value)
    return msg, 200 if ok else 400


@app.route("/shutdown", methods=["POST"])
def shutdown():
    subprocess.Popen(["sudo", "/sbin/shutdown", "-h", "now"])
    return "Shutdown command sent", 200


@app.route("/reboot", methods=["POST"])
def reboot():
    subprocess.Popen(["sudo", "/sbin/reboot"])
    return "Reboot command sent", 200


if __name__ == "__main__":
    get_cpu_percent()
    player.launch_player()

    ok, msg = player.play_random()
    print(f"Startup playback: {msg}")

    worker = threading.Thread(target=idle_monitor_worker, daemon=True)
    worker.start()

    keepalive_worker = threading.Thread(target=network_keepalive_worker, daemon=True)
    keepalive_worker.start()

    app.run(host="0.0.0.0", port=5000)