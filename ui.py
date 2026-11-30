"""JARVIS desktop UI -- frameless dark window with a reactive arc reactor.

Run this instead of jarvis.py to get the window. Launch it through
pythonw.exe (not python.exe) and no console appears; install_shortcut.ps1
builds a Desktop and Start Menu shortcut that does exactly that.

Threading model, which is the part that matters:

  Tkinter is not thread safe. Every widget call must happen on the thread
  that created the root window, and violating that does not raise -- it
  corrupts Tcl's interpreter state and hangs or crashes minutes later,
  somewhere unrelated.

  So the voice loop runs on a background thread and never touches a widget.
  It reports through emit(), which does nothing but push onto a Queue. The Tk
  thread drains that queue on a timer via root.after(). The queue is the only
  thing the two threads share, and Queue is already thread safe.

Canvas has no alpha channel, so every "glow" here is a solid colour
interpolated toward the background. Stacking a few interpolated rings from
dim to bright reads as a gradient at normal viewing distance.
"""

import math
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path

import config

BG = "#05080e"          # near-black with a blue cast
PANEL = "#0a1018"
ACCENT = "#22d3ee"      # cyan -- the primary reactor colour
ACCENT_DEEP = "#3b82f6" # blue -- outer glow
TEXT_DIM = "#4b6479"
TEXT = "#a5c9d8"
DANGER = "#f87171"

W, H = 520, 770        # taller than the reactor+transcript need, to fit the input row
REACTOR_H = 330

# Per-state visual tuning: (label, colour, base radius fraction, spin speed)
STATE_STYLE = {
    "BOOTING":   ("INITIALISING",           TEXT_DIM,    0.55, 0.6),
    "IDLE":      ("STANDBY",                ACCENT_DEEP, 0.55, 0.15),
    "LISTENING": ("LISTENING",              ACCENT,      0.62, 0.4),
    "THINKING":  ("PROCESSING",             ACCENT,      0.60, 2.4),
    "SPEAKING":  ("SPEAKING",               ACCENT,      0.66, 0.8),
    # Follow-up looks like listening but calmer, so a glance tells you
    # whether he is still in the conversation or has dropped to standby.
    "FOLLOW_UP": ("LISTENING · GO ON", ACCENT,      0.58, 0.3),
}


def mix(c1: str, c2: str, t: float) -> str:
    """Blend two #rrggbb colours. t=0 gives c1, t=1 gives c2."""
    t = max(0.0, min(1.0, t))
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(a, b))


