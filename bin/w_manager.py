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
  Alt+R                   back to its normal size (the one it had before
                          W_Manager moved it); auto arrange leaves it alone
                          until it is moved to a zone again
  Alt+Q                   close the window
  Alt+M                   minimize the window
  Alt+Shift+M             bring back the last minimized window
  Alt+L / Alt+Shift+L     next / previous layout
  Alt+A                   arrange every window of the workspace into the zones
  Alt+Shift+1..9          move the window to zone N
  Alt+Shift+Left/Right    move the window to the monitor on that side (same
                          zone there; with one other monitor, either key)
  Alt+Ctrl+arrows         focus the window that way, on any monitor
  Alt+Tab / Alt+Shift+Tab (Linux) focus the next / previous window, through
                          the windows shown on every monitor

Auto arrange (on by default): a window that opens goes into the next zone,
from the left of the screen; the layout follows the number of windows
(1-2 Halves, 3 Thirds, 4+ Grid 2x2, all changeable in the settings). On
Linux `w-manager watch` listens to Hyprland's events (the Omarchy bar widget
or the exec-once line starts it); on Windows the daemon does it.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time

VERSION = "2.14.0"
REPO = "eudunitrwe/omarchy-w-manager"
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
        "restore": "alt+r",
        "minimize": "alt+m",
        "unminimize": "alt+shift+m",
        "next-layout": "alt+l",
        "prev-layout": "alt+shift+l",
        "arrange": "alt+a",
        "monitor-left": "alt+shift+left",
        "monitor-right": "alt+shift+right",
        "focus-left": "alt+ctrl+left",
        "focus-right": "alt+ctrl+right",
        "focus-up": "alt+ctrl+up",
        "focus-down": "alt+ctrl+down",
        # Windows' own Alt+Tab already goes through every monitor (and cannot
        # be taken over); give these a key in the settings to have them.
        "focus-next": "",
        "focus-prev": "",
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
    # Arrange windows by themselves when they open (and close).
    "auto": {
        "enabled": True,
        # count: the layout depends on how many windows there are (steps[n-1]
        # for n windows, the last step for more); active: always the layout
        # picked with Alt+L, windows past the last zone start over at zone 1.
        "mode": "count",
        "steps": ["halves", "halves", "thirds", "grid"],
        "on_close": True,  # close the gap a closed window leaves
        "exclude": [],  # app classes (Linux) / program names (Windows) left alone
    },
}

# Pseudo layout for an auto step: one zone, the whole work area.
FULL_LAYOUT = {"id": "full", "name": "Maximized", "zones": [[0.0, 0.0, 1.0, 1.0]], "spec": "cols 100"}
MAX_STEPS = 9

NOTIFY_HOOK = None  # set by the Windows tray

MAX_LAYOUTS = 64
MAX_ZONES = 32
MAX_FIT_ZONES = 64  # zones a layout grows to so that every window has its own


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
    cfg["auto"] = clean_auto(raw.get("auto"))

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


def clean_auto(raw):
    auto = dict(DEFAULT_CONFIG["auto"])
    if not isinstance(raw, dict):
        return auto
    for key in ("enabled", "on_close"):
        if key in raw:
            auto[key] = bool(raw[key])
    if raw.get("mode") in ("count", "active"):
        auto["mode"] = raw["mode"]
    steps = raw.get("steps")
    if isinstance(steps, list):
        steps = [slugify(str(x)) for x in steps if isinstance(x, str) and x.strip()][:MAX_STEPS]
        if steps:
            auto["steps"] = steps
    if isinstance(raw.get("exclude"), list):
        auto["exclude"] = [str(x).strip()[:100] for x in raw["exclude"] if str(x).strip()][:50]
    return auto


