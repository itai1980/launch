"""
RF Switch Controller - local server
===================================
Serves index.html and a small JSON API that drives the NI USB-6501
(-> 8-relay module -> 12 V -> Mini-Circuits MSP2TA-18-12D+ pin 1(+)/2(-)).

    python server.py              # opens http://127.0.0.1:8765 in the browser
    python server.py --simulate   # no hardware
    python server.py --port 9000 --no-browser

Only the Python standard library is needed, plus `nidaqmx` for real hardware.
Switch logic:  relay OFF / 0 V -> IN-J1 (J2 terminated)   [power-off default]
               relay ON / +12 V -> IN-J2 (J1 terminated)
"""

import argparse
import json
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "rf_switch_config.json")
INDEX_PATH = os.path.join(HERE, "index.html")

J1, J2 = "J1", "J2"

DEFAULT_CONFIG = {
    "device": "Dev1",
    "active_low": True,   # cheap opto relay boards energise when IN is LOW
    "simulate": False,
    "switches": [
        {"name": f"Switch {i + 1}", "line": f"port0/line{i}", "enabled": i < 4}
        for i in range(8)
    ],
}


# --------------------------------------------------------------------------- #
# Hardware
# --------------------------------------------------------------------------- #
class DioBackend:
    def __init__(self, device, lines, active_low, simulate):
        self.device, self.lines = device, lines
        self.active_low, self.simulate = active_low, simulate
        self.task, self.error = None, None
        if not simulate:
            self._open()

    def _open(self):
        try:
            import nidaqmx
            from nidaqmx.constants import LineGrouping
        except ImportError:
            self.error = "nidaqmx is not installed (pip install nidaqmx) - simulation mode"
            self.simulate = True
            return
        try:
            self.task = nidaqmx.Task()
            chans = ",".join(f"{self.device}/{ln}" for ln in self.lines)
            self.task.do_channels.add_do_chan(chans, line_grouping=LineGrouping.CHAN_PER_LINE)
            self.task.start()
        except Exception as exc:
            self.error = f"Could not open {self.device}: {exc} - simulation mode"
            self.close()
            self.simulate = True

    def write(self, relay_states):
        """relay_states: list of bool, True = relay energised (+12 V, IN-J2)."""
        levels = [bool(s) != self.active_low for s in relay_states]
        if not self.simulate and self.task is not None:
            self.task.write(levels if len(levels) > 1 else levels[0])
        return levels

    def close(self):
        if self.task is not None:
            try:
                self.task.close()
            except Exception:
                pass
            self.task = None


def list_devices():
    try:
        import nidaqmx.system
        return [d.name for d in nidaqmx.system.System.local().devices]
    except Exception:
        return []


# --------------------------------------------------------------------------- #
# Controller (shared state, thread-safe)
# --------------------------------------------------------------------------- #
class Controller:
    def __init__(self, force_simulate=False):
        self.lock = threading.Lock()
        self.cfg = self._load()
        if force_simulate:
            self.cfg["simulate"] = True
        self.backend = None
        self.states, self.levels = [], []
        self.connect()

    def _load(self):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, encoding="utf-8") as f:
                    cfg.update(json.load(f))
            except Exception as exc:
                print("Config read failed, using defaults:", exc)
        return cfg

    def _save(self):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2, ensure_ascii=False)

    def connect(self):
        """(Re)open the device and drive every switch to J1 (safe state)."""
        with self.lock:
            if self.backend:
                self.backend.close()
            lines = [s["line"] for s in self.cfg["switches"]]
            self.backend = DioBackend(self.cfg["device"], lines,
                                      self.cfg["active_low"], self.cfg["simulate"])
            self.states = [J1] * len(lines)
            self.levels = self.backend.write([False] * len(lines))
            self._save()

    def _apply(self, new_states):
        levels = self.backend.write([s == J2 for s in new_states])
        self.states, self.levels = new_states, levels

    def set_switch(self, index, state):
        with self.lock:
            if not 0 <= index < len(self.states) or state not in (J1, J2):
                raise ValueError("bad index/state")
            new = list(self.states)
            new[index] = state
            self._apply(new)

    def set_all(self, state):
        with self.lock:
            if state not in (J1, J2):
                raise ValueError("bad state")
            new = [state if s.get("enabled", True) else self.states[i]
                   for i, s in enumerate(self.cfg["switches"])]
            self._apply(new)

    def update_config(self, data):
        with self.lock:
            for key in ("device", "active_low", "simulate"):
                if key in data:
                    self.cfg[key] = data[key]
            if "switches" in data:
                self.cfg["switches"] = [
                    {"name": str(s.get("name", f"Switch {i + 1}"))[:40],
                     "line": str(s.get("line", f"port0/line{i}")).strip(),
                     "enabled": bool(s.get("enabled", True))}
                    for i, s in enumerate(data["switches"])
                ]
        self.connect()

    def rename(self, index, name):
        with self.lock:
            self.cfg["switches"][index]["name"] = str(name)[:40] or self.cfg["switches"][index]["name"]
            self._save()

    def status(self):
        with self.lock:
            b = self.backend
            return {
                "device": self.cfg["device"],
                "active_low": self.cfg["active_low"],
                "simulate": b.simulate,
                "simulate_requested": self.cfg["simulate"],
                "error": b.error,
                "switches": [
                    {**s, "index": i, "state": self.states[i], "level": self.levels[i]}
                    for i, s in enumerate(self.cfg["switches"])
                ],
            }

    def shutdown(self, release=True):
        with self.lock:
            if release and self.backend:
                try:
                    self.backend.write([False] * len(self.states))
                except Exception:
                    pass
            if self.backend:
                self.backend.close()


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def make_handler(ctrl):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # keep console quiet
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(INDEX_PATH, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif self.path == "/api/status":
                self._send(200, ctrl.status())
            elif self.path == "/api/devices":
                self._send(200, {"devices": list_devices()})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/switch":
                    ctrl.set_switch(int(data["index"]), data["state"])
                elif self.path == "/api/all":
                    ctrl.set_all(data["state"])
                elif self.path == "/api/rename":
                    ctrl.rename(int(data["index"]), data["name"])
                elif self.path == "/api/config":
                    ctrl.update_config(data)
                elif self.path == "/api/connect":
                    ctrl.connect()
                else:
                    return self._send(404, {"error": "not found"})
                self._send(200, ctrl.status())
            except Exception as exc:
                self._send(500, {"error": str(exc)})

    return Handler


def main():
    ap = argparse.ArgumentParser(description="RF switch controller web server")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    ctrl = Controller(force_simulate=args.simulate)
    st = ctrl.status()
    print(f"Device: {st['device']}  simulate={st['simulate']}  active_low={st['active_low']}")
    if st["error"]:
        print("!", st["error"])

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(ctrl))
    url = f"http://127.0.0.1:{args.port}/"
    print("Open", url, " (Ctrl+C to stop - all switches return to J1)")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        ctrl.shutdown(release=True)
        print("Stopped. All relays released (J1).")


if __name__ == "__main__":
    main()
