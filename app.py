import base64
import json
import os
import signal
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BAT = os.getenv("BAT", "/battery")
CHG = os.getenv("CHG", "/charger")
EXTCON = os.getenv("EXTCON", "/extcon")
CONF = os.getenv("CONF", "/data/config.json")
STATE = os.path.join(
    os.path.dirname(CONF), "state.json"
)
PASSWORD = os.getenv("PASSWORD", "")
cfg = {"low": 50, "high": 70, "max_temp": 45, "mode": "limit"}
lock = threading.Lock()
charging = False
overheated = False
TEMP_HYSTERESIS = 3
error, seen = "", {}


def log(msg):
    print(time.strftime("%F %T %z"), msg, flush=True)


def read(d, name):
    with open(f"{d}/{name}") as f:
        return f.read().strip()


def read_behaviour():
    raw = read(CHG, "charge_behaviour")
    for token in raw.split():
        if token.startswith("[") and token.endswith("]"):
            return token[1:-1]
    return raw


def read_extcon_usb():
    path = EXTCON if os.path.isfile(EXTCON) else os.path.join(EXTCON, "state")
    with open(path) as f:
        raw = f.read().strip()
    if raw in ("0", "1"):
        return raw == "1"
    for line in raw.splitlines():
        if line.startswith("USB="):
            return line.split("=", 1)[1].strip() == "1"
    raise ValueError(f"USB state not found in {path}: {raw!r}")


def apply(value):
    with open(f"{CHG}/charge_behaviour", "w") as f:
        f.write(value)


def save_config(path, data):
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def choose_mode(cap, temp, usb_connected):
    global charging, overheated

    previous_charging = charging

    if cap <= cfg["low"]:
        charging = True
    elif cap >= cfg["high"]:
        charging = False

    if charging != previous_charging:
        save_config(STATE, {"charging": charging})
        log(f"charging cycle: {charging}")

    if cfg["mode"] == "full":
        mode = "auto"
    elif cfg["mode"] == "hold":
        mode = "inhibit-charge"
    else:
        if cap > cfg["high"]:
            mode = "force-discharge" if usb_connected else "inhibit-charge"
        elif charging:
            mode = "auto"
        else:
            mode = "inhibit-charge"

    if temp >= cfg["max_temp"]:
        overheated = True
    elif temp <= cfg["max_temp"] - TEMP_HYSTERESIS:
        overheated = False

    if overheated or not usb_connected:
        mode = "inhibit-charge"

    return mode, overheated


def tick():
    global error
    with lock:
        try:
            cap = int(read(BAT, "capacity"))
            temp = int(read(BAT, "temp")) / 10
            try:
                usb_connected = read_extcon_usb()
            except (OSError, ValueError):
                if read_behaviour() != "inhibit-charge":
                    apply("inhibit-charge")
                raise
            mode, hot = choose_mode(cap, temp, usb_connected)
            actual = read_behaviour()

            if actual != mode:
                apply(mode)
                actual = read_behaviour()
            charger_online = read(CHG, "online") == "1"
            bat_status = read(BAT, "status")
            report(
                cap,
                temp,
                {
                    "mode": mode,
                    "actual": actual,
                    "hot": hot,
                    "usb": "connected" if usb_connected else "disconnected",
                    "charger": "online" if charger_online else "offline",
                    "battery": bat_status,
                },
            )
            if error:
                log("recovered")
            error = ""
        except (OSError, ValueError) as e:
            if str(e) != error:
                log(f"error: {e}")
            error = str(e)


def report(cap, temp, now):
    info = f"{cap}%, {temp} C"
    changed = [
        f"{k}: {seen[k]} -> {v}" for k, v in now.items() if k in seen and seen[k] != v
    ]
    if "cap" not in seen:
        log(f"state: {info}, {now}")
    elif changed:
        log(f"{'; '.join(changed)} ({info})")
    elif abs(cap - seen["cap"]) >= 5:
        log(f"level: {seen['cap']}% -> {info}")
    else:
        return
    seen.update(now, cap=cap)


def status():
    cur_ua = int(read(BAT, "current_now"))
    volt_uv = int(read(BAT, "voltage_now"))
    cap = int(read(BAT, "capacity"))
    temp = int(read(BAT, "temp")) / 10
    charger_online = read(CHG, "online") == "1"
    try:
        usb_connected = read_extcon_usb()
    except (OSError, ValueError):
        usb_connected = None
    try:
        behaviour = read_behaviour()
    except (OSError, ValueError):
        behaviour = ""
    return {
        **cfg,
        "error": error,
        "capacity": cap,
        "temp": temp,
        "status": read(BAT, "status"),
        "current": round(cur_ua / 1000, 2),
        "voltage": round(volt_uv / 1_000_000, 3),
        "power": round((cur_ua / 1_000_000) * (volt_uv / 1_000_000), 3),
        "online": charger_online,
        "charger_online": charger_online,
        "usb_connected": usb_connected,
        "behaviour": behaviour,
        "hot": overheated,
    }


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=b"", kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="charge"')
        self.end_headers()
        self.wfile.write(body)

    def authed(self):
        good = "Basic " + base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
        if self.headers.get("Authorization") == good:
            return True
        if self.headers.get("Authorization"):
            log(f"wrong password from {self.client_address[0]}")
        self.send(401)
        return False

    def do_GET(self):
        if not self.authed():
            return
        if self.path == "/":
            with open(os.path.join(os.path.dirname(__file__), "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api":
            return self.send(200, json.dumps(status()).encode())
        self.send(404)

    def do_POST(self):
        if not self.authed():
            return
        # JSON content type blocks cross-site form posts
        if self.headers.get("Content-Type") != "application/json":
            return self.send(415)
        try:
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            new = {**cfg, **{k: data[k] for k in cfg if k in data}}
            low, high, t = int(new["low"]), int(new["high"]), int(new["max_temp"])
            assert 20 <= low < high <= 100 and 30 <= t <= 50
            assert new["mode"] in ("limit", "full", "hold")
        except Exception:
            log(f"rejected settings from {self.client_address[0]}")
            return self.send(400)
        with lock:
            cfg.update(low=low, high=high, max_temp=t, mode=new["mode"])
            save_config(CONF, cfg)
            log(f"settings from {self.client_address[0]}: {cfg}")
        tick()
        self.send(200, json.dumps(status()).encode())


def loop():
    while True:
        tick()
        time.sleep(30)


def stop(*_):
    with lock:
        try:
            apply("inhibit-charge")
            log("stopped, charging inhibited")
        except OSError as e:
            log(f"shutdown error: {e}")

    sys.exit(0)


if __name__ == "__main__":
    if not PASSWORD:
        sys.exit("Set PASSWORD")
    if os.path.exists(CONF):
        with open(CONF) as f:
            loaded = json.load(f)
            cfg.update({k: loaded[k] for k in cfg if k in loaded})
    if os.path.exists(STATE):
        try:
            with open(STATE) as f:
                charging = json.load(f).get(
                    "charging", False
                ) is True

            log(f"restored charging cycle: {charging}")

        except (OSError, ValueError, AttributeError) as e:
            log(f"state restore error: {e}")
    log(f"started: {cfg}")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("", 8080), H).serve_forever()