def load_state():
    st = read_json(state_path(), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("active", "")
    st.setdefault("saved", {})
    st.setdefault("minimized", [])
    if not isinstance(st.get("auto"), dict):
        st["auto"] = {}  # workspace -> {"order": [window ids], "layout": id}
    if not isinstance(st.get("side"), dict):
        st["side"] = {}  # window -> the side Alt+Shift+Left/Right sent it to, for auto arrange
    if not isinstance(st.get("free"), list):
        st["free"] = []  # windows put back to their normal size: auto arrange skips them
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


def fit_layout(layout, count: int, area=None):
    """The layout with at least `count` zones, so no two windows ever share
    one (and so never overlap). A layout with enough zones is returned as it
    is. Otherwise: "main" gets a taller stack, "grid" more cells (the last
    row's cells widen to fill it), and any other layout, including ones drawn
    in the editor, has its biggest zone split in two along its longer side
    until there are enough; the first zone is split last, so a main window
    stays big. The id and name stay, so the layout is still the same one."""
    zones = [list(z) for z in layout["zones"]]
    if count <= len(zones) or count < 1:
        return layout
    count = min(count, MAX_FIT_ZONES)
    parts = str(layout.get("spec") or "").strip().lower().split()
    kind = parts[0] if parts else ""
    try:
        if kind in ("main", "main-left", "main-right") and count - 1 <= 8:
            main = parts[1] if len(parts) > 1 else "60"
            zones = parse_spec(f"{kind} {main} {count - 1}")
        elif kind == "grid":
            cols = max(1, math.ceil(math.sqrt(count)))
            rows = math.ceil(count / cols)
            zones = []
            for r in range(rows):
                n = min(cols, count - r * cols)
                zones += [[c / n, r / rows, 1 / n, 1 / rows] for c in range(n)]
    except (ValueError, IndexError):
        pass
    aspect = (area[2] / area[3]) if area and area[3] > 0 else 16 / 9
    while len(zones) < count:
        # Biggest zone; on a tie the later one, so zone 1 is kept whole longest.
        i = max(range(len(zones)), key=lambda k: (round(zones[k][2] * zones[k][3], 6), k))
        x, y, w, h = zones[i]
        if w * aspect >= h:
            a, b = [x, y, w / 2, h], [x + w / 2, y, w / 2, h]
        else:
            a, b = [x, y, w, h / 2], [x, y + h / 2, w, h / 2]
        zones[i:i + 1] = [a, b]
    return dict(layout, zones=zones)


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
    dispatching an empty Lua function: a Lua Hyprland runs it and answers
    "ok", a classic one rejects it as an unknown dispatcher. Neither leaves an
    entry in `hyprctl configerrors` (a bad Lua dispatcher would, and Hyprland
    would show it as a config error). Override with W_MANAGER_HYPR=lua or
    =classic.
    """

    name = "hyprland"

    def __init__(self):
        self._mode = os.environ.get("W_MANAGER_HYPR") or None

    def mode(self) -> str:
        if self._mode not in ("lua", "classic"):
            out = subprocess.run(["hyprctl", "dispatch", "function() end"],
                                 capture_output=True, text=True)
            self._mode = "lua" if out.stdout.strip() == "ok" else "classic"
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

    def _fullscreen_leave(self, win, state):
        """Out of full screen (state 2, 3) or maximized (1). A toggle in the
        other mode would not end it: maximized + toggle "fullscreen" = 2."""
        if self.mode() == "classic":
            self._focus_window(win)
        mode = "maximized" if state == 1 else "fullscreen"
        self._dispatch(f'hl.dsp.window.fullscreen({{ window = "{win}", mode = "{mode}", action = "unset" }})',
                       "fullscreenstate 0 0")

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

    # Omarchy gives every floating window a titlebar (hyprbars) drawn above
    # the window, outside its "at"/"size". Every rect W_Manager deals in is the
    # outer one, titlebar included, so the bar never slides under the top bar.
    # `hyprctl decorations` lists "Hyprbar" on every window, also the ones the
    # bar is not drawn on, so the windows without one follow Omarchy's own
    # hyprbars:no_bar rules (default/hypr/workspace-modes.lua). Hyprland
    # matches a rule's class against the whole class: Chrome web apps
    # ("chrome-<site>__...") are not the browser and do get a titlebar.
    _CSD_APPS_DEFAULT = r"((google-)?[cC]hrom(e|ium)|[bB]rave-(browser|origin)|[mM]icrosoft-edge|Vivaldi-stable|helium)"
    _NO_BAR_CLASSES = re.compile(r"WebcamOverlay-(small|medium|large)")

    def _csd_apps(self):
        """Omarchy's o.self_framed_apps (= o.chromium_browsers), read from its
        helpers.lua so the two stay in step; the 3.x value when not found."""
        if getattr(self, "_csd_re", None) is None:
            pattern = self._CSD_APPS_DEFAULT
            base = os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy"
            try:
                with open(os.path.join(base, "default", "hypr", "helpers.lua"), encoding="utf-8") as f:
                    m = re.search(r'^o\.chromium_browsers\s*=\s*"([^"\\]+)"', f.read(), re.M)
                if m:
                    pattern = m.group(1)
            except OSError:
                pass
            try:
                self._csd_re = re.compile(pattern)
            except re.error:
                self._csd_re = re.compile(self._CSD_APPS_DEFAULT)
        return self._csd_re

    def no_bar(self, w) -> bool:
        cls = w.get("class") or ""
        tags = [str(t).rstrip("*") for t in w.get("tags") or []]
        return bool(self._csd_apps().fullmatch(cls) or self._NO_BAR_CLASSES.fullmatch(cls) or "pip" in tags
                    or (cls == "Hermes" and w.get("title") == "Hermes HUD"))

    def titlebar(self, w) -> int:
        if os.environ.get("W_MANAGER_TITLEBAR"):
            return int(os.environ["W_MANAGER_TITLEBAR"])
        if not titlebars_on():
            return 0
        # Tiled windows have no titlebar; a maximized one (fullscreen 1) keeps
        # it, only real full screen (2, 3) hides it.
        if not w.get("floating") or (w.get("fullscreen") or 0) >= 2 or self.no_bar(w):
            return 0
        try:
            decos = json.loads(subprocess.run(["hyprctl", "decorations", f'address:{w["address"]}', "-j"],
                                              capture_output=True, text=True).stdout or "[]")
        except ValueError:
            return 0
        if not any(d.get("decorationName") == "Hyprbar" for d in decos or []):
            return 0  # the titlebars plugin is not loaded
        if getattr(self, "_bar_height", None) is None:
            try:
                out = subprocess.run(["hyprctl", "getoption", "plugin:hyprbars:bar_height", "-j"],
                                     capture_output=True, text=True).stdout
                self._bar_height = int(json.loads(out).get("int") or 0)
            except (ValueError, AttributeError, TypeError):
                self._bar_height = 30
        return self._bar_height

    def rect(self, w):
        tb = self.titlebar(w)
        return (w["at"][0], w["at"][1] - tb, w["size"][0], w["size"][1] + tb)

    def work_area(self, w):
        mons = self._json("monitors") or []
        mon = next((m for m in mons if m["id"] == w.get("monitor")), mons[0])
        return self._mon_area(mon)

    def monitors(self):
        """Every monitor as {"key", "area", "workspace"} (its shown workspace)."""
        return [{"key": str(m["id"]), "area": self._mon_area(m), "workspace": m.get("activeWorkspace", {}).get("id")}
                for m in (self._json("monitors") or []) if not m.get("disabled")]

    def monitor_key(self, w) -> str:
        return str(w.get("monitor"))

    def move_to_monitor(self, w, mon, rect, maximize=False):
        win = f'address:{w["address"]}'
        ws = mon["workspace"]
        self._dispatch(f'hl.dsp.window.move({{ workspace = "{ws}", follow = true, window = "{win}" }})',
                       f"movetoworkspace {ws},{win}")
        self.place(w, rect)

    @staticmethod
    def _mon_area(mon):
        scale = mon.get("scale") or 1
        width, height = mon["width"] / scale, mon["height"] / scale
        if mon.get("transform", 0) % 2 == 1:
            width, height = height, width
        l, t, r, b = (mon.get("reserved") or [0, 0, 0, 0])[:4]
        return (mon["x"] + l, mon["y"] + t, width - l - r, height - t - b)

    def remember(self, w):
        return {"rect": list(self.rect(w)), "floating": bool(w.get("floating"))}

    def place(self, w, rect, focus=True):
        win = f'address:{w["address"]}'
        if w.get("fullscreen"):
            self._fullscreen_leave(win, w["fullscreen"])
        if not w.get("floating"):
            self._float(win, True)
        x, y, width, height = (int(v) for v in rect)
        tb = self.titlebar(dict(w, fullscreen=0, floating=True))  # floated and out of full screen above
        y, height = y + tb, height - tb
        x, y, width, height = self._snap(x, y, width, height)
        self._dispatch(f'hl.dsp.window.resize({{ window = "{win}", x = {width}, y = {height} }})',
                       f"resizewindowpixel exact {width} {height},{win}")
        self._dispatch(f'hl.dsp.window.move({{ window = "{win}", x = {x}, y = {y} }})',
                       f"movewindowpixel exact {x} {y},{win}")
        # With follow_mouse the window under the cursor would take focus once
        # this one moves away; keep focus on the window that was moved.
        self._dispatch(f'hl.dsp.window.alter_zorder({{ window = "{win}", mode = "top" }})', f"alterzorder top,{win}")
        if focus:
            self._focus_window(win)

    def _snap(self, x, y, width, height):
        """Put every edge of the window on a whole physical pixel of its
        monitor. At a fractional scale (laptop 1.25) a window at y=66 starts on
        pixel 82.5, and while it animates Hyprland leaves a 1 px trail of its
        border under the top bar. Each edge moves at most a few pixels, ties
        towards the inside of the rect so it never grows into the bar."""
        cx, cy = x + width / 2, y + height / 2
        mon = None
        for m in self._json("monitors") or []:
            if m.get("disabled"):
                continue
            mx, my, mw, mh = self._mon_area(dict(m, reserved=[0, 0, 0, 0]))
            if mx <= cx < mx + mw and my <= cy < my + mh:
                mon = m
                break
        # Hyprland's scales are whole multiples of 1/120 (Wayland fractional
        # scale), but hyprctl may print them rounded (4/3 as 1.33): take the
        # nearest 1/120. A logical coordinate is then on a whole pixel every
        # `step` px: 1.25 → 4, 1.5 → 2, 4/3 → 3, 1.6 → 5, whole scales → 1.
        num = round(float((mon or {}).get("scale") or 1) * 120)
        step = 120 // math.gcd(num, 120) if num > 0 else 1
        # Past 6 px an edge would move more than is_placed tolerates; leave
        # such rare scales (1.125 → 8) as they are.
        if step <= 1 or step > 6:
            return x, y, width, height
        ox, oy = mon["x"], mon["y"]

        def snap(v, origin, inward):
            r = (v - origin) % step
            if r == 0:
                return v
            if 2 * r != step:
                return v - r if 2 * r < step else v - r + step
            return v - r + step if inward > 0 else v - r

        left, top = snap(x, ox, 1), snap(y, oy, 1)
        right, bottom = snap(x + width, ox, -1), snap(y + height, oy, -1)
        return left, top, right - left, bottom - top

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

    def restore_normal(self, w, saved, shift=0):
        """Alt+R: the size the window had before W_Manager moved it. A window
        that was floating gets its old place back; one that was tiled (its
        "size" was only its tile) floats in the middle of the screen at a
        comfortable size, so the zones around it stay as they are."""
        if saved and saved.get("floating"):
            self.place(w, saved["rect"])
            return
        if not saved and not w.get("floating"):
            return  # tiled and never touched: it already is as Hyprland made it
        ax, ay, aw, ah = self.work_area(w)
        width, height = round(aw * 0.6), round(ah * 0.7)
        step = 32 * (shift % 6)  # several at once: a cascade, not a pile
        self.place(w, (ax + (aw - width) // 2 - 80 + step, ay + (ah - height) // 2 - 80 + step, width, height)
                   if shift else (ax + (aw - width) // 2, ay + (ah - height) // 2, width, height))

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
        self._fullscreen_leave(f'address:{w["address"]}', w["fullscreen"])
        # Where it is now, out of full screen (and so place() leaves it be).
        now = next((c for c in (self._json("clients") or []) if c.get("address") == w["address"]), None)
        w.update(now or {}, fullscreen=0)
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

    # -- auto arrange
    def workspace_key(self, w) -> str:
        return str(w.get("workspace", {}).get("id"))

    def workspace_ref(self, key):
        """Something workspace_windows() and work_area() take, for a workspace
        that may have no window left; None when the workspace is gone."""
        try:
            wsid = int(key)
        except ValueError:
            return None
        ws = next((x for x in (self._json("workspaces") or []) if x.get("id") == wsid), None)
        return {"workspace": {"id": wsid}, "monitor": ws.get("monitorID")} if ws else None

    def is_tiled(self, w) -> bool:
        return not w.get("floating")

    def is_fullscreen(self, w, st) -> bool:
        return bool(w.get("fullscreen")) or bool(w.get("pinned"))

    def app_name(self, w) -> str:
        return str(w.get("class") or w.get("initialClass") or "")

    def is_placed(self, w, rect) -> bool:
        return bool(w.get("floating")) and same_rect(self.rect(w), rect, tol=5)

    def focus(self, w):
        self._focus_window(f'address:{w["address"]}')

    # -- focus navigation, across monitors
    def shown_windows(self):
        """Every window that can be seen now: on the workspace each monitor
        shows (and its open special workspace). On a workspace with a full
        screen window only that one counts, the others are behind it."""
        mons = [m for m in (self._json("monitors") or []) if not m.get("disabled")]
        shown = set()
        for m in mons:
            shown.add(m.get("activeWorkspace", {}).get("id"))
            special = m.get("specialWorkspace") or {}
            if special.get("name"):
                shown.add(special.get("id"))
        shown.discard(None)
        clients = [c for c in (self._json("clients") or [])
                   if c.get("workspace", {}).get("id") in shown and c.get("mapped", True) and not c.get("hidden")]
        full = {c["workspace"]["id"] for c in clients if c.get("fullscreen")}
        return [c for c in clients if c["workspace"]["id"] not in full or c.get("fullscreen")]

    def focused_area(self):
        """Work area of the monitor with the focus (for an empty workspace)."""
        mons = [m for m in (self._json("monitors") or []) if not m.get("disabled")]
        mon = next((m for m in mons if m.get("focused")), mons[0] if mons else None)
        return self._mon_area(mon) if mon else None

    def activate(self, w):
        """Focus a window (any monitor) and bring it above the others."""
        self._focus_window(f'address:{w["address"]}')
        self._dispatch("hl.dsp.window.bring_to_top()", "bringactivetotop")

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

    def _monitor(self, w):
        if w.get("monitor"):
            return self.wt.HMONITOR(int(w["monitor"]))
        return self.user32.MonitorFromWindow(self._hwnd(w), 2)

    def work_area(self, w):
        mon = self._monitor(w)
        mi = self.MONITORINFO()
        mi.cbSize = self.ct.sizeof(mi)
        self.user32.GetMonitorInfoW(mon, self.ct.byref(mi))
        r = mi.rcWork
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def remember(self, w):
        return {"rect": list(self.rect(w)), "floating": True}

    def place(self, w, rect, focus=True):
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

    def monitors(self):
        found = []
        MONITORENUMPROC = self.ct.WINFUNCTYPE(self.wt.BOOL, self.wt.HMONITOR, self.wt.HDC,
                                              self.ct.POINTER(self.wt.RECT), self.wt.LPARAM)

        def cb(hmon, hdc, rect, data):
            mi = self.MONITORINFO()
            mi.cbSize = self.ct.sizeof(mi)
            if self.user32.GetMonitorInfoW(hmon, self.ct.byref(mi)):
                r = mi.rcWork
                found.append({"key": str(int(hmon)), "area": (r.left, r.top, r.right - r.left, r.bottom - r.top)})
            return True

        self.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
        return found

    def monitor_key(self, w) -> str:
        return str(int(self._monitor(w) or 0))

    def move_to_monitor(self, w, mon, rect, maximize=False):
        # Twice: a monitor with another DPI scale resizes the window once it
        # lands there, the second call puts it on the zone.
        self.place(w, rect)
        self.place(w, rect)
        if maximize:
            self.user32.ShowWindow(self._hwnd(w), 3)
        self.user32.SetForegroundWindow(self._hwnd(w))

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

    def restore_normal(self, w, saved, shift=0):
        self.restore(w, saved)
        self.user32.SetForegroundWindow(self._hwnd(w))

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

    def is_app_window(self, hwnd) -> bool:
        """A normal top-level window: shown, titled, not a tool window, popup or
        hidden (cloaked) UWP frame."""
        u = self.user32
        hwnd = getattr(hwnd, "value", hwnd)
        if not hwnd or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd) or u.GetWindowTextLengthW(hwnd) == 0:
            return False
        if u.GetWindowLongW(hwnd, -20) & 0x80:  # GWL_EXSTYLE, WS_EX_TOOLWINDOW
            return False
        if u.GetWindow(hwnd, 4):  # owned popup (dialogs)
            return False
        if hwnd == u.GetShellWindow():
            return False
        cloaked = self.wt.DWORD()
        self.dwm.DwmGetWindowAttribute(hwnd, 14, self.ct.byref(cloaked), 4)
        return not cloaked.value

    def workspace_windows(self, w):
        target = self._monitor(w)
        found = []
        WNDENUMPROC = self.ct.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)
        u = self.user32

        def cb(hwnd, _):
            if self.is_app_window(hwnd) and u.MonitorFromWindow(hwnd, 2) == target:
                found.append({"id": str(hwnd)})
            return True

        u.EnumWindows(WNDENUMPROC(cb), 0)
        return found

    # -- auto arrange (the "workspace" is the monitor)
    def workspace_key(self, w) -> str:
        return str(int(self._monitor(w) or 0))

    def workspace_ref(self, key):
        return {"monitor": key} if key and key != "0" else None

    def title(self, hwnd) -> str:
        hwnd = getattr(hwnd, "value", hwnd)
        buf = self.ct.create_unicode_buffer(256)
        self.user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value

    def is_tiled(self, w) -> bool:
        """Windows has no tiling, so every normal resizable app window on the
        monitor takes part (the one already open moves over when a second one
        opens). Fixed-size and always-on-top windows (dialogs, picture in
        picture) and W_Manager's own settings stay where they are."""
        u, hwnd = self.user32, self._hwnd(w)
        style = u.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF  # GWL_STYLE
        if style & 0x00050000 != 0x00050000:  # WS_THICKFRAME | WS_MAXIMIZEBOX
            return False
        if u.GetWindowLongW(hwnd, -20) & 0x8:  # GWL_EXSTYLE, WS_EX_TOPMOST
            return False
        return not self.title(hwnd).startswith("W_Manager")

    def is_fullscreen(self, w, st) -> bool:
        return w["id"] in st.get("fullscreen", {})

    def app_name(self, w) -> str:
        """Program file name, e.g. notepad.exe."""
        pid = self.wt.DWORD()
        self.user32.GetWindowThreadProcessId(self._hwnd(w), self.ct.byref(pid))
        k32 = self.ct.WinDLL("kernel32")
        k32.OpenProcess.restype = self.wt.HANDLE
        h = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = self.ct.create_unicode_buffer(1024)
            size = self.wt.DWORD(1024)
            if k32.QueryFullProcessImageNameW(self.wt.HANDLE(h), 0, buf, self.ct.byref(size)):
                return os.path.basename(buf.value)
            return ""
        finally:
            k32.CloseHandle(self.wt.HANDLE(h))

    def is_placed(self, w, rect) -> bool:
        return not self.user32.IsZoomed(self._hwnd(w)) and same_rect(self.rect(w), rect, tol=2)

    def focus(self, w):
        pass  # place() does not take the focus on Windows

    # -- focus navigation, across monitors
    def shown_windows(self):
        """Every normal app window that is not minimized, on every monitor."""
        found = []
        WNDENUMPROC = self.ct.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)

        def cb(hwnd, _):
            if self.is_app_window(hwnd):
                found.append({"id": str(hwnd)})
            return True

        self.user32.EnumWindows(WNDENUMPROC(cb), 0)
        return found

    def focused_area(self):
        """Work area of the monitor under the mouse."""
        pt = self.wt.POINT()
        self.user32.GetCursorPos(self.ct.byref(pt))
        self.user32.MonitorFromPoint.restype = self.wt.HMONITOR
        self.user32.MonitorFromPoint.argtypes = [self.wt.POINT, self.wt.DWORD]
        mon = self.user32.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
        return self.work_area({"monitor": str(mon or 0)}) if mon else None

    def activate(self, w):
        hwnd = self._hwnd(w)
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        self.user32.SetForegroundWindow(hwnd)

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


