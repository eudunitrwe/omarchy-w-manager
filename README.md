# W_Manager

Zone layouts for windows, with the same Alt keys on Omarchy, on plain Arch
with Hyprland (`hyprland.conf`) and on Windows. A tray icon opens the settings
(layouts, options, keys and updates from GitHub) on every platform.

| Key | Action |
|---|---|
| Alt + ← → ↑ ↓ | move the window to the next zone that way (↑ with nothing above maximizes, ↓ with nothing below restores; on a full screen window it leaves full screen) |
| Alt + Shift + 1…9 | move the window to zone N |
| Alt + Shift + ← / → | move the window to the monitor on that side, into the same zone there (a maximized window stays maximized; with two monitors either key goes to the other one) |
| Alt + L / Alt + Shift + L | next / previous layout |
| Alt + A | arrange every window into the zones |
| Alt + F (Linux), Alt + Enter (Windows) | full screen on / off (press again to leave) |
| Alt + R | back to the window's normal size (the size and place it had before W_Manager moved it; a window that was tiled floats in the middle of the screen). Auto arrange then leaves it alone until it goes into a zone again |
| Alt + Q | close the window |
| Alt + M / Alt + Shift + M | minimize / bring back the last minimized window |

From a terminal: `w-manager monitor left|right|up|down|next|prev`.
`w-manager restore` does Alt + R; `w-manager restore all` (the *Normal size*
button in the settings) does it for every window of the workspace.

The settings show every key with the *Key binds* button (the keyboard button on
Omarchy and plain Arch, *⌨ Key binds* on Windows, or *Key binds…* in the tray
menu). The settings window is compact enough for a 1280×720 screen and scrolls
when there is more than fits.

## Auto arrange

On by default: a window that opens goes into the next zone, filling the screen
from the left, and the layout follows the number of windows:

| Windows | Layout (default) |
|---|---|
| 1 | Halves (left half) |
| 2 | Halves |
| 3 | Thirds |
| 4 or more | Grid 2x2 |

When a window closes (or moves to another workspace), the others close the gap.
Windows keep their order, so a swap made with Alt + arrows stays. Dialogs and
windows that open floating are never moved, and neither are full screen windows
or the apps you list as excluded.

On Windows, where nothing is tiled, every normal resizable window on the
monitor takes part: with one window open, the next one that opens takes the
free zone and the first one moves into its own. Fixed-size and always-on-top
windows stay where they are.

Everything is in the settings (*Auto arrange*): on / off, the layout for each
window count (add rows for 5, 6… windows; *Maximized* is one window over the
whole screen), or *Active layout* to always use the layout picked with Alt + L,
whether closing a window rearranges, and the apps to leave alone (window class
on Linux, e.g. `gimp`; program name on Windows, e.g. `steam.exe`).

From a terminal: `w-manager auto on|off`, `w-manager auto steps halves halves thirds grid`,
`w-manager auto mode count|active`, `w-manager auto on-close on|off`,
`w-manager auto exclude gimp steam`, `w-manager auto now` (arrange the current
workspace with these rules). In `layouts.json`:

```json
"auto": { "enabled": true, "mode": "count", "steps": ["halves", "halves", "thirds", "grid"],
          "on_close": true, "exclude": [] }
```

Who listens for new windows: on Omarchy the bar widget keeps `w-manager watch`
running; on Arch `w-manager.conf` starts it (`exec-once`); on Windows it is part
of the daemon. Only one listener runs per session.

## Window opacity (Linux)

Off by default (Omarchy's own Opaque / Transparent / Glassy applies). Switched
on in the panel's **Window opacity** section, W_Manager sets:

- **Focused window** / **Other windows**: every window, through a Hyprland rule.
- **Terminal and text**: terminal windows alone; the whole window fades, text included.
  Unfocused terminals dim by the same share as the other windows.
- **Terminal background**: only the terminal's background (kitty, Alacritty,
  Ghostty, foot), so the text stays solid.

Full screen windows stay solid. The rules go to `~/.config/hypr/w-manager-opacity.lua`
(or `.conf`), loaded from the W_Manager block, and Hyprland reloads; the terminal
backgrounds go into each terminal's config in `~/.config` between
`# >>> W_Manager opacity` and `# <<< W_Manager opacity`, taken out again when
opacity is switched off. From a terminal: `w-manager opacity on|off`,
`w-manager opacity windows 90 80`, `w-manager opacity terminal 95`,
`w-manager opacity terminal-bg 80`, `w-manager opacity reset`.

## Tray icon and settings

| Platform | Tray icon | Settings |
|---|---|---|
| Omarchy | this folder is the bar widget `yuki.w-manager`, in the bar's tray | its panel |
| Arch + Hyprland | `w-manager tray` (StatusNotifierItem, for Waybar and other bars) | GTK 4 window |
| Windows | part of `w-manager daemon` (notification area) | window (tkinter) |

Left click opens the settings; right click (Arch, Windows) has a menu to pick a
layout, arrange the windows, check for updates or quit. `w-manager settings`
opens them from a terminal.

## Updates

The settings check the latest release of `github.com/eudunitrwe/w-manager` and
update in place: a `git pull` of this folder on Omarchy, the release's source
run through `linux/install.sh` on Arch, the release's Setup.exe run silently on
Windows. From a terminal: `w-manager update check`, `w-manager update install`.

The repository is private, so GitHub wants a token. W_Manager uses, in order,
`W_MANAGER_GITHUB_TOKEN`, a token saved in Settings > Updates (or
`w-manager token set <token>`), or the GitHub CLI login (`gh auth login`). A
fine-grained token with read-only access to *Contents* of this repository is
enough.

## Monitors

The settings have a **Monitors** page (in the Omarchy panel: the monitor button at the top). It shows the monitors on a small map; pick one and set:

