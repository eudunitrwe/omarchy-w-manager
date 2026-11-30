# Arch_D W_manager

Zone layouts for windows, with the same Alt keys on Linux (Hyprland/Omarchy)
and Windows. One Python file (`bin/arch-d-wmanager.py`), standard library only, plus an
Omarchy bar widget (this folder).

| Key | Action |
|---|---|
| Alt + ← → ↑ ↓ | move the window to the next zone that way (↑ with nothing above maximizes, ↓ with nothing below restores) |
| Alt + Shift + 1…9 | move the window to zone N |
| Alt + L / Alt + Shift + L | next / previous layout |
| Alt + A | arrange every window into the zones |
| Alt + F (Linux), Alt + Enter (Windows) | full screen on / off (press again to leave) |
| Alt + Q | close the window |
| Alt + M / Alt + Shift + M | minimize / bring back the last minimized window |

## Layouts

`layouts.json` (Linux `~/.config/arch-d-wmanager/`, Windows `%APPDATA%\arch-d-wmanager\`) — the same
file works on both, so you can copy it across. Each layout is a short `spec`
or explicit `zones` as `[x, y, width, height]` fractions of the screen:

```json
{ "id": "code", "name": "Code", "spec": "cols 65 35" }
{ "id": "wide", "name": "Wide", "zones": [[0, 0, 0.7, 1], [0.7, 0, 0.3, 0.4], [0.7, 0.4, 0.3, 0.6]] }
```

Specs: `cols 60 40`, `rows 50 50`, `grid 3x2`, `main 60 3`, `main-right 65 2`.
From the CLI: `arch-d-wmanager layout add "Code" "cols 65 35"`, `arch-d-wmanager layout remove code`,
`arch-d-wmanager layout list`. `"gap"` is pixels between zones (`"auto"` = Hyprland's
gaps_out on Linux, 8 on Windows).

## Linux (Omarchy)

- `~/.local/bin/arch-d-wmanager` → `bin/arch-d-wmanager.py`
- keys in `~/.config/hypr/bindings.lua` (Arch_D W_manager block)
- this folder is also the bar widget `yuki.arch-d-wmanager` (`~/.config/omarchy/plugins/yuki.arch-d-wmanager`): left click
  opens the panel, right click = next layout, middle click = arrange.
  Super + Alt + Z opens it from the keyboard.

## Windows

Download `ArchD-WManager-Setup-<version>.exe` from the repository's Releases
and run it. It installs for your user only (no administrator rights):

- finds Python 3, or offers to install it with winget;
- installs to `%LOCALAPPDATA%\Programs\Arch_D W_manager`;
- adds Start menu entries: Arch_D W_manager (start), Stop, Edit layouts,
  Read me, Uninstall;
- optionally starts with Windows (on by default);
- shows up in Settings > Apps, where it can be uninstalled. Uninstalling keeps
  your `layouts.json`.

Silent install: `ArchD-WManager-Setup-<version>.exe /S`. Errors and keys that
another program already uses are logged to
`%LOCALAPPDATA%\arch-d-wmanager\daemon.log`. After changing `"keys"` in
`layouts.json`, run Stop and then start it again; layout changes apply at once.

Without the installer: `python bin\arch-d-wmanager.py daemon` (Ctrl+C stops
it), `... startup on|off`, `... stop`.

The keys are in `layouts.json` under `"keys"` (Windows only; on Linux edit
bindings.lua). Note that a global Alt + ← / → takes over Back / Forward in browsers
and Explorer, and Alt + Enter the Properties / full screen key of some apps (Explorer,
Excel, games); change them there if
that gets in the way.

## Building the installer

On Linux with NSIS (`pacman -S nsis`): `windows/build.sh` writes
`dist/ArchD-WManager-Setup-<version>.exe`.