def covered(a, b) -> float:
    """How much of rect a (0..1) rect b covers."""
    ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ix * iy / (a[2] * a[3]) if a[2] > 0 and a[3] > 0 else 0.0


def managed_windows(be, cfg, st, ref, fresh=()):
    """The windows of ref's workspace that W_Manager arranges: tiled ones,
    ones it placed before and `fresh` ones; not windows put back to their
    normal size, full screen ones, excluded apps, or dialogs."""
    known = {wid for e in st["auto"].values() for wid in e.get("order", [])}
    exclude = {x.lower() for x in cfg["auto"]["exclude"]}
    free = set(st.get("free", []))
    out = []
    for c in be.workspace_windows(ref):
        wid = be.window_id(c)
        if wid in free or be.is_fullscreen(c, st) or be.app_name(c).lower() in exclude:
            continue
        if wid in fresh or wid in known or wid in st["saved"] or be.is_tiled(c):
            out.append(c)
    return out


def make_room(be, cfg, st, w, rect, old=None):
    """w was just put on rect: move the windows it now covers out of the way,
    each into a free zone of the layout (first the place w left, then the
    nearest), so no two windows overlap. With no free zone left, every
    window of the workspace follows the layout (it grows zones if needed),
    w staying in the zone it went to."""
    wid = be.window_id(w)
    others = [c for c in managed_windows(be, cfg, st, w) if be.window_id(c) != wid]
    hit = [c for c in others if covered(be.rect(c), rect) > 0.15 or covered(rect, be.rect(c)) > 0.15]
    if not hit:
        return
    area, gap = be.work_area(w), be.gap(cfg)
    layout = active_layout(cfg, st)
    zones = zone_rects(layout, area, gap)
    taken = [rect] + [be.rect(c) for c in others if c not in hit]

    def is_free(z):
        return all(covered(z, t) <= 0.15 and covered(t, z) <= 0.15 for t in taken)

    plan = []
    for c in sorted(hit, key=lambda c: math.dist(center(be.rect(c)), center(old or rect))):
        cands = [z for z in zones if is_free(z)]
        if not cands:
            plan = None
            break
        here = center(be.rect(c))
        back = max(cands, key=lambda z: overlap(z, old)) if old else None
        if back is not None and overlap(back, old) >= 0.5:
            z = back
        else:
            z = min(cands, key=lambda z: math.dist(center(z), here))
        plan.append((c, z))
        taken.append(z)
    if plan is None:
        # No free zone: the whole workspace follows the layout.
        windows = [w] + others
        rects = zone_rects(fit_layout(layout, len(windows), area), area, gap)
        mine = max(range(len(rects)), key=lambda i: overlap(rect, rects[i]))
        left = [i for i in range(len(rects)) if i != mine]
        plan = [(w, rects[mine])]
        # The others keep their reading order, into the zones in order.
        for c, i in zip(sorted(others, key=lambda c: (round(center(be.rect(c))[1] / 40), center(be.rect(c))[0])), left):
            plan.append((c, rects[i]))
    for c, z in plan:
        if c is w:
            if not same_rect(rect, z, tol=2):
                be.place(w, z)
        elif not be.is_placed(c, z):
            snap_to(be, st, c, z, focus=False)
    be.focus(w)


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
        make_room(be, cfg, st, w, rects[target], None if maximized else rect)
    elif direction == "up" and not maximized:
        set_free(st, wid, False)
        st["saved"].setdefault(wid, be.remember(w))
        be.maximize(w, area, gap)
    elif direction == "down":
        be.restore(w, st["saved"].pop(wid, None))


def set_free(st, wid, free: bool) -> None:
    """A free window (put back to its normal size) is left alone by auto
    arrange until it goes into a zone again."""
    st["free"] = [x for x in st.get("free", []) if x != wid]
    if free:
        st["free"] = st["free"][-199:] + [wid]


def snap_to(be, st, w, rect, focus=True):
    set_free(st, be.window_id(w), False)
    be.leave_fullscreen(w, st)
    st["saved"].setdefault(be.window_id(w), be.remember(w))
    be.place(w, rect, focus)


def pick_monitor(monitors, current, direction):
    """The monitor next to `current` that way; with none that way, the one
    furthest the other way (so two monitors swap with either key)."""
    cx = current["area"][0] + current["area"][2] / 2
    cy = current["area"][1] + current["area"][3] / 2
    others = [m for m in monitors if m["key"] != current["key"]]
    if not others:
        return None

    def mcenter(m):
        return (m["area"][0] + m["area"][2] / 2, m["area"][1] + m["area"][3] / 2)

    if direction == "next":
        ring = sorted(monitors, key=lambda m: (m["area"][0], m["area"][1]))
        return ring[(ring.index(current) + 1) % len(ring)]
    if direction == "prev":
        ring = sorted(monitors, key=lambda m: (m["area"][0], m["area"][1]))
        return ring[(ring.index(current) - 1) % len(ring)]
    axis, sign = {"left": (0, -1), "right": (0, 1), "up": (1, -1), "down": (1, 1)}[direction]
    here = (cx, cy)
    ahead = [m for m in others if (mcenter(m)[axis] - here[axis]) * sign > 1]
    if ahead:
        return min(ahead, key=lambda m: abs(mcenter(m)[axis] - here[axis]) + 0.5 * abs(mcenter(m)[1 - axis] - here[1 - axis]))
    return max(others, key=lambda m: (here[axis] - mcenter(m)[axis]) * sign)


