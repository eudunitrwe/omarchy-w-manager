#!/bin/bash
# W_Manager — install on Arch (or any Linux) running Hyprland configured with
# hyprland.conf. Per user, no root:
#
#   ~/.local/share/w-manager/                 the program (bin/*.py)
#   ~/.local/bin/w-manager                    command, links to the program
#   ~/.config/hypr/w-manager.conf             the keys + tray and auto arrange autostart, sourced from hyprland.conf
#   ~/.local/share/applications/w-manager.desktop   "W_Manager settings" in the app launcher
#   ~/.config/w-manager/layouts.json          the layouts (kept on uninstall)
#
# Usage: linux/install.sh            install or update (also used by the in-app updater)
#        linux/install.sh --uninstall
#
# On Hyprland configured in Lua (Omarchy, hyprland.lua) this folder is the bar
# plugin (see README), so the script only adds what the plugin cannot:
#   ~/.local/bin/w-manager                    command, links to bin/w_manager.py in this folder
#   ~/.config/hypr/bindings.lua               the keys from linux/w-manager.lua, between
#                                             "-- >>> W_Manager keys" and "-- <<< W_Manager keys"

set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$here")
config_home="${XDG_CONFIG_HOME:-$HOME/.config}"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
hypr_dir="$config_home/hypr"
hypr_conf="$hypr_dir/hyprland.conf"
keys_conf="$hypr_dir/w-manager.conf"
app="$data_home/w-manager"
bin="$HOME/.local/bin/w-manager"
desktop="$data_home/applications/w-manager.desktop"
source_line="source = ~/.config/hypr/w-manager.conf"
marker="# W_Manager"

# Hyprland configured in Lua.
lua_conf="$hypr_dir/hyprland.lua"
lua_bindings="$hypr_dir/bindings.lua"
lua_keys="$here/w-manager.lua"
lua_begin="-- >>> W_Manager keys"
lua_end="-- <<< W_Manager keys"

# Names used before 2.0.0 (Arch_D W_manager).
old_bin="$HOME/.local/bin/arch-d-wmanager"
old_keys_conf="$hypr_dir/arch-d-wmanager.conf"
old_source_line="source = ~/.config/hypr/arch-d-wmanager.conf"
old_marker="# Arch_D W_manager"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

hyprland_running() { [[ -z ${W_MANAGER_NO_RELOAD:-} && -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]]; }

reload_hyprland() {
  hyprland_running || return 0
  hyprctl reload >/dev/null
  local errors
  errors=$(hyprctl configerrors 2>/dev/null | grep -v '^\s*$' || true)
  if [[ -n $errors ]]; then
    warn "Hyprland reports config errors:"
    printf '%s\n' "$errors" >&2
  else
    say "Hyprland reloaded, no config errors."
  fi
}

stop_tray() {
  [[ -n ${W_MANAGER_NO_RELOAD:-} ]] && return 0
  local pid
  for pid in $(pgrep -u "$(id -u)" -f "(w_manager\.py|/w-manager) (tray|watch)( |$)" || true); do
    [[ $pid != "$$" ]] && kill "$pid" 2>/dev/null || true
  done
}

backup() { cp -- "$1" "$1.bak.$(date +%s)"; }

# Remove the given exact lines from hyprland.conf, keeping a backup.
drop_lines() {
  [[ -f $hypr_conf ]] || return 0
  local line found=0
  for line in "$@"; do grep -qxF -- "$line" "$hypr_conf" && found=1; done
  ((found)) || return 0
  backup "$hypr_conf"
  local args=()
  for line in "$@"; do args+=(-e "$line"); done
  grep -vxF "${args[@]}" "$hypr_conf" > "$hypr_conf.tmp" || true
  cat "$hypr_conf.tmp" > "$hypr_conf" && rm -f "$hypr_conf.tmp"
}

remove_old_names() {
  rm -f -- "$old_bin" "$old_keys_conf"
  drop_lines "$old_source_line" "$old_marker"
}

