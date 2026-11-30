#!/usr/bin/env python3
"""W_Manager: a small cross-platform window manager helper with zone layouts.

Runs on Linux (Hyprland, through hyprctl) and on Windows (Win32, through
ctypes). The core uses only the Python standard library; the tray icon and
settings window use GTK 4 through PyGObject on Linux (wm_linux.py) and
Win32 + tkinter on Windows (wm_windows.py). On Omarchy the bar widget is the
tray icon and its panel the settings.

Both platforms read the same layouts file:
  Linux    ~/.config/w-manager/layouts.json
  Windows  %APPDATA%\\w-manager\\layouts.json

Default keys (Linux: bound in Hyprland; Windows: `w-manager daemon`):
  Alt+Left/Right/Up/Down  move the window to the next zone in that direction
                          (Up with nothing above maximizes, Down with nothing
                          below restores the window)
  Alt+F (Linux)           full screen on / off
  Alt+Enter (Windows)
  Alt+Q                   close the window
  Alt+M                   minimize the window
  Alt+Shift+M             bring back the last minimized window
  Alt+L / Alt+Shift+L     next / previous layout
  Alt+A                   arrange every window of the workspace into the zones
  Alt+Shift+1..9          move the window to zone N
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

VERSION = "2.0.0"
REPO = "eudunitrwe/w-manager"
APP_ID = "io.github.eudunitrwe.WManager"
IS_WINDOWS = sys.platform == "win32"

DEFAULT_CONFIG = {
    "gap": "auto",
    "notify": True,
    "tray": True,  # Linux: start the tray icon with Hyprland (exec-once)
    "keys": {
        "left": "alt+left",
        "right": "alt+right",
        "up": "alt+up",
        "down": "alt+down",
        "fullscreen": "alt+enter",  # Windows only; Linux binds Alt+F in Hyprland
        "close": "alt+q",
        "minimize": "alt+m",
        "unminimize": "alt+shift+m",
        "next-layout": "alt+l",
        "prev-layout": "alt+shift+l",
        "arrange": "alt+a",
        "zones": "alt+shift",
    },
    "layouts": [
        {"id": "halves", "name": "Halves", "spec": "cols 50 50"},
        {"id": "focus", "name": "Focus 60/40", "spec": "cols 60 40"},
        {"id": "thirds", "name": "Thirds", "spec": "cols 33 34 33"},
        {"id": "center", "name": "Center stage", "spec": "cols 25 50 25"},
        {"id": "main-stack", "name": "Main + stack", "spec": "main 60 2"},
        {"id": "grid", "name": "Grid 2x2", "spec": "grid 2x2"},
    ],
}

NOTIFY_HOOK = None  # set by the Windows tray

MAX_LAYOUTS = 64
MAX_ZONES = 32


# ---------------------------------------------------------------- paths


def config_dir() -> str:
    if IS_WINDOWS:
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "w-manager")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "w-manager")


def state_dir() -> str:
    if IS_WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", config_dir()), "w-manager")
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "w-manager")


OLD_DIR_NAME = "arch-d-wmanager"  # before 2.0.0


def migrate_old_dirs() -> None:
    """Move settings from the Arch_D W_manager names (1.x) to W_Manager ones."""
    for new in (config_dir(), state_dir()):
        old = os.path.join(os.path.dirname(new), OLD_DIR_NAME)
        if os.path.isdir(old) and not os.path.exists(new):
            try:
                os.replace(old, new)
            except OSError:
                pass


def app_dir() -> str:
    """Folder holding w_manager.py (symlinks resolved)."""
    return os.path.dirname(os.path.realpath(__file__))


def config_path() -> str:
    return os.path.join(config_dir(), "layouts.json")


def state_path() -> str:
    return os.path.join(state_dir(), "state.json")


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path: str, fallback):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return fallback


# ---------------------------------------------------------------- layouts


def parse_spec(spec: str):
    """Turn a short layout spec into zones as [x, y, w, h] fractions.

      cols 60 40       columns, widths in any unit (normalized)
      rows 50 50       rows
      grid 3x2         equal grid, columns x rows
      main 60 3        main column on the left, N stacked windows on the right
      main-right 60 3  the same with the main column on the right
    """
    parts = str(spec).strip().lower().split()
    if not parts:
        raise ValueError("empty spec")
    kind, args = parts[0], parts[1:]

    def weights(values):
        nums = [float(v) for v in values]
        if not nums or any(n <= 0 for n in nums):
            raise ValueError("sizes must be positive numbers")
        total = sum(nums)
        out, pos = [], 0.0
        for n in nums:
            out.append((pos, n / total))
            pos += n / total
        return out

    if kind in ("cols", "columns"):
        return [[x, 0.0, w, 1.0] for x, w in weights(args)]
    if kind == "rows":
        return [[0.0, y, 1.0, h] for y, h in weights(args)]
    if kind == "grid":
        m = re.fullmatch(r"(\d+)x(\d+)", args[0] if args else "")
        if not m:
            raise ValueError("grid needs COLSxROWS, e.g. grid 2x2")
        cols, rows = int(m.group(1)), int(m.group(2))
        if not (1 <= cols <= 8 and 1 <= rows <= 8):
            raise ValueError("grid size must be 1..8")
        return [[c / cols, r / rows, 1 / cols, 1 / rows] for r in range(rows) for c in range(cols)]
    if kind in ("main", "main-left", "main-right"):
        main = float(args[0]) if args else 60.0
        count = int(args[1]) if len(args) > 1 else 2
        if not (5 <= main <= 95 and 1 <= count <= 8):
            raise ValueError("main needs a size 5..95 and a stack count 1..8")
        mw = main / 100
        sw = 1 - mw
        left = kind != "main-right"
        mx, sx = (0.0, mw) if left else (sw, 0.0)
        zones = [[mx, 0.0, mw, 1.0]]
        zones += [[sx, i / count, sw, 1 / count] for i in range(count)]
        return zones
    raise ValueError(f"unknown layout kind '{kind}' (use cols, rows, grid, main, main-right)")


def clean_zone(z):
    if not isinstance(z, (list, tuple)) or len(z) != 4:
        return None
    try:
        x, y, w, h = (float(v) for v in z)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 1.0001 or y + h > 1.0001:
        return None
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:40] or "layout"


def load_config():
    path = config_path()
    if not os.path.exists(path):
        write_json(path, DEFAULT_CONFIG)
    raw = read_json(path, None)
    if not isinstance(raw, dict):
        raise SystemExit(f"w-manager: {path} is not valid JSON")
    # 1.1.0 wrote Alt+F as the Windows full screen key; it is Alt+Enter now.
    if isinstance(raw.get("keys"), dict) and raw["keys"].get("fullscreen") == "alt+f":
        raw["keys"]["fullscreen"] = "alt+enter"
        write_json(path, raw)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(raw)
    keys = dict(DEFAULT_CONFIG["keys"])
    if isinstance(raw.get("keys"), dict):
        keys.update(raw["keys"])
    cfg["keys"] = keys

    layouts = []
    for entry in (raw.get("layouts") or [])[:MAX_LAYOUTS]:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or entry.get("id") or "Layout")[:60]
        lid = slugify(str(entry.get("id") or name))
        zones = None
        if "zones" in entry:
            zones = [z for z in (clean_zone(z) for z in entry.get("zones") or []) if z]
        elif "spec" in entry:
            try:
                zones = parse_spec(entry["spec"])
            except (ValueError, IndexError) as e:
                print(f"w-manager: layout '{name}': {e}", file=sys.stderr)
        if zones:
            layouts.append({"id": lid, "name": name, "zones": zones[:MAX_ZONES], "spec": entry.get("spec")})
    if not layouts:
        layouts = [{"id": "halves", "name": "Halves", "zones": parse_spec("cols 50 50"), "spec": "cols 50 50"}]
    cfg["layouts"] = layouts
    return cfg


def load_state():
    st = read_json(state_path(), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("active", "")
    st.setdefault("saved", {})
    st.setdefault("minimized", [])
    return st


def save_state(st) -> None:
    write_json(state_path(), st)


def active_layout(cfg, st):
    for lay in cfg["layouts"]:
        if lay["id"] == st.get("active"):
            return lay
    return cfg["layouts"][0]


# ---------------------------------------------------------------- geometry


def zone_rects(layout, area, gap):
    ax, ay, aw, ah = area
    half = gap / 2
    rects = []
    for zx, zy, zw, zh in layout["zones"]:
        x0, y0 = ax + zx * aw, ay + zy * ah
        x1, y1 = ax + (zx + zw) * aw, ay + (zy + zh) * ah
        # Outer edges get a full gap, shared inner edges half each.
        l = gap if zx <= 0.001 else half
        t = gap if zy <= 0.001 else half
        r = gap if zx + zw >= 0.999 else half
        b = gap if zy + zh >= 0.999 else half
        rects.append((round(x0 + l), round(y0 + t), round(x1 - x0 - l - r), round(y1 - y0 - t - b)))
    return rects


def overlap(a, b) -> float:
    ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def center(r):
    return (r[0] + r[2] / 2, r[1] + r[3] / 2)


def pick_zone(rect, rects, direction):
    """Index of the nearest zone in a direction from rect, or None.

    A window that is not snapped to a zone counts as being in the zone under
    its center, and Left/Right with nothing further that way snap it into that
    zone, so Alt+Left on a tiled window in the left half lands it there.
    """
    cx, cy = center(rect)
    current = max(range(len(rects)), key=lambda i: overlap(rect, rects[i]))
    snapped = overlap(rect, rects[current]) >= 0.8
    if not snapped:
        inside = [i for i, r in enumerate(rects) if r[0] <= cx <= r[0] + r[2] and r[1] <= cy <= r[1] + r[3]]
        if inside:
            current = inside[0]
    best, best_score = None, None
    for i, r in enumerate(rects):
        if i == current:
            continue
        zx, zy = center(r)
        dx, dy = zx - cx, zy - cy
        if direction == "left" and dx < -4:
            score = -dx + 2 * abs(dy)
        elif direction == "right" and dx > 4:
            score = dx + 2 * abs(dy)
        elif direction == "up" and dy < -4:
            score = -dy + 2 * abs(dx)
        elif direction == "down" and dy > 4:
            score = dy + 2 * abs(dx)
        else:
            continue
        if best_score is None or score < best_score:
            best, best_score = i, score
    if best is None and not snapped and direction in ("left", "right"):
        return current
    return best


def same_rect(a, b, tol=6) -> bool:
    return all(abs(p - q) <= tol for p, q in zip(a, b))


# ---------------------------------------------------------------- Hyprland backend


class Hyprland:
    """Hyprland through hyprctl.

    Hyprland configured in Lua (Omarchy, hyprland.lua) only takes Lua
    dispatchers (`hl.dsp...`); one configured with hyprland.conf takes the
    classic ones (`movewindowpixel ...`). Which one is found once per run, by
    sending a harmless bad Lua dispatcher and reading the error. Override with
    W_MANAGER_HYPR=lua or =classic.
    """

    name = "hyprland"

    def __init__(self):
        self._mode = os.environ.get("W_MANAGER_HYPR") or None

    def mode(self) -> str:
        if self._mode not in ("lua", "classic"):
            out = subprocess.run(["hyprctl", "dispatch", "hl.dsp.w_manager_probe"],
                                 capture_output=True, text=True)
            text = (out.stdout + out.stderr).lower()
            self._mode = "lua" if ("hl.dispatch" in text or "lua" in text) else "classic"
        return self._mode

    def _json(self, what):
        out = subprocess.run(["hyprctl", what, "-j"], capture_output=True, text=True, check=True).stdout
        return json.loads(out or "null")

    def _dispatch(self, lua: str, classic: str) -> None:
        """Send one dispatcher: `lua` on a Lua Hyprland, `classic` ("name args") otherwise."""
        if self.mode() == "lua":
            subprocess.run(["hyprctl", "dispatch", lua], capture_output=True, text=True)
        else:
            name, _, args = classic.partition(" ")
            subprocess.run(["hyprctl", "dispatch", name, args] if args else ["hyprctl", "dispatch", name],
                           capture_output=True, text=True)

    # -- dispatchers, both spellings
    def _focus_window(self, win):
        self._dispatch(f'hl.dsp.focus({{ window = "{win}" }})', f"focuswindow {win}")

    def _float(self, win, on: bool):
        action = "enable" if on else "disable"
        self._dispatch(f'hl.dsp.window.float({{ window = "{win}", action = "{action}" }})',
                       f"{'setfloating' if on else 'settiled'} {win}")

    def _fullscreen_toggle(self, win):
        # Classic `fullscreen` acts on the focused window only.
        if self.mode() == "classic":
            self._focus_window(win)
        self._dispatch(f'hl.dsp.window.fullscreen({{ window = "{win}", mode = "fullscreen", action = "toggle" }})',
                       "fullscreen 0")

    def _tag(self, win, tag):
        self._dispatch(f'hl.dsp.window.tag({{ tag = "{tag}", window = "{win}" }})', f"tagwindow {tag} {win}")

    def gap(self, cfg) -> int:
        if isinstance(cfg.get("gap"), (int, float)):
            return int(cfg["gap"])
        try:
            out = subprocess.run(["hyprctl", "getoption", "general:gaps_out", "-j"],
                                 capture_output=True, text=True).stdout
            data = json.loads(out)
            # Newer Hyprland reports "css" ("10 10 10 10"), older "custom" or "int".
            value = data.get("css") or data.get("custom") or data.get("int") or 10
            return int(str(value).split()[0])
        except (ValueError, AttributeError, IndexError, TypeError):
            return 10

    def active(self):
        target = os.environ.get("W_MANAGER_WINDOW")  # for scripts and tests
        if target:
            return next((c for c in (self._json("clients") or []) if c.get("address") == target), None)
        w = self._json("activewindow")
        if not isinstance(w, dict) or not w.get("address"):
            return None
        return w

    def window_id(self, w) -> str:
        return w["address"]

    def rect(self, w):
        return (w["at"][0], w["at"][1], w["size"][0], w["size"][1])

    def work_area(self, w):
        mons = self._json("monitors") or []
        mon = next((m for m in mons if m["id"] == w.get("monitor")), mons[0])
        scale = mon.get("scale") or 1
        width, height = mon["width"] / scale, mon["height"] / scale
        if mon.get("transform", 0) % 2 == 1:
            width, height = height, width
        l, t, r, b = (mon.get("reserved") or [0, 0, 0, 0])[:4]
        return (mon["x"] + l, mon["y"] + t, width - l - r, height - t - b)

    def remember(self, w):
        return {"rect": list(self.rect(w)), "floating": bool(w.get("floating"))}

    def place(self, w, rect):
        win = f'address:{w["address"]}'
        if w.get("fullscreen"):
            self._fullscreen_toggle(win)
        if not w.get("floating"):
            self._float(win, True)
        x, y, width, height = (int(v) for v in rect)
        self._dispatch(f'hl.dsp.window.resize({{ window = "{win}", x = {width}, y = {height} }})',
                       f"resizewindowpixel exact {width} {height},{win}")
        self._dispatch(f'hl.dsp.window.move({{ window = "{win}", x = {x}, y = {y} }})',
                       f"movewindowpixel exact {x} {y},{win}")
        # With follow_mouse the window under the cursor would take focus once
        # this one moves away; keep focus on the window that was moved.
        self._dispatch(f'hl.dsp.window.alter_zorder({{ window = "{win}", mode = "top" }})', f"alterzorder top,{win}")
        self._focus_window(win)

    def maximize(self, w, area, gap):
        self.place(w, (area[0] + gap, area[1] + gap, area[2] - 2 * gap, area[3] - 2 * gap))

    def is_maximized(self, w, area, gap):
        return same_rect(self.rect(w), (area[0] + gap, area[1] + gap, area[2] - 2 * gap, area[3] - 2 * gap))

    def restore(self, w, saved):
        win = f'address:{w["address"]}'
        if saved and saved.get("floating"):
            self.place(w, saved["rect"])
        else:
            self._float(win, False)
            self._focus_window(win)

    def close(self, w):
        win = f'address:{w["address"]}'
        self._dispatch(f'hl.dsp.window.close({{ window = "{win}" }})', f"closewindow {win}")

    def toggle_fullscreen(self, w, st):
        win = f'address:{w["address"]}'
        self._fullscreen_toggle(win)
        self._focus_window(win)

    def leave_fullscreen(self, w, st) -> bool:
        if not w.get("fullscreen"):
            return False
        self._fullscreen_toggle(f'address:{w["address"]}')
        w["fullscreen"] = 0  # so place() does not toggle it back on
        return True

    def minimize(self, w, st):
        # Same hidden workspace and tag Omarchy's own minimize uses, so the
        # Omarchy dock can bring the window back too.
        ws = w.get("workspace", {}).get("id")
        win = f'address:{w["address"]}'
        if isinstance(ws, int) and ws > 0:
            self._tag(win, f"+omarchy-minimized-from-{ws}")
        self._dispatch(f'hl.dsp.window.move({{ workspace = "special:minimized", follow = false, window = "{win}" }})',
                       f"movetoworkspacesilent special:minimized,{win}")
        if isinstance(ws, int) and ws > 0:
            self._dispatch(f'hl.dsp.focus({{ workspace = "{ws}" }})', f"workspace {ws}")
        st["minimized"] = ([e for e in st["minimized"] if e.get("id") != w["address"]]
                           + [{"id": w["address"], "workspace": ws}])[-50:]

    def unminimize(self, st):
        clients = {c["address"]: c for c in (self._json("clients") or [])}
        while st["minimized"]:
            entry = st["minimized"].pop()
            c = clients.get(entry.get("id"))
            if not c or not str(c.get("workspace", {}).get("name", "")).startswith("special:minimized"):
                continue
            current = (self._json("activeworkspace") or {}).get("id", entry.get("workspace"))
            win = f'address:{c["address"]}'
            self._tag(win, f'-omarchy-minimized-from-{entry.get("workspace")}')
            self._dispatch(f'hl.dsp.window.move({{ workspace = "{current}", follow = true, window = "{win}" }})',
                           f"movetoworkspace {current},{win}")
            self._focus_window(win)
            return True
        return False

    def workspace_windows(self, w):
        ws = w.get("workspace", {}).get("id")
        return [c for c in (self._json("clients") or [])
                if c.get("workspace", {}).get("id") == ws and c.get("mapped", True) and not c.get("hidden")]

    def notify(self, text: str):
        try:
            subprocess.Popen(["notify-send", "-a", "W_Manager", "-t", "1200",
                              "-h", "string:x-canonical-private-synchronous:w-manager",
                              "W_Manager", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass  # notify-send (libnotify) is optional


# ---------------------------------------------------------------- Windows backend


class Win32:
    name = "windows"

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct = ctypes
        self.wt = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi")
        try:
            self.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per monitor v2
        except (AttributeError, OSError):
            pass
        u = self.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.MonitorFromWindow.restype = wintypes.HMONITOR
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.IsZoomed.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.GetShellWindow.restype = wintypes.HWND
        u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = ctypes.c_long
        u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        u.SetWindowLongW.restype = ctypes.c_long

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        self.MONITORINFO = MONITORINFO

    # -- helpers
    def _hwnd(self, w):
        return self.wt.HWND(int(w["id"]))

    def _frame(self, hwnd):
        r = self.wt.RECT()
        ok = self.dwm.DwmGetWindowAttribute(hwnd, 9, self.ct.byref(r), self.ct.sizeof(r)) == 0  # extended frame
        if not ok:
            self.user32.GetWindowRect(hwnd, self.ct.byref(r))
        return r

    def gap(self, cfg) -> int:
        return int(cfg["gap"]) if isinstance(cfg.get("gap"), (int, float)) else 8

    def active(self):
        h = self.user32.GetForegroundWindow()
        if not h or h == self.user32.GetShellWindow():
            return None
        return {"id": str(h)}

    def window_id(self, w) -> str:
        return w["id"]

    def rect(self, w):
        hwnd = self._hwnd(w)
        if self.user32.IsZoomed(hwnd):
            return self.work_area(w)
        r = self._frame(hwnd)
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def work_area(self, w):
        mon = self.user32.MonitorFromWindow(self._hwnd(w), 2)
        mi = self.MONITORINFO()
        mi.cbSize = self.ct.sizeof(mi)
        self.user32.GetMonitorInfoW(mon, self.ct.byref(mi))
        r = mi.rcWork
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def remember(self, w):
        return {"rect": list(self.rect(w)), "floating": True}

    def place(self, w, rect):
        hwnd = self._hwnd(w)
        if self.user32.IsZoomed(hwnd) or self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        # Windows 10/11 draw invisible resize borders outside the visible frame;
        # grow the target by them so the visible edges land on the zone.
        outer, frame = self.wt.RECT(), self._frame(hwnd)
        self.user32.GetWindowRect(hwnd, self.ct.byref(outer))
        dl, dt = frame.left - outer.left, frame.top - outer.top
        dr, db = outer.right - frame.right, outer.bottom - frame.bottom
        x, y, width, height = (int(v) for v in rect)
        self.user32.SetWindowPos(hwnd, None, x - dl, y - dt, width + dl + dr, height + dt + db,
                                 0x0004 | 0x0010)  # NOZORDER | NOACTIVATE

    def maximize(self, w, area, gap):
        self.user32.ShowWindow(self._hwnd(w), 3)  # SW_MAXIMIZE

    def is_maximized(self, w, area, gap):
        return bool(self.user32.IsZoomed(self._hwnd(w)))

    def restore(self, w, saved):
        hwnd = self._hwnd(w)
        if self.user32.IsZoomed(hwnd):
            self.user32.ShowWindow(hwnd, 9)
        if saved:
            self.place(w, saved["rect"])

    def close(self, w):
        self.user32.PostMessageW(self._hwnd(w), 0x0010, 0, 0)  # WM_CLOSE

    # Borderless full screen for any window: drop the title bar and frame and
    # cover the whole monitor (taskbar included); the second press puts back
    # the style, size and maximized state it had.
    GWL_STYLE = -16
    FRAME_STYLES = 0x00C00000 | 0x00040000  # WS_CAPTION | WS_THICKFRAME

    def toggle_fullscreen(self, w, st):
        if w["id"] in st.setdefault("fullscreen", {}):
            self.leave_fullscreen(w, st)
            return
        u, hwnd = self.user32, self._hwnd(w)
        outer = self.wt.RECT()
        maximized = bool(u.IsZoomed(hwnd))
        if maximized:
            u.ShowWindow(hwnd, 9)  # SW_RESTORE, so the saved size is the normal one
        u.GetWindowRect(hwnd, self.ct.byref(outer))
        style = u.GetWindowLongW(hwnd, self.GWL_STYLE)
        st["fullscreen"][w["id"]] = {"style": style & 0xFFFFFFFF, "maximized": maximized,
                                     "rect": [outer.left, outer.top, outer.right - outer.left, outer.bottom - outer.top]}
        mon = u.MonitorFromWindow(hwnd, 2)
        mi = self.MONITORINFO()
        mi.cbSize = self.ct.sizeof(mi)
        u.GetMonitorInfoW(mon, self.ct.byref(mi))
        r = mi.rcMonitor
        u.SetWindowLongW(hwnd, self.GWL_STYLE, self.ct.c_long(style & ~self.FRAME_STYLES).value)
        u.SetWindowPos(hwnd, self.wt.HWND(0), r.left, r.top, r.right - r.left, r.bottom - r.top,
                       0x0020 | 0x0040)  # FRAMECHANGED | SHOWWINDOW, HWND_TOP

    def leave_fullscreen(self, w, st) -> bool:
        saved = st.setdefault("fullscreen", {}).pop(w["id"], None)
        if not saved:
            return False
        u, hwnd = self.user32, self._hwnd(w)
        u.SetWindowLongW(hwnd, self.GWL_STYLE, self.ct.c_long(saved["style"] & 0xFFFFFFFF).value)
        x, y, width, height = saved["rect"]
        u.SetWindowPos(hwnd, None, x, y, width, height, 0x0004 | 0x0020 | 0x0040)  # NOZORDER | FRAMECHANGED | SHOWWINDOW
        if saved.get("maximized"):
            u.ShowWindow(hwnd, 3)
        return True

    def minimize(self, w, st):
        self.user32.ShowWindow(self._hwnd(w), 6)  # SW_MINIMIZE
        st["minimized"] = ([e for e in st["minimized"] if e.get("id") != w["id"]] + [{"id": w["id"]}])[-50:]

    def unminimize(self, st):
        while st["minimized"]:
            hwnd = self.wt.HWND(int(st["minimized"].pop()["id"]))
            if self.user32.IsWindow(hwnd) and self.user32.IsIconic(hwnd):
                self.user32.ShowWindow(hwnd, 9)
                self.user32.SetForegroundWindow(hwnd)
                return True
        return False

    def workspace_windows(self, w):
        target = self.user32.MonitorFromWindow(self._hwnd(w), 2)
        found = []
        WNDENUMPROC = self.ct.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)
        GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x80
        u = self.user32

        def cb(hwnd, _):
            if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd) or u.GetWindowTextLengthW(hwnd) == 0:
                return True
            if u.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            if u.GetWindow(hwnd, 4):  # owned popup
                return True
            cloaked = self.wt.DWORD()
            self.dwm.DwmGetWindowAttribute(hwnd, 14, self.ct.byref(cloaked), 4)
            if cloaked.value or u.MonitorFromWindow(hwnd, 2) != target:
                return True
            found.append({"id": str(hwnd)})
            return True

        u.EnumWindows(WNDENUMPROC(cb), 0)
        return found

    def notify(self, text: str):
        # Shown as the tray icon's tooltip; a popup on every layout switch would be too much.
        if NOTIFY_HOOK:
            NOTIFY_HOOK(text)


def backend():
    if IS_WINDOWS:
        return Win32()
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return Hyprland()
    raise SystemExit("w-manager: only Hyprland (Linux) and Windows are supported")


# ---------------------------------------------------------------- actions


def act_move(be, cfg, st, direction):
    w = be.active()
    if not w:
        return
    # On a full screen window an arrow only leaves full screen, back to where
    # the window was; the next press moves it.
    if be.leave_fullscreen(w, st):
        return
    area, gap = be.work_area(w), be.gap(cfg)
    rects = zone_rects(active_layout(cfg, st), area, gap)
    rect = be.rect(w)
    wid = be.window_id(w)
    maximized = be.is_maximized(w, area, gap)
    target = pick_zone(rect, rects, direction)
    if target is None and maximized and direction in ("left", "right"):
        # From full screen, Left/Right take the zone on that edge.
        edge = min if direction == "left" else max
        target = edge(range(len(rects)), key=lambda i: center(rects[i])[0])
    if target is not None:
        snap_to(be, st, w, rects[target])
    elif direction == "up" and not maximized:
        st["saved"].setdefault(wid, be.remember(w))
        be.maximize(w, area, gap)
    elif direction == "down":
        be.restore(w, st["saved"].pop(wid, None))


def snap_to(be, st, w, rect):
    be.leave_fullscreen(w, st)
    st["saved"].setdefault(be.window_id(w), be.remember(w))
    be.place(w, rect)


def act_zone(be, cfg, st, n):
    w = be.active()
    if not w:
        return
    rects = zone_rects(active_layout(cfg, st), be.work_area(w), be.gap(cfg))
    if 1 <= n <= len(rects):
        snap_to(be, st, w, rects[n - 1])


def act_arrange(be, cfg, st):
    w = be.active()
    if not w:
        return
    rects = zone_rects(active_layout(cfg, st), be.work_area(w), be.gap(cfg))
    windows = sorted(be.workspace_windows(w), key=lambda c: center(be.rect(c)))
    for i, c in enumerate(windows):
        snap_to(be, st, c, rects[i % len(rects)])


def set_layout(cfg, st, lid):
    ids = [l["id"] for l in cfg["layouts"]]
    if lid not in ids:
        raise SystemExit(f"w-manager: no layout '{lid}' (have: {', '.join(ids)})")
    st["active"] = lid


def step_layout(cfg, st, delta):
    ids = [l["id"] for l in cfg["layouts"]]
    cur = active_layout(cfg, st)["id"]
    st["active"] = ids[(ids.index(cur) + delta) % len(ids)]


def edit_layouts(mutate):
    path = config_path()
    load_config()  # creates the file on first use
    raw = read_json(path, {})
    raw.setdefault("layouts", [])
    mutate(raw)
    write_json(path, raw)


# ---------------------------------------------------------------- Windows hotkey daemon

VK = {"left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "space": 0x20, "tab": 0x09,
      "enter": 0x0D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}
MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "super": 0x8}


def parse_hotkey(text: str):
    mods, vk = 0, None
    for part in text.lower().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part in VK:
            vk = VK[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", part):
            vk = 0x6F + int(part[1:])
        else:
            raise ValueError(f"unknown key '{part}' in '{text}'")
    if vk is None:
        raise ValueError(f"no key in '{text}'")
    return mods, vk


def log(text: str) -> None:
    """Print, and on Windows also append to daemon.log: pythonw has no console."""
    print(text, file=sys.stderr)
    if IS_WINDOWS:
        try:
            os.makedirs(state_dir(), exist_ok=True)
            path = os.path.join(state_dir(), "daemon.log")
            if os.path.exists(path) and os.path.getsize(path) > 256 * 1024:
                os.replace(path, path + ".old")
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
        except OSError:
            pass


def daemon_pid_path() -> str:
    return os.path.join(state_dir(), "daemon.json")


def stop_daemon() -> bool:
    """Ask a running daemon to quit. True when one was running."""
    if not IS_WINDOWS:
        raise SystemExit("w-manager: stop is for Windows")
    import ctypes
    info = read_json(daemon_pid_path(), {})
    tid = info.get("thread") if isinstance(info, dict) else None
    ok = bool(tid) and bool(ctypes.WinDLL("user32").PostThreadMessageW(int(tid), 0x0012, 0, 0))  # WM_QUIT
    try:
        os.remove(daemon_pid_path())
    except OSError:
        pass
    return ok


def run_daemon():
    if not IS_WINDOWS:
        raise SystemExit("w-manager: the daemon is for Windows; on Linux, Hyprland binds the keys (see README)")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    # One daemon per user session; a second start just exits.
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    mutex = kernel32.CreateMutexW(None, False, "Local\\W_Manager-daemon")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        log("W_Manager is already running")
        return

    cfg = load_config()
    keys = cfg["keys"]
    actions = {}
    names = ["left", "right", "up", "down", "fullscreen", "close", "minimize", "unminimize",
             "next-layout", "prev-layout", "arrange"]
    bindings = [(name, keys.get(name)) for name in names if keys.get(name)]
    zone_mod = keys.get("zones")
    if zone_mod:
        bindings += [(f"zone{n}", f"{zone_mod}+{n}") for n in range(1, 10)]

    taken = []
    for hid, (name, combo) in enumerate(bindings, start=1):
        try:
            mods, vk = parse_hotkey(combo)
        except ValueError as e:
            log(f"w-manager: {e}")
            continue
        if not user32.RegisterHotKey(None, hid, mods | 0x4000, vk):  # MOD_NOREPEAT
            log(f"w-manager: {combo} is already taken by another program")
            taken.append(combo)
            continue
        actions[hid] = name

    write_json(daemon_pid_path(), {"pid": os.getpid(), "thread": kernel32.GetCurrentThreadId()})
    log(f"W_Manager {VERSION}: {len(actions)} hotkeys active")

    global NOTIFY_HOOK
    tray = None
    try:
        import wm_windows
        tray = wm_windows.Tray(on_quit=lambda: user32.PostQuitMessage(0))
        NOTIFY_HOOK = tray.set_tip
        tray.set_tip("Layout: " + active_layout(cfg, load_state())["name"])
    except Exception as e:  # the keys work without the icon
        log(f"w-manager: tray icon: {e}")
    if taken and sys.stdout is None:  # started without a console: say it once on screen
        user32.MessageBoxW(None, "These keys are used by another program and were skipped:\n\n"
                           + "\n".join(taken), "W_Manager", 0x30)

    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.hWnd:  # the tray icon's window
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
                continue
            if msg.message == 0x0312 and msg.wParam in actions:  # WM_HOTKEY
                name = actions[msg.wParam]
                try:
                    if name.startswith("zone"):
                        run_action(["zone", name[4:]])
                    elif name in ("left", "right", "up", "down"):
                        run_action(["move", name])
                    elif name in ("next-layout", "prev-layout"):
                        run_action(["layout", name.split("-")[0]])
                    else:
                        run_action([name])
                except Exception as e:  # keep the daemon alive
                    log(f"w-manager: {name}: {e}")
    finally:
        if tray:
            tray.remove()
        for hid in actions:
            user32.UnregisterHotKey(None, hid)
        log("W_Manager stopped")
        kernel32.CloseHandle(mutex)


# ---------------------------------------------------------------- settings


def set_option(key: str, value) -> None:
    """Change one top-level option in layouts.json (gap, notify, tray)."""
    if key == "gap":
        if value != "auto":
            value = int(value)
            if not 0 <= value <= 200:
                raise ValueError("gap must be 0..200 or auto")
    elif key in ("notify", "tray"):
        value = bool(value)
    else:
        raise ValueError(f"unknown option '{key}'")
    edit_layouts(lambda raw: raw.__setitem__(key, value))


KEY_NAMES = ["left", "right", "up", "down", "fullscreen", "close", "minimize", "unminimize",
             "next-layout", "prev-layout", "arrange", "zones"]


def set_key(name: str, combo: str) -> None:
    """Change a Windows hotkey; empty turns it off. Validated before saving."""
    if name not in KEY_NAMES:
        raise ValueError(f"unknown key name '{name}'")
    combo = combo.strip().lower()
    if combo:
        parse_hotkey(combo + ("+1" if name == "zones" else ""))

    def change(raw):
        keys = raw.get("keys") if isinstance(raw.get("keys"), dict) else {}
        keys[name] = combo
        raw["keys"] = keys

    edit_layouts(change)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def pythonw_path() -> str:
    exe = sys.executable or "python"
    if IS_WINDOWS:
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(w):
            return w
    return exe


def autostart_get() -> bool:
    if IS_WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, "W_Manager")
                return True
        except OSError:
            return False
    return bool(load_config().get("tray", True))


def autostart_set(on: bool) -> None:
    """Windows: the Run registry value starts the daemon (keys + tray) at sign-in.
    Linux: Hyprland runs `w-manager tray --autostart`, which exits when this is off."""
    if IS_WINDOWS:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                cmd = f'"{pythonw_path()}" "{os.path.join(app_dir(), "w_manager.py")}" daemon'
                winreg.SetValueEx(k, "W_Manager", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, "W_Manager")
                except OSError:
                    pass
        # The 1.x CLI "startup on" left a script in the Startup folder.
        old = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                           "arch-d-wmanager.vbs")
        if os.path.exists(old):
            os.remove(old)
    else:
        set_option("tray", on)


def spawn_detached(args) -> None:
    """Start a process that outlives this one, with no console window."""
    if IS_WINDOWS:
        subprocess.Popen(args, creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | NEW_PROCESS_GROUP
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
    else:
        subprocess.Popen(args, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


def self_command(*args):
    """The command line that runs this program with args."""
    script = os.path.join(app_dir(), "w_manager.py")
    return [pythonw_path() if IS_WINDOWS else sys.executable, script, *args]


def is_omarchy_plugin() -> bool:
    return os.path.isfile(os.path.join(os.path.dirname(app_dir()), "manifest.json"))


# ---------------------------------------------------------------- updates from GitHub
#
# Releases of github.com/eudunitrwe/w-manager. The repository is private, so a
# token is needed: W_MANAGER_GITHUB_TOKEN, the token saved in the settings
# (state dir, github-token), or the GitHub CLI's (`gh auth token`). How the
# update is applied depends on how this copy was installed:
#   git checkout (Omarchy plugin)   git pull --ff-only
#   Windows installer               download Setup.exe and run it silently
#   linux/install.sh copy           download the source and run its install.sh

MAX_DOWNLOAD = 64 * 1024 * 1024


def token_path() -> str:
    return os.path.join(state_dir(), "github-token")


def token_get() -> str:
    tok = os.environ.get("W_MANAGER_GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    try:
        with open(token_path(), encoding="utf-8") as f:
            tok = f.read().strip()
        if tok:
            return tok
    except OSError:
        pass
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=5,
                             creationflags=0x08000000 if IS_WINDOWS else 0)  # CREATE_NO_WINDOW
        tok = out.stdout.strip()
        if out.returncode == 0 and re.fullmatch(r"[A-Za-z0-9_]{20,255}", tok):
            return tok
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def token_source() -> str:
    if os.environ.get("W_MANAGER_GITHUB_TOKEN", "").strip():
        return "env"
    if os.path.exists(token_path()):
        return "saved"
    return "gh" if token_get() else ""


def token_set(tok: str) -> None:
    tok = tok.strip()
    if tok and not re.fullmatch(r"[A-Za-z0-9_]{20,255}", tok):
        raise ValueError("that does not look like a GitHub token")
    if not tok:
        try:
            os.remove(token_path())
        except OSError:
            pass
        return
    os.makedirs(state_dir(), exist_ok=True)
    fd = os.open(token_path(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok + "\n")


class UpdateError(Exception):
    pass


def _http(url: str, accept: str, limit: int, auth: bool = True) -> bytes:
    """GET with the token, following redirects by hand: GitHub sends downloads
    to signed URLs that refuse a second Authorization header."""
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    tok = token_get() if auth else ""
    for _ in range(5):
        if not url.startswith("https://"):
            raise UpdateError("refusing a non-HTTPS URL")
        headers = {"Accept": accept, "User-Agent": "w-manager-updater", "X-GitHub-Api-Version": "2022-11-28"}
        if tok and url.startswith("https://api.github.com/"):
            headers["Authorization"] = f"Bearer {tok}"
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=30) as r:
                data = r.read(limit + 1)
                if len(data) > limit:
                    raise UpdateError("download too large")
                return data
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                url = e.headers["Location"]
                continue
            if e.code in (401, 403, 404):
                raise UpdateError("GitHub refused access: the repository is private, so W_Manager needs a "
                                  "GitHub token (Settings > Updates) or a logged-in GitHub CLI (gh auth login)")
            raise UpdateError(f"GitHub answered HTTP {e.code}")
        except urllib.error.URLError as e:
            raise UpdateError(f"cannot reach GitHub: {e.reason}")
    raise UpdateError("too many redirects")


def parse_version(text: str):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(text).strip())
    return tuple(int(x) for x in m.groups()) if m else None


def update_check() -> dict:
    """Latest release vs this version. Raises UpdateError."""
    data = json.loads(_http(f"https://api.github.com/repos/{REPO}/releases/latest",
                            "application/vnd.github+json", 2 * 1024 * 1024))
    tag = str(data.get("tag_name", ""))
    latest = parse_version(tag)
    if not latest:
        raise UpdateError(f"unexpected release tag '{tag[:40]}'")
    assets = [{"name": str(a.get("name", "")), "url": str(a.get("url", "")), "size": int(a.get("size") or 0)}
              for a in data.get("assets") or [] if isinstance(a, dict)]
    return {
        "current": VERSION,
        "latest": ".".join(map(str, latest)),
        "tag": tag,
        "newer": latest > parse_version(VERSION),
        "notes": str(data.get("body") or "")[:4000],
        "url": str(data.get("html_url") or ""),
        "assets": assets,
        "method": update_method(),
    }


def update_method() -> str:
    root = os.path.dirname(app_dir())
    if os.path.isdir(os.path.join(root, ".git")):
        return "git"
    return "windows" if IS_WINDOWS else "linux"


def update_install(info: dict | None = None) -> str:
    """Apply the latest release. Returns a short message. Raises UpdateError."""
    info = info or update_check()
    method = info["method"]
    if method == "git":
        root = os.path.dirname(app_dir())
        dirty = subprocess.run(["git", "-C", root, "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True)
        if dirty.stdout.strip():
            raise UpdateError(f"{root} has local changes; commit or stash them first")
        out = subprocess.run(["git", "-C", root, "pull", "--ff-only"], capture_output=True, text=True)
        if out.returncode != 0:
            raise UpdateError("git pull failed: " + (out.stderr or out.stdout).strip()[:300])
        return "updated with git pull"
    if not info["newer"]:
        return "already up to date"

    import tempfile
    if method == "windows":
        asset = next((a for a in info["assets"] if re.fullmatch(r"W_Manager-Setup-[\d.]+\.exe", a["name"])), None)
        if not asset or not asset["url"].startswith(f"https://api.github.com/repos/{REPO}/releases/assets/"):
            raise UpdateError("the release has no Windows installer")
        data = _http(asset["url"], "application/octet-stream", MAX_DOWNLOAD)
        if not data.startswith(b"MZ"):
            raise UpdateError("the download is not a Windows program")
        path = os.path.join(tempfile.gettempdir(), asset["name"])
        with open(path, "wb") as f:
            f.write(data)
        # The installer stops this copy, replaces the files and starts the new one.
        spawn_detached([path, "/S"])
        return f"installing {info['latest']}"

    # linux/install.sh copy: fetch the tagged source and run its installer.
    import tarfile
    data = _http(f"https://api.github.com/repos/{REPO}/tarball/{info['tag']}", "application/vnd.github+json",
                 MAX_DOWNLOAD)
    work = tempfile.mkdtemp(prefix="w-manager-update-")
    archive = os.path.join(work, "source.tar.gz")
    with open(archive, "wb") as f:
        f.write(data)
    src = os.path.join(work, "src")
    os.makedirs(src)
    with tarfile.open(archive) as tar:
        try:
            tar.extractall(src, filter="data")
        except TypeError:  # Python < 3.12 has no filter; reject unsafe members ourselves
            for m in tar.getmembers():
                target = os.path.realpath(os.path.join(src, m.name))
                if not target.startswith(os.path.realpath(src) + os.sep) or m.issym() or m.islnk() or m.isdev():
                    raise UpdateError("unsafe file in the downloaded archive")
            tar.extractall(src)
    tops = os.listdir(src)
    installer = os.path.join(src, tops[0], "linux", "install.sh") if len(tops) == 1 else ""
    if not os.path.isfile(installer):
        raise UpdateError("the downloaded source has no linux/install.sh")
    out = subprocess.run(["bash", installer], capture_output=True, text=True)
    if out.returncode != 0:
        raise UpdateError("install.sh failed: " + (out.stderr or out.stdout).strip()[-400:])
    return f"updated to {info['latest']}"


# ---------------------------------------------------------------- CLI

USAGE = """usage: w-manager <command>

  move left|right|up|down     move the active window to the next zone that way
  zone <n>                    move the active window to zone n
  arrange                     put every window of the workspace into the zones
  fullscreen                  full screen on / off for the active window
  close | minimize | unminimize
  layout list [--json]        list layouts (* marks the active one)
  layout set <id>             choose the active layout
  layout next | prev
  layout add <name> <spec>    e.g. layout add "Code" "cols 65 35"
  layout remove <id>
  status --json               active layout, layouts and options, for the UIs
  config                      print the layouts file path
  set gap <px|auto> | set notify on|off
  key <name> <combo>          (Windows) change a hotkey, e.g. key fullscreen alt+enter
  autostart on|off|status     start with the system (Windows: keys + tray; Linux: tray)
  settings                    open the settings window
  tray [--autostart]          (Linux without Omarchy) tray icon
  update check [--json] | update install
  token set <token> | token clear | token status   GitHub token for updates
  daemon                      (Windows) hotkeys and tray icon
  stop                        (Windows) stop the running daemon