def map_rect(rect, src, dst):
    """rect on work area src -> the same place, in proportion, on dst."""
    fx, fy = (rect[0] - src[0]) / src[2], (rect[1] - src[1]) / src[3]
    fw, fh = rect[2] / src[2], rect[3] / src[3]
    w, h = min(dst[2], round(fw * dst[2])), min(dst[3], round(fh * dst[3]))
    x = min(max(dst[0], round(dst[0] + fx * dst[2])), dst[0] + dst[2] - w)
    y = min(max(dst[1], round(dst[1] + fy * dst[3])), dst[1] + dst[3] - h)
    return (x, y, w, h)


def edge_zone(rects, side, y):
    """Index of the zone on the `side` ("left" / "right") edge of a layout;
    of the zones on that edge (a stack), the one nearest height y."""
    if side == "right":
        edge = max(r[0] + r[2] for r in rects)
        on_edge = [i for i, r in enumerate(rects) if r[0] + r[2] >= edge - 8]
    else:
        edge = min(r[0] for r in rects)
        on_edge = [i for i, r in enumerate(rects) if r[0] <= edge + 8]
    return min(on_edge, key=lambda i: abs(center(rects[i])[1] - y))


def act_monitor(be, cfg, st, direction):
    """Move the active window to another monitor. Left / Right put it into
    the zone on that side of the monitor (the arrow picks the side, also with
    two monitors, where both go to the other one); Up / Down / next / prev
    keep its zone (or maximized, or the same place in proportion)."""
    w = be.active()
    if not w:
        return
    be.leave_fullscreen(w, st)
    monitors = be.monitors()
    key = be.monitor_key(w)
    current = next((m for m in monitors if m["key"] == key), None)
    target = pick_monitor(monitors, current, direction) if current else None
    if not target:
        return
    gap = be.gap(cfg)
    src, dst = current["area"], target["area"]
    rect = be.rect(w)
    layout = active_layout(cfg, st)
    src_rects = zone_rects(layout, src, gap)
    zone = max(range(len(src_rects)), key=lambda i: overlap(rect, src_rects[i]))
    maximized = be.is_maximized(w, src, gap)
    wid = be.window_id(w)
    side = direction if direction in ("left", "right") else None
    if side:
        # Same height in proportion, to pick within a stack on that edge.
        y = dst[1] + (center(rect)[1] - src[1]) / src[3] * dst[3]
        dst_rects = zone_rects(layout, dst, gap)
        new = dst_rects[edge_zone(dst_rects, side, y)]
        maximized = False
        # Auto arrange (the watcher on Linux, below on Windows) would put a
        # window that arrives last; this tells it which side it goes to.
        st["side"][wid] = {"side": side, "y": y, "time": time.time()}
    elif maximized:
        new = (dst[0] + gap, dst[1] + gap, dst[2] - 2 * gap, dst[3] - 2 * gap)
    elif overlap(rect, src_rects[zone]) >= 0.8:
        new = zone_rects(layout, dst, gap)[zone]
    else:
        new = map_rect(rect, src, dst)
    saved = st["saved"].get(wid)
    if saved and saved.get("rect"):  # Alt+Down puts it back on this monitor
        saved["rect"] = list(map_rect(saved["rect"], src, dst))
    else:
        st["saved"][wid] = be.remember(w)
        st["saved"][wid]["rect"] = list(map_rect(rect, src, dst))
    be.move_to_monitor(w, target, new, maximize=maximized)
    if not maximized and not cfg["auto"]["enabled"]:
        # Read again: the window is on the other monitor's workspace now.
        moved = be.active()
        if moved and be.window_id(moved) == wid:
            make_room(be, cfg, st, moved, new)
    # Linux: the move fires Hyprland's movewindowv2 and `w-manager watch`
    # auto arranges both workspaces; Windows has no such event, so do it here.
    if IS_WINDOWS and cfg["auto"]["enabled"]:
        old = auto_forget(st, wid)
        if old and cfg["auto"]["on_close"] and be.workspace_ref(old):
            auto_arrange(be, cfg, st, be.workspace_ref(old))
        auto_arrange(be, cfg, st, w, fresh={wid})


def pick_window(here, rects, direction, cone=True):
    """Index of the nearest rect from `here` in a direction (the coordinates
    span every monitor, so the next window that way may be on another one),
    or None. Like pick_zone: distance that way plus twice the sideways offset.
    With cone, only rects more that way than sideways count (so Right does
    not jump to a window up on the monitor above)."""
    cx, cy = here
    best, best_score = None, None
    for i, r in enumerate(rects):
        zx, zy = center(r)
        dx, dy = zx - cx, zy - cy
        if cone and (abs(dx) < abs(dy) if direction in ("left", "right") else abs(dy) < abs(dx)):
            continue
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
    return best


def act_focus(be, cfg, st, direction):
    """Focus the window next to the active one in a direction, or the
    next / previous one, out of the windows shown on every monitor. With
    nothing further that way it wraps around to the other side."""
    w = be.active()
    wid = be.window_id(w) if w else None
    windows = be.shown_windows()
    others = [c for c in windows if be.window_id(c) != wid]
    if not others:
        return
    rects = {be.window_id(c): be.rect(c) for c in windows}
    if direction in ("next", "prev"):
        # Monitor by monitor (left to right, then top to bottom, as
        # `monitor next` goes), and on each one in reading order.
        areas = sorted((m["area"] for m in be.monitors()), key=lambda a: (a[0], a[1]))

        def order(c):
            r = rects[be.window_id(c)]
            mon = max(range(len(areas)), key=lambda i: overlap(r, areas[i])) if areas else 0
            cx, cy = center(r)
            return (mon, round(cy / 40), cx, be.window_id(c))

        ring = sorted(windows, key=order)
        if wid is None or all(be.window_id(c) != wid for c in ring):
            be.activate(ring[0] if direction == "next" else ring[-1])
            return
        i = next(i for i, c in enumerate(ring) if be.window_id(c) == wid)
        be.activate(ring[(i + (1 if direction == "next" else -1)) % len(ring)])
        return
    if w and wid in rects:
        here = center(rects[wid])
    else:
        area = be.focused_area()
        if not area:
            return
        here = center(area)
    cand = [rects[be.window_id(c)] for c in others]
    # Wrap: look again from just past the far edge on the other side.
    xs = [r[0] for r in cand] + [r[0] + r[2] for r in cand]
    ys = [r[1] for r in cand] + [r[1] + r[3] for r in cand]
    wrapped = {"left": (max(xs) + 10, here[1]), "right": (min(xs) - 10, here[1]),
               "up": (here[0], max(ys) + 10), "down": (here[0], min(ys) - 10)}[direction]
    # In the row / column first (that way, then wrapped), then anything that way.
    target = None
    for cone in (True, False):
        for origin in (here, wrapped):
            if target is None:
                target = pick_window(origin, cand, direction, cone)
    if target is not None:
        be.activate(others[target])


def act_restore(be, cfg, st, everything=False):
    """Put the active window (or every window of its workspace) back to the
    size it had before W_Manager moved it."""
    w = be.active()
    if not w:
        return
    shift = 0
    for c in (be.workspace_windows(w) if everything else [w]):
        wid = be.window_id(c)
        left = be.leave_fullscreen(c, st)
        saved = st["saved"].pop(wid, None)
        if left and not saved:
            continue
        auto_forget(st, wid)
        set_free(st, wid, True)
        if everything and not (saved and saved.get("floating")):
            shift += 1
        be.restore_normal(c, saved, shift if everything else 0)
    if everything:
        be.focus(w)


def act_zone(be, cfg, st, n):
    w = be.active()
    if not w:
        return
    rects = zone_rects(active_layout(cfg, st), be.work_area(w), be.gap(cfg))
    if 1 <= n <= len(rects):
        old = be.rect(w)
        snap_to(be, st, w, rects[n - 1])
        make_room(be, cfg, st, w, rects[n - 1], old)


def act_arrange(be, cfg, st):
    w = be.active()
    if not w:
        return
    area = be.work_area(w)
    windows = sorted(be.workspace_windows(w), key=lambda c: center(be.rect(c)))
    rects = zone_rects(fit_layout(active_layout(cfg, st), len(windows), area), area, be.gap(cfg))
    for i, c in enumerate(windows):
        snap_to(be, st, c, rects[i % len(rects)])


def find_layout(cfg, lid):
    for lay in cfg["layouts"]:
        if lay["id"] == lid:
            return lay
    return FULL_LAYOUT if lid == FULL_LAYOUT["id"] else None


def auto_layout_for(cfg, st, count: int):
    auto = cfg["auto"]
    if auto["mode"] == "count" and count > 0:
        steps = auto["steps"]
        lay = find_layout(cfg, steps[min(count, len(steps)) - 1])
        if lay:
            return lay
    return active_layout(cfg, st)


def auto_forget(st, wid) -> str | None:
    """Drop a window from every workspace's order; the workspace it was in."""
    found = None
    for key, entry in st["auto"].items():
        if wid in entry.get("order", []):
            entry["order"] = [x for x in entry["order"] if x != wid]
            found = key
    return found


