#!/bin/bash
# Arch_D W_manager — install on Arch (or any Linux) running Hyprland configured
# with hyprland.conf. Per user, no root:
#
#   ~/.local/bin/arch-d-wmanager             the program
#   ~/.config/hypr/arch-d-wmanager.conf      the keys, sourced from hyprland.conf
#   ~/.config/arch-d-wmanager/layouts.json   the layouts (kept on uninstall)
#
# Usage: linux/install.sh            install or update
#        linux/install.sh --uninstall
#
# On Omarchy (hyprland.lua) use the repository as the bar plugin instead; see README.

set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$here")
hypr_dir="${XDG_CONFIG_HOME:-$HOME/.config}/hypr"
hypr_conf="$hypr_dir/hyprland.conf"
keys_conf="$hypr_dir/arch-d-wmanager.conf"
bin="$HOME/.local/bin/arch-d-wmanager"
source_line="source = ~/.config/hypr/arch-d-wmanager.conf"
marker="# Arch_D W_manager"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

reload_hyprland() {
  [[ -n ${ARCH_D_WMANAGER_NO_RELOAD:-} ]] && return 0
  [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} ]] || return 0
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

backup() { cp -- "$1" "$1.bak.$(date +%s)"; }

uninstall() {
  rm -f -- "$bin" "$keys_conf"
  if [[ -f $hypr_conf ]] && grep -qxF "$source_line" "$hypr_conf"; then
    backup "$hypr_conf"
    # Drop our two lines (marker + source), leave everything else as it is.
    grep -vxF -e "$source_line" -e "$marker" "$hypr_conf" > "$hypr_conf.tmp"
    cat "$hypr_conf.tmp" > "$hypr_conf" && rm -f "$hypr_conf.tmp"
  fi
  reload_hyprland
  say "Arch_D W_manager removed. Your layouts stay in ~/.config/arch-d-wmanager/."
}

if [[ ${1:-} == "--uninstall" ]]; then
  uninstall
  exit 0
fi
[[ $# -eq 0 ]] || die "usage: $0 [--uninstall]"

# ---- checks
command -v python3 >/dev/null || die "python3 is missing: sudo pacman -S python"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || die "Python 3.8 or newer is needed"
command -v hyprctl >/dev/null || die "hyprctl is missing: Arch_D W_manager needs Hyprland (sudo pacman -S hyprland)"
command -v notify-send >/dev/null || warn "notify-send is missing; layout changes will not show a notification (sudo pacman -S libnotify)"

if [[ ! -f $hypr_conf ]]; then
  if [[ -f $hypr_dir/hyprland.lua ]]; then
    die "This Hyprland is configured in Lua ($hypr_dir/hyprland.lua). On Omarchy, use the repository as the bar plugin (see README); otherwise add the keys from linux/arch-d-wmanager.conf to your Lua config by hand."
  fi
  die "No $hypr_conf found. Start Hyprland once so it creates one, then run this again."
fi

# ---- install
install -Dm755 "$repo/bin/arch-d-wmanager.py" "$bin"
install -Dm644 "$here/arch-d-wmanager.conf" "$keys_conf"
say "Installed $bin"
say "Installed $keys_conf"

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

# Creates layouts.json with the default layouts, leaves an existing one alone.
layouts=$("$bin" config)
say "Layouts: $layouts"

reload_hyprland

cat <<EOF

Keys: Alt+arrows zones, Alt+F full screen, Alt+Q close, Alt+M / Alt+Shift+M
minimize / bring back, Alt+L / Alt+Shift+L layouts, Alt+A arrange,
Alt+Shift+1..9 zone N. Add layouts with:
  arch-d-wmanager layout add "Code" "cols 65 35"
EOF
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) warn "~/.local/bin is not on your PATH, so type ~/.local/bin/arch-d-wmanager in a terminal (the keys work either way)." ;;
esac