class Reactor:
    """The animated arc reactor. Owns its canvas items and redraws in place.

    Items are created once and moved with coords()/itemconfig() rather than
    deleted and recreated each frame. Recreating them churns Tcl objects at
    30 fps and makes the window visibly stutter.
    """

    RINGS = 5      # concentric glow rings
    ARCS = 3       # rotating arc segments
    SPOKES = 12    # radial ticks

    def __init__(self, canvas: tk.Canvas):
        self.c = canvas
        self.angle = 0.0
        self.level = 0.0        # smoothed mic amplitude, 0..1
        self.pulse = 0.0        # free-running phase for the idle breathe
        self.state = "BOOTING"

        cx, cy = W / 2, REACTOR_H / 2
        self.cx, self.cy = cx, cy

        self.glow = [canvas.create_oval(0, 0, 0, 0, outline="", width=0)
                     for _ in range(self.RINGS)]
        self.spokes = [canvas.create_line(0, 0, 0, 0, fill=BG, width=2)
                       for _ in range(self.SPOKES)]
        self.arcs = [canvas.create_arc(0, 0, 0, 0, start=0, extent=48,
                                       style=tk.ARC, outline=BG, width=3)
                     for _ in range(self.ARCS)]
        self.ring = canvas.create_oval(0, 0, 0, 0, outline=ACCENT, width=2)
        self.core = canvas.create_oval(0, 0, 0, 0, outline="", fill=ACCENT)

    def set_state(self, state: str) -> None:
        self.state = state if state in STATE_STYLE else "IDLE"
        if self.state != "LISTENING":
            self.level = 0.0

    def set_level(self, value: float) -> None:
        # Exponential smoothing. Raw per-frame RMS is jittery enough that the
        # ring visibly buzzes; this keeps it responsive but not twitchy.
        self.level += (value - self.level) * 0.35

    def _circle(self, item, radius: float) -> None:
        self.c.coords(item, self.cx - radius, self.cy - radius,
                      self.cx + radius, self.cy + radius)

    def draw(self, dt: float) -> None:
        _label, colour, base_frac, spin = STATE_STYLE[self.state]
        self.angle = (self.angle + spin * dt * 90) % 360
        self.pulse += dt * (2.2 if self.state == "SPEAKING" else 1.1)

        unit = min(W, REACTOR_H) / 2
        breathe = 0.5 + 0.5 * math.sin(self.pulse)

        # Mic level drives the radius while listening; otherwise it breathes.
        if self.state == "LISTENING":
            radius = unit * (base_frac + 0.16 * self.level)
            intensity = 0.35 + 0.65 * self.level
        elif self.state == "SPEAKING":
            radius = unit * (base_frac + 0.05 * breathe)
            intensity = 0.6 + 0.4 * breathe
        elif self.state == "THINKING":
            radius = unit * base_frac
            intensity = 0.85
        else:
            radius = unit * (base_frac + 0.03 * breathe)
            intensity = 0.18 + 0.14 * breathe

        # Glow: rings from largest/dimmest to smallest/brightest. Each is a
        # solid colour blended toward BG, which fakes an alpha falloff.
        for i, item in enumerate(self.glow):
            t = (i + 1) / self.RINGS
            self._circle(item, radius * (1.0 + (1 - t) * 0.85))
            self.c.itemconfig(
                item,
                outline=mix(BG, mix(ACCENT_DEEP, colour, t), intensity * t * 0.9),
                width=max(1, int(10 * (1 - t) + 2)),
            )

        # Rotating arcs. Tk measures arc angles counter-clockwise from 3
        # o'clock, which is why this reads backwards from screen space.
        for i, item in enumerate(self.arcs):
            r = radius * (1.18 + i * 0.12)
            self._circle(item, r)
            self.c.itemconfig(
                item,
                start=(self.angle * (1 + i * 0.35)) % 360,
                outline=mix(BG, colour, intensity * (0.9 - i * 0.22)),
            )

        # Radial ticks, brightest at the top and fading around.
        for i, item in enumerate(self.spokes):
            a = math.radians(i * 360 / self.SPOKES - self.angle * 0.4)
            r0, r1 = radius * 0.72, radius * 0.92
            self.c.coords(item,
                          self.cx + math.cos(a) * r0, self.cy + math.sin(a) * r0,
                          self.cx + math.cos(a) * r1, self.cy + math.sin(a) * r1)
            fade = 0.35 + 0.65 * (0.5 + 0.5 * math.cos(a))
            self.c.itemconfig(item, fill=mix(BG, colour, intensity * fade * 0.8))

        self._circle(self.ring, radius)
        self.c.itemconfig(self.ring, outline=mix(BG, colour, min(1.0, intensity + 0.2)))

        self._circle(self.core, radius * (0.30 + 0.05 * breathe))
        self.c.itemconfig(self.core, fill=mix(BG, mix(colour, "#ffffff", 0.45),
                                              min(1.0, intensity + 0.25)))


