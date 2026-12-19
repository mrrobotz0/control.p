#!/usr/bin/env python3
"""
Control Móvil: controla móviles y tabletas Android conectados por USB.

Requisitos:
  - Python 3.8 o superior (tkinter viene incluido)
  - adb y scrcpy (https://github.com/Genymobile/scrcpy)
      Windows: descomprime scrcpy-win64 en la misma carpeta que este archivo
      Mac:     brew install scrcpy android-platform-tools
      Linux:   sudo apt install scrcpy adb
  - En el móvil: Ajustes > Opciones de desarrollador > Depuración USB activada
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import queue
import base64
import io
import math
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import tkinter.font as tkfont

try:  # Opcional: si está Pillow, las vistas previas son más nítidas y ligeras
    from PIL import Image, ImageTk
except Exception:
    Image = ImageTk = None

APP_NAME = "Control Móvil"
SCRIPT_DIR = Path(sys.argv[0]).resolve().parent
OUT_DIR = Path.home() / "Pictures" / "ControlMovil"
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WIN else 0

# Colores
BG = "#17181c"
PANEL = "#22242b"
PANEL2 = "#2c2f38"
ACCENT = "#4f8cff"
ACCENT_HOVER = "#6a9fff"
TEXT = "#e9e9ee"
MUTED = "#9a9caa"
OK = "#3ecf8e"
WARN = "#f5b041"
ERR = "#ff6b6b"

QUALITY = {
    "Máxima calidad": {"size": 0, "bitrate": "16M"},
    "Equilibrada": {"size": 1600, "bitrate": "8M"},
    "Más fluida": {"size": 1024, "bitrate": "4M"},
}

KEYS = [
    ("◀  Atrás", "4"),
    ("●  Inicio", "3"),
    ("▢  Recientes", "187"),
    ("⏻  Bloquear", "26"),
    ("－ Volumen", "25"),
    ("＋ Volumen", "24"),
    ("✕  Silencio", "164"),
]

STATE_TEXT = {
    "device": "Conectado",
    "unauthorized": "Acepta en el móvil",
    "offline": "Sin conexión",
    "recovery": "Modo recovery",
    "bootloader": "Modo bootloader",
}


# Utilidades

def find_tool(name):
    """Busca adb/scrcpy junto al programa, en subcarpetas scrcpy* o en el PATH."""
    exe = name + (".exe" if IS_WIN else "")
    candidates = [SCRIPT_DIR / exe]
    candidates += [d / exe for d in sorted(SCRIPT_DIR.glob("scrcpy*")) if d.is_dir()]
    for c in candidates:
        if c.is_file():
            return str(c)
    found = shutil.which(name)
    if found:
        return found
    if IS_MAC:  # Homebrew a veces no está en el PATH de apps gráficas
        for p in ("/opt/homebrew/bin", "/usr/local/bin"):
            if (Path(p) / name).is_file():
                return str(Path(p) / name)
    return None


def run(args, timeout=15, binary=False):
    """Ejecuta un comando y devuelve (codigo, salida, error)."""
    empty = b"" if binary else ""
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout,
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 1, empty, "Tardó demasiado en responder"
    except (FileNotFoundError, OSError) as e:
        return 1, empty, str(e)
    out = r.stdout if binary else r.stdout.decode("utf-8", "replace")
    return r.returncode, out, r.stderr.decode("utf-8", "replace").strip()


def parse_devices(text):
    devices = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        for p in parts[2:]:
            if p.startswith("model:"):
                model = p[6:].replace("_", " ")
        devices[serial] = {"state": state, "model": model or serial}
    return devices


def open_path(path):
    path = str(path)
    try:
        if IS_WIN:
            os.startfile(path)  # noqa
        elif IS_MAC:
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def stamp():
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


# Aplicación

class App:
    def __init__(self, root):
        self.root = root
        self.adb = find_tool("adb")
        self.scrcpy = find_tool("scrcpy")
        self.devices = {}
        self.selected = None
        self.mirrors = {}
        self.ui_q = queue.Queue()
        self.busy = 0
        self.running = True
        self.device_widgets = []
        self.screen_widgets = []

        root.title(APP_NAME)
        root.configure(bg=BG)
        root.minsize(1080, 640)
        root.geometry("1140x700")

        self._setup_style()
        self._build()
        self._update_enabled()
        root.after(30, self._drain)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        if not self.adb:
            root.after(200, self._show_missing)
            self.status("No se encuentra adb, mira las instrucciones", "err")
        else:
            if not self.scrcpy:
                self.status("Falta scrcpy: los botones funcionan, pero no podrás ver la pantalla", "warn")
            else:
                self.status("Conecta un móvil o tableta por USB")
            threading.Thread(target=self._poll_loop, daemon=True).start()

    # Estilo
    def _setup_style(self):
        base = tkfont.nametofont("TkDefaultFont")
        family = "Segoe UI" if IS_WIN else base.actual("family")
        base.configure(family=family, size=10)
        tkfont.nametofont("TkTextFont").configure(family=family, size=10)
        self.f_title = (family, 16, "bold")
        self.f_big = (family, 12, "bold")
        self.f_small = (family, 9)

        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL2,
                    bordercolor=PANEL2, lightcolor=PANEL2, darkcolor=PANEL2,
                    troughcolor=PANEL, focuscolor=ACCENT)
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=TEXT)
        s.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=self.f_small)
        s.configure("Head.TLabel", background=PANEL, foreground=TEXT, font=self.f_big)
        s.configure("Title.TLabel", background=BG, foreground=TEXT, font=self.f_title)

        s.configure("TButton", background=PANEL2, foreground=TEXT, borderwidth=0,
                    padding=(12, 8), relief="flat")
        s.map("TButton",
              background=[("disabled", PANEL), ("pressed", ACCENT), ("active", "#383c48")],
              foreground=[("disabled", "#5a5d68")])
        s.configure("Accent.TButton", background=ACCENT, foreground="white",
                    font=self.f_big, padding=(16, 12))
        s.map("Accent.TButton",
              background=[("disabled", PANEL2), ("pressed", "#3a74e0"), ("active", ACCENT_HOVER)],
              foreground=[("disabled", "#5a5d68")])
        s.configure("Spy.TButton", background="#2a2140", foreground="#c9a7ff",
                    font=self.f_big, padding=(16, 12))
        s.map("Spy.TButton",
              background=[("disabled", PANEL2), ("pressed", "#3a2b5c"), ("active", "#352a52")],
              foreground=[("disabled", "#5a5d68")])
        s.configure("Danger.TButton", background=PANEL2, foreground=ERR)
        s.map("Danger.TButton", background=[("disabled", PANEL), ("active", "#4a2b2f")],
              foreground=[("disabled", "#5a5d68")])

        s.configure("TCheckbutton", background=PANEL, foreground=TEXT)
        s.map("TCheckbutton", background=[("active", PANEL)],
              foreground=[("disabled", "#5a5d68")],
              indicatorcolor=[("selected", ACCENT), ("!selected", PANEL2)])
        s.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                    foreground=TEXT, arrowcolor=TEXT, padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL2)],
              foreground=[("readonly", TEXT)], selectbackground=[("readonly", PANEL2)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        s.configure("TEntry", fieldbackground=PANEL2, foreground=TEXT,
                    insertcolor=TEXT, padding=7)

        s.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=TEXT, rowheight=34, borderwidth=0)
        s.map("Treeview", background=[("selected", ACCENT)],
              foreground=[("selected", "white")])
        s.configure("Treeview.Heading", background=PANEL2, foreground=MUTED,
                    relief="flat", padding=6)
        s.map("Treeview.Heading", background=[("active", PANEL2)])
        s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL,
                    thickness=4)

    # Interfaz
    def _card(self, parent, title):
        f = ttk.Frame(parent, style="Panel.TFrame", padding=14)
        ttk.Label(f, text=title, style="Head.TLabel").pack(anchor="w", pady=(0, 10))
        return f

    def _build(self):
        top = ttk.Frame(self.root, padding=(18, 14, 18, 6))
        top.pack(fill="x")
        ttk.Label(top, text="📱  " + APP_NAME, style="Title.TLabel").pack(side="left")
        self.btn_all = ttk.Button(top, text="▦   Todas las pantallas",
                                  command=self.open_multiview)
        self.btn_all.pack(side="right")
        self.multiview = None

        body = ttk.Frame(self.root, padding=(18, 8, 18, 8))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=0, minsize=320)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # Columna izquierda: dispositivos e información
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)

        devcard = self._card(left, "Dispositivos")
        devcard.grid(row=0, column=0, sticky="nsew")
        self.tree = ttk.Treeview(devcard, columns=("estado",), show="tree headings",
                                 selectmode="browse", height=6)
        self.tree.heading("#0", text="Dispositivo", anchor="w")
        self.tree.heading("estado", text="Estado", anchor="w")
        self.tree.column("#0", width=140)
        self.tree.column("estado", width=140)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.tag_configure("ok", foreground=OK)
        self.tree.tag_configure("warn", foreground=WARN)
        self.tree_hint = ttk.Label(
            devcard, style="Muted.TLabel", justify="left", wraplength=280,
            text="No hay nada conectado.\n\n1. Conecta el móvil o la tableta por USB.\n"
                 "2. Activa Ajustes > Opciones de desarrollador > Depuración USB.\n"
                 "3. Acepta el aviso «¿Permitir depuración USB?» en la pantalla.")
        self.tree_hint.pack(fill="x", pady=(10, 0))

        infocard = self._card(left, "Información")
        infocard.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.info = {}
        for key, label in (("modelo", "Modelo"), ("android", "Android"),
                           ("bateria", "Batería"), ("pantalla", "Pantalla")):
            row = ttk.Frame(infocard, style="Panel.TFrame")
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label, style="Muted.TLabel", width=10).pack(side="left")
            v = ttk.Label(row, text="–", style="Panel.TLabel")
            v.pack(side="left")
            self.info[key] = v

        # Columna derecha: acciones
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.columnconfigure(1, weight=1)

        # Pantalla
        scr = self._card(right, "Pantalla")
        scr.grid(row=0, column=0, columnspan=2, sticky="ew")
        mrow = ttk.Frame(scr, style="Panel.TFrame")
        mrow.pack(fill="x")
        self.btn_mirror = ttk.Button(mrow, text="▶   Ver y controlar la pantalla",
                                     style="Accent.TButton", command=self.mirror)
        self.btn_mirror.pack(side="left", fill="x", expand=True)
        self.btn_spy = ttk.Button(mrow, text="🕶   Modo espía", style="Spy.TButton",
                                  command=lambda: self.mirror(spy=True))
        self.btn_spy.pack(side="left", padx=(8, 0))
        self.screen_widgets += [self.btn_mirror, self.btn_spy]

        opts = ttk.Frame(scr, style="Panel.TFrame")
        opts.pack(fill="x", pady=(12, 0))
        ttk.Label(opts, text="Calidad", style="Panel.TLabel").pack(side="left")
        self.v_quality = tk.StringVar(value="Equilibrada")
        cq = ttk.Combobox(opts, textvariable=self.v_quality, values=list(QUALITY),
                          state="readonly", width=15)
        cq.pack(side="left", padx=(6, 16))
        ttk.Label(opts, text="FPS", style="Panel.TLabel").pack(side="left")
        self.v_fps = tk.StringVar(value="60")
        cf = ttk.Combobox(opts, textvariable=self.v_fps, values=["30", "60", "90", "120"],
                          state="readonly", width=5)
        cf.pack(side="left", padx=(6, 0))

        checks = ttk.Frame(scr, style="Panel.TFrame")
        checks.pack(fill="x", pady=(10, 0))
        self.v_audio = tk.BooleanVar(value=True)
        self.v_off = tk.BooleanVar(value=False)
        self.v_awake = tk.BooleanVar(value=True)
        self.v_top = tk.BooleanVar(value=False)
        for text, var in (("Sonido en el PC", self.v_audio),
                          ("Apagar pantalla del móvil", self.v_off),
                          ("Mantener despierto", self.v_awake),
                          ("Siempre encima", self.v_top)):
            ttk.Checkbutton(checks, text=text, variable=var).pack(side="left", padx=(0, 14))

        row = ttk.Frame(scr, style="Panel.TFrame")
        row.pack(fill="x", pady=(12, 0))
        b1 = ttk.Button(row, text="📷  Captura de pantalla", command=self.screenshot)
        b1.pack(side="left", expand=True, fill="x", padx=(0, 6))
        b2 = ttk.Button(row, text="⏺  Ver y grabar en vídeo", command=lambda: self.mirror(record=True))
        b2.pack(side="left", expand=True, fill="x", padx=6)
        b4 = ttk.Button(row, text="🖥  Segunda pantalla", command=self.second_screen)
        b4.pack(side="left", expand=True, fill="x", padx=6)
        b3 = ttk.Button(row, text="📁  Carpeta", command=self.open_folder)
        b3.pack(side="left", expand=True, fill="x", padx=(6, 0))
        self.device_widgets.append(b1)
        self.screen_widgets += [b2, b4]

        # Botones del móvil
        keys = self._card(right, "Botones del móvil")
        keys.grid(row=1, column=0, sticky="nsew", pady=(12, 0), padx=(0, 6))
        grid = ttk.Frame(keys, style="Panel.TFrame")
        grid.pack(fill="both", expand=True)
        all_keys = KEYS + [("☰  Avisos", "notif")]
        for i, (text, code) in enumerate(all_keys):
            b = ttk.Button(grid, text=text, command=lambda c=code: self.key(c))
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=3, pady=3)
            self.device_widgets.append(b)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        # Texto, archivos y más
        side = ttk.Frame(right)
        side.grid(row=1, column=1, sticky="nsew", pady=(12, 0), padx=(6, 0))
        side.columnconfigure(0, weight=1)

        txt = self._card(side, "Escribir en el móvil")
        txt.grid(row=0, column=0, sticky="ew")
        er = ttk.Frame(txt, style="Panel.TFrame")
        er.pack(fill="x")
        self.v_text = tk.StringVar()
        self.entry = ttk.Entry(er, textvariable=self.v_text)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.send_text())
        bt = ttk.Button(er, text="Enviar", command=self.send_text)
        bt.pack(side="left", padx=(6, 0))
        self.device_widgets += [self.entry, bt]
        ttk.Label(txt, text="Toca antes un campo de texto en el móvil. Sin tildes ni ñ.",
                  style="Muted.TLabel", wraplength=300).pack(anchor="w", pady=(6, 0))

        files = self._card(side, "Archivos y más")
        files.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        fg = ttk.Frame(files, style="Panel.TFrame")
        fg.pack(fill="x")
        fg.columnconfigure(0, weight=1)
        fg.columnconfigure(1, weight=1)
        actions = [
            ("📦  Instalar APK", self.install_apk, "TButton"),
            ("⬆  Enviar archivos", self.push_files, "TButton"),
            ("📶  Usar por WiFi", self.wifi, "TButton"),
            ("↻  Reiniciar", self.reboot, "Danger.TButton"),
        ]
        for i, (text, cmd, style) in enumerate(actions):
            b = ttk.Button(fg, text=text, command=cmd, style=style)
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=3, pady=3)
            self.device_widgets.append(b)

        # Barra de estado
        bar = ttk.Frame(self.root, style="Panel.TFrame", padding=(18, 8))
        bar.pack(fill="x", side="bottom")
        self.lbl_status = tk.Label(bar, text="", bg=PANEL, fg=MUTED, anchor="w")
        self.lbl_status.pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=120)
        tools = f"adb {'✓' if self.adb else '✗'}   scrcpy {'✓' if self.scrcpy else '✗'}"
        tk.Label(bar, text=tools, bg=PANEL, fg=MUTED).pack(side="right")

    # Hilos y cola de la interfaz
    def _drain(self):
        try:
            while True:
                self.ui_q.get_nowait()()
        except queue.Empty:
            pass
        if self.running:
            self.root.after(30, self._drain)

    def ui(self, fn):
        self.ui_q.put(fn)

    def task(self, label, fn, done=None):
        """Ejecuta fn en segundo plano para que la ventana no se congele."""
        self._busy(+1)
        if label:
            self.status(label)

        def worker():
            try:
                res, err = fn(), None
            except Exception as e:  # noqa
                res, err = None, e

            def finish():
                self._busy(-1)
                if err:
                    self.status(f"Error: {err}", "err")
                elif done:
                    done(res)
            self.ui(finish)
        threading.Thread(target=worker, daemon=True).start()

    def _busy(self, delta):
        self.busy = max(0, self.busy + delta)
        if self.busy:
            if not self.progress.winfo_ismapped():
                self.progress.pack(side="right", padx=12)
                self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def status(self, text, kind="info"):
        color = {"info": MUTED, "ok": OK, "warn": WARN, "err": ERR}[kind]
        self.lbl_status.config(text=text, fg=color)

    # Detección de dispositivos
    def _poll_loop(self):
        last = None
        while self.running:
            rc, out, _ = run([self.adb, "devices", "-l"], timeout=8)
            devs = parse_devices(out) if rc == 0 else {}
            if devs != last:
                last = devs
                self.ui(lambda d=devs: self._set_devices(d))
            time.sleep(1.5)

    def _set_devices(self, devs):
        old = self.devices
        self.devices = devs
        for iid in self.tree.get_children():
            if iid not in devs:
                self.tree.delete(iid)
        for serial, d in devs.items():
            name = d["model"] + ("  (WiFi)" if ":" in serial else "")
            state = STATE_TEXT.get(d["state"], d["state"])
            tag = "ok" if d["state"] == "device" else "warn"
            if self.tree.exists(serial):
                self.tree.item(serial, text=name, values=(state,), tags=(tag,))
            else:
                self.tree.insert("", "end", iid=serial, text=name, values=(state,), tags=(tag,))

        if devs:
            self.tree_hint.pack_forget()
        elif not self.tree_hint.winfo_ismapped():
            self.tree_hint.pack(fill="x", pady=(10, 0))

        if self.selected not in devs:
            self.selected = None
            ready = [s for s, d in devs.items() if d["state"] == "device"]
            pick = ready[0] if ready else (next(iter(devs)) if devs else None)
            if pick:
                self.tree.selection_set(pick)
            else:
                self._clear_info()
        elif old.get(self.selected, {}).get("state") != devs[self.selected]["state"]:
            self._on_select()

        new = [s for s in devs if s not in old and devs[s]["state"] == "device"]
        if new:
            self.status(f"Conectado: {devs[new[0]]['model']}", "ok")
        unauth = [s for s in devs if devs[s]["state"] == "unauthorized"]
        if unauth:
            self.status("Mira el móvil y pulsa «Permitir» en el aviso de depuración USB", "warn")
        self._update_enabled()

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        self.selected = sel[0] if sel else None
        self._update_enabled()
        if self.selected and self.devices.get(self.selected, {}).get("state") == "device":
            self._load_info(self.selected)
        else:
            self._clear_info()

    def _clear_info(self):
        for v in self.info.values():
            v.config(text="–")

    def _load_info(self, serial):
        cmd = ("getprop ro.product.manufacturer; getprop ro.product.model; "
               "getprop ro.build.version.release; dumpsys battery; wm size")

        def fn():
            return run([self.adb, "-s", serial, "shell", cmd], timeout=10)[1]

        def done(out):
            if serial != self.selected:
                return
            lines = out.splitlines()
            brand = lines[0].strip().capitalize() if lines else ""
            model = lines[1].strip() if len(lines) > 1 else ""
            self.info["modelo"].config(text=f"{brand} {model}".strip() or "–")
            self.info["android"].config(text=lines[2].strip() if len(lines) > 2 else "–")
            lvl = re.search(r"^\s*level:\s*(\d+)", out, re.M)
            charging = re.search(r"(AC|USB|Wireless) powered:\s*true", out)
            if lvl:
                self.info["bateria"].config(
                    text=f"{lvl.group(1)} %" + ("  ⚡ cargando" if charging else ""))
            size = re.findall(r"(?:Physical|Override) size:\s*(\d+x\d+)", out)
            if size:
                self.info["pantalla"].config(text=size[-1].replace("x", " × "))
        self.task(None, fn, done)

    def _update_enabled(self):
        ok = bool(self.selected) and self.devices.get(self.selected, {}).get("state") == "device"
        for w in self.device_widgets:
            w.state(["!disabled"] if ok else ["disabled"])
        for w in self.screen_widgets:
            w.state(["!disabled"] if ok and self.scrcpy else ["disabled"])

    def _need(self):
        if not self.selected or self.devices.get(self.selected, {}).get("state") != "device":
            self.status("Selecciona un dispositivo conectado", "warn")
            return None
        return self.selected

    # Acciones
    def is_mirroring(self, serial):
        p = self.mirrors.get(serial)
        return bool(p and p.poll() is None)

    def mirror(self, record=False, spy=False, serial=None, geom=None,
               extra=None, key=None, title=None):
        if serial:
            s = serial if self.devices.get(serial, {}).get("state") == "device" else None
        else:
            s = self._need()
        if not s or not self.scrcpy:
            return
        key = key or s
        p = self.mirrors.get(key)
        if p and p.poll() is None:
            self.status("Esa pantalla ya está abierta", "warn")
            return
        q = QUALITY[self.v_quality.get()]
        args = [self.scrcpy, "-s", s,
                "--window-title", title or self.devices[s]["model"],
                "--max-fps", self.v_fps.get(),
                "--video-bit-rate", q["bitrate"]]
        if q["size"]:
            args += ["--max-size", str(q["size"])]
        if not self.v_audio.get():
            args.append("--no-audio")
        virtual = bool(extra)
        if (self.v_off.get() and not virtual) or spy:
            args.append("--turn-screen-off")
        if self.v_awake.get() or spy:
            args.append("--stay-awake")
        if spy:
            args[4] = "🕶 " + args[4]  # título de la ventana
        if extra:
            args += extra
        if geom:
            x, y, w, h = geom
            args += [f"--window-x={x}", f"--window-y={y}",
                     f"--window-width={w}", f"--window-height={h}"]
        if self.v_top.get():
            args.append("--always-on-top")
        rec_path = None
        if record:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            rec_path = OUT_DIR / f"grabacion_{stamp()}.mp4"
            args.append(f"--record={rec_path}")

        try:
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    creationflags=NO_WINDOW)
        except OSError as e:
            self.status(f"No se pudo abrir scrcpy: {e}", "err")
            return
        self.mirrors[key] = proc
        if virtual:
            msg = "Segunda pantalla abierta: úsala en el PC mientras la tablet sigue a lo suyo"
        elif record:
            msg = "Grabando… cierra la ventana del móvil para terminar"
        elif spy:
            msg = ("Modo espía: la pantalla del móvil está apagada pero sigue funcionando. "
                   "Alt+Mayús+O la enciende y Alt+O la vuelve a apagar")
        else:
            msg = "Pantalla abierta: usa el ratón y el teclado sobre ella"
        self.status(msg, "ok")

        def watch():
            _, err = proc.communicate()
            msg = err.decode("utf-8", "replace") if err else ""

            def done():
                if proc.returncode == 1:
                    last = [l for l in msg.splitlines() if "ERROR" in l]
                    self.status("scrcpy: " + (last[-1].split("ERROR:")[-1].strip()
                                              if last else "error al abrir la pantalla"), "err")
                elif rec_path and rec_path.exists():
                    self.status(f"Vídeo guardado: {rec_path.name}", "ok")
                else:
                    self.status("Pantalla cerrada")
            self.ui(done)
        threading.Thread(target=watch, daemon=True).start()

    def screenshot(self):
        s = self._need()
        if not s:
            return

        def fn():
            rc, data, err = run([self.adb, "-s", s, "exec-out", "screencap", "-p"],
                                timeout=20, binary=True)
            if not data.startswith(b"\x89PNG"):
                raise RuntimeError(err or "no se pudo hacer la captura")
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUT_DIR / f"captura_{stamp()}.png"
            path.write_bytes(data)
            return path

        def done(path):
            self.status(f"Captura guardada: {path.name}", "ok")
            open_path(path)
        self.task("Haciendo captura…", fn, done)

    def open_folder(self):
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        open_path(OUT_DIR)

    def key(self, code):
        s = self._need()
        if not s:
            return
        if code == "notif":
            cmd = [self.adb, "-s", s, "shell", "cmd", "statusbar", "expand-notifications"]
        else:
            cmd = [self.adb, "-s", s, "shell", "input", "keyevent", code]
        self.task(None, lambda: run(cmd, timeout=8))

    def send_text(self):
        s = self._need()
        text = self.v_text.get()
        if not s or not text:
            return
        # input text: los espacios van como %s; shlex.quote protege símbolos
        safe = shlex.quote(text.replace("%", r"\%").replace(" ", "%s"))

        def fn():
            rc, out, err = run([self.adb, "-s", s, "shell", "input", "text", safe], timeout=15)
            if rc != 0 or "Exception" in out:
                raise RuntimeError(err or "no se pudo escribir (¿tildes o ñ?)")

        def done(_):
            self.v_text.set("")
            self.status("Texto enviado", "ok")
        self.task("Escribiendo…", fn, done)

    def install_apk(self):
        s = self._need()
        if not s:
            return
        paths = filedialog.askopenfilenames(title="Elige APK para instalar",
                                            filetypes=[("Aplicaciones Android", "*.apk")])
        if not paths:
            return

        def fn():
            results = []
            for p in paths:
                rc, out, err = run([self.adb, "-s", s, "install", "-r", p], timeout=600)
                results.append((Path(p).name, "Success" in out, (err or out).strip()))
            return results

        def done(results):
            bad = [r for r in results if not r[1]]
            if bad:
                self.status(f"Falló: {bad[0][0]}: {bad[0][2][-120:]}", "err")
            else:
                self.status(f"Instalado: {', '.join(r[0] for r in results)}", "ok")
        self.task("Instalando… (si el móvil pregunta algo, acéptalo)", fn, done)

    def push_files(self):
        s = self._need()
        if not s:
            return
        paths = filedialog.askopenfilenames(title="Elige archivos para enviar")
        if not paths:
            return

        def fn():
            for p in paths:
                rc, out, err = run([self.adb, "-s", s, "push", p, "/sdcard/Download/"],
                                   timeout=1800)
                if rc != 0:
                    raise RuntimeError(f"{Path(p).name}: {err or out}")
            return len(paths)

        def done(n):
            self.status(f"{n} archivo(s) enviados a la carpeta Descargas del móvil", "ok")
        self.task("Enviando archivos…", fn, done)

    def wifi(self):
        s = self._need()
        if not s:
            return
        if ":" in s:
            self.status("Este dispositivo ya está conectado por WiFi", "warn")
            return

        def fn():
            _, out, _ = run([self.adb, "-s", s, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"])
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
            if not m:
                raise RuntimeError("el móvil no está conectado a una red WiFi")
            ip = m.group(1)
            run([self.adb, "-s", s, "tcpip", "5555"], timeout=10)
            time.sleep(2.5)
            for _ in range(3):
                rc, out, err = run([self.adb, "connect", f"{ip}:5555"], timeout=10)
                if "connected" in out and "cannot" not in out:
                    return ip
                time.sleep(1.5)
            raise RuntimeError(f"no se pudo conectar a {ip} (¿mismo WiFi que el PC?)")

        def done(ip):
            self.status(f"Conectado por WiFi ({ip}). Ya puedes quitar el cable", "ok")
        self.task("Activando conexión WiFi…", fn, done)

    def reboot(self):
        s = self._need()
        if not s:
            return
        name = self.devices[s]["model"]
        if not messagebox.askyesno(APP_NAME, f"¿Reiniciar {name}?"):
            return
        self.task("Reiniciando…", lambda: run([self.adb, "-s", s, "reboot"], timeout=15),
                  lambda _: self.status(f"{name} se está reiniciando", "ok"))

    # Varios
    def _show_missing(self):
        if IS_WIN:
            how = ("1. Descarga scrcpy-win64 desde:\n   github.com/Genymobile/scrcpy/releases\n"
                   "2. Descomprímelo en la misma carpeta que este programa.\n"
                   "3. Vuelve a abrir Control Móvil.")
        elif IS_MAC:
            how = "Abre la Terminal y ejecuta:\n\n   brew install scrcpy android-platform-tools"
        else:
            how = "Abre una terminal y ejecuta:\n\n   sudo apt install scrcpy adb"
        messagebox.showwarning(APP_NAME, "Faltan las herramientas adb y scrcpy.\n\n" + how)

    def second_screen(self):
        s = self._need()
        if s and self.scrcpy:
            AppPicker(self, s)

    def open_multiview(self):
        if self.multiview and self.multiview.alive:
            self.multiview.win.deiconify()
            self.multiview.win.lift()
            return
        self.multiview = MultiView(self)

    def _on_close(self):
        self.running = False
        self.root.destroy()


VD_SIZES = {
    "Igual que la tablet": None,
    "Horizontal 1920 × 1080": "1920x1080",
    "Horizontal 1280 × 720": "1280x720",
    "Vertical 1080 × 1920": "1080x1920",
}


def parse_apps(text):
    """Lee la lista de «scrcpy --list-apps»: [(nombre, paquete, es_sistema)]."""
    apps = []
    for line in text.splitlines():
        line = re.sub(r"^\[\w+\]\s+\w+:\s*", "", line)
        m = re.match(r"^\s*([*-])\s+(.*\S)\s+([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)\s*$", line)
        if m:
            apps.append((m.group(2).strip(), m.group(3), m.group(1) == "*"))
    return apps


class AppPicker:
    """Elige una app para abrirla en una pantalla virtual que solo se ve en el PC."""

    def __init__(self, app, serial):
        self.app = app
        self.serial = serial
        self.apps = []
        model = app.devices[serial]["model"]

        w = self.win = tk.Toplevel(app.root)
        w.title(f"Segunda pantalla · {model}")
        w.configure(bg=BG)
        w.geometry("520x640")
        w.minsize(420, 480)
        w.transient(app.root)

        box = ttk.Frame(w, style="Panel.TFrame", padding=16)
        box.pack(fill="both", expand=True, padx=14, pady=14)
        ttk.Label(box, text="🖥  Segunda pantalla", style="Head.TLabel").pack(anchor="w")
        ttk.Label(box, style="Muted.TLabel", wraplength=460, justify="left",
                  text="Elige una app: se abrirá en una pantalla aparte que solo ves en el PC. "
                       "En la tablet puedes seguir usando otra cosa a la vez.").pack(
            anchor="w", pady=(4, 12))

        self.v_search = tk.StringVar()
        self.v_search.trace_add("write", lambda *a: self._fill())
        e = ttk.Entry(box, textvariable=self.v_search)
        e.pack(fill="x")
        e.focus_set()

        lf = ttk.Frame(box, style="Panel.TFrame")
        lf.pack(fill="both", expand=True, pady=10)
        self.lb = tk.Listbox(lf, bg=PANEL2, fg=TEXT, selectbackground=ACCENT,
                             selectforeground="white", highlightthickness=0, borderwidth=0,
                             activestyle="none", font=tkfont.nametofont("TkDefaultFont"))
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.lb.yview)
        self.lb.config(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.lb.insert("end", "  Cargando apps…")
        self.lb.bind("<Double-Button-1>", lambda ev: self.open())
        self.lb.bind("<Return>", lambda ev: self.open())

        opts = ttk.Frame(box, style="Panel.TFrame")
        opts.pack(fill="x")
        ttk.Label(opts, text="Tamaño", style="Panel.TLabel").pack(side="left")
        self.v_size = tk.StringVar(value="Igual que la tablet")
        ttk.Combobox(opts, textvariable=self.v_size, values=list(VD_SIZES),
                     state="readonly", width=24).pack(side="left", padx=8)
        self.v_user = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="Solo apps instaladas por mí", variable=self.v_user,
                        command=self._fill).pack(anchor="w", pady=(8, 0))

        self.btn = ttk.Button(box, text="▶   Abrir en el PC", style="Accent.TButton",
                              command=self.open)
        self.btn.pack(fill="x", pady=(12, 0))
        self.msg = ttk.Label(box, text="", style="Muted.TLabel", wraplength=460)
        self.msg.pack(anchor="w", pady=(8, 0))
        self._load()

    def _load(self):
        app, s = self.app, self.serial

        def fn():
            _, out, _ = run([app.scrcpy, "--version"], timeout=10)
            m = re.search(r"scrcpy\s+(\d+)\.(\d+)", out)
            if m and int(m.group(1)) < 3:
                raise RuntimeError(f"tienes scrcpy {m.group(1)}.{m.group(2)} y hace falta "
                                   "la versión 3 o superior. Descarga la última.")
            _, sdk, _ = run([app.adb, "-s", s, "shell", "getprop", "ro.build.version.sdk"])
            if sdk.strip().isdigit() and int(sdk.strip()) < 29:
                raise RuntimeError("esta función necesita Android 10 o superior.")
            rc, out, err = run([app.scrcpy, "-s", s, "--list-apps"], timeout=40)
            apps = parse_apps(out + "\n" + err)
            if not apps:  # Plan B: solo nombres de paquete
                _, out, _ = run([app.adb, "-s", s, "shell", "pm", "list", "packages", "-3"])
                apps = [(p[8:], p[8:], False) for p in out.split() if p.startswith("package:")]
            return sorted(apps, key=lambda a: a[0].lower())

        def done(apps):
            if not self.win.winfo_exists():
                return
            self.apps = apps
            self._fill()

        def worker():
            try:
                res = fn()
                self.app.ui(lambda: done(res))
            except Exception as e:  # noqa
                self.app.ui(lambda: self._error(str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _error(self, text):
        if self.win.winfo_exists():
            self.lb.delete(0, "end")
            self.msg.config(text="⚠ " + text, foreground=ERR)
            self.btn.state(["disabled"])

    def _fill(self):
        if not self.apps:
            return
        q = self.v_search.get().strip().lower()
        self.shown = [a for a in self.apps
                      if (not self.v_user.get() or not a[2])
                      and (q in a[0].lower() or q in a[1].lower())]
        self.lb.delete(0, "end")
        for name, pkg, _ in self.shown:
            self.lb.insert("end", f"  {name}")
        if self.shown:
            self.lb.selection_set(0)

    def open(self):
        sel = self.lb.curselection()
        if not self.apps or not sel:
            return
        name, pkg, _ = self.shown[sel[0]]
        size = VD_SIZES[self.v_size.get()]
        extra = [f"--new-display={size}" if size else "--new-display",
                 f"--start-app={pkg}"]
        model = self.app.devices.get(self.serial, {}).get("model", "")
        self.app.mirror(serial=self.serial, extra=extra,
                        key=(self.serial, "vd", pkg), title=f"{name} · {model}")
        self.msg.config(text=f"Abriendo {name}… Puedes abrir más apps a la vez desde aquí.",
                        foreground=OK)


def best_grid(n, width, height, aspect=9 / 16):
    """Elige filas y columnas para que cada pantalla salga lo más grande posible."""
    best = (1, n, 0)
    for cols in range(1, n + 1):
        rows = math.ceil(n / cols)
        cw, ch = width / cols, height / rows
        size = min(cw, ch * aspect)
        if size > best[2]:
            best = (cols, rows, size)
    return best[0], best[1]


class MultiView:
    """Ventana con todas las pantallas conectadas a la vez."""

    HEADER = 44

    def __init__(self, app):
        self.app = app
        self.alive = True
        self.cards = {}
        self.cell = (260, 460)
        self._relayout_job = None

        w = self.win = tk.Toplevel(app.root)
        w.title("Todas las pantallas")
        w.configure(bg=BG)
        w.geometry("1180x760")
        w.minsize(600, 420)
        w.protocol("WM_DELETE_WINDOW", self.close)

        top = ttk.Frame(w, padding=(18, 14, 18, 8))
        top.pack(fill="x")
        ttk.Label(top, text="▦  Todas las pantallas", style="Title.TLabel").pack(side="left")
        self.b_spy = ttk.Button(top, text="🕶  Todas en modo espía", style="Spy.TButton",
                                command=lambda: self.mosaic(spy=True))
        self.b_spy.pack(side="right")
        self.b_mosaic = ttk.Button(top, text="▶  Abrir todas en mosaico", style="Accent.TButton",
                                   command=self.mosaic)
        self.b_mosaic.pack(side="right", padx=(0, 8))
        if not app.scrcpy:
            self.b_spy.state(["disabled"])
            self.b_mosaic.state(["disabled"])

        tk.Label(w, bg=BG, fg=MUTED, anchor="w",
                 text="Vista previa en directo. Haz clic en una pantalla para controlarla. "
                      "«Abrir todas en mosaico» las abre todas a la vez, fluidas y controlables, "
                      "repartidas por tu monitor.").pack(fill="x", padx=18)

        self.area = ttk.Frame(w, padding=(12, 10, 12, 12))
        self.area.pack(fill="both", expand=True)
        self.empty = tk.Label(self.area, bg=BG, fg=MUTED, font=app.f_big,
                              text="No hay dispositivos conectados")
        self.area.bind("<Configure>", lambda e: self._schedule_relayout())
        self._sync()

    # Tarjetas
    def _ready(self):
        return [s for s, d in self.app.devices.items() if d["state"] == "device"]

    def _sync(self):
        if not self.alive:
            return
        ready = self._ready()
        changed = False
        for s in list(self.cards):
            if s not in ready:
                self.cards.pop(s)["frame"].destroy()
                changed = True
        for s in ready:
            if s not in self.cards:
                self._add_card(s)
                changed = True
        for s, c in self.cards.items():
            live = self.app.is_mirroring(s)
            c["badge"].config(text="● abierta" if live else "", fg=OK)
        if changed:
            self._relayout()
        self.win.after(1000, self._sync)

    def _add_card(self, serial):
        model = self.app.devices[serial]["model"]
        f = ttk.Frame(self.area, style="Panel.TFrame", padding=8)
        head = ttk.Frame(f, style="Panel.TFrame")
        head.pack(fill="x", pady=(0, 6))
        ttk.Label(head, text=model + ("  (WiFi)" if ":" in serial else ""),
                  style="Panel.TLabel").pack(side="left")
        badge = tk.Label(head, text="", bg=PANEL, fg=OK, font=self.app.f_small)
        badge.pack(side="left", padx=8)
        ttk.Button(head, text="🕶", width=3, style="Spy.TButton",
                   command=lambda: self.app.mirror(spy=True, serial=serial)).pack(side="right")
        ttk.Button(head, text="Controlar",
                   command=lambda: self.app.mirror(serial=serial)).pack(side="right", padx=(0, 4))
        img = tk.Label(f, bg="#000000", fg=MUTED, text="Cargando…", cursor="hand2")
        img.pack(fill="both", expand=True)
        img.bind("<Button-1>", lambda e: self.app.mirror(serial=serial))
        self.cards[serial] = {"frame": f, "img": img, "badge": badge, "photo": None}
        threading.Thread(target=self._preview_loop, args=(serial,), daemon=True).start()

    def _schedule_relayout(self):
        if self._relayout_job:
            self.win.after_cancel(self._relayout_job)
        self._relayout_job = self.win.after(120, self._relayout)

    def _relayout(self):
        self._relayout_job = None
        for c in self.cards.values():
            c["frame"].grid_forget()
        for i in range(12):
            self.area.columnconfigure(i, weight=0, uniform="")
            self.area.rowconfigure(i, weight=0, uniform="")
        n = len(self.cards)
        if not n:
            self.empty.place(relx=0.5, rely=0.4, anchor="center")
            return
        self.empty.place_forget()
        W = max(200, self.area.winfo_width() - 24)
        H = max(200, self.area.winfo_height() - 22)
        cols, rows = best_grid(n, W, H - rows_header(n, W, H, self.HEADER))
        for i, (s, c) in enumerate(self.cards.items()):
            c["frame"].grid(row=i // cols, column=i % cols, sticky="nsew", padx=5, pady=5)
        for i in range(cols):
            self.area.columnconfigure(i, weight=1, uniform="col")
        for i in range(rows):
            self.area.rowconfigure(i, weight=1, uniform="row")
        self.cell = (int(W / cols) - 26, int(H / rows) - self.HEADER - 26)

    # Vista previa
    def _preview_loop(self, serial):
        adb = self.app.adb
        while self.alive and serial in self.cards:
            t0 = time.time()
            rc, data, _ = run([adb, "-s", serial, "exec-out", "screencap", "-p"],
                              timeout=10, binary=True)
            if not (self.alive and serial in self.cards):
                break
            if data.startswith(b"\x89PNG"):
                tw, th = max(40, self.cell[0]), max(40, self.cell[1])
                payload = None
                if Image:
                    try:
                        im = Image.open(io.BytesIO(data))
                        im.thumbnail((tw, th), Image.BILINEAR)
                        payload = ("pil", im)
                    except Exception:
                        payload = None
                if payload is None:
                    payload = ("png", base64.b64encode(data), tw, th)
                done = threading.Event()
                self.app.ui(lambda p=payload: (self._show(serial, p), done.set()))
                done.wait(5)
            elif rc != 0:
                time.sleep(2)
            # Más lento si ya está abierta en grande, para no gastar recursos
            pause = 3.0 if self.app.is_mirroring(serial) else 0.25
            time.sleep(max(0.0, pause - (time.time() - t0) * 0.2))

    def _show(self, serial, payload):
        c = self.cards.get(serial)
        if not (self.alive and c):
            return
        try:
            if payload[0] == "pil":
                photo = ImageTk.PhotoImage(payload[1])
            else:
                _, b64, tw, th = payload
                photo = tk.PhotoImage(data=b64)
                f = max(1, math.ceil(max(photo.width() / tw, photo.height() / th)))
                if f > 1:
                    photo = photo.subsample(f)
        except tk.TclError:
            return
        c["photo"] = photo
        c["img"].config(image=photo, text="")

    # Mosaico con scrcpy
    def mosaic(self, spy=False):
        ready = self._ready()
        if not ready:
            self.app.status("No hay dispositivos conectados", "warn")
            return
        root = self.app.root
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight() - 60
        cols, rows = best_grid(len(ready), sw, sh)
        cw, ch = sw // cols, sh // rows
        bar = 32  # barra de título de cada ventana
        opened = 0
        for i, s in enumerate(ready):
            if self.app.is_mirroring(s):
                continue
            x, y = (i % cols) * cw, (i // cols) * ch + bar
            self.app.mirror(spy=spy, serial=s, geom=(x + 2, y, cw - 4, ch - bar - 4))
            opened += 1
        self.app.status(f"{opened} pantalla(s) abiertas en mosaico" if opened
                        else "Ya estaban todas abiertas", "ok" if opened else "warn")

    def close(self):
        self.alive = False
        self.win.destroy()


def rows_header(n, W, H, header):
    """Espacio que ocupan las cabeceras de las tarjetas, para calcular bien la cuadrícula."""
    cols, rows = best_grid(n, W, H)
    return rows * header


def main():
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