def auto_arrange(be, cfg, st, ref, fresh=()) -> None:
    """Put the windows of ref's workspace into the zones of the auto layout.

    The windows kept are the tiled ones, the ones W_Manager placed before and
    the ones in `fresh` (just opened); dialogs and other floating windows the
    user did not hand over stay where they are. Windows keep their order:
    the zone each one is in now (so a swap with Alt+arrows sticks), then the
    order of the last arrange; new windows come last, so they fill the
    screen from the left.
    """
    key = be.workspace_key(ref)
    entry = st["auto"].setdefault(key, {"order": [], "layout": ""})
    windows = managed_windows(be, cfg, st, ref, fresh)
    for wid in (be.window_id(c) for c in windows):
        auto_forget(st, wid)
    if not windows:
        st["auto"].pop(key, None)
        return

    area, gap = be.work_area(ref), be.gap(cfg)
    prev = find_layout(cfg, entry.get("layout", ""))
    prev_order = entry.get("order", [])
    prev_rects = zone_rects(fit_layout(prev, len(prev_order), area), area, gap) if prev else []

    def sort_key(c):
        wid, r = be.window_id(c), be.rect(c)
        if wid in fresh or (wid not in prev_order and prev_order):
            return (2, 0, 0, *center(r))
        zone = max(range(len(prev_rects)), key=lambda i: overlap(r, prev_rects[i])) if prev_rects else 0
        if prev_rects and overlap(r, prev_rects[zone]) < 0.3:
            zone = len(prev_rects)
        idx = prev_order.index(wid) if wid in prev_order else len(prev_order)
        return (1, zone, idx, *center(r))

    windows.sort(key=sort_key)
    layout = auto_layout_for(cfg, st, len(windows))
    # More windows than zones: the layout grows zones, so none overlap.
    rects = zone_rects(fit_layout(layout, len(windows), area), area, gap)
    # A window just sent here with Alt+Shift+Left/Right takes the zone on
    # that side; the others keep their order around it.
    sides = st["side"]
    for wid in [x for x, v in sides.items() if time.time() - v.get("time", 0) > 30]:
        sides.pop(wid)
    zones = list(range(len(windows)))
    for c in windows:
        hint = sides.pop(be.window_id(c), None)
        if hint and len(windows) > 1:
            # Among the zones in use (a layout may have more than windows).
            edge = edge_zone(rects[:len(windows)], hint["side"], hint["y"])
            rest = [i for i in range(len(windows)) if i != edge]
            mine = windows.index(c)
            others = [k for k in range(len(windows)) if k != mine]
            zones = [0] * len(windows)
            zones[mine] = edge
            for k, z in zip(others, rest):
                zones[k] = z
            # Zone order, so the next arrange keeps it there.
            windows = [windows[k] for k in sorted(range(len(windows)), key=lambda k: zones[k])]
            zones = sorted(zones)
            break
    # Placing takes no focus (that would pull the view to a workspace in the
    # background); the window that had it gets it back at the end, since with
    # follow_mouse the window left under the cursor would take it.
    active = be.active()
    active_id = be.window_id(active) if active else None
    moved = False
    for i, c in enumerate(windows):
        target = rects[zones[i] % len(rects)]
        if not be.is_placed(c, target):
            snap_to(be, st, c, target, focus=False)
            moved = True
    if moved and active_id is not None:
        focus = next((c for c in windows if be.window_id(c) == active_id), None)
        if focus is not None:
            be.focus(focus)
    st["auto"][key] = {"order": [be.window_id(c) for c in windows], "layout": layout["id"]}
    if layout is not FULL_LAYOUT:
        st["active"] = layout["id"]


def act_auto_now(be, cfg, st):
    """Auto arrange the active window's workspace now (all its windows)."""
    w = be.active()
    if not w:
        return
    windows = be.workspace_windows(w)
    for c in windows:
        set_free(st, be.window_id(c), False)
    auto_arrange(be, cfg, st, w, fresh={be.window_id(c) for c in windows
                                        if not be.is_fullscreen(c, st)})


# ---------------------------------------------------------------- Hyprland event listener


