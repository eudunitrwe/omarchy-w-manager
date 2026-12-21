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
# On Omarchy (hyprland.lua) use the repository as the bar plugin instead; see README.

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

# ---- ownership: only paths W_Manager put there are replaced or removed.
# Anything else at one of these paths stops the install before it changes a thing.
keys_header="# W_Manager — keys for Hyprland configured with hyprland.conf."
desktop_class="StartupWMClass=io.github.eudunitrwe.WManager"
owner_mark=".w-manager-install"

exists() { [[ -e $1 || -L $1 ]]; }

owns_bin() { [[ -L $bin && $(readlink -- "$bin") == "$app/w_manager.py" ]]; }
owns_keys() { [[ -f $keys_conf && ! -L $keys_conf ]] && [[ $(head -n1 -- "$keys_conf") == "$keys_header" ]]; }
owns_desktop() { [[ -f $desktop && ! -L $desktop ]] && grep -qxF "$desktop_class" -- "$desktop"; }
owns_app() {
  [[ -d $app && ! -L $app ]] || return 1
  [[ -f $app/$owner_mark ]] && return 0
  # Older installs left no mark: accept one that holds only their files.
  [[ -f $app/w_manager.py ]] || return 1
  local f
  for f in "$app"/* "$app"/.[!.]*; do
    exists "$f" || continue
    case ${f##*/} in
      *.py | LICENSE | README.md | __pycache__) ;;
      *) return 1 ;;
    esac
  done
}

