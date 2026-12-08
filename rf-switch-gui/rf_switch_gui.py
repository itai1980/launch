"""
RF Switch Controller
====================
GUI for Mini-Circuits MSP2TA-18-12D+ SPDT absorptive switches driven by
NI USB-6501 digital lines -> 8-channel relay module -> 12 V -> switch pin 1(+)/2(-).

Switch logic (from the switch label):
    0 V   (relay off)  ->  IN-J1,  J2 terminated (T2)     [power-off default]
    +12 V (relay on)   ->  IN-J2,  J1 terminated (T1)

Runs in SIMULATION mode automatically if nidaqmx / the NI device is missing.
Settings are stored in rf_switch_config.json next to this script.
"""

import json
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox, ttk

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rf_switch_config.json")

DEFAULT_CONFIG = {
    "device": "Dev1",
    # Most cheap opto-isolated relay boards energise the relay when IN is LOW.
    "active_low": True,
    "simulate": False,
    "switches": [
        {"name": f"Switch {i + 1}", "line": f"port0/line{i}", "enabled": i < 4}
        for i in range(8)
    ],
}

J1, J2 = "J1", "J2"

# Colours
BG = "#1e2229"
CARD = "#2a2f38"
FG = "#e6e6e6"
MUTED = "#8a919c"
C_J1 = "#3b82f6"   # blue  (matches the blue mark on J1)
C_J2 = "#f97316"   # orange (matches the orange mark on J2)
C_IN = "#22c55e"   # green (matches the green mark on IN)
C_TERM = "#6b7280"
C_ERR = "#ef4444"


# --------------------------------------------------------------------------- #
# Hardware back-end
# --------------------------------------------------------------------------- #
class DioBackend:
    """Writes the relay states to the NI USB-6501 (or simulates it)."""

    def __init__(self, device, lines, active_low, simulate):
        self.device = device
        self.lines = lines
        self.active_low = active_low
        self.simulate = simulate
        self.task = None
        self.error = None
        if not simulate:
            self._open()

    def _open(self):
        try:
            import nidaqmx
            from nidaqmx.constants import LineGrouping
        except ImportError:
            self.error = "nidaqmx is not installed (pip install nidaqmx) - running in simulation."
            self.simulate = True
            return
        try:
            self.task = nidaqmx.Task()
            chans = ",".join(f"{self.device}/{ln}" for ln in self.lines)
            self.task.do_channels.add_do_chan(chans, line_grouping=LineGrouping.CHAN_PER_LINE)
            self.task.start()
        except Exception as exc:  # DaqError, missing driver, missing device ...
            self.error = f"Could not open {self.device}: {exc}\nRunning in simulation."
            self.close()
            self.simulate = True

    def write(self, relay_states):
        """relay_states: list of bool, True = relay energised (= +12 V = IN-J2)."""
        levels = [bool(s) != self.active_low for s in relay_states]
        if self.simulate or self.task is None:
            return levels
        self.task.write(levels if len(levels) > 1 else levels[0])
        return levels

    def close(self):
        if self.task is not None:
            try:
                self.task.close()
            except Exception:
                pass
            self.task = None

    @staticmethod
    def list_devices():
        try:
            import nidaqmx.system
            return [d.name for d in nidaqmx.system.System.local().devices]
        except Exception:
            return []


# --------------------------------------------------------------------------- #
# Config helpers
# --------------------------------------------------------------------------- #
def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
            for k, v in DEFAULT_CONFIG.items():
                cfg.setdefault(k, v)
            return cfg
        except Exception as exc:
            messagebox.showwarning("Config", f"Could not read config, using defaults:\n{exc}")
    return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# One switch card