- **on / off** (on Omarchy only the laptop's own screen can be switched off),
- **resolution** and **refresh rate** (only modes the monitor offers),
- **scale** (Linux; on Windows it stays in Windows' display settings),
- **rotation** (0°, 90°, 180°, 270°),
- **position**: right of / left of / above / below another monitor (it stays there when sizes change), or an exact X, Y,
- **main monitor** (Windows).

**Apply** changes every monitor at once. Like Windows does, the old settings come back by themselves after 15 seconds unless you press **Keep**, so a mode the screen can't show never leaves you in the dark.

Where they are saved: on Omarchy, per physical monitor where the Omarchy monitor panel keeps its settings (they win over `monitors.lua`); on Hyprland with `hyprland.conf`, in `~/.config/hypr/w-manager-monitors.conf`; on Windows, in Windows itself.

```
w-manager monitors                      # list
w-manager monitors set DP-2 mode 2560x1440@144
w-manager monitors set HDMI-A-1 right-of DP-2 scale 1.25
w-manager monitors keep                 # keep the last change (else it reverts after 15 s)
```

## Layouts

`layouts.json` (Linux `~/.config/w-manager/`, Windows `%APPDATA%\w-manager\`) — the same
file works on both, so you can copy it across. Each layout is a short `spec`
or explicit `zones` as `[x, y, width, height]` fractions of the screen:

```json
{ "id": "code", "name": "Code", "spec": "cols 65 35" }
{ "id": "wide", "name": "Wide", "zones": [[0, 0, 0.7, 1], [0.7, 0, 0.3, 0.4], [0.7, 0.4, 0.3, 0.6]] }
```

Specs: `cols 60 40`, `rows 50 50`, `grid 3x2`, `main 60 3`, `main-right 65 2`.
From the CLI: `w-manager layout add "Code" "cols 65 35"`, `w-manager layout remove code`,
`w-manager layout list`, `w-manager set gap 12|auto`, `w-manager set notify on|off`.
`"gap"` is pixels between zones (`"auto"` = Hyprland's gaps_out on Linux, 8 on Windows).

Settings from "Arch_D W_manager" 1.x (`arch-d-wmanager` folders) are moved over
on the first run.

## Linux (Omarchy)

- `~/.local/bin/w-manager` → `bin/w_manager.py`
- keys in `~/.config/hypr/bindings.lua` (W_Manager block)
- this folder is the bar widget `yuki.w-manager` (`~/.config/omarchy/plugins/yuki.w-manager`),
  in the bar's tray: left click opens the settings panel, right click = next
  layout, middle click = arrange. Super + Alt + Z opens it from the keyboard.

`linux/install.sh` (run from this folder) adds the command link and the keys:
it writes `linux/w-manager.lua` into `bindings.lua` between
`-- >>> W_Manager keys` and `-- <<< W_Manager keys` (backup made first),
replaces that block on every run, warns about the same keys bound elsewhere in
`bindings.lua` and reloads Hyprland. `linux/install.sh --uninstall` removes the
block and the link.

## Arch Linux (Hyprland with hyprland.conf)

Needs `hyprland` and `python`; the tray icon and the settings window need
`python-gobject` and `gtk4`; `libnotify` shows the layout notification.

```sh
sudo pacman -S --needed python python-gobject gtk4 libnotify
gh repo clone eudunitrwe/w-manager && cd w-manager
linux/install.sh              # install or update
linux/install.sh --uninstall  # remove; layouts.json stays
```

It installs the program in `~/.local/share/w-manager` with the command
`~/.local/bin/w-manager`, puts the keys and the tray autostart in
`~/.config/hypr/w-manager.conf`, adds `source = ~/.config/hypr/w-manager.conf`
to `hyprland.conf` (backup made first), adds "W_Manager settings" to the app
launcher, reloads Hyprland and starts the tray icon. It warns when
`hyprland.conf` already binds one of the same keys. Change keys in
`w-manager.conf`; it is overwritten on update, so copy a line into
`hyprland.conf` instead if you want to keep a change.

The program finds out by itself whether Hyprland takes Lua dispatchers
(Omarchy, `hyprland.lua`) or the classic ones (`hyprland.conf`); force one with
`W_MANAGER_HYPR=lua` or `=classic`. Minimized windows wait on the hidden
workspace `special:minimized`; Alt + Shift + M brings back the last one.

## Windows

Download `W_Manager-Setup-<version>.exe` from the repository's Releases
and run it. It installs for your user only (no administrator rights):

- finds Python 3, or offers to install it with winget;
- installs to `%LOCALAPPDATA%\Programs\W_Manager` and removes an
  Arch_D W_manager 1.x install;
- adds Start menu entries: W_Manager (start), W_Manager settings, Stop W_Manager,
  Read me, Uninstall;
- optionally starts with Windows (on by default, also a switch in the settings);
- shows up in Settings > Apps, where it can be uninstalled. Uninstalling keeps
  your `layouts.json`.

The keys can be changed in the settings (Keys tab), which restarts the hotkeys.
Errors and keys that another program already uses are logged to
`%LOCALAPPDATA%\w-manager\daemon.log`. Silent install: `W_Manager-Setup-<version>.exe /S`.

Without the installer: `python bin\w_manager.py daemon` (Ctrl+C stops it),
`... settings`, `... autostart on|off`, `... stop`.

Note that a global Alt + ← / → takes over Back / Forward in browsers and
Explorer, and Alt + Enter the Properties / full screen key of some apps
(Explorer, Excel, games); change them in the settings if that gets in the way.

## Building the installer

On Linux with NSIS (`pacman -S nsis`): `windows/build.sh` writes
`dist/W_Manager-Setup-<version>.exe`.
