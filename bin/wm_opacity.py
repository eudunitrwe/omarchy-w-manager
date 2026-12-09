"""Window opacity for W_Manager on Hyprland (layouts.json "opacity").

Three things can be set, and each goes where it can work:

  windows              a Hyprland window rule for every window: opacity when
                       focused and when not
  terminal (text)      a Hyprland rule for terminals alone; it fades the whole
                       window, the text with it
  terminal background  the terminal's own background opacity (kitty,
                       Alacritty, Ghostty, foot): the text stays solid

The rules live in ~/.config/hypr/w-manager-opacity.lua (Lua Hyprland, loaded
from the W_Manager block in bindings.lua) or w-manager-opacity.conf (sourced
from w-manager.conf), rewritten on every change, and Hyprland reloads so open
windows follow. Full screen windows stay solid. Omarchy's own Opaque / Glassy
window modes load after them, so those still win while picked.

The terminal backgrounds go into each terminal's config in ~/.config between
"# >>> W_Manager opacity" and "# <<< W_Manager opacity"; switching opacity off
takes the block out again and leaves the file as it was.
"""

from __future__ import annotations

import glob
import os
import re
import subprocess

HOME = os.path.expanduser("~")
HYPR_DIR = os.path.join(HOME, ".config", "hypr")
LUA_RULES = os.path.join(HYPR_DIR, "w-manager-opacity.lua")
CONF_RULES = os.path.join(HYPR_DIR, "w-manager-opacity.conf")
LUA_BINDINGS = os.path.join(HYPR_DIR, "bindings.lua")
CLASSIC_KEYS = os.path.join(HYPR_DIR, "w-manager.conf")

BEGIN = "# >>> W_Manager opacity"
END = "# <<< W_Manager opacity"
LUA_KEYS_END = "-- <<< W_Manager keys"
LUA_INCLUDE = 'pcall(dofile, os.getenv("HOME") .. "/.config/hypr/w-manager-opacity.lua")'
CONF_INCLUDE = "source = ~/.config/hypr/w-manager-opacity.conf"

# Classic configs have no Omarchy "terminal" tag, so terminals go by class.
TERMINAL_CLASSES = (r"^(kitty|Alacritty|com\.mitchellh\.ghostty|foot|footclient|org\.codeberg\.dnkl\.foot"
                    r"|org\.wezfurlong\.wezterm|org\.kde\.konsole|xterm)$")

MIN, MAX = 0.1, 1.0


def clamp(v) -> float:
    return round(max(MIN, min(MAX, float(v))), 2)


def fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def terminal_inactive(op) -> float:
    """Unfocused terminals dim by the same share as the other windows."""
    return clamp(op["terminal"] * op["inactive"] / max(op["active"], MIN))


# ---------------------------------------------------------------- Hyprland rules


def lua_rules(op) -> str:
    head = "-- Written by W_Manager (`w-manager opacity`); rewritten on every change.\n"
    if not op["enabled"]:
        return head + "-- Opacity is off: Omarchy's own window opacity applies.\n"
    return head + "\n".join([
        f'hl.window_rule({{ match = {{ class = ".*" }}, opacity = "{fmt(op["active"])} {fmt(op["inactive"])}" }})',
        f'hl.window_rule({{ match = {{ tag = "terminal" }}, '
        f'opacity = "{fmt(op["terminal"])} {fmt(terminal_inactive(op))}" }})',
        'hl.window_rule({ match = { fullscreen = true }, opacity = "1 1" })',
    ]) + "\n"


def conf_rules(op) -> str:
    head = "# Written by W_Manager (`w-manager opacity`); rewritten on every change.\n"
    if not op["enabled"]:
        return head + "# Opacity is off.\n"
    return head + "\n".join([
        f"windowrule = match:class .*, opacity {fmt(op['active'])} {fmt(op['inactive'])}",
        f"windowrule = match:class {TERMINAL_CLASSES}, opacity {fmt(op['terminal'])} {fmt(terminal_inactive(op))}",
        "windowrule = match:fullscreen 1, opacity 1 1",
    ]) + "\n"


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def ensure_lua_include(notes) -> None:
    """Installs from before 2.5.0 have a W_Manager keys block that does not load
    the rules file yet: add the line inside it (or a block of its own)."""
    text = read_text(LUA_BINDINGS)
    if text is None:
        notes.append(f"{LUA_BINDINGS} is missing, so the opacity rules will not load")
        return
    if "w-manager-opacity.lua" in text:
        return
    line = f"\n-- Window opacity set in the W_Manager panel.\n{LUA_INCLUDE}\n"
    if LUA_KEYS_END in text:
        text = text.replace(LUA_KEYS_END, line.lstrip("\n") + LUA_KEYS_END, 1)
    else:
        text = text.rstrip("\n") + "\n\n-- >>> W_Manager opacity" + line + "-- <<< W_Manager opacity\n"
    write_text(LUA_BINDINGS, text)