# --------------------------------------------------------------------------- #
class SwitchCard(tk.Frame):
    W, H = 230, 120

    def __init__(self, master, index, sw_cfg, on_select, on_rename):
        super().__init__(master, bg=CARD, padx=10, pady=8,
                         highlightthickness=1, highlightbackground="#3a404b")
        self.index = index
        self.cfg = sw_cfg
        self.on_select = on_select
        self.on_rename = on_rename
        self.state = J1

        top = tk.Frame(self, bg=CARD)
        top.pack(fill="x")
        self.name_lbl = tk.Label(top, text=sw_cfg["name"], bg=CARD, fg=FG,
                                 font=("Segoe UI", 12, "bold"), cursor="hand2")
        self.name_lbl.pack(side="left")
        self.name_lbl.bind("<Double-Button-1>", self._rename)
        tk.Label(top, text=f"[{index + 1}]  {sw_cfg['line']}", bg=CARD, fg=MUTED,
                 font=("Consolas", 9)).pack(side="right")

        self.canvas = tk.Canvas(self, width=self.W, height=self.H, bg=CARD,
                                highlightthickness=0, cursor="hand2")
        self.canvas.pack(pady=4)
        self.canvas.bind("<Button-1>", lambda e: self.on_select(self.index, None))

        btns = tk.Frame(self, bg=CARD)
        btns.pack(fill="x")
        self.b1 = tk.Button(btns, text="IN → J1", width=10, relief="flat",
                            font=("Segoe UI", 10, "bold"),
                            command=lambda: self.on_select(self.index, J1))
        self.b2 = tk.Button(btns, text="IN → J2", width=10, relief="flat",
                            font=("Segoe UI", 10, "bold"),
                            command=lambda: self.on_select(self.index, J2))
        self.b1.pack(side="left", expand=True, padx=2)
        self.b2.pack(side="right", expand=True, padx=2)

        self.status = tk.Label(self, text="", bg=CARD, fg=MUTED, font=("Segoe UI", 9))
        self.status.pack(fill="x", pady=(4, 0))
        self.set_state(J1, line_level=None)

    def _rename(self, _evt=None):
        win = tk.Toplevel(self)
        win.title("Rename switch")
        win.configure(bg=BG)
        win.transient(self.winfo_toplevel())
        var = tk.StringVar(value=self.cfg["name"])
        ent = tk.Entry(win, textvariable=var, width=28, font=("Segoe UI", 11))
        ent.pack(padx=12, pady=12)
        ent.select_range(0, "end")
        ent.focus_set()

        def ok(_e=None):
            name = var.get().strip()
            if name:
                self.cfg["name"] = name
                self.name_lbl.config(text=name)
                self.on_rename()
            win.destroy()

        ent.bind("<Return>", ok)
        tk.Button(win, text="OK", width=10, command=ok).pack(pady=(0, 12))

    def set_state(self, state, line_level):
        self.state = state
        on1 = state == J1
        self.b1.config(bg=C_J1 if on1 else "#3a404b", fg="white" if on1 else MUTED,
                       activebackground=C_J1)
        self.b2.config(bg=C_J2 if not on1 else "#3a404b", fg="white" if not on1 else MUTED,
                       activebackground=C_J2)
        relay = "ON (+12 V)" if not on1 else "OFF (0 V)"
        lvl = "" if line_level is None else f"   line={'HIGH' if line_level else 'LOW'}"
        self.status.config(text=f"Relay {relay}{lvl}")
        self._draw()

    def _draw(self):
        c = self.canvas
        c.delete("all")
        x_in, y_mid = 30, self.H // 2
        x_out = self.W - 55
        y1, y2 = 25, self.H - 25
        # Ports
        c.create_oval(x_in - 7, y_mid - 7, x_in + 7, y_mid + 7, outline=C_IN, width=3)
        c.create_text(x_in, y_mid + 20, text="IN", fill=C_IN, font=("Segoe UI", 9, "bold"))
        for y, name, col in ((y1, "J1", C_J1), (y2, "J2", C_J2)):
            active = (name == self.state)
            c.create_oval(x_out - 7, y - 7, x_out + 7, y + 7,
                          outline=col if active else C_TERM, width=3)
            c.create_text(x_out + 22, y, text=name, fill=col if active else C_TERM,
                          font=("Segoe UI", 10, "bold"))
            if not active:  # draw 50 ohm termination to ground
                tx = x_out - 30
                c.create_line(x_out - 7, y, tx, y, fill=C_TERM, width=2)
                c.create_line(tx, y, tx, y + (8 if y == y1 else -8), fill=C_TERM, width=2)
                c.create_text(tx - 14, y, text="50Ω", fill=C_TERM, font=("Segoe UI", 8))
        # Active arm
        yt = y1 if self.state == J1 else y2
        col = C_J1 if self.state == J1 else C_J2
        c.create_line(x_in + 7, y_mid, x_out - 8, yt, fill=col, width=4, capstyle="round")


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("RF Switch Controller - MSP2TA-18-12D+ / NI USB-6501")
        self.configure(bg=BG)
        self.minsize(560, 420)
        self.cfg = load_config()
        self.backend = None
        self.cards = []
        self.states = []
        self._build_toolbar()
        self.grid_frame = tk.Frame(self, bg=BG)
        self.grid_frame.pack(fill="both", expand=True, padx=10, pady=6)
        self._build_log()
        self._connect()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---- UI ---------------------------------------------------------------
    def _build_toolbar(self):
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=10, pady=(10, 0))

        tk.Label(bar, text="Device:", bg=BG, fg=FG).pack(side="left")
        self.dev_var = tk.StringVar(value=self.cfg["device"])
        devs = DioBackend.list_devices()
        self.dev_combo = ttk.Combobox(bar, textvariable=self.dev_var, width=10,
                                      values=devs or [self.cfg["device"]])
        self.dev_combo.pack(side="left", padx=(4, 10))

        self.al_var = tk.BooleanVar(value=self.cfg["active_low"])
        tk.Checkbutton(bar, text="Active-LOW relays", variable=self.al_var, bg=BG, fg=FG,
                       selectcolor=CARD, activebackground=BG, activeforeground=FG
                       ).pack(side="left")
        self.sim_var = tk.BooleanVar(value=self.cfg["simulate"])
        tk.Checkbutton(bar, text="Simulate", variable=self.sim_var, bg=BG, fg=FG,
                       selectcolor=CARD, activebackground=BG, activeforeground=FG
                       ).pack(side="left", padx=6)
        tk.Button(bar, text="Connect", command=self._connect).pack(side="left", padx=4)
        tk.Button(bar, text="Switches…", command=self._edit_switches).pack(side="left", padx=4)

        self.conn_lbl = tk.Label(bar, text="", bg=BG, font=("Segoe UI", 10, "bold"))
        self.conn_lbl.pack(side="right")

        bar2 = tk.Frame(self, bg=BG)
        bar2.pack(fill="x", padx=10, pady=(6, 0))
        tk.Button(bar2, text="All → J1 (safe / 0 V)", bg=C_J1, fg="white", relief="flat",
                  command=lambda: self._set_all(J1)).pack(side="left", padx=(0, 4))
        tk.Button(bar2, text="All → J2", bg=C_J2, fg="white", relief="flat",
                  command=lambda: self._set_all(J2)).pack(side="left", padx=4)
        tk.Label(bar2, text="Keys 1-8 toggle a switch · double-click a name to rename",
                 bg=BG, fg=MUTED).pack(side="right")

    def _build_log(self):
        frm = tk.Frame(self, bg=BG)
        frm.pack(fill="x", padx=10, pady=(0, 10))
        self.log = tk.Text(frm, height=6, bg="#14171c", fg=FG, font=("Consolas", 9),
                           relief="flat", state="disabled")
        self.log.pack(fill="x")

    def _log(self, msg, err=False):
        self.log.config(state="normal")
        self.log.insert("end", f"{time.strftime('%H:%M:%S')}  {msg}\n", ("err",) if err else ())
        self.log.tag_config("err", foreground=C_ERR)
        self.log.see("end")
        self.log.config(state="disabled")

    def _build_cards(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.cards = []
        for k in range(1, 10):
            self.unbind(str(k))
        enabled = [(i, s) for i, s in enumerate(self.cfg["switches"]) if s.get("enabled", True)]
        cols = 4 if len(enabled) > 4 else max(1, len(enabled))
        for n, (i, sw) in enumerate(enabled):
            card = SwitchCard(self.grid_frame, i, sw, self._select, lambda: save_config(self.cfg))
            card.grid(row=n // cols, column=n % cols, padx=6, pady=6, sticky="n")
            self.cards.append(card)
            if i < 9:
                self.bind(str(i + 1), lambda e, idx=i: self._select(idx, None))

    # ---- Hardware ---------------------------------------------------------
    def _connect(self):
        if self.backend:
            self.backend.close()
        self.cfg["device"] = self.dev_var.get().strip() or "Dev1"
        self.cfg["active_low"] = self.al_var.get()
        self.cfg["simulate"] = self.sim_var.get()
        save_config(self.cfg)

        lines = [s["line"] for s in self.cfg["switches"]]
        self.backend = DioBackend(self.cfg["device"], lines, self.cfg["active_low"],
                                  self.cfg["simulate"])
        if self.backend.error:
            self._log(self.backend.error, err=True)
        if self.backend.simulate:
            self.conn_lbl.config(text="● SIMULATION", fg="#eab308")
        else:
            self.conn_lbl.config(text=f"● {self.cfg['device']} connected", fg=C_IN)
            self._log(f"Connected to {self.cfg['device']} ({len(lines)} lines, "
                      f"{'active-LOW' if self.cfg['active_low'] else 'active-HIGH'})")
        # Safe start: every switch to J1 (relays released, 0 V on the switch)
        self.states = [J1] * len(self.cfg["switches"])
        self._build_cards()
        self._apply("Init: all switches → J1")

    def _apply(self, what):
        relays = [s == J2 for s in self.states]
        try:
            levels = self.backend.write(relays)
        except Exception as exc:
            self._log(f"WRITE FAILED: {exc}", err=True)
            messagebox.showerror("DAQ error", str(exc))
            return False
        for card in self.cards:
            card.set_state(self.states[card.index], levels[card.index])
        self._log(what)
        return True

    def _select(self, idx, state):
        old = self.states[idx]
        new = state or (J2 if old == J1 else J1)
        if new == old:
            return
        self.states[idx] = new
        name = self.cfg["switches"][idx]["name"]
        if not self._apply(f"{name}: IN → {new}"):
            self.states[idx] = old

    def _set_all(self, state):
        old = list(self.states)
        for card in self.cards:
            self.states[card.index] = state
        if not self._apply(f"All switches → {state}"):
            self.states = old

    # ---- Switch list editor ----------------------------------------------
    def _edit_switches(self):
        win = tk.Toplevel(self)
        win.title("Switches / DIO lines")
        win.configure(bg=BG, padx=12, pady=12)
        win.transient(self)
        hdr = ("Use", "Name", "DIO line (e.g. port0/line3)")
        for c, h in enumerate(hdr):
            tk.Label(win, text=h, bg=BG, fg=MUTED).grid(row=0, column=c, sticky="w", padx=4)
        rows = []
        for r, sw in enumerate(self.cfg["switches"], start=1):
            en = tk.BooleanVar(value=sw.get("enabled", True))
            nm = tk.StringVar(value=sw["name"])
            ln = tk.StringVar(value=sw["line"])
            tk.Checkbutton(win, variable=en, bg=BG, selectcolor=CARD,
                           activebackground=BG).grid(row=r, column=0)
            tk.Entry(win, textvariable=nm, width=20).grid(row=r, column=1, padx=4, pady=2)
            tk.Entry(win, textvariable=ln, width=18).grid(row=r, column=2, padx=4, pady=2)
            rows.append((en, nm, ln))

        def save():
            for sw, (en, nm, ln) in zip(self.cfg["switches"], rows):
                sw["enabled"] = en.get()
                sw["name"] = nm.get().strip() or sw["name"]
                sw["line"] = ln.get().strip() or sw["line"]
            save_config(self.cfg)
            win.destroy()
            self._connect()

        tk.Button(win, text="Save & reconnect", command=save).grid(
            row=len(rows) + 1, column=0, columnspan=3, pady=(10, 0))

    # ---- Exit ---------------------------------------------------------------
    def _on_close(self):
        if any(s == J2 for s in self.states):
            ans = messagebox.askyesnocancel(
                "Exit", "Return all switches to J1 (release all relays) before exiting?")
            if ans is None:
                return
            if ans:
                self._set_all(J1)
        if self.backend:
            self.backend.close()
        self.destroy()


if __name__ == "__main__":
    if "--simulate" in sys.argv:
        cfg = load_config() if os.path.exists(CONFIG_PATH) else dict(DEFAULT_CONFIG)
        cfg["simulate"] = True
        save_config(cfg)
    App().mainloop()
