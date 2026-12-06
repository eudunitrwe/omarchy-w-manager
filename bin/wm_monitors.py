"""W_Manager monitors: on/off, resolution, refresh rate, scale, rotation and
position of every connected monitor, on Hyprland and on Windows.

Every UI (the Omarchy panel, the GTK and tkinter settings) and the CLI go
through the same three calls:

  state()             what is connected and how it runs, as plain JSON data
  apply(changes)      change any monitors in one go; unless confirm=0, the old
                      settings come back by themselves after `confirm` seconds
                      unless keep() is called (a mode the screen can't show
                      must not leave the user in the dark)
  keep() / revert()   answer that question

A monitor in `changes` is {"name", and any of: "enabled", "mode" ("WxH@Hz"),
"scale", "transform" (0..3 = 0/90/180/270 degrees), "x"/"y", "place"
({"side": "right|left|above|below", "of": <name>}), "primary" (Windows)}.
A placed monitor goes next to the other one at the size it will have, so a
new resolution never leaves a gap or an overlap.

Where the settings are kept:
  Omarchy             omarchy-hyprland-monitor-persist (the state file the
                      Omarchy monitor panel uses, which wins over monitors.lua);
                      the laptop screen on/off is Omarchy's own toggle
  Hyprland .conf      ~/.config/hypr/w-manager-monitors.conf, sourced from
                      w-manager.conf
  Windows             the registry (ChangeDisplaySettingsEx, CDS_UPDATEREGISTRY)
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import time

import w_manager as core

SIDES = ("right", "left", "above", "below")
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
MODE_RE = re.compile(r"^(\d+)x(\d+)(?:@([\d.]+))?$")
CONFIRM_SECONDS = 15


class MonitorError(Exception):
    pass


def pending_path() -> str:
    return os.path.join(core.state_dir(), "monitors-pending.json")


# ---------------------------------------------------------------- geometry


def logical_size(m) -> tuple[int, int]:
    """The size a monitor takes in the layout: mode / scale, turned."""
    scale = m.get("scale") or 1
    w, h = round(m["width"] / scale), round(m["height"] / scale)
    return (h, w) if m.get("transform", 0) % 2 else (w, h)


def boxes_overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def box(m):
    w, h = logical_size(m)
    return (m["x"], m["y"], w, h)


def detect_places(mons):
    """For each enabled monitor, the side of an earlier one it touches, so the
    UIs can show "right of DP-2" and keep it there when sizes change. The
    first one (top left) is the anchor and keeps its x, y."""
    on = sorted((m for m in mons if m["enabled"]), key=lambda m: (m["x"], m["y"]))
    for m in mons:
        m["place"] = None
    for i, m in enumerate(on):
        mx, my, mw, mh = box(m)
        for o in on[:i]:
            ox, oy, ow, oh = box(o)
            side = None
            if mx == ox + ow and my < oy + oh and oy < my + mh:
                side = "right"
            elif mx + mw == ox and my < oy + oh and oy < my + mh:
                side = "left"
            elif my == oy + oh and mx < ox + ow and ox < mx + mw:
                side = "below"
            elif my + mh == oy and mx < ox + ow and ox < mx + mw:
                side = "above"
            if side:
                # How far along that edge it starts, so placing it again
                # keeps it there.
                offset = (my - oy) if side in ("right", "left") else (mx - ox)
                m["place"] = {"side": side, "of": o["name"], "offset": offset}
                break
    return mons


def resolve_positions(target):
    """Give every monitor with a "place" its x, y next to the other one."""
    by = {m["name"]: m for m in target}
    todo = [m for m in target if m["enabled"] and m.get("place")]
    for _ in range(len(todo) + 1):
        left = []
        for m in todo:
            ref = by.get(m["place"].get("of"))
            if not ref or not ref["enabled"] or ref is m:
                m["place"] = None
                continue
            if ref in todo and ref.get("place"):
                left.append(m)
                continue
            rx, ry, rw, rh = box(ref)
            w, h = logical_size(m)
            side = m["place"]["side"]
            off = int(m["place"].get("offset") or 0)
            if side == "right":
                m["x"], m["y"] = rx + rw, ry + off
            elif side == "left":
                m["x"], m["y"] = rx - w, ry + off
            elif side == "below":
                m["x"], m["y"] = rx + off, ry + rh
            else:
                m["x"], m["y"] = rx + off, ry - h
            m["place"] = None
        if len(left) == len(todo):
            for m in left:  # a cycle: those keep where they are
                m["place"] = None
            break
        todo = left
    on = [m for m in target if m["enabled"] and not m.get("mirror")]
    for i, a in enumerate(on):
        for b in on[i + 1:]:
            if boxes_overlap(box(a), box(b)):
                raise MonitorError(f"{a['name']} and {b['name']} would overlap; place one next to the other")
    return target


def clean_scale(scale, width, height) -> float:
    """Hyprland takes only scales that divide the mode into whole logical
    pixels (in 1/120 steps); round up to the nearest one (as Omarchy does)."""
    g = math.gcd(int(width) * 120, int(height) * 120)
    k = max(1, min(int(scale * 120 + 0.5), g))
    while g % k:
        k += 1
    return round(k / 120, 4)


def parse_mode(text):
    m = MODE_RE.match(str(text or ""))
    if not m:
        raise MonitorError(f"not a mode: {text!r} (WIDTHxHEIGHT@HZ)")
    return int(m.group(1)), int(m.group(2)), float(m.group(3)) if m.group(3) else None


def pick_mode(mon, text):
    """The advertised mode closest to "WxH@Hz" (the fastest one without Hz)."""
    w, h, hz = parse_mode(text)
    rates = next((r["rates"] for r in mon["modes"] if r["width"] == w and r["height"] == h), None)
    if not rates:
        raise MonitorError(f"{mon['name']} does not support {w}x{h}")
    rate = max(rates) if hz is None else min(rates, key=lambda r: abs(r - hz))
    if hz is not None and abs(rate - hz) > 0.6:
        raise MonitorError(f"{mon['name']} does not support {w}x{h} at {hz:g} Hz")
    return w, h, rate


def group_modes(pairs):
    """[(w, h, hz)] -> [{"width", "height", "rates": [fastest first]}], biggest first."""
    out = {}
    for w, h, hz in pairs:
        rates = out.setdefault((w, h), [])
        if not any(abs(r - hz) < 0.05 for r in rates):
            rates.append(round(hz, 2))
    return [{"width": w, "height": h, "rates": sorted(r, reverse=True)}
            for (w, h), r in sorted(out.items(), key=lambda kv: (-kv[0][0] * kv[0][1], -kv[0][0]))]


# ---------------------------------------------------------------- Hyprland


class HyprMonitors:
    name = "hyprland"

    def __init__(self):
        self.hypr = core.Hyprland()

    def store(self) -> str:
        if self.hypr.mode() == "lua":
            return "omarchy" if shutil.which("omarchy-hyprland-monitor-persist") else "none"
        return "conf"

    def features(self):
        omarchy = self.store() == "omarchy"
        return {"scale": True, "rotate": True, "primary": False,
                # Omarchy keeps an off switch only for the laptop's own screen.
                "enable": "internal" if omarchy else "all"}

    @staticmethod
    def internal(name) -> bool:
        return name.startswith(("eDP", "LVDS", "DSI"))

    def list(self):
        out = []
        for m in self._monitors_all():
            pairs = []
            for text in m.get("availableModes") or []:
                g = re.match(r"^(\d+)x(\d+)@([\d.]+)Hz$", text)
                if g:
                    pairs.append((int(g.group(1)), int(g.group(2)), float(g.group(3))))
            enabled = not m.get("disabled") and m.get("width", 0) > 0
            label = " ".join(x for x in (m.get("make"), m.get("model")) if x and x != "Unknown") or m.get("description") or m["name"]
            width, height = m.get("width") or 0, m.get("height") or 0
            if not enabled and pairs:
                width, height = pairs[0][0], pairs[0][1]
            mirror = m.get("mirrorOf") or "none"
            out.append({
                "name": m["name"], "label": label, "description": m.get("description") or "",
                "enabled": enabled, "internal": self.internal(m["name"]),
                "x": m.get("x", 0) if enabled else 0, "y": m.get("y", 0) if enabled else 0,
                "width": width, "height": height,
                "refresh": round(float(m.get("refreshRate") or (pairs[0][2] if pairs else 60)), 2),
                "scale": float(m.get("scale") or 1), "transform": int(m.get("transform") or 0) % 4,
                "flipped": int(m.get("transform") or 0) >= 4,
                "primary": False, "mirror": "" if mirror == "none" else mirror,
                "modes": group_modes(pairs) or [{"width": width, "height": height, "rates": [60.0]}],
            })
        return out

    def _monitors_all(self):
        res = subprocess.run(["hyprctl", "monitors", "all", "-j"], capture_output=True, text=True)
        try:
            return json.loads(res.stdout or "[]") or []
        except ValueError:
            raise MonitorError("hyprctl monitors: no answer from Hyprland")

    def _lua_rule(self, m) -> str:
        if not m["enabled"]:
            return f'hl.monitor({{ output = "{m["name"]}", disabled = true }})'
        turn = m["transform"] + (4 if m.get("flipped") else 0)
        return (f'hl.monitor({{ output = "{m["name"]}", mode = "{m["width"]}x{m["height"]}@{m["refresh"]:g}", '
                f'position = "{m["x"]}x{m["y"]}", scale = {m["scale"]:g}, transform = {turn} }})')

    def _conf_rule(self, m) -> str:
        if not m["enabled"]:
            return f'{m["name"]},disable'
        turn = m["transform"] + (4 if m.get("flipped") else 0)
        return (f'{m["name"]},{m["width"]}x{m["height"]}@{m["refresh"]:g},{m["x"]}x{m["y"]},'
                f'{m["scale"]:g},transform,{turn}')

    def apply(self, target, before):
        for m in target:
            if not SAFE_NAME.match(m["name"]):
                raise MonitorError(f"refusing an unsafe monitor name: {m['name']!r}")
            if m["enabled"]:
                m["scale"] = clean_scale(m["scale"], m["width"], m["height"])
        old = {m["name"]: m for m in before}
        changed = [m for m in target if self._differs(m, old.get(m["name"]))]
        if not changed:
            return False
        store = self.store()
        if store == "omarchy":
            self._apply_omarchy(target, changed, old)
        else:
            # Monitors that turn on or grow last, so none passes over another.
            changed.sort(key=lambda m: (m["enabled"], m["width"] * m["height"]))
            if self.hypr.mode() == "lua":
                res = subprocess.run(["hyprctl", "eval", " ".join(self._lua_rule(m) for m in changed)],
                                     capture_output=True, text=True)
            else:
                res = subprocess.run(["hyprctl", "--batch", " ; ".join(f"keyword monitor {self._conf_rule(m)}"
                                                                         for m in changed)],
                                     capture_output=True, text=True)
            self._check(res)
            if store == "conf":
                self._save_conf(target)
        return True

    @staticmethod
    def _differs(m, o) -> bool:
        if not o:
            return True
        keys = ("enabled",) if not m["enabled"] and not o["enabled"] else \
            ("enabled", "width", "height", "x", "y", "scale", "transform")
        return any(m[k] != o[k] for k in keys) or (m["enabled"] and abs(m["refresh"] - o["refresh"]) > 0.05)

    @staticmethod
    def _check(res):
        text = (res.stdout + res.stderr).strip()
        if res.returncode != 0 or re.search(r"error|invalid|unknown", text, re.I):
            raise MonitorError(f"Hyprland: {text[:300] or 'failed'}")

    def _apply_omarchy(self, target, changed, old):
        # The laptop screen on/off goes through Omarchy's toggle; it reloads
        # Hyprland itself, which also applies what was saved below.
        toggles = [m for m in changed if m["enabled"] != old[m["name"]]["enabled"]]
        for m in toggles:
            if not m["internal"]:
                raise MonitorError(f"Omarchy can only turn the laptop screen off, not {m['name']}")
        live = [m for m in changed if m["enabled"]]
        live.sort(key=lambda m: m["width"] * m["height"])
        if live:
            res = subprocess.run(["hyprctl", "eval", " ".join(self._lua_rule(m) for m in live)],
                                 capture_output=True, text=True)
            self._check(res)
            for m in live:
                subprocess.run(["omarchy-hyprland-monitor-persist", m["name"], f'{m["scale"]:g}',
                                f'{m["width"]}x{m["height"]}@{m["refresh"]:g}', f'{m["x"]}x{m["y"]}',
                                str(m["transform"] + (4 if m.get("flipped") else 0))],
                               capture_output=True, text=True, check=False)
        for m in toggles:
            res = subprocess.run(["omarchy-hyprland-monitor-internal", "on" if m["enabled"] else "off"],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise MonitorError((res.stderr or res.stdout).strip()[:300]
                                   or f"could not turn {m['name']} {'on' if m['enabled'] else 'off'}")

    # -- plain Hyprland (.conf): our own file, sourced from w-manager.conf
    def _save_conf(self, target):
        hypr = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "hypr")
        path = os.path.join(hypr, "w-manager-monitors.conf")
        lines = ["# Monitors, written by W_Manager (settings > Monitors). Every save replaces this file.",
                 "# Sourced from w-manager.conf, after hyprland.conf's own monitor lines.", ""]
        lines += [f"monitor = {self._conf_rule(m)}" for m in target]
        os.makedirs(hypr, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
        main = os.path.join(hypr, "w-manager.conf")
        if os.path.isfile(main):
            with open(main, encoding="utf-8") as f:
                text = f.read()
            if "w-manager-monitors.conf" not in text:
                with open(main, "a", encoding="utf-8") as f:
                    f.write("\n# Monitors set in the W_Manager settings.\nsource = ~/.config/hypr/w-manager-monitors.conf\n")

    def notify(self, text):
        self.hypr.notify(text)


# ---------------------------------------------------------------- Windows


class WinMonitors:
    name = "windows"

    ENUM_CURRENT = -1
    ENUM_REGISTRY = -2
    ATTACHED = 0x1
    PRIMARY = 0x4
    MIRRORING = 0x8
    DM_POSITION = 0x20
    DM_ORIENTATION = 0x80
    DM_BITSPERPEL = 0x40000
    DM_PELSWIDTH = 0x80000
    DM_PELSHEIGHT = 0x100000
    DM_FREQUENCY = 0x400000
    CDS_UPDATEREGISTRY = 0x1
    CDS_SET_PRIMARY = 0x10
    CDS_NORESET = 0x10000000

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct = ctypes

        class POINTL(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class DEVMODEW(ctypes.Structure):
            _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                        ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD),
                        ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                        ("dmPosition", POINTL), ("dmDisplayOrientation", wintypes.DWORD),
                        ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short),
                        ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                        ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                        ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD),
                        ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
                        ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
                        ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
                        ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD),
                        ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
                        ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD),
                        ("dmPanningHeight", wintypes.DWORD)]

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                        ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                        ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]

        self.DEVMODEW, self.DISPLAY_DEVICEW = DEVMODEW, DISPLAY_DEVICEW
        u = self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, not scaled ones
        except (AttributeError, OSError):
            pass
        u.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), wintypes.DWORD]
        u.EnumDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DEVMODEW), wintypes.DWORD]
        u.ChangeDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(DEVMODEW), wintypes.HWND,
                                               wintypes.DWORD, ctypes.c_void_p]
        u.ChangeDisplaySettingsExW.restype = ctypes.c_long

    def store(self) -> str:
        return "registry"

    def features(self):
        # Windows keeps the scale in its own settings (no public API to set it).
        return {"scale": False, "rotate": True, "primary": True, "enable": "all"}

    def _devmode(self):
        dm = self.DEVMODEW()
        dm.dmSize = self.ct.sizeof(self.DEVMODEW)
        return dm

    def _adapters(self):
        i = 0
        while True:
            dd = self.DISPLAY_DEVICEW()
            dd.cb = self.ct.sizeof(self.DISPLAY_DEVICEW)
            if not self.user32.EnumDisplayDevicesW(None, i, self.ct.byref(dd), 0):
                return
            i += 1
            if dd.StateFlags & self.MIRRORING:
                continue
            mon = self.DISPLAY_DEVICEW()
            mon.cb = self.ct.sizeof(self.DISPLAY_DEVICEW)
            if not self.user32.EnumDisplayDevicesW(dd.DeviceName, 0, self.ct.byref(mon), 0):
                continue  # an output with nothing plugged in
            yield dd, mon

    def list(self):
        out = []
        for dd, mon in self._adapters():
            name = dd.DeviceName
            enabled = bool(dd.StateFlags & self.ATTACHED)
            cur = self._devmode()
            if not self.user32.EnumDisplaySettingsExW(name, self.ENUM_CURRENT & 0xFFFFFFFF, self.ct.byref(cur), 0):
                self.user32.EnumDisplaySettingsExW(name, self.ENUM_REGISTRY & 0xFFFFFFFF, self.ct.byref(cur), 0)
            turn = int(cur.dmDisplayOrientation) % 4
            width, height = int(cur.dmPelsWidth), int(cur.dmPelsHeight)
            if turn % 2:  # Windows reports the turned size; keep the mode's own
                width, height = height, width
            pairs, j = [], 0
            while True:
                dm = self._devmode()
                if not self.user32.EnumDisplaySettingsExW(name, j, self.ct.byref(dm), 0):
                    break
                j += 1
                if dm.dmBitsPerPel >= 24 and dm.dmDisplayFrequency > 1:
                    w, h = int(dm.dmPelsWidth), int(dm.dmPelsHeight)
                    if turn % 2:
                        w, h = h, w
                    pairs.append((w, h, float(dm.dmDisplayFrequency)))
            if not width and pairs:
                width, height = pairs[0][0], pairs[0][1]
            label = (mon.DeviceString or "").strip() or name
            out.append({
                "name": name, "label": f"{label} ({name.replace(chr(92), '').replace('.', '')})",
                "description": mon.DeviceString or "", "enabled": enabled, "internal": False,
                "x": int(cur.dmPosition.x) if enabled else 0, "y": int(cur.dmPosition.y) if enabled else 0,
                "width": width, "height": height, "refresh": float(cur.dmDisplayFrequency or 60),
                "scale": 1.0, "transform": turn, "flipped": False,
                "primary": bool(dd.StateFlags & self.PRIMARY), "mirror": "",
                "modes": group_modes(pairs) or [{"width": width, "height": height, "rates": [60.0]}],
            })
        return out

    def apply(self, target, before):
        on = [m for m in target if m["enabled"]]
        if not on:
            raise MonitorError("at least one monitor has to stay on")
        primary = next((m for m in on if m.get("primary")), on[0])
        # The primary monitor sits at 0, 0 on Windows: move everything with it.
        dx, dy = primary["x"], primary["y"]
        for m in target:
            dm = self._devmode()
            name = m["name"]
            flags = self.CDS_UPDATEREGISTRY | self.CDS_NORESET
            if m["enabled"]:
                w, h = (m["height"], m["width"]) if m["transform"] % 2 else (m["width"], m["height"])
                dm.dmFields = (self.DM_POSITION | self.DM_ORIENTATION | self.DM_PELSWIDTH
                               | self.DM_PELSHEIGHT | self.DM_FREQUENCY)
                dm.dmPelsWidth, dm.dmPelsHeight = w, h
                dm.dmDisplayFrequency = int(round(m["refresh"]))
                dm.dmDisplayOrientation = m["transform"]
                dm.dmPosition.x, dm.dmPosition.y = m["x"] - dx, m["y"] - dy
                if m is primary:
                    flags |= self.CDS_SET_PRIMARY
            else:  # detached: no size, a position
                dm.dmFields = self.DM_POSITION | self.DM_PELSWIDTH | self.DM_PELSHEIGHT
            res = self.user32.ChangeDisplaySettingsExW(name, self.ct.byref(dm), None, flags, None)
            if res < 0:
                raise MonitorError(f"Windows refused the settings for {name} (error {res})")
        res = self.user32.ChangeDisplaySettingsExW(None, None, None, 0, None)
        if res < 0:
            raise MonitorError(f"Windows could not apply the monitor settings (error {res})")
        return True

    def notify(self, text):
        try:
            core.Win32().notify(text)
        except Exception:
            pass


def backend():
    if core.IS_WINDOWS:
        return WinMonitors()
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return HyprMonitors()
    raise MonitorError("only Hyprland (Linux) and Windows are supported")


# ---------------------------------------------------------------- the three calls


def read_pending():
    p = core.read_json(pending_path(), None)
    if isinstance(p, dict) and p.get("deadline", 0) > time.time() - 5:
        return p
    return None


def state(be=None) -> dict:
    be = be or backend()
    mons = detect_places(be.list())
    pend = read_pending()
    return {"backend": be.name, "store": be.store(), "features": be.features(), "monitors": mons,
            "pending": {"deadline": pend["deadline"], "left": max(0, round(pend["deadline"] - time.time()))}
            if pend else None}


def snapshot(mons):
    keys = ("name", "enabled", "x", "y", "width", "height", "refresh", "scale", "transform", "flipped", "primary")
    return [{k: m[k] for k in keys} for m in mons]


def build_target(current, changes, features):
    by = {m["name"]: dict(m) for m in current}
    for c in changes:
        if not isinstance(c, dict) or c.get("name") not in by:
            raise MonitorError(f"no such monitor: {c.get('name') if isinstance(c, dict) else c!r}")
        m = by[c["name"]]
        m["place"] = None
        if "enabled" in c:
            m["enabled"] = bool(c["enabled"])
        if c.get("mode"):
            m["width"], m["height"], m["refresh"] = pick_mode(m, c["mode"])
        if c.get("scale") is not None:
            if not features["scale"]:
                raise MonitorError("the scale is set in Windows' own display settings")
            s = float(c["scale"])
            if not 0.25 <= s <= 4:
                raise MonitorError(f"scale {s:g} is out of range (0.25 – 4)")
            m["scale"] = s
        if c.get("transform") is not None:
            t = int(c["transform"])
            if t in (90, 180, 270):
                t //= 90
            if t not in (0, 1, 2, 3):
                raise MonitorError("rotation is 0, 90, 180 or 270")
            m["transform"] = t
        if c.get("x") is not None and c.get("y") is not None:
            m["x"], m["y"] = int(c["x"]), int(c["y"])
        place = c.get("place")
        if isinstance(place, dict) and place.get("side") in SIDES and place.get("of") in by and place["of"] != m["name"]:
            try:
                offset = max(-20000, min(20000, int(place.get("offset") or 0)))
            except (TypeError, ValueError):
                offset = 0
            m["place"] = {"side": place["side"], "of": place["of"], "offset": offset}
        if c.get("primary"):
            if not features["primary"]:
                raise MonitorError("Hyprland has no primary monitor")
            for o in by.values():
                o["primary"] = False
            m["primary"] = True
    target = [by[m["name"]] for m in current]
    if not any(m["enabled"] for m in target):
        raise MonitorError("at least one monitor has to stay on")
    if features["primary"] and not any(m["primary"] and m["enabled"] for m in target):
        next(m for m in target if m["enabled"])["primary"] = True
    return resolve_positions(target)


def apply(changes, confirm: int = CONFIRM_SECONDS) -> dict:
    be = backend()
    current = be.list()
    pend = read_pending()
    # Changing again while a change waits for an answer: the old settings to
    # come back to are still the ones from before the first change.
    before = pend["before"] if pend else snapshot(current)
    target = build_target(current, changes, be.features())
    if be.apply(target, current) is False:
        return state(be)  # nothing changed: nothing to confirm
    if confirm > 0:
        token = secrets.token_hex(8)
        core.write_json(pending_path(), {"token": token, "deadline": time.time() + confirm, "before": before})
        core.spawn_detached(core.self_command("monitors", "revert", "--token", token, "--after", str(confirm)))
    else:
        clear_pending()
    return state(be)


def clear_pending():
    try:
        os.remove(pending_path())
    except OSError:
        pass


def keep():
    clear_pending()


def revert(token: str = "", after: float = 0) -> bool:
    if after:
        time.sleep(after)
    pend = core.read_json(pending_path(), None)
    if not isinstance(pend, dict) or (token and pend.get("token") != token):
        return False  # kept, or another change took over
    clear_pending()
    be = backend()
    current = be.list()
    by = {m["name"]: m for m in pend.get("before") or []}
    changes = []
    for m in current:
        old = by.get(m["name"])
        if not old:
            continue
        c = {"name": m["name"], "enabled": old["enabled"], "x": old["x"], "y": old["y"]}
        if old["enabled"]:
            c.update(mode=f'{old["width"]}x{old["height"]}@{old["refresh"]:g}', transform=old["transform"])
            if be.features()["scale"]:
                c["scale"] = old["scale"]
            if old.get("primary"):
                c["primary"] = True
        changes.append(c)
    target = build_target(current, changes, be.features())
    be.apply(target, current)
    if after:
        be.notify("Monitors: the previous settings are back")
    return True


# ---------------------------------------------------------------- shared by the settings windows
#
# The GTK and tkinter pages edit a draft per monitor and send it all at once.

SCALES = [1, 1.25, 1.333333, 1.5, 1.6, 1.666667, 1.75, 2, 2.5, 3]
ROTATIONS = [(0, "0°"), (1, "90°"), (2, "180°"), (3, "270°")]
SIDE_TEXT = {"right": "Right of {}", "left": "Left of {}", "above": "Above {}", "below": "Below {}"}


def drafts(st):
    out = []
    for m in st["monitors"]:
        d = {k: m[k] for k in ("name", "label", "enabled", "internal", "primary", "width", "height",
                               "scale", "transform", "x", "y", "modes")}
        own = next((x for x in m["modes"] if x["width"] == m["width"] and x["height"] == m["height"]), None)
        d["refresh"] = min(own["rates"], key=lambda r: abs(r - m["refresh"])) if own else m["refresh"]
        place = m.get("place")
        d["pos"] = f'{place["side"]}:{place["of"]}' if place else "xy"
        d["offset"] = place.get("offset", 0) if place else 0
        out.append(d)
    return out


def draft_changed(d, st) -> bool:
    return drafts({"monitors": [m for m in st["monitors"] if m["name"] == d["name"]]})[0] != d


def rates_for(d):
    own = next((x for x in d["modes"] if x["width"] == d["width"] and x["height"] == d["height"]), None)
    return own["rates"] if own else [d["refresh"]]


def set_size(d, width, height):
    d["width"], d["height"] = width, height
    rates = rates_for(d)
    if not any(abs(r - d["refresh"]) < 0.05 for r in rates):
        d["refresh"] = rates[0]


def pos_options(all_drafts, d):
    out = [("xy", "Exact place (X, Y)")]
    for o in all_drafts:
        if o["name"] != d["name"] and o["enabled"]:
            out += [(f"{side}:{o['name']}", text.format(o["name"])) for side, text in SIDE_TEXT.items()]
    return out


def to_changes(all_drafts, features):
    out = []
    for d in all_drafts:
        c = {"name": d["name"], "enabled": d["enabled"]}
        if d["enabled"]:
            c["mode"] = f'{d["width"]}x{d["height"]}@{d["refresh"]:g}'
            c["transform"] = d["transform"]
            if features["scale"]:
                c["scale"] = d["scale"]
            if features["primary"] and d["primary"]:
                c["primary"] = True
            if d["pos"] == "xy":
                c["x"], c["y"] = d["x"], d["y"]
            else:
                side, _, of = d["pos"].partition(":")
                c["place"] = {"side": side, "of": of, "offset": d["offset"]}
        out.append(c)
    return out


def store_text(store) -> str:
    return {"omarchy": "Saved per monitor where the Omarchy monitor panel keeps its settings; they win over monitors.lua.",
            "conf": "Saved in ~/.config/hypr/w-manager-monitors.conf (sourced from w-manager.conf).",
            "registry": "Saved in Windows. The scale stays in Windows' own display settings.",
            }.get(store, "Applied now, but not saved: put the monitor rules in your Hyprland config to keep them.")


# ---------------------------------------------------------------- CLI

USAGE = """usage: w-manager monitors [list] [--json]
       w-manager monitors set <name> [mode WxH[@HZ]] [scale S] [rotate 0|90|180|270]
                                     [pos XxY | right-of|left-of|above|below <name>]
                                     [on|off] [primary] [--no-confirm]
       w-manager monitors apply '<json list>' [--no-confirm]
       w-manager monitors keep | revert