def ensure_conf_include(notes) -> None:
    text = read_text(CLASSIC_KEYS)
    if text is None:
        notes.append(f"{CLASSIC_KEYS} is missing (run linux/install.sh), so the opacity rules will not load")
        return
    if "w-manager-opacity.conf" not in text:
        write_text(CLASSIC_KEYS, text.rstrip("\n") + "\n\n# Window opacity set in the W_Manager settings.\n"
                   + CONF_INCLUDE + "\n")


# ---------------------------------------------------------------- terminal backgrounds


def strip_block(text: str) -> str:
    """The file without W_Manager's block (and the blank line put before it)."""
    out, skip = [], False
    for line in text.split("\n"):
        if line.strip() == BEGIN:
            skip = True
            if out and out[-1] == "":
                out.pop()
            continue
        if skip:
            if line.strip() == END:
                skip = False
            continue
        out.append(line)
    return "\n".join(out)


def with_block(text: str, lines) -> str:
    body = text.rstrip("\n")
    return (body + "\n\n" if body else "") + "\n".join([BEGIN, *lines, END]) + "\n"


def edit_config(path: str, lines) -> bool:
    """Put the block in (lines) or take it out (None). Returns False when the
    file is not there: a terminal that is not set up is left alone."""
    text = read_text(path)
    if text is None:
        return False
    clean = strip_block(text)
    new = with_block(clean, lines) if lines is not None else clean.rstrip("\n") + "\n"
    if new != text:
        write_text(path, new)
    return True


def kitty(bg, notes) -> None:
    path = os.path.join(HOME, ".config", "kitty", "kitty.conf")
    lines = None if bg is None else ["dynamic_background_opacity yes", f"background_opacity {fmt(bg)}"]
    if not edit_config(path, lines):
        return
    # Open windows: remote control (Omarchy's kitty listens on a socket) and a
    # config reload. Windows started before dynamic_background_opacity was on
    # keep their background until they are opened again.
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    for sock in glob.glob(os.path.join(runtime, "omarchy-kitty-*"))[:50]:
        try:
            subprocess.run(["kitty", "@", "--to", f"unix:{sock}", "set-background-opacity", "--all",
                            fmt(bg if bg is not None else 1.0)], capture_output=True, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass
    subprocess.run(["pkill", "-SIGUSR1", "-x", "kitty"], capture_output=True)


def alacritty(bg, notes) -> None:
    path = os.path.join(HOME, ".config", "alacritty", "alacritty.toml")
    text = read_text(path)
    if text is None:
        return
    clean = strip_block(text)
    # TOML refuses a table declared twice and a key set twice, so the line goes
    # in under an existing [window], and a user's own opacity is left to win.
    section, own = None, False
    for line in clean.split("\n"):
        m = re.match(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$", line)
        if m:
            section = m.group(1).strip()
        elif section == "window" and re.match(r"^\s*opacity\s*=", line):
            own = True
        elif section is None and re.match(r"^\s*window\.opacity\s*=", line):
            own = True
    if bg is not None and own:
        notes.append(f"{path} sets its own window opacity; Alacritty keeps that one")
        bg = None
    if bg is None:
        new = clean.rstrip("\n") + "\n"
    else:
        block = f"{BEGIN}\nopacity = {fmt(bg)}\n{END}"
        header = re.search(r"^\[window\][ \t]*(#.*)?$", clean, re.M)
        if header:
            new = clean[:header.end()] + "\n" + block + clean[header.end():]
            new = new.rstrip("\n") + "\n"
        else:
            new = with_block(clean, ["[window]", f"opacity = {fmt(bg)}"])
    if new != text:
        write_text(path, new)  # Alacritty reloads its config by itself


def ghostty(bg, notes) -> None:
    path = os.path.join(HOME, ".config", "ghostty", "config")
    lines = None if bg is None else [f"background-opacity = {fmt(bg)}"]
    if edit_config(path, lines):
        subprocess.run(["pkill", "-SIGUSR2", "-x", "ghostty"], capture_output=True)


def foot(bg, notes) -> None:
    # foot reads it only when a window opens.
    path = os.path.join(HOME, ".config", "foot", "foot.ini")
    edit_config(path, None if bg is None else ["[colors-dark]", f"alpha={fmt(bg)}"])


# ---------------------------------------------------------------- apply


def apply(op, lua: bool) -> list[str]:
    """Write everything for these settings and reload. Returns notes for the
    user (things that could not be done); raises nothing for a missing app."""
    notes: list[str] = []
    if lua:
        write_text(LUA_RULES, lua_rules(op))
        ensure_lua_include(notes)
    else:
        write_text(CONF_RULES, conf_rules(op))
        ensure_conf_include(notes)

    bg = op["terminal_bg"] if op["enabled"] else None
    for fn in (kitty, alacritty, ghostty, foot):
        try:
            fn(bg, notes)
        except OSError as e:
            notes.append(f"{fn.__name__}: {e}")

    try:
        subprocess.run(["hyprctl", "reload"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        notes.append(f"hyprctl reload: {e}")
    return notes