def watch_lock():
    """One listener per session: an exclusive lock held while it runs."""
    import fcntl
    os.makedirs(state_dir(), exist_ok=True)
    f = open(os.path.join(state_dir(), "watch.lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def run_watch():
    """Listen to Hyprland's event socket and auto arrange on open / close /
    move to another workspace. Exits 3 when another listener runs."""
    if IS_WINDOWS:
        raise SystemExit("w-manager: on Windows the daemon arranges windows")
    import select
    import socket

    lock = watch_lock()
    if lock is None:
        print("w-manager: watch is already running", file=sys.stderr)
        raise SystemExit(3)
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig:
        raise SystemExit("w-manager: Hyprland is not running")
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    path = os.path.join(runtime, "hypr", sig, ".socket2.sock")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(path)
    be = Hyprland()
    fresh, pending, buf = set(), set(), b""
    first = None  # when the oldest pending event came in
    QUIET, MAX_WAIT = 0.25, 1.0

    def flush():
        cfg = load_config()
        if not cfg["auto"]["enabled"]:
            return
        st = load_state()
        clients = {c["address"]: c for c in (be._json("clients") or [])}
        new = set()
        for addr in fresh:
            c = clients.get(addr)
            # Floating at open = a dialog or a window rule wants it floating.
            if c and c.get("workspace", {}).get("id", -1) > 0 and not c.get("floating"):
                new.add(addr)
                pending.add(be.workspace_key(c))
        for key in pending:
            ref = be.workspace_ref(key)
            if ref is None or int(ref["workspace"]["id"]) <= 0:
                st["auto"].pop(key, None)
                continue
            try:
                auto_arrange(be, cfg, st, ref, fresh=new)
            except (subprocess.CalledProcessError, ValueError, KeyError) as e:
                print(f"w-manager: watch: {e}", file=sys.stderr)
        save_state(st)

    while True:
        timeout = None
        if first is not None:
            timeout = max(0.0, min(QUIET, first + MAX_WAIT - time.monotonic()))
        ready, _, _ = select.select([sock], [], [], timeout)
        if ready:
            data = sock.recv(65536)
            if not data:
                raise SystemExit("w-manager: Hyprland closed the event socket")
            buf += data
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                event, _, args = raw.decode("utf-8", "replace").partition(">>")
                if event not in ("openwindow", "closewindow", "movewindowv2"):
                    continue
                addr = "0x" + args.split(",")[0]
                if event == "openwindow":
                    fresh.add(addr)
                else:
                    # The window left its workspace: close the gap there (if
                    # wanted) and, when moved, fit it in on the new one.
                    st = load_state()
                    old = auto_forget(st, addr)
                    # Hyprland reuses addresses: a new window must not inherit
                    # what was remembered about a closed one.
                    gone = event == "closewindow" and (st["saved"].pop(addr, None) is not None
                                                       or st.get("fullscreen", {}).pop(addr, None) is not None
                                                       or addr in st["free"])
                    if event == "closewindow":
                        set_free(st, addr, False)
                    if old is not None or gone:
                        save_state(st)
                        if load_config()["auto"]["on_close"]:
                            pending.add(old)
                    if event == "movewindowv2":
                        wsid = args.split(",")[1] if "," in args else ""
                        if wsid.lstrip("-").isdigit() and int(wsid) > 0:
                            pending.add(wsid)
                if first is None and (fresh or pending):
                    first = time.monotonic()
            if first is not None and time.monotonic() - first < MAX_WAIT:
                continue
        if first is not None:
            try:
                flush()
            except Exception as e:  # keep listening
                print(f"w-manager: watch: {e}", file=sys.stderr)
            fresh.clear()
            pending.clear()
            first = None


def set_auto(key: str, value) -> None:
    """Change one auto arrange option in layouts.json."""
    if key in ("enabled", "on_close"):
        value = bool(value)
    elif key == "mode":
        if value not in ("count", "active"):
            raise ValueError("mode is count or active")
    elif key == "steps":
        cfg = load_config()
        ids = [l["id"] for l in cfg["layouts"]] + [FULL_LAYOUT["id"]]
        value = [str(v) for v in value]
        if not 1 <= len(value) <= MAX_STEPS:
            raise ValueError(f"give 1..{MAX_STEPS} layouts, one per window count")
        bad = [v for v in value if v not in ids]
        if bad:
            raise ValueError(f"no layout '{bad[0]}' (have: {', '.join(ids)})")
    elif key == "exclude":
        value = [v.strip() for v in value if v.strip()][:50]
    else:
        raise ValueError(f"unknown auto option '{key}'")

    def change(raw):
        auto = raw.get("auto") if isinstance(raw.get("auto"), dict) else {}
        auto[key] = value
        raw["auto"] = auto

    edit_layouts(change)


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
    names = ["left", "right", "up", "down", "fullscreen", "close", "restore", "minimize", "unminimize",
             "next-layout", "prev-layout", "arrange", "monitor-left", "monitor-right",
             "focus-left", "focus-right", "focus-up", "focus-down", "focus-next", "focus-prev"]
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

    # Auto arrange: watch windows being shown / hidden / destroyed, then act
    # once things are quiet for a moment (a timer on this thread's queue).
    be = Win32()
    events = {"fresh": set(), "gone": set(), "timer": 0}
    user32.SetTimer.restype = ctypes.c_size_t
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    user32.SetWinEventHook.restype = wintypes.HANDLE
    WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                      wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

    user32.GetAncestor.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    events["check"], events["check_refs"] = 0, {}
    # Windows already open: coming back from another virtual desktop
    # (uncloaked) does not make them new.
    events["seen"] = set()
    ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(ENUMPROC(lambda h, _: events["seen"].add(str(int(h))) or True), 0)
    events["fresh"] = {}  # window id -> how many times it was not ready yet

    def debounce(ms=300):
        if events["timer"]:
            user32.KillTimer(None, events["timer"])
        events["timer"] = user32.SetTimer(None, 0, ms, None)

    def on_win_event(hook, event, hwnd, id_object, id_child, thread, when):
        if id_object != 0 or id_child != 0 or not hwnd:  # OBJID_WINDOW only
            return
        try:
            wid = str(int(hwnd))
            if event in (0x8002, 0x8018):  # EVENT_OBJECT_SHOW / EVENT_OBJECT_UNCLOAKED
                if user32.GetAncestor(wintypes.HWND(int(hwnd)), 2) != int(hwnd):  # GA_ROOT: top level only
                    return
                if event == 0x8018 and wid in events["seen"]:
                    return
                # Whether it is an app window is checked later: many programs
                # show the window before it has a title, and new style apps
                # (Notepad, Terminal, Settings) are still cloaked when shown.
                events["fresh"].setdefault(wid, 0)
            elif event in (0x8001, 0x8003):  # EVENT_OBJECT_DESTROY / HIDE
                events["gone"].add(wid)
            else:
                return
            debounce()
        except Exception as e:
            log(f"w-manager: event: {e}")

    def auto_flush():
        user32.KillTimer(None, events["timer"])
        events["timer"] = 0
        fresh, gone = events["fresh"], events["gone"]
        events["fresh"], events["gone"] = {}, set()
        cfg = load_config()
        if not cfg["auto"]["enabled"]:
            return
        st = load_state()
        refs = {}
        new, later = set(), {}
        for wid, tries in fresh.items():
            h = wintypes.HWND(int(wid))
            if not user32.IsWindow(h):
                continue
            if be.is_app_window(h):
                events["seen"].add(wid)
                if not be.title(h).startswith("W_Manager"):
                    new.add(wid)
            elif tries < 6 and user32.IsWindowVisible(h):
                later[wid] = tries + 1  # no title yet or still cloaked: look again
        if later:
            events["fresh"].update(later)
            debounce()
        for wid in gone - set(fresh):
            if user32.IsWindow(wintypes.HWND(int(wid))) and user32.IsWindowVisible(wintypes.HWND(int(wid))):
                continue  # hidden and shown again
            key = auto_forget(st, wid)
            if not user32.IsWindow(wintypes.HWND(int(wid))):  # handles are reused
                st["saved"].pop(wid, None)
                st.setdefault("fullscreen", {}).pop(wid, None)
                set_free(st, wid, False)
            if key and cfg["auto"]["on_close"]:
                refs.setdefault(key, be.workspace_ref(key))
        for wid in new:
            ref = {"id": wid}
            refs[be.workspace_key(ref)] = ref
        for key, ref in refs.items():
            if ref:
                auto_arrange(be, cfg, st, ref, fresh=new)
        save_state(st)
        if new:
            # Many programs (browsers, Explorer, Office) put their window back
            # where it was last time just after showing it: check again.
            events["check_refs"].update({k: r for k, r in refs.items() if r})
            if events["check"]:
                user32.KillTimer(None, events["check"])
            events["check"] = user32.SetTimer(None, 0, 900, None)

    def auto_recheck():
        user32.KillTimer(None, events["check"])
        events["check"] = 0
        refs, events["check_refs"] = events["check_refs"], {}
        cfg = load_config()
        if not cfg["auto"]["enabled"]:
            return
        st = load_state()
        for ref in refs.values():
            if "id" in ref and not user32.IsWindow(wintypes.HWND(int(ref["id"]))):
                ref = be.workspace_ref(be.workspace_key(ref))
                if not ref:
                    continue
            auto_arrange(be, cfg, st, ref)
        save_state(st)

    event_proc = WINEVENTPROC(on_win_event)  # kept alive while the loop runs
    flags = 0x0002  # WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
    hook = user32.SetWinEventHook(0x8001, 0x8003, None, event_proc, 0, 0, flags)  # destroy, show, hide
    hook_uncloak = user32.SetWinEventHook(0x8018, 0x8018, None, event_proc, 0, 0, flags)
    if not hook:
        log("w-manager: auto arrange: SetWinEventHook failed")

    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113 and not msg.hWnd and msg.wParam in (events["timer"], events["check"]):  # WM_TIMER
                try:
                    if msg.wParam == events["timer"]:
                        auto_flush()
                    else:
                        auto_recheck()
                except Exception as e:  # keep the daemon alive
                    log(f"w-manager: auto arrange: {e}")
                continue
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
                    elif name.startswith(("monitor-", "focus-")):
                        run_action(name.split("-"))
                    else:
                        run_action([name])
                except Exception as e:  # keep the daemon alive
                    log(f"w-manager: {name}: {e}")
    finally:
        for h in (hook, hook_uncloak):
            if h:
                user32.UnhookWinEvent(wintypes.HANDLE(h))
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


KEY_NAMES = ["left", "right", "up", "down", "fullscreen", "close", "restore", "minimize", "unminimize",
             "next-layout", "prev-layout", "arrange", "monitor-left", "monitor-right",
             "focus-left", "focus-right", "focus-up", "focus-down", "focus-next", "focus-prev", "zones"]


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


# ---------------------------------------------------------------- titlebars
#
# Omarchy puts a titlebar (close, tile, maximize, minimize) on every floating
# window. Turning it off drops a file in Omarchy's Hyprland toggles folder that
# gives every window the hyprbars:no_bar rule; the file is the setting, so it
# survives updates of W_Manager and Omarchy reloads it with the rest of the
# config. Linux with Omarchy's Lua config only.

TITLEBARS_TOGGLE = """-- Written by W_Manager: no titlebar (close, tile, maximize, minimize) on
-- floating windows. Turn it back on in the W_Manager panel, or delete this file
-- and reload Hyprland.
hl.window_rule({ match = { class = ".*" }, ["hyprbars:no_bar"] = true })
"""


def titlebars_toggle_path() -> str:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "omarchy", "toggles", "hypr", "w-manager-no-titlebars.lua")


def titlebars_supported() -> bool:
    return not IS_WINDOWS and os.path.isdir(os.path.join(
        os.environ.get("OMARCHY_PATH") or "/usr/share/omarchy", "default", "hypr"))


def titlebars_on() -> bool:
    return IS_WINDOWS or not os.path.exists(titlebars_toggle_path())


def titlebars_set(on: bool) -> None:
    if not titlebars_supported():
        raise ValueError("titlebars can only be turned off on Omarchy")
    path = titlebars_toggle_path()
    if on:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(TITLEBARS_TOGGLE)
    subprocess.run(["hyprctl", "reload"], capture_output=True, text=True)


# ---------------------------------------------------------------- window opacity
#
# How see-through windows are, on Omarchy: the focused window ("active"), the
# other windows ("inactive"), and for terminals the background ("terminal") and
# the text ("terminal_text") apart. Hyprland can only fade a whole window, so
# the terminal's window is faded to the text's opacity and kitty's own
# background_opacity takes the background the rest of the way down:
#   text = terminal_text, background = terminal_text * kitty = terminal.
# A background more opaque than the text is not possible; it stops at the text.
#
# The values are kept in ~/.local/state/w-manager/opacity.json. On, they are
# written to a file in Omarchy's Hyprland toggles folder (named to load after
# Omarchy's own opaque / glassy toggles and the user's looknfeel.lua, so it
# wins over them) and to a marked block at the end of ~/.config/kitty/kitty.conf.
# Off removes both and Omarchy's transparency comes back.

OPACITY_KEYS = ("active", "inactive", "terminal", "terminal_text")
OPACITY_DEFAULTS = {"active": 1.0, "inactive": 0.95, "terminal": 0.8, "terminal_text": 1.0}
OPACITY_MIN = 0.1
KITTY_BEGIN = "# w-manager-opacity begin (written by W_Manager; turn it off in its panel)"
KITTY_END = "# w-manager-opacity end"


def opacity_toggle_path() -> str:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "omarchy", "toggles", "hypr", "zz-w-manager-opacity.lua")


def opacity_values_path() -> str:
    return os.path.join(state_dir(), "opacity.json")


def kitty_conf_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "kitty", "kitty.conf")


def opacity_values() -> dict:
    values = dict(OPACITY_DEFAULTS)
    try:
        with open(opacity_values_path(), encoding="utf-8") as f:
            data = json.load(f)
        for k in OPACITY_KEYS:
            if isinstance(data.get(k), (int, float)) and not isinstance(data.get(k), bool):
                values[k] = min(1.0, max(OPACITY_MIN, float(data[k])))
    except (OSError, ValueError, AttributeError):
        pass
    return values


def opacity_on() -> bool:
    return not IS_WINDOWS and os.path.exists(opacity_toggle_path())


def opacity_status() -> dict:
    return dict(opacity_values(), enabled=opacity_on(), supported=titlebars_supported(),
                kitty=os.path.isfile(kitty_conf_path()))


def _num(v: float) -> str:
    return format(round(v, 3), "g")


def kitty_background(values: dict) -> float:
    return min(1.0, values["terminal"] / values["terminal_text"])


def _kitty_strip(text: str) -> str:
    lines, out, inside = text.split("\n"), [], False
    for line in lines:
        if line == KITTY_BEGIN:
            inside = True
        elif inside and line == KITTY_END:
            inside = False
        elif not inside:
            out.append(line)
    return "\n".join(out)


def _kitty_write(values) -> None:
    """Put the block in kitty.conf (values) or take it out (None)."""
    path = kitty_conf_path()
    if not os.path.isfile(path):
        return
    path = os.path.realpath(path)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    new = _kitty_strip(text)
    if values is not None:
        new = new.rstrip("\n") + "\n\n" if new.strip() else ""
        new += (f"{KITTY_BEGIN}\ndynamic_background_opacity yes\n"
                f"background_opacity {_num(kitty_background(values))}\n{KITTY_END}\n")
    else:
        new = new.rstrip("\n") + "\n" if new.strip() else ""
    if new != text:
        tmp = path + ".w-manager.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new)
        os.replace(tmp, path)


def _kitty_config_opacity() -> float:
    """kitty's background_opacity from its config and the theme, block left out."""
    value = 1.0
    theme = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
                         "omarchy", "current", "theme", "kitty.conf")
    for path in (theme, kitty_conf_path()):
        try:
            with open(path, encoding="utf-8") as f:
                text = _kitty_strip(f.read())
        except OSError:
            continue
        for line in text.split("\n"):
            parts = line.split()
            if len(parts) == 2 and parts[0] == "background_opacity":
                try:
                    value = min(1.0, max(0.0, float(parts[1])))
                except ValueError:
                    pass
    return value