specs: cols 60 40 | rows 50 50 | grid 3x2 | main 60 3 | main-right 65 2
"""


def run_action(argv):
    cfg = load_config()
    st = load_state()
    cmd, args = (argv[0], argv[1:]) if argv else ("help", [])

    if cmd in ("help", "-h", "--help"):
        print(USAGE)
        return
    if cmd == "version":
        print(VERSION)
        return
    if cmd == "config":
        print(config_path())
        return
    if cmd == "daemon":
        return run_daemon()
    if cmd in ("autostart", "startup"):
        sub = (args or ["status"])[0]
        if sub in ("on", "off"):
            autostart_set(sub == "on")
        print("on" if autostart_get() else "off")
        return
    if cmd == "stop":
        print("stopped" if stop_daemon() else "not running")
        return
    if cmd == "set":
        if len(args) != 2 or args[0] not in ("gap", "notify", "tray"):
            raise SystemExit("w-manager: set gap <px|auto> | set notify on|off | set tray on|off")
        try:
            value = args[1] if args[0] == "gap" else args[1] in ("on", "true", "1", "yes")
            set_option(args[0], value)
        except ValueError as e:
            raise SystemExit(f"w-manager: {e}")
        return
    if cmd == "key":
        if len(args) not in (1, 2):
            raise SystemExit("w-manager: key <name> <combo>   (empty combo turns it off)")
        try:
            set_key(args[0], args[1] if len(args) == 2 else "")
        except ValueError as e:
            raise SystemExit(f"w-manager: {e}")
        return
    if cmd == "token":
        sub = (args or ["status"])[0]
        if sub == "set" and len(args) == 2:
            try:
                token_set(args[1])
            except ValueError as e:
                raise SystemExit(f"w-manager: {e}")
        elif sub == "clear":
            token_set("")
        print(token_source() or "none")
        return
    if cmd == "update":
        sub = (args or ["check"])[0]
        try:
            if sub == "check":
                info = update_check()
                if "--json" in args:
                    print(json.dumps(info, ensure_ascii=False))
                else:
                    print(f"{info['current']} installed, {info['latest']} latest"
                          + (" — update available" if info["newer"] else " — up to date"))
            elif sub == "install":
                print(update_install())
            else:
                raise SystemExit("w-manager: update check | update install")
        except UpdateError as e:
            if "--json" in args:
                print(json.dumps({"error": str(e)}))
                raise SystemExit(1)
            raise SystemExit(f"w-manager: {e}")
        return
    if cmd == "settings":
        if IS_WINDOWS:
            import wm_windows
            return wm_windows.run_settings()
        if is_omarchy_plugin() and "--gtk" not in args:
            # On Omarchy the settings are the bar widget's panel.
            subprocess.run(["omarchy-shell", "shell", "toggle", "yuki.w-manager"])
            return
        import wm_linux
        return wm_linux.run_settings()
    if cmd == "tray":
        if IS_WINDOWS:
            raise SystemExit("w-manager: on Windows the tray icon is part of `w-manager daemon`")
        if "--autostart" in args and not cfg.get("tray", True):
            return
        import wm_linux
        return wm_linux.run_tray()

    if cmd == "status":
        active = active_layout(cfg, st)["id"]
        print(json.dumps({"active": active, "layouts": cfg["layouts"], "version": VERSION,
                          "gap": cfg.get("gap"), "notify": bool(cfg.get("notify", True)),
                          "keys": cfg.get("keys")}, ensure_ascii=False))
        return

    if cmd == "layout":
        sub = args[0] if args else "list"
        if sub == "list":
            active = active_layout(cfg, st)["id"]
            if "--json" in args:
                print(json.dumps(cfg["layouts"], ensure_ascii=False))
            else:
                for l in cfg["layouts"]:
                    mark = "*" if l["id"] == active else " "
                    print(f"{mark} {l['id']:<16} {l['name']:<20} {l.get('spec') or str(len(l['zones'])) + ' zones'}")
            return
        if sub in ("set", "next", "prev"):
            if sub == "set":
                if len(args) < 2:
                    raise SystemExit("w-manager: layout set <id>")
                set_layout(cfg, st, args[1])
            else:
                step_layout(cfg, st, 1 if sub == "next" else -1)
            save_state(st)
            if cfg.get("notify", True):
                lay = active_layout(cfg, st)
                try:
                    backend().notify(f"Layout: {lay['name']}")
                except SystemExit:
                    pass
            return
        if sub == "add":
            if len(args) < 3:
                raise SystemExit('w-manager: layout add <name> <spec>   e.g. layout add "Code" "cols 65 35"')
            name, spec = args[1][:60], " ".join(args[2:])
            try:
                parse_spec(spec)
            except (ValueError, IndexError) as e:
                raise SystemExit(f"w-manager: {e}")
            lid = slugify(name)

            def add(raw):
                raw["layouts"] = [l for l in raw["layouts"] if slugify(str(l.get("id") or l.get("name", ""))) != lid]
                raw["layouts"].append({"id": lid, "name": name, "spec": spec})

            edit_layouts(add)
            print(f"w-manager: added layout '{lid}'")
            return
        if sub == "remove":
            if len(args) < 2:
                raise SystemExit("w-manager: layout remove <id>")
            lid = args[1]
            edit_layouts(lambda raw: raw.__setitem__(
                "layouts", [l for l in raw["layouts"] if slugify(str(l.get("id") or l.get("name", ""))) != lid]))
            return
        raise SystemExit(f"w-manager: unknown layout command '{sub}'")

    be = backend()
    if cmd == "move":
        if not args or args[0] not in ("left", "right", "up", "down"):
            raise SystemExit("w-manager: move left|right|up|down")
        act_move(be, cfg, st, args[0])
    elif cmd == "zone":
        act_zone(be, cfg, st, int(args[0]) if args and args[0].isdigit() else 0)
    elif cmd == "arrange":
        act_arrange(be, cfg, st)
    elif cmd == "fullscreen":
        w = be.active()
        if w:
            be.toggle_fullscreen(w, st)
    elif cmd == "close":
        w = be.active()
        if w:
            be.close(w)
            st["saved"].pop(be.window_id(w), None)
            st.setdefault("fullscreen", {}).pop(be.window_id(w), None)
    elif cmd == "minimize":
        w = be.active()
        if w:
            be.minimize(w, st)
    elif cmd == "unminimize":
        be.unminimize(st)
    else:
        raise SystemExit(f"w-manager: unknown command '{cmd}'\n\n{USAGE}")

    # Forget remembered sizes of windows that are long gone.
    if len(st["saved"]) > 200:
        st["saved"] = dict(list(st["saved"].items())[-100:])
    save_state(st)


def main():
    # The UI modules `import w_manager`; let them share this module.
    sys.modules.setdefault("w_manager", sys.modules[__name__])
    if app_dir() not in sys.path:
        sys.path.insert(0, app_dir())
    migrate_old_dirs()
    try:
        run_action(sys.argv[1:])
    except subprocess.CalledProcessError as e:
        raise SystemExit(f"w-manager: {' '.join(e.cmd)} failed")


if __name__ == "__main__":
    main()