A change comes back by itself after 15 s unless `monitors keep` follows
(--no-confirm skips that)."""


def describe(m) -> str:
    if not m["enabled"]:
        return f"{m['name']:<10} off      {m['label']}"
    turn = f"  rotated {m['transform'] * 90}°" if m["transform"] else ""
    place = f"  ({m['place']['side']} of {m['place']['of']})" if m.get("place") else ""
    prim = "  primary" if m.get("primary") else ""
    return (f"{m['name']:<10} {m['width']}x{m['height']}@{m['refresh']:g}Hz  scale {m['scale']:g}  "
            f"at {m['x']},{m['y']}{turn}{place}{prim}  {m['label']}")


def cli(args) -> None:
    try:
        sub = args[0] if args else "list"
        confirm = 0 if "--no-confirm" in args else CONFIRM_SECONDS
        args = [a for a in args if a != "--no-confirm"]
        if sub in ("list", "--json"):
            st = state()
            if "--json" in args:
                print(json.dumps(st, ensure_ascii=False))
            else:
                for m in st["monitors"]:
                    print(describe(m))
                if st["pending"]:
                    print(f"waiting for `w-manager monitors keep` ({st['pending']['left']} s left)")
            return
        if sub == "keep":
            keep()
            return
        if sub == "revert":
            token = args[args.index("--token") + 1] if "--token" in args else ""
            after = float(args[args.index("--after") + 1]) if "--after" in args else 0
            if not revert(token, after) and not after:
                print("w-manager: nothing to revert")
            return
        if sub == "apply" and len(args) == 2:
            try:
                changes = json.loads(args[1])
            except ValueError:
                raise MonitorError("monitors apply takes a JSON list")
            if not isinstance(changes, list):
                raise MonitorError("monitors apply takes a JSON list")
            apply(changes, confirm)
            return
        if sub == "set" and len(args) >= 3:
            c = {"name": args[1]}
            rest = args[2:]
            while rest:
                word = rest.pop(0)
                if word in ("on", "off"):
                    c["enabled"] = word == "on"
                elif word == "primary":
                    c["primary"] = True
                elif word in ("mode", "scale", "rotate", "pos") and rest:
                    value = rest.pop(0)
                    if word == "mode":
                        c["mode"] = value
                    elif word == "scale":
                        c["scale"] = float(value)
                    elif word == "rotate":
                        c["transform"] = int(value)
                    else:
                        x, _, y = value.partition("x")
                        c["x"], c["y"] = int(x), int(y)
                elif word in ("right-of", "left-of", "above", "below") and rest:
                    c["place"] = {"side": word.split("-")[0], "of": rest.pop(0)}
                else:
                    raise MonitorError(USAGE)
            st = apply([c], confirm)
            if st["pending"]:
                print(f"w-manager: applied; run `w-manager monitors keep` within {confirm} s to keep it")
            elif confirm:
                print("w-manager: nothing changed")
            return
        raise MonitorError(USAGE)
    except MonitorError as e:
        raise SystemExit(f"w-manager: {e}")
    except ValueError as e:
        raise SystemExit(f"w-manager: {e}")


if __name__ == "__main__":
    sys.modules.setdefault("w_manager", core)
    cli(sys.argv[1:])