def _kitty_live(background: float) -> None:
    """Change the background of the kitty windows already open."""
    run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    try:
        sockets = [n for n in os.listdir(run_dir) if n.startswith("omarchy-kitty-")]
    except OSError:
        sockets = []
    for name in sockets:
        try:
            subprocess.run(["kitty", "@", "--to", "unix:" + os.path.join(run_dir, name),
                            "set-background-opacity", "--all", _num(background)],
                           capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _opacity_lua(values: dict) -> str:
    return (
        "-- Written by W_Manager: window opacity. Change it in the W_Manager panel\n"
        "-- (Windows > Opacity), or delete this file and reload Hyprland.\n"
        f'o.window(".*", {{ opacity = "{_num(values["active"])} {_num(values["inactive"])}" }})\n'
        "-- Terminals are faded to the text's opacity; kitty takes the background lower.\n"
        f'o.window({{ tag = "terminal" }}, {{ opacity = "{_num(values["terminal_text"])} '
        f'{_num(values["terminal_text"])}" }})\n'
    )


def opacity_apply(enabled: bool, values=None) -> None:
    if not titlebars_supported():
        raise ValueError("window opacity is only for Omarchy")
    values = values or opacity_values()
    os.makedirs(state_dir(), exist_ok=True)
    with open(opacity_values_path(), "w", encoding="utf-8") as f:
        json.dump({k: values[k] for k in OPACITY_KEYS}, f)
    path = opacity_toggle_path()
    if enabled:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(_opacity_lua(values))
        _kitty_write(values)
        _kitty_live(kitty_background(values))
    else:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        _kitty_write(None)
        _kitty_live(_kitty_config_opacity())
    subprocess.run(["hyprctl", "reload"], capture_output=True, text=True)


def opacity_cli(args) -> None:
    sub = (args or ["status"])[0]
    if sub in ("on", "off"):
        opacity_apply(sub == "on")
    elif sub == "set":
        pairs = args[1:]
        if not pairs or len(pairs) % 2:
            raise ValueError("opacity set <active|inactive|terminal|terminal_text> <0.1-1> ...")
        values = opacity_values()
        for key, raw in zip(pairs[::2], pairs[1::2]):
            key = key.replace("-", "_")
            if key == "text":
                key = "terminal_text"
            if key not in OPACITY_KEYS:
                raise ValueError(f"unknown opacity {key!r}")
            try:
                v = float(raw.rstrip("%")) / (100 if raw.endswith("%") else 1)
            except ValueError:
                raise ValueError(f"not a number: {raw!r}")
            values[key] = min(1.0, max(OPACITY_MIN, v))
        opacity_apply(True, values)
    elif sub != "status":
        raise ValueError("opacity on|off|status | opacity set <name> <value> ...")
    if "--json" in args:
        print(json.dumps(opacity_status()))
        return
    st = opacity_status()
    print(("on" if st["enabled"] else "off") + "  " +
          "  ".join(f"{k}={_num(st[k])}" for k in OPACITY_KEYS))


# ---------------------------------------------------------------- updates from GitHub
#
# Releases of github.com/eudunitrwe/omarchy-w-manager. The repository is public; a token
# is optional and only raises the API rate limit: W_MANAGER_GITHUB_TOKEN, the
# token saved in the settings (state dir, github-token), or the GitHub CLI's
# (`gh auth token`). How the
# update is applied depends on how this copy was installed:
#   git checkout (Omarchy plugin)   omarchy plugin update (fast-forward + validation)
#   Windows installer               the release's W_Manager-Setup-<v>.exe, checked
#                                   against its SHA-256, staged in a private new
#                                   directory and run silently
#   linux/install.sh copy           the release's w-manager-<v>.tar.gz, checked the
#                                   same way, and its linux/install.sh run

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
                raise UpdateError(f"GitHub refused the request (HTTP {e.code}): the hourly limit may be used up, "
                                  "or the saved token is wrong. A valid GitHub token (Settings > Updates) "
                                  "or gh auth login helps")
            raise UpdateError(f"GitHub answered HTTP {e.code}")
        except urllib.error.URLError as e:
            raise UpdateError(f"cannot reach GitHub: {e.reason}")
    raise UpdateError("too many redirects")


def parse_version(text: str):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(text).strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _git(root: str, *args, timeout: int = 60):
    """git in the plugin folder, never asking for a password (that would hang
    with nobody to type it). With a token saved in the settings (or gh's) it
    goes along as an HTTP header in the environment, not on the command line
    where any process could read it."""
    import base64
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    tok = token_get()
    if tok:
        basic = base64.b64encode(f"x-access-token:{tok}".encode()).decode()
        n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
        env.update({"GIT_CONFIG_COUNT": str(n + 1), f"GIT_CONFIG_KEY_{n}": "http.https://github.com/.extraheader",
                    f"GIT_CONFIG_VALUE_{n}": f"Authorization: Basic {basic}"})
    try:
        return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise UpdateError(f"git {args[0]} took too long (no network?)")
    except OSError as e:
        raise UpdateError(f"cannot run git: {e}")


def _git_upstream(root: str) -> str:
    out = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if out.returncode != 0:
        raise UpdateError("the plugin folder's branch follows no GitHub branch")
    return out.stdout.strip()


def update_check_git() -> dict:
    """A git install (the Omarchy plugin) follows its GitHub branch, not the
    releases: every commit pushed there is an update, even without a release
    (and a release made from an older commit is none)."""
    root = os.path.dirname(app_dir())
    fetch = _git(root, "fetch", "--quiet", "origin")
    if fetch.returncode != 0:
        err = (fetch.stderr or fetch.stdout).strip()
        if re.search(r"authentication|could not read username|403|404|not found|terminal prompts disabled", err, re.I):
            raise UpdateError("GitHub refused access: the repository is private, so W_Manager needs a "
                              "GitHub token (Settings > Updates) or a logged-in GitHub CLI (gh auth login)")
        raise UpdateError("git fetch failed: " + err[:300])
    upstream = _git_upstream(root)
    count = _git(root, "rev-list", "--count", f"HEAD..{upstream}")
    behind = int(count.stdout.strip() or 0) if count.returncode == 0 else 0
    latest = VERSION
    show = _git(root, "show", f"{upstream}:manifest.json")
    if show.returncode == 0:
        try:
            v = parse_version(json.loads(show.stdout).get("version", ""))
            latest = ".".join(map(str, v)) if v else VERSION
        except (ValueError, AttributeError):
            pass
    log_out = _git(root, "log", "--format=- %s", "-n", "20", f"HEAD..{upstream}")
    return {
        "current": VERSION,
        "latest": latest,
        "tag": "",
        "newer": behind > 0,
        "behind": behind,
        "notes": log_out.stdout.strip()[:4000] if log_out.returncode == 0 else "",
        "url": f"https://github.com/{REPO}/commits",
        "assets": [],
        "method": "git",
    }


def update_check() -> dict:
    """Latest version vs this one. Raises UpdateError."""
    if update_method() == "git":
        return update_check_git()
    data = json.loads(_http(f"https://api.github.com/repos/{REPO}/releases/latest",
                            "application/vnd.github+json", 2 * 1024 * 1024))
    tag = str(data.get("tag_name", ""))
    latest = parse_version(tag)
    if not latest:
        raise UpdateError(f"unexpected release tag '{tag[:40]}'")
    assets = [{"name": str(a.get("name", "")), "url": str(a.get("url", "")), "size": int(a.get("size") or 0),
               "digest": str(a.get("digest") or "")}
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


PLUGIN_ID = "eudunitrwe.w-manager"


def _release_asset(info: dict, name: str) -> tuple:
    """The release asset named exactly for this version, and its SHA-256 as
    GitHub recorded it when the asset was uploaded. An asset without a digest
    is refused: nothing is run that cannot be checked byte for byte."""
    asset = next((a for a in info["assets"] if a["name"] == name), None)
    if not asset or not asset["url"].startswith(f"https://api.github.com/repos/{REPO}/releases/assets/"):
        raise UpdateError(f"the release {info['tag']} has no {name}")
    m = re.fullmatch(r"sha256:([0-9a-f]{64})", asset.get("digest", ""))
    if not m:
        raise UpdateError(f"the release asset {asset['name']} has no SHA-256 digest to check it against")
    return asset, m.group(1)


def _download_verified(asset: dict, digest: str) -> bytes:
    import hashlib
    import hmac
    data = _http(asset["url"], "application/octet-stream", MAX_DOWNLOAD)
    if asset["size"] and len(data) != asset["size"]:
        raise UpdateError(f"{asset['name']}: downloaded {len(data)} bytes, the release lists {asset['size']}")
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
        raise UpdateError(f"{asset['name']}: SHA-256 does not match the release; not installing it")
    return data


def _write_private(directory: str, name: str, data: bytes) -> str:
    """Write into a directory only this user can use, failing if the file is
    already there (O_EXCL), so nothing else can swap it before it runs."""
    path = os.path.join(directory, name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


def update_install(info: dict | None = None) -> str:
    """Apply the latest release. Returns a short message. Raises UpdateError."""
    info = info or update_check()
    method = info["method"]
    if method == "git":
        # A git copy is an Omarchy plugin: Omarchy's own plugin updater applies
        # it (fast-forward, manifest validation, rollback, shell reload).
        root = os.path.dirname(app_dir())
        plugins = os.path.realpath(os.path.expanduser("~/.config/omarchy/plugins"))
        if os.path.realpath(root) != os.path.join(plugins, PLUGIN_ID) or not shutil.which("omarchy-plugin-update"):
            raise UpdateError(f"{root} is a git checkout; update it with git yourself")
        if not info["newer"]:
            return "already up to date"
        out = subprocess.run(["omarchy-plugin-update", PLUGIN_ID, "--yes"], capture_output=True, text=True)
        if out.returncode != 0:
            raise UpdateError((out.stderr or out.stdout).strip().replace("omarchy-plugin-update: ", "")[-400:])
        return f"updated to {info['latest']}"
    if not info["newer"]:
        return "already up to date"

    import tempfile
    if method == "windows":
        asset, digest = _release_asset(info, f"W_Manager-Setup-{info['latest']}.exe")
        data = _download_verified(asset, digest)
        if not data.startswith(b"MZ"):
            raise UpdateError("the download is not a Windows program")
        # mkdtemp makes a new directory with a random name that only this user
        # can open; the installer is created inside it, never overwritten.
        work = tempfile.mkdtemp(prefix="w-manager-update-")
        path = _write_private(work, asset["name"], data)
        # The installer stops this copy, replaces the files and starts the new one.
        spawn_detached([path, "/S"])
        return f"installing {info['latest']}"

    # linux/install.sh copy: the release's source archive, checked against its
    # digest, unpacked privately, and its installer run.
    import tarfile
    asset, digest = _release_asset(info, f"w-manager-{info['latest']}.tar.gz")
    data = _download_verified(asset, digest)
    work = tempfile.mkdtemp(prefix="w-manager-update-")
    try:
        archive = _write_private(work, "source.tar.gz", data)
        src = os.path.join(work, "src")
        os.mkdir(src, 0o700)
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
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return f"updated to {info['latest']}"


# ---------------------------------------------------------------- CLI

USAGE = """usage: w-manager <command>

  move left|right|up|down     move the active window to the next zone that way
  zone <n>                    move the active window to zone n
  monitor left|right|up|down|next|prev
                              move the active window to another monitor (Left / Right: into the zone on that side)
  focus left|right|up|down|next|prev
                              focus another window, on any monitor
  arrange                     put every window of the workspace into the zones
  fullscreen                  full screen on / off for the active window
  restore [all]               the active window (or every window of the
                              workspace) back to its normal size
  close | minimize | unminimize
  layout list [--json]        list layouts (* marks the active one)
  layout set <id>             choose the active layout
  layout next | prev
  layout add <name> <spec>    e.g. layout add "Code" "cols 65 35"
  layout save <name> '<zones json>' [--id <id>]
                              save zones drawn in the layout editor, e.g.
                              layout save "Wide" '[[0,0,0.7,1],[0.7,0,0.3,1]]'
                              (--id replaces that layout; it becomes active)
  layout remove <id>
  status --json               active layout, layouts and options, for the UIs
  config                      print the layouts file path
  set gap <px|auto> | set notify on|off
  titlebars on|off|status     (Omarchy) the titlebar with close / minimize /
                              maximize on floating windows
  opacity on|off|status       (Omarchy) window opacity set by W_Manager
  opacity set <name> <0.1-1>  active, inactive (other windows), terminal
                              (its background), text (terminal text), e.g.
                              opacity set active 1 inactive 0.9 terminal 0.75
  key <name> <combo>          (Windows) change a hotkey, e.g. key fullscreen alt+enter
  autostart on|off|status     start with the system (Windows: keys + tray; Linux: tray)
  settings                    open the settings window
  tray [--autostart]          (Linux without Omarchy) tray icon
  update check [--json] | update install
  token set <token> | token clear | token status   GitHub token for updates
  monitors [--json]           connected monitors: mode, scale, rotation, position
  monitors set <name> [mode WxH@HZ] [scale S] [rotate 0|90|180|270]
               [pos XxY | right-of|left-of|above|below <name>] [on|off] [primary]
                              change a monitor; it comes back after 15 s
                              unless `monitors keep` follows (--no-confirm skips that)
  auto [status]               auto arrange settings
  auto on|off                 arrange windows by themselves when they open
  auto mode count|active      layout by window count, or always the active one
  auto steps <id> <id> ...    layout for 1, 2, 3... windows (last one for more;
                              "full" = maximized), e.g. auto steps halves halves thirds grid
  auto on-close on|off        close the gap a closed window leaves
  auto exclude [class ...]    apps auto arrange leaves alone (none = clear)
  auto now                    auto arrange the active workspace now
  watch                       (Linux) listen to Hyprland and auto arrange
  daemon                      (Windows) hotkeys, tray icon and auto arrange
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
    if cmd == "watch":
        return run_watch()
    if cmd == "auto" and (not args or args[0] != "now"):
        sub = (args or ["status"])[0]
        try:
            if sub in ("on", "off"):
                set_auto("enabled", sub == "on")
            elif sub == "mode" and len(args) == 2:
                set_auto("mode", args[1])
            elif sub == "steps" and len(args) >= 2:
                set_auto("steps", args[1:])
            elif sub in ("on-close", "on_close") and len(args) == 2:
                set_auto("on_close", args[1] in ("on", "true", "1", "yes"))
            elif sub == "exclude":
                set_auto("exclude", [x for a in args[1:] for x in a.split(",")])
            elif sub != "status":
                raise SystemExit("w-manager: auto on|off | mode count|active | steps <id>... | "
                                 "on-close on|off | exclude [class...] | now | status")
        except ValueError as e:
            raise SystemExit(f"w-manager: {e}")
        a = load_config()["auto"]
        print(f"{'on' if a['enabled'] else 'off'}, mode {a['mode']}, steps {' '.join(a['steps'])}, "
              f"on close {'on' if a['on_close'] else 'off'}, exclude {', '.join(a['exclude']) or '-'}")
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
    if cmd == "opacity":
        try:
            opacity_cli(args)
        except ValueError as e:
            raise SystemExit(f"w-manager: {e}")
        return
    if cmd == "titlebars":
        sub = (args or ["status"])[0]
        if sub in ("on", "off"):
            try:
                titlebars_set(sub == "on")
            except ValueError as e:
                raise SystemExit(f"w-manager: {e}")
        elif sub != "status":
            raise SystemExit("w-manager: titlebars on|off|status")
        print("on" if titlebars_on() else "off")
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
            subprocess.run(["omarchy-shell", "shell", "toggle", "eudunitrwe.w-manager"])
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

    if cmd in ("monitors", "displays"):
        import wm_monitors
        return wm_monitors.cli(args)

    if cmd == "status":
        active = active_layout(cfg, st)["id"]
        print(json.dumps({"active": active, "layouts": cfg["layouts"], "version": VERSION,
                          "gap": cfg.get("gap"), "notify": bool(cfg.get("notify", True)),
                          "keys": cfg.get("keys"), "auto": cfg["auto"],
                          "titlebars": titlebars_on(), "titlebars_supported": titlebars_supported(),
                          "opacity": opacity_status(),
                          "full": FULL_LAYOUT}, ensure_ascii=False))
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
        if sub == "save":
            # Zones drawn in the settings' layout editor: replaces the layout
            # with --id in place, or adds a new one (and makes it active).
            usage = "w-manager: layout save <name> '<zones json>' [--id <id>]   zones: [[x, y, w, h], ...] fractions"
            rest, lid = [], None
            i = 1
            while i < len(args):
                if args[i] == "--id" and i + 1 < len(args):
                    lid = slugify(args[i + 1])
                    i += 2
                    continue
                rest.append(args[i])
                i += 1
            if len(rest) != 2:
                raise SystemExit(usage)
            name = rest[0].strip()[:60]
            if not name:
                raise SystemExit("w-manager: the layout needs a name")
            try:
                raw_zones = json.loads(rest[1])
            except ValueError:
                raise SystemExit(usage)
            if not isinstance(raw_zones, list) or not 1 <= len(raw_zones) <= MAX_ZONES:
                raise SystemExit(f"w-manager: give 1..{MAX_ZONES} zones")
            zones = [clean_zone(z) for z in raw_zones]
            if not all(zones):
                raise SystemExit("w-manager: every zone is [x, y, w, h], inside 0..1")
            ids = [l["id"] for l in cfg["layouts"]]
            if lid is None or lid not in ids:
                base = lid or slugify(name)
                lid, n = base, 2
                while lid in ids or lid == FULL_LAYOUT["id"]:
                    lid, n = f"{base[:36]}-{n}", n + 1

            def save(raw):
                entry = {"id": lid, "name": name, "zones": zones}
                for k, l in enumerate(raw["layouts"]):
                    if isinstance(l, dict) and slugify(str(l.get("id") or l.get("name", ""))) == lid:
                        raw["layouts"][k] = entry
                        return
                raw["layouts"].append(entry)

            edit_layouts(save)
            st["active"] = lid
            save_state(st)
            print(f"w-manager: saved layout '{lid}'")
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
    elif cmd == "monitor":
        if not args or args[0] not in ("left", "right", "up", "down", "next", "prev"):
            raise SystemExit("w-manager: monitor left|right|up|down|next|prev")
        act_monitor(be, cfg, st, args[0])
    elif cmd == "focus":
        if not args or args[0] not in ("left", "right", "up", "down", "next", "prev"):
            raise SystemExit("w-manager: focus left|right|up|down|next|prev")
        act_focus(be, cfg, st, args[0])
        return  # nothing in the state changed
    elif cmd == "zone":
        act_zone(be, cfg, st, int(args[0]) if args and args[0].isdigit() else 0)
    elif cmd == "arrange":
        act_arrange(be, cfg, st)
    elif cmd == "auto":  # auto now
        act_auto_now(be, cfg, st)
    elif cmd == "fullscreen":
        w = be.active()
        if w:
            be.toggle_fullscreen(w, st)
    elif cmd == "restore":
        act_restore(be, cfg, st, everything=bool(args) and args[0] == "all")
    elif cmd == "close":
        w = be.active()
        if w:
            be.close(w)
            st["saved"].pop(be.window_id(w), None)
            st.setdefault("fullscreen", {}).pop(be.window_id(w), None)
            set_free(st, be.window_id(w), False)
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
    try:
        run_action(sys.argv[1:])
    except subprocess.CalledProcessError as e:
        raise SystemExit(f"w-manager: {' '.join(e.cmd)} failed")


if __name__ == "__main__":
    main()