# Print bindings.lua without the W_Manager keys block and without the blank
# lines left at its end.
lua_without_block() {
  awk -v b="$lua_begin" -v e="$lua_end" '
    index($0, b) == 1 { skip = 1; next }
    skip && index($0, e) == 1 { skip = 0; next }
    !skip' "$lua_bindings" | sed -e :a -e '/^\n*$/{$d;N;ba' -e '}'
}

# Remove the W_Manager keys block from bindings.lua, keeping a backup.
drop_lua_block() {
  [[ -f $lua_bindings ]] && grep -qF -- "$lua_begin" "$lua_bindings" || return 0
  backup "$lua_bindings"
  lua_without_block > "$lua_bindings.tmp"
  cat "$lua_bindings.tmp" > "$lua_bindings" && rm -f "$lua_bindings.tmp"
}

# Hyprland configured in Lua: link the command to this folder and write the keys.
install_lua() {
  [[ -f $lua_keys ]] || die "$lua_keys is missing"
  local plugin_dir="$config_home/omarchy/plugins/yuki.w-manager"
  if [[ $repo != "$(cd "$plugin_dir" 2>/dev/null && pwd)" ]]; then
    warn "This folder is not $plugin_dir; the command and the keys will use $repo."
  fi
  grep -qE 'hypr\.bindings|bindings\.lua' "$lua_conf" ||
    warn "$lua_conf does not load hypr.bindings, so the keys written to $lua_bindings will not load."

  mkdir -p "$(dirname "$bin")"
  ln -sfn "$repo/bin/w_manager.py" "$bin"
  say "Linked $bin -> $repo/bin/w_manager.py"

  mkdir -p "$hypr_dir"
  if [[ -f $lua_bindings ]]; then
    backup "$lua_bindings"
    lua_without_block > "$lua_bindings.tmp"
  else
    : > "$lua_bindings.tmp"
  fi
  { [[ -s $lua_bindings.tmp ]] && printf '\n'; cat "$lua_keys"; } >> "$lua_bindings.tmp"
  cat "$lua_bindings.tmp" > "$lua_bindings" && rm -f "$lua_bindings.tmp"
  say "Wrote the keys to $lua_bindings (backup next to it)"

  # Keys the user already binds outside the block would fire twice or not at all.
  local conflicts
  conflicts=$(awk -v b="$lua_begin" -v e="$lua_end" '
      index($0, b) == 1 { skip = 1 } !skip { print NR ": " $0 } skip && index($0, e) == 1 { skip = 0 }' \
      "$lua_bindings" |
    grep -E 'bind\("(ALT|ALT \+ SHIFT|SUPER \+ ALT) \+ (LEFT|RIGHT|UP|DOWN|F|R|Q|M|L|A|Z|code:1[0-8])"' |
    grep -vE '^[0-9]+: *--' || true)
  if [[ -n $conflicts ]]; then
    warn "bindings.lua already binds some of the same keys; remove or change these lines:"
    printf '%s\n' "$conflicts" >&2
  fi

  layouts=$("$bin" config)
  say "Layouts: $layouts"
  reload_hyprland

  cat <<EOF

Keys: Alt+arrows zones, Alt+F full screen, Alt+R normal size, Alt+Q close,
Alt+M / Alt+Shift+M minimize / bring back, Alt+L / Alt+Shift+L layouts,
Alt+A arrange, Alt+Shift+←/→ monitor, Alt+Shift+1..9 zone N,
Super+Alt+Z the W_Manager panel. Add the bar widget yuki.w-manager for the
tray icon and auto arrange.
EOF
}

uninstall() {
  stop_tray
  rm -f -- "$bin" "$keys_conf" "$desktop"
  rm -rf -- "$app"
  drop_lines "$source_line" "$marker"
  drop_lua_block
  remove_old_names
  reload_hyprland
  say "W_Manager removed. Your layouts stay in ~/.config/w-manager/."
}

if [[ ${1:-} == "--uninstall" ]]; then
  uninstall
  exit 0