class JarvisUI:
    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        # Typed messages, drained by the engine thread. Queue is the whole
        # synchronisation story between the Tk thread and the engine.
        self.text_queue: queue.Queue = queue.Queue()
        self.stop_flag = threading.Event()

        self.root = tk.Tk()
        self.root.title("JARVIS")
        self.root.configure(bg=BG)
        # Frameless. We draw our own title bar and handle dragging below.
        self.root.overrideredirect(True)
        self._center()
        self.root.attributes("-topmost", False)

        icon = Path(__file__).parent / "jarvis.ico"
        if icon.exists():
            try:
                self.root.iconbitmap(str(icon))
            except tk.TclError:
                pass  # iconbitmap is unreliable on overrideredirect windows

        self._build_titlebar()
        self._build_reactor()
        self._build_transcript()
        self._build_input()

        self.root.bind("<Escape>", lambda _e: self.close())
        # Ctrl-L focuses the box from anywhere; Escape inside it hands focus
        # back so the window shortcuts work again.
        self.root.bind("<Control-l>", lambda _e: self.entry.focus_set())

        self._last_tick = None
        self.root.after(16, self._animate)
        self.root.after(40, self._drain)
        self._start_engine()

    # -- layout ------------------------------------------------------------

    def _center(self) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{W}x{H}+{(sw - W) // 2}+{(sh - H) // 3}")

    def _build_titlebar(self) -> None:
        bar = tk.Frame(self.root, bg=BG, height=34)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        tk.Label(bar, text="J A R V I S", bg=BG, fg=ACCENT,
                 font=("Consolas", 11, "bold")).pack(side="left", padx=16)

        for label, cmd in (("✕", self.close), ("–", self.minimize)):
            btn = tk.Label(bar, text=label, bg=BG, fg=TEXT_DIM,
                           font=("Consolas", 12), cursor="hand2")
            btn.pack(side="right", padx=(0, 14 if label == "✕" else 0))
            btn.bind("<Button-1>", lambda _e, c=cmd: c())
            btn.bind("<Enter>", lambda e: e.widget.config(fg=ACCENT))
            btn.bind("<Leave>", lambda e: e.widget.config(fg=TEXT_DIM))

        # Frameless windows get no OS drag, so implement it: record the
        # click offset, then move the window by the pointer delta.
        def press(event):
            self._drag = (event.x_root - self.root.winfo_x(),
                          event.y_root - self.root.winfo_y())

        def drag(event):
            dx, dy = self._drag
            self.root.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")

        for widget in (bar, *bar.winfo_children()):
            if isinstance(widget, tk.Label) and widget.cget("text") in ("✕", "–"):
                continue
            widget.bind("<Button-1>", press, add="+")
            widget.bind("<B1-Motion>", drag, add="+")

    def _build_reactor(self) -> None:
        self.canvas = tk.Canvas(self.root, width=W, height=REACTOR_H,
                                bg=BG, highlightthickness=0)
        self.canvas.pack()
        self.reactor = Reactor(self.canvas)

        self.status = tk.Label(self.root, text="INITIALISING", bg=BG, fg=TEXT_DIM,
                               font=("Consolas", 13, "bold"))
        self.status.pack(pady=(0, 2))
        self.hint = tk.Label(self.root, text="", bg=BG, fg=TEXT_DIM,
                             font=("Consolas", 9))
        self.hint.pack(pady=(0, 10))

    def _build_transcript(self) -> None:
        wrap = tk.Frame(self.root, bg=PANEL)
        wrap.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        self.log = tk.Text(wrap, bg=PANEL, fg=TEXT, bd=0, wrap="word",
                           font=("Consolas", 10), padx=14, pady=12,
                           insertwidth=0, highlightthickness=0)
        self.log.pack(side="left", fill="both", expand=True)
        scroll = tk.Scrollbar(wrap, command=self.log.yview, width=8,
                              bg=PANEL, troughcolor=PANEL, bd=0,
                              highlightthickness=0, activebackground=ACCENT_DEEP)
        scroll.pack(side="right", fill="y")
        self.log.config(yscrollcommand=scroll.set)

        self.log.tag_config("you", foreground="#e2e8f0")
        self.log.tag_config("jarvis", foreground=ACCENT)
        self.log.tag_config("info", foreground=TEXT_DIM)
        self.log.tag_config("tool", foreground="#a78bfa")
        self.log.tag_config("alert", foreground="#fbbf24")   # proactive, not a reply
        self.log.tag_config("error", foreground=DANGER)
        self.log.config(state="disabled")

    def _build_input(self) -> None:
        """Text box for typing to JARVIS instead of speaking."""
        wrap = tk.Frame(self.root, bg=PANEL)
        wrap.pack(fill="x", padx=18, pady=(0, 18))

        tk.Label(wrap, text="›", bg=PANEL, fg=ACCENT,
                 font=("Consolas", 13, "bold")).pack(side="left", padx=(12, 4))

        self.entry = tk.Entry(
            wrap, bg=PANEL, fg=TEXT, bd=0, font=("Consolas", 11),
            insertbackground=ACCENT,      # the caret
            highlightthickness=0, relief="flat",
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=10, padx=(0, 12))
        self.entry.bind("<Return>", self._submit_text)
        self.entry.bind("<Escape>", lambda _e: self.root.focus_set())

        # Placeholder. Tk has no native one, so it is a real value that gets
        # cleared on focus and restored when the box is left empty.
        self._placeholder = "type to Jarvis…"
        self._show_placeholder()
        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", lambda _e: self._show_placeholder())

    def _show_placeholder(self) -> None:
        if not self.entry.get():
            self._placeholder_on = True
            self.entry.insert(0, self._placeholder)
            self.entry.config(fg=TEXT_DIM)

    def _clear_placeholder(self, _event=None) -> None:
        if getattr(self, "_placeholder_on", False):
            self._placeholder_on = False
            self.entry.delete(0, "end")
            self.entry.config(fg=TEXT)

    def _submit_text(self, _event=None) -> None:
        if getattr(self, "_placeholder_on", False):
            return
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        # Hand it to the engine thread. It is picked up within ~80 ms even
        # when the engine is blocked waiting for the wake word.
        self.text_queue.put(text)

    # -- event plumbing ----------------------------------------------------

    def _start_engine(self) -> None:
        """Run the voice loop on a background thread.

        emit() and on_level() are called from that thread and must not touch
        Tk -- they only push onto the queue, which _drain() reads on the Tk
        thread.
        """
        import jarvis

        def emit(kind, payload):
            self.events.put((kind, payload))

        def on_level(value):
            self.events.put(("level", value))

        def run():
            try:
                jarvis.run_voice_loop(
                    emit=emit,
                    on_level=on_level,
                    should_stop=self.stop_flag.is_set,
                    text_queue=self.text_queue,
                )
            except Exception as exc:
                self.events.put(("error", f"engine stopped: {exc}"))

        self.engine = threading.Thread(target=run, daemon=True)
        self.engine.start()

    def _drain(self) -> None:
        """Pull everything queued and apply it to the widgets. Tk thread only."""
        try:
            while True:
                kind, payload = self.events.get_nowait()

                if kind == "level":
                    self.reactor.set_level(payload)
                elif kind == "state":
                    self.reactor.set_state(payload)
                    label, colour, *_ = STATE_STYLE.get(
                        payload, STATE_STYLE["IDLE"])
                    self.status.config(text=label, fg=colour)
                    hints = {
                        "IDLE": 'say "Jarvis"',
                        "FOLLOW_UP": "no wake word needed",
                    }
                    self.hint.config(text=hints.get(payload, ""))
                elif kind == "you":
                    self._append(f"you      {payload}", "you")
                elif kind == "jarvis":
                    self._append(f"jarvis   {payload}", "jarvis")
                elif kind == "alert":
                    self._append(f"  ▲      {payload}", "alert")
                elif kind == "tool":
                    self._append(f"  ·      {payload}", "tool")
                elif kind == "tool_result":
                    self._append(f"         {payload}", "info")
                elif kind == "error":
                    self._append(f"         {payload}", "error")
                else:
                    self._append(f"         {payload}", "info")
        except queue.Empty:
            pass
        self.root.after(40, self._drain)

    def _append(self, line: str, tag: str) -> None:
        self.log.config(state="normal")
        self.log.insert("end", line + "\n", tag)
        self.log.see("end")
        self.log.config(state="disabled")

    def _animate(self) -> None:
        import time

        now = time.monotonic()
        dt = 0.033 if self._last_tick is None else min(now - self._last_tick, 0.1)
        self._last_tick = now
        self.reactor.draw(dt)
        self.root.after(16, self._animate)  # ~60 fps

    # -- window controls ---------------------------------------------------

    def minimize(self) -> None:
        # overrideredirect windows cannot iconify normally on Windows; drop
        # the override, iconify, and restore it when the window is remapped.
        self.root.overrideredirect(False)
        self.root.iconify()
        self.root.bind("<Map>", self._restore)

    def _restore(self, _event=None) -> None:
        self.root.unbind("<Map>")
        self.root.overrideredirect(True)

    def close(self) -> None:
        self.stop_flag.set()
        self.root.destroy()
        # The engine thread is a daemon and may be blocked in a mic read, so
        # it cannot be joined cleanly. Exiting the process releases the device.
        sys.exit(0)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    import setup

    if not setup.is_complete():
        # The window is useless without a brain, and a dialog box cannot walk
        # someone through setup. Point them at the wizard, which can.
        import tkinter.messagebox as mb

        tk.Tk().withdraw()
        mb.showinfo(
            "JARVIS - setup needed",
            "JARVIS has not been set up yet.\n\n"
            "Open a terminal in this folder and run:\n\n"
            "    python setup.py\n\n"
            "It takes about a minute.")
        sys.exit(1)
    JarvisUI().run()
