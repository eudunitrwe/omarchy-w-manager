# omarchy-w-manager (W_Manager)

![Listed on Omarchy Plugin Marketplace](assets/plugins-badge-logo.svg)

Zone layouts for windows, with the same Alt keys on Omarchy, on plain Arch
with Hyprland (`hyprland.conf`) and on Windows. A tray icon opens the settings
(layouts, options, keys and updates from GitHub) on every platform.

![Settings panel on Omarchy](docs/screenshots/panel-layouts.png)

- [Screenshots](#screenshots)
- [Install](#install): [Omarchy](#omarchy) · [Arch Linux](#arch-linux) · [Windows](#windows)

| Key | Action |
|---|---|
| Alt + ← → ↑ ↓ | move the window to the next zone that way (↑ with nothing above maximizes, ↓ with nothing below restores; on a full screen window it leaves full screen) |
| Alt + Shift + 1…9 | move the window to zone N |
| Alt + Shift + ← / → | move the window to the monitor on that side, into the zone on the arrow's side there: → the right zone, ← the left one (with two monitors either key goes to the other one, and the arrow picks the side; with auto arrange the other windows make room) |
| Alt + Ctrl + ← → ↑ ↓ | focus the window that way, also on the other monitors (with nothing further that way it wraps around) |
| Alt + Tab / Alt + Shift + Tab (Linux) | focus the next / previous window, going through the windows shown on every monitor (Hyprland's own cycling stays on one workspace); on Windows, Windows' Alt + Tab already does this, and `focus-next` / `focus-prev` can get other keys in the settings |
| Alt + L / Alt + Shift + L | next / previous layout |
| Alt + A | arrange every window into the zones |
| Alt + F (Linux), Alt + Enter (Windows) | full screen on / off (press again to leave) |
| Alt + R | back to the window's normal size (the size and place it had before W_Manager moved it; a window that was tiled floats in the middle of the screen). Auto arrange then leaves it alone until it goes into a zone again |
| Alt + Q | close the window |
| Alt + M / Alt + Shift + M | minimize / bring back the last minimized window |

Moving a window never leaves it on top of another one. A window in the zone it
goes to moves to a free zone: the one the moved window left, if it is free,
else the nearest. With no free zone left, every window of the workspace follows
the current layout (which grows zones if needed).

From a terminal: `w-manager monitor left|right|up|down|next|prev`,
`w-manager focus left|right|up|down|next|prev`.
`w-manager restore` does Alt + R; `w-manager restore all` (the *Normal size*
button in the settings) does it for every window of the workspace.

The settings show every key with the *Key binds* button (the keyboard button on
Omarchy and plain Arch, *⌨ Key binds* on Windows, or *Key binds…* in the tray
menu). The settings window is compact enough for a 1280×720 screen and scrolls
when there is more than fits.

## Screenshots

On Omarchy the settings are the panel of the bar widget, in the bar's tray.

| Layouts and auto arrange | Windows: titlebars and opacity | Layout editor |
|---|---|---|
| ![Layouts](docs/screenshots/panel-layouts.png) | ![Window opacity](docs/screenshots/panel-windows-opacity.png) | ![Layout editor](docs/screenshots/panel-layout-editor.png) |

| Monitors | Key binds |
|---|---|
| ![Monitors](docs/screenshots/panel-monitors.png) | ![Key binds](docs/screenshots/panel-keys.png) |

On plain Arch (Hyprland with `hyprland.conf`) the tray icon opens the GTK settings window:

![GTK settings window](docs/screenshots/gtk-settings.png)

## Install

Every platform updates itself afterwards from the settings (*Updates*).

### Omarchy

W_Manager is an Omarchy shell plugin (bar widget `eudunitrwe.w-manager`).

Requirements: Omarchy 4.5 or newer (Hyprland with the Lua config) and
`python3`, which Omarchy already ships. Nothing else is installed. The plugin
changes no file of yours on its own: the command and the keys are added by step 2 below, and the
optional window opacity writes its own marked files only when you switch it on
(see [Window opacity](#window-opacity-omarchy)).

```sh
# 1. Add the plugin and put it on the bar (it goes into the tray)
omarchy plugin add https://github.com/eudunitrwe/omarchy-w-manager.git --enable

# 2. The w-manager command (used by the keys) and the Alt keys; reloads Hyprland
~/.config/omarchy/plugins/eudunitrwe.w-manager/linux/omarchy-setup.sh
```

Step 2 adds `~/.local/bin/w-manager` (a link to the plugin's `bin/w_manager.py`)
and the keys as one marked block in `~/.config/hypr/bindings.lua` (backup made
first). It is safe to run again, also to bring the keys up to date after an
update: the block is replaced in place, never added twice, and a block added by
hand from an earlier version is turned into the marked one. It changes nothing
when `~/.local/bin/w-manager` is something else (another program, or the
standalone install from `linux/install.sh`), when the W_Manager keys were
edited by hand, or when `bindings.lua` changes while it runs.

Open the settings with a click on
the tray icon or Super + Alt + Z. Updates: *Update now* in the panel, or
`omarchy plugin update eudunitrwe.w-manager`.

#### Remove (Omarchy)

```sh
# 1. Undo the window settings if you changed them (removes their files)
w-manager opacity off
w-manager titlebars on

# 2. The keys and the command (only if they are W_Manager's); reloads Hyprland
~/.config/omarchy/plugins/eudunitrwe.w-manager/linux/omarchy-setup.sh --uninstall

# 3. The plugin
omarchy plugin remove eudunitrwe.w-manager

# 4. Optional: your layouts and state
rm -rf ~/.config/w-manager ~/.local/state/w-manager
```

### Arch Linux

Hyprland configured with `hyprland.conf`:

```sh
sudo pacman -S --needed python python-gobject gtk4 libnotify
git clone https://github.com/eudunitrwe/omarchy-w-manager.git && cd omarchy-w-manager
linux/install.sh
```

Details, and how to uninstall, in [Arch Linux (Hyprland with hyprland.conf)](#arch-linux-hyprland-with-hyprlandconf).

### Windows

1. Download `W_Manager-Setup-<version>.exe` from the latest
   [release](https://github.com/eudunitrwe/omarchy-w-manager/releases/latest) (signed
   in to GitHub with an account that can see the repository).
2. Run it. It installs for your user only, no administrator rights, and offers
   to install Python 3 with winget when it is missing.
3. W_Manager starts with the tray icon; its settings are in the Start menu
   (*W_Manager settings*) or the tray icon's menu.

Details in [Windows](#windows-1).

## Auto arrange

On by default: a window that opens goes into the next zone, filling the screen
from the left, and the layout follows the number of windows:

| Windows | Layout (default) |
|---|---|
| 1 | Halves (left half) |
| 2 | Halves |
| 3 | Thirds |
| 4 or more | Grid 2x2 |

Every layout makes room for every window: with more windows than zones it
grows zones instead of stacking windows on top of each other (*Main + stack*
gets a taller stack, *Grid* more cells, any other layout splits its biggest
zone, keeping the first one whole longest). Alt + A does the same.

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

## Tray icon and settings

| Platform | Tray icon | Settings |
|---|---|---|
| Omarchy | this folder is the bar widget `eudunitrwe.w-manager`, in the bar's tray | its panel |
| Arch + Hyprland | `w-manager tray` (StatusNotifierItem, for Waybar and other bars) | GTK 4 window |
| Windows | part of `w-manager daemon` (notification area) | window (tkinter) |

Left click opens the settings; right click (Arch, Windows) has a menu to pick a
layout, arrange the windows, check for updates or quit. `w-manager settings`
opens them from a terminal.

## Updates

On Omarchy (a git copy of the repository) the settings follow the `main`
branch: every commit pushed there is an update, with or without a release.
*Update now* hands it to Omarchy's plugin updater (`omarchy plugin update
eudunitrwe.w-manager`), which fast-forwards this folder, validates the manifest
and rolls back if that fails. On Arch and Windows they check the latest release
of `github.com/eudunitrwe/omarchy-w-manager` and install only its own assets,
`w-manager-<version>.tar.gz` (run through its `linux/install.sh`) or
`W_Manager-Setup-<version>.exe` (run silently), after checking each download
against the SHA-256 GitHub records for the asset; a release without them, or a
download that does not match, is refused. The download is staged in a new
private folder. From a terminal: `w-manager update check`, `w-manager update install`.

`linux/install.sh` replaces or removes only what it installed: a
`~/.local/bin/w-manager`, `~/.local/share/w-manager`, `~/.config/hypr/w-manager.conf`
or launcher entry that is someone else's stops it before it changes anything.
The new copy is built and checked next to the old one, then swapped in, and
`hyprland.conf` is rewritten only if nothing edited it while it ran.

Releasing: `windows/build.sh` and `linux/dist.sh` build the two assets; upload
both to the GitHub release.

The repository is public, so no token is needed. A token is optional: it only
raises GitHub's limit of 60 requests an hour. W_Manager uses, in order,
`W_MANAGER_GITHUB_TOKEN`, a token saved in Settings > Updates (or
`w-manager token set <token>`), or the GitHub CLI login (`gh auth login`). A
fine-grained token with read-only access to public repositories is enough.

## Window opacity (Omarchy)

In the panel, *Windows > Window opacity*: four values in percent (10–100). Type a
number and press Enter, or step by 5 with ↑ / ↓; the mouse wheel only scrolls
the panel and never changes them.

| Value | What it fades |
|---|---|
| Main window | the focused window |
| Other windows | every window that is not focused |
| Terminal: window background | the terminal's background (kitty) |
| Terminal: text | the terminal's text |

Hyprland can only fade a whole window, so a terminal is faded to the text's
opacity and kitty's `background_opacity` takes the background the rest of the
way down. The background can therefore not be more opaque than the text. With
another terminal than kitty the background value is hidden and the text value
fades the whole terminal.

On, it writes `~/.local/state/omarchy/toggles/hypr/zz-w-manager-opacity.lua`
(loaded after Omarchy's opaque / glassy modes and `looknfeel.lua`, so it wins
over them) and a marked block at the end of `~/.config/kitty/kitty.conf`, then
reloads Hyprland and the open kitty windows. Off removes both and Omarchy's own
transparency is back. The values stay in `~/.local/state/w-manager/opacity.json`.

From a terminal: `w-manager opacity on|off|status`,
`w-manager opacity set active 1 inactive 0.9 terminal 0.75 text 1`.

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

### Layout editor (Omarchy)

In the panel, *New layout* (a copy of the active one) or *Customize this one*
opens the editor; right click a layout card to edit that one. Start from a
template or any layout, click a zone, then **split** it (side by side or one
above the other), **remove** it (a neighbour with the same edge takes its
room) or change its **number** (the zone for Alt + Shift + N and the order auto
arrange fills). Drag the line between zones to resize them: it snaps to whole
percents and to thirds, and every zone on that line moves with it. *Save*
writes the zones to `layouts.json` and makes the layout active; *Delete layout*
removes it. From a terminal the same is
`w-manager layout save "Wide" '[[0,0,0.7,1],[0.7,0,0.3,1]]' [--id <id>]`.

Specs: `cols 60 40`, `rows 50 50`, `grid 3x2`, `main 60 3`, `main-right 65 2`.
From the CLI: `w-manager layout add "Code" "cols 65 35"`, `w-manager layout remove code`,
`w-manager layout list`, `w-manager set gap 12|auto`, `w-manager set notify on|off`.
`"gap"` is pixels between zones (`"auto"` = Hyprland's gaps_out on Linux, 8 on Windows).

## Linux (Omarchy)

Install: see [Omarchy](#omarchy) above.

- `~/.local/bin/w-manager` → `bin/w_manager.py` (by `linux/omarchy-setup.sh`)
- keys in `~/.config/hypr/bindings.lua` (the marked W_Manager block)
- this folder is the bar widget `eudunitrwe.w-manager` (`~/.config/omarchy/plugins/eudunitrwe.w-manager`),
  in the bar's tray: left click opens the settings panel, right click = next
  layout, middle click = arrange. Super + Alt + Z opens it from the keyboard.
- the panel follows the language picked under Setup > Region > Language, live,
  in all 50 Omarchy languages (`i18n/<code>.json`; a missing string falls back
  to English)

## Arch Linux (Hyprland with hyprland.conf)

Needs `hyprland` and `python`; the tray icon and the settings window need
`python-gobject` and `gtk4`; `libnotify` shows the layout notification.

```sh
sudo pacman -S --needed python python-gobject gtk4 libnotify
git clone https://github.com/eudunitrwe/omarchy-w-manager.git && cd omarchy-w-manager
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
- installs to `%LOCALAPPDATA%\Programs\W_Manager`;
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