fi
[[ $# -eq 0 ]] || die "usage: $0 [--uninstall]"

# ---- checks
command -v python3 >/dev/null || die "python3 is missing: sudo pacman -S python"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || die "Python 3.8 or newer is needed"
command -v hyprctl >/dev/null || die "hyprctl is missing: W_Manager needs Hyprland (sudo pacman -S hyprland)"

if [[ ! -f $hypr_conf && -f $lua_conf ]]; then
  install_lua
  exit 0
fi

gui=1
python3 -c 'import gi; gi.require_version("Gtk", "4.0")' 2>/dev/null || {
  gui=0
  warn "PyGObject or GTK 4 is missing, so there is no tray icon or settings window yet (the keys work):"
  warn "  sudo pacman -S python-gobject gtk4"
}
command -v notify-send >/dev/null || warn "notify-send is missing; layout changes will not show a notification (sudo pacman -S libnotify)"

if [[ ! -f $hypr_conf ]]; then
  die "No $hypr_conf found. Start Hyprland once so it creates one, then run this again."
fi

# ---- install
stop_tray
remove_old_names
rm -rf -- "$app"
mkdir -p "$app" "$(dirname "$bin")"
install -m644 "$repo"/bin/*.py "$app"/
chmod 755 "$app/w_manager.py"
install -m644 "$repo/LICENSE" "$repo/README.md" "$app"/
ln -sfn "$app/w_manager.py" "$bin"
install -Dm644 "$here/w-manager.conf" "$keys_conf"
# The monitors file the settings write; sourced from w-manager.conf, so it has to exist.
[[ -f "$hypr_dir/w-manager-monitors.conf" ]] || : >"$hypr_dir/w-manager-monitors.conf"
# The same for the opacity rules.
[[ -f "$hypr_dir/w-manager-opacity.conf" ]] || : >"$hypr_dir/w-manager-opacity.conf"
say "Installed $app (command: $bin)"
say "Installed $keys_conf"

mkdir -p "$(dirname "$desktop")"
cat > "$desktop" <<EOF
[Desktop Entry]
Type=Application
Name=W_Manager settings
Comment=Window zone layouts, keys and updates
Exec=$bin settings --gtk
Icon=preferences-desktop
Terminal=false
Categories=Settings;Utility;
StartupWMClass=io.github.eudunitrwe.WManager
EOF
say "Added \"W_Manager settings\" to the app launcher"

if grep -qxF "$source_line" "$hypr_conf"; then
  say "hyprland.conf already sources the keys."
else
  backup "$hypr_conf"
  printf '\n%s\n%s\n' "$marker" "$source_line" >> "$hypr_conf"
  say "Added to hyprland.conf: $source_line (backup next to it)"
fi

# Keys the user already binds elsewhere would fire twice or not at all.
conflicts=$(grep -nE '^\s*bind[a-z]*\s*=\s*ALT\s*(SHIFT\s*)?,\s*(left|right|up|down|F|Q|M|L|A|code:1[0-8])\s*,' \
  "$hypr_conf" 2>/dev/null || true)
if [[ -n $conflicts ]]; then
  warn "hyprland.conf already binds some of the same keys; remove or change these lines:"
  printf '%s\n' "$conflicts" >&2
fi

# Moves 1.x settings over and creates layouts.json with the defaults if needed.
layouts=$("$bin" config)
say "Layouts: $layouts"

reload_hyprland

# exec-once only runs when Hyprland starts, so start the tray icon and the
# auto arrange listener now.
if hyprland_running; then
  setsid -f "$bin" watch >/dev/null 2>&1 < /dev/null || true
  say "Auto arrange started (new windows fill the zones from the left; switch it off in the settings)."
fi
if ((gui)) && hyprland_running; then
  setsid -f "$bin" tray --autostart >/dev/null 2>&1 < /dev/null || true
  say "Tray icon started."
fi

cat <<EOF

Keys: Alt+arrows zones, Alt+F full screen, Alt+Q close, Alt+M / Alt+Shift+M
minimize / bring back, Alt+L / Alt+Shift+L layouts, Alt+A arrange,
Alt+Shift+1..9 zone N. Click the tray icon (or "W_Manager settings" in the
launcher) for layouts, options and updates.
EOF
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) warn "~/.local/bin is not on your PATH, so type ~/.local/bin/w-manager in a terminal (the keys work either way)." ;;
esac