# die unless every path is absent or W_Manager's own.
check_owned() {
  local bad=()
  exists "$app" && ! owns_app && bad+=("$app")
  exists "$bin" && ! owns_bin && bad+=("$bin")
  exists "$keys_conf" && ! owns_keys && bad+=("$keys_conf")
  exists "$desktop" && ! owns_desktop && bad+=("$desktop")
  ((${#bad[@]} == 0)) && return 0
  warn "These paths exist but were not installed by W_Manager, so nothing was changed:"
  printf '  %s\n' "${bad[@]}" >&2
  die "Move them away (or remove them) and run this again."
}

# One install or uninstall at a time.
lock() {
  local dir="${XDG_RUNTIME_DIR:-$data_home}"
  mkdir -p -- "$dir"
  exec 9>>"$dir/w-manager-install.lock"
  flock -n 9 || die "Another W_Manager install is running."
}

# Put file $1 at $2 by an atomic rename in $2's folder; $3 is the ownership
# test, run again right before the rename.
place() {
  local src=$1 dest=$2 owns=$3 mode=${4:-644} tmp
  mkdir -p -- "$(dirname -- "$dest")"
  tmp=$(mktemp -- "$dest.new.XXXXXX")
  cat -- "$src" >"$tmp"
  chmod "$mode" -- "$tmp"
  if exists "$dest" && ! "$owns"; then rm -f -- "$tmp"; die "$dest changed while installing; it was left alone."; fi
  mv -fT -- "$tmp" "$dest"
}

# Rewrite hyprland.conf through filter command "$@" (stdin -> stdout).
# The file is read once; the result replaces it only if it is still exactly
# what was read, so an edit made meanwhile is never lost. A symlinked
# hyprland.conf (dotfiles) keeps its link: its target is rewritten.
edit_hypr_conf() {
  local target snap tmp
  target=$(readlink -f -- "$hypr_conf")
  snap=$(mktemp -- "$target.bak.$(date +%s).XXXXXX")
  cp -p -- "$target" "$snap"
  tmp=$(mktemp -- "$target.new.XXXXXX")
  "$@" <"$snap" >"$tmp" || { rm -f -- "$tmp"; die "could not rewrite $hypr_conf"; }
  chmod --reference="$snap" -- "$tmp"
  if cmp -s -- "$snap" "$tmp"; then rm -f -- "$tmp" "$snap"; return 0; fi
  if ! cmp -s -- "$snap" "$target"; then
    rm -f -- "$tmp" "$snap"
    die "$hypr_conf changed while installing; it was left alone. Run this again."
  fi
  mv -fT -- "$tmp" "$target"
  say "Updated $hypr_conf (backup: $snap)"
}

filter_out_ours() { grep -vxF -e "$source_line" -e "$marker" || true; }
append_ours() { cat; printf '\n%s\n%s\n' "$marker" "$source_line"; }

uninstall() {
  lock
  check_owned
  stop_tray
  exists "$bin" && rm -f -- "$bin"
  exists "$keys_conf" && rm -f -- "$keys_conf"
  exists "$desktop" && rm -f -- "$desktop"
  exists "$app" && rm -rf -- "$app"
  [[ -f $hypr_conf ]] && grep -qxF -e "$source_line" -e "$marker" -- "$hypr_conf" && edit_hypr_conf filter_out_ours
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
command -v flock >/dev/null || die "flock is missing (sudo pacman -S util-linux)"
gui=1
python3 -c 'import gi; gi.require_version("Gtk", "4.0")' 2>/dev/null || {
  gui=0
  warn "PyGObject or GTK 4 is missing, so there is no tray icon or settings window yet (the keys work):"
  warn "  sudo pacman -S python-gobject gtk4"
}
command -v notify-send >/dev/null || warn "notify-send is missing; layout changes will not show a notification (sudo pacman -S libnotify)"

if [[ ! -f $hypr_conf ]]; then
  if [[ -f $hypr_dir/hyprland.lua ]]; then
    die "This Hyprland is configured in Lua ($hypr_dir/hyprland.lua). On Omarchy, use the repository as the bar plugin (see README); otherwise add the keys from linux/w-manager.conf to your Lua config by hand."
  fi
  die "No $hypr_conf found. Start Hyprland once so it creates one, then run this again."
fi
[[ $(head -n1 -- "$here/w-manager.conf") == "$keys_header" ]] || die "$here/w-manager.conf is not W_Manager's keys file"

lock
check_owned

# ---- stage: the new program is built and checked next to the old one, then
# swapped in by renames, so a failed or interrupted install leaves the old one.
mkdir -p -- "$data_home" "$(dirname -- "$bin")"
stage=$(mktemp -d -- "$data_home/.w-manager.new.XXXXXX")
chmod 755 -- "$stage"
old=""
swapped=0
# The previous copy goes only once the new one is in place. If the swap did
# not finish, it is put back where it was.
cleanup() {
  if [[ -n $old ]] && exists "$old"; then
    if ((swapped)); then
      rm -rf -- "$old"
    elif ! exists "$app"; then
      mv -T -- "$old" "$app" && warn "The install failed; the previous W_Manager was put back." ||
        warn "The install failed; the previous W_Manager is in $old (move it to $app)."
    else
      warn "The install failed; the previous W_Manager is kept in $old."
    fi
  fi
  rm -rf -- "$stage"
}
trap cleanup EXIT
install -m644 "$repo"/bin/*.py "$repo/LICENSE" "$repo/README.md" "$stage"/
chmod 755 -- "$stage/w_manager.py"
python3 -I -c 'import ast, sys
for f in sys.argv[1:]:
    ast.parse(open(f, encoding="utf-8").read(), f)' "$stage"/*.py || die "the new version does not parse; nothing was changed"
: >"$stage/$owner_mark"

# ---- install
stop_tray
if exists "$app"; then
  owns_app || die "$app changed while installing; it was left alone."
  old=$(mktemp -u -- "$data_home/.w-manager.old.XXXXXX")
  mv -T -- "$app" "$old"
fi
mv -T -- "$stage" "$app"
swapped=1

link=$(mktemp -u -- "$bin.new.XXXXXX")
ln -s -- "$app/w_manager.py" "$link"
if exists "$bin" && ! owns_bin; then rm -f -- "$link"; die "$bin changed while installing; it was left alone."; fi
mv -fT -- "$link" "$bin"

place "$here/w-manager.conf" "$keys_conf" owns_keys
# The monitors file the settings write; sourced from w-manager.conf, so it has to exist.
# noclobber: created only if missing, never truncated.
(set -C; : >"$hypr_dir/w-manager-monitors.conf") 2>/dev/null || true
say "Installed $app (command: $bin)"
say "Installed $keys_conf"

desktop_src=$(mktemp)
cat >"$desktop_src" <<EOF
[Desktop Entry]
Type=Application
Name=W_Manager settings
Comment=Window zone layouts, keys and updates
Exec=$bin settings --gtk
Icon=preferences-desktop
Terminal=false
Categories=Settings;Utility;
$desktop_class
EOF
place "$desktop_src" "$desktop" owns_desktop
rm -f -- "$desktop_src"
say "Added \"W_Manager settings\" to the app launcher"

if grep -qxF -- "$source_line" "$hypr_conf"; then
  say "hyprland.conf already sources the keys."
else
  edit_hypr_conf append_ours
fi

# Keys the user already binds elsewhere would fire twice or not at all.
conflicts=$(grep -nE '^\s*bind[a-z]*\s*=\s*ALT\s*((SHIFT|CTRL)\s*)?,\s*(left|right|up|down|F|Q|M|L|A|Tab|code:1[0-8])\s*,' \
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
Alt+Shift+1..9 zone N, Alt+Ctrl+arrows / Alt+Tab focus a window on any monitor. Click the tray icon (or "W_Manager settings" in the
launcher) for layouts, options and updates.
EOF
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) warn "~/.local/bin is not on your PATH, so type ~/.local/bin/w-manager in a terminal (the keys work either way)." ;;
esac
