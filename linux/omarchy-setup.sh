#!/bin/bash
# W_Manager — the two things the Omarchy plugin needs outside its own folder:
#
#   ~/.local/bin/w-manager          command used by the keys, links to bin/w_manager.py
#   ~/.config/hypr/bindings.lua     the Alt keys, as one marked W_Manager block
#
# Usage: linux/omarchy-setup.sh              set up, or bring the keys up to date
#        linux/omarchy-setup.sh --uninstall  take both out again
#
# Safe to run again: the command is only created when the path is free (or is
# already this link), and the key block is replaced in place, never added twice.
# A command or key block that is not W_Manager's stops it before it changes a thing.

set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(dirname "$here")
config_home="${XDG_CONFIG_HOME:-$HOME/.config}"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
bindings="$config_home/hypr/bindings.lua"
keys="$here/omarchy-bindings.lua"
target="$repo/bin/w_manager.py"
bin="$HOME/.local/bin/w-manager"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

exists() { [[ -e $1 || -L $1 ]]; }

mode=install
case ${1:-} in
  "") ;;
  --uninstall) mode=uninstall ;;
  *) die "usage: $0 [--uninstall]" ;;
esac
[[ $# -le 1 ]] || die "usage: $0 [--uninstall]"

command -v python3 >/dev/null || die "python3 is missing"
command -v flock >/dev/null || die "flock is missing (sudo pacman -S util-linux)"
[[ -f $target && -f $keys ]] || die "$repo is not a W_Manager folder"
[[ -f $bindings ]] || die "No $bindings: this is for Omarchy (Hyprland with the Lua config)."

# The same lock as linux/install.sh: one W_Manager setup at a time.
lock_dir="${XDG_RUNTIME_DIR:-$data_home}"
mkdir -p -- "$lock_dir"
exec 9>>"$lock_dir/w-manager-install.lock"
flock -n 9 || die "Another W_Manager install is running."

# ---- the command
owns_bin() {
  [[ -L $bin ]] || return 1
  local to
  to=$(readlink -- "$bin")
  [[ $to == "$target" || $(readlink -f -- "$bin") == "$(readlink -f -- "$target")" ]]
}

describe_bin() {
  local to
  if [[ -L $bin ]]; then
    to=$(readlink -- "$bin")
    if [[ $to == "$data_home/w-manager/w_manager.py" ]]; then
      echo "it is the standalone W_Manager (linux/install.sh); remove that first with its linux/install.sh --uninstall"
    else
      echo "it is a link to $to"
    fi
  else
    echo "it is not a link to this plugin"
  fi
}

# ---- the key block, edited by the Python below (it reads the file once, from
# a snapshot; the result replaces the file only if it is still the snapshot).
edit_bindings() {
  local file snap tmp rc=0
  file=$(readlink -f -- "$bindings")   # a symlinked bindings.lua (dotfiles) keeps its link
  snap=$(mktemp -- "$file.bak.$(date +%s).XXXXXX")
  cp -p -- "$file" "$snap"
  tmp=$(mktemp -- "$file.new.XXXXXX")
  python3 -I - "$mode" "$snap" "$keys" "$tmp" <<'PY' || rc=$?
import re, sys

mode, snap_path, keys_path, out_path = sys.argv[1:5]
BEGIN = "-- >>> W_Manager (eudunitrwe.w-manager): managed by linux/omarchy-setup.sh >>>"
END = "-- <<< W_Manager <<<"
HEADER = "-- W_Manager (plugin eudunitrwe.w-manager): zone layouts with the Alt keys."
# Lines the unmarked block of earlier versions (copied in with cat >>) is made of.
LEGACY = [re.compile(p) for p in (
    r'--.*',
    r'local wm = os\.getenv\("HOME"\) \.\. "/\.local/bin/w-manager"',
    r'\s*o\.(re)?bind\("[A-Z0-9 +:]+", "W_Manager[^"]*", (wm \.\. "[^"]*"|wm \.\. " zone " \.\. n|\{ panel = "eudunitrwe\.w-manager" \})\)',
    r'for n = 1, 9 do',
    r'\s*o\.bind\("ALT \+ SHIFT \+ code:" \.\. \(9 \+ n\), "W_Manager: zone " \.\. n, wm \.\. " zone " \.\. n\)',
    r'end',
)]
LAST = 'o.bind("SUPER + ALT + Z", "W_Manager settings"'

def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)

with open(snap_path, encoding="utf-8") as f:
    text = f.read()
lines = text.split("\n")

begins = [i for i, l in enumerate(lines) if l.strip() == BEGIN]
ends = [i for i, l in enumerate(lines) if l.strip() == END]
headers = [i for i, l in enumerate(lines) if l.strip() == HEADER]
span = None
if begins or ends:
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        fail("bindings.lua has a broken W_Manager block (its >>> and <<< lines do not pair up); fix it by hand")
    span = (begins[0], ends[0] + 1)
    if any(h < span[0] or h >= span[1] for h in headers):
        fail("bindings.lua has W_Manager keys outside the marked block; remove them by hand")
elif headers:
    if len(headers) != 1:
        fail("bindings.lua has the W_Manager keys more than once; keep one block and run this again")
    start = headers[0]
    stop = next((i for i in range(start, len(lines)) if lines[i].startswith(LAST)), None)
    if stop is None or not all(any(p.fullmatch(l) for p in LEGACY) for l in lines[start:stop + 1]):
        fail("bindings.lua has an older W_Manager block that was edited; remove it by hand and run this again")
    span = (start, stop + 1)

if mode == "install":
    with open(keys_path, encoding="utf-8") as f:
        block = [BEGIN] + f.read().rstrip("\n").split("\n") + [END]
    if span:
        lines[span[0]:span[1]] = block
    else:
        if lines and lines[-1] == "":
            lines.pop()
        lines += [""] + block + [""]
elif span:
    del lines[span[0]:span[1]]

with open(out_path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
PY
  if ((rc != 0)); then
    rm -f -- "$tmp" "$snap"
    die "Nothing was changed."
  fi
  chmod --reference="$snap" -- "$tmp"
  if cmp -s -- "$snap" "$tmp"; then
    rm -f -- "$tmp" "$snap"
    if [[ $mode == install ]]; then say "$bindings already has the current W_Manager keys."
    else say "$bindings has no W_Manager keys."; fi
    return 1
  fi
  if ! cmp -s -- "$snap" "$file"; then
    rm -f -- "$tmp" "$snap"
    die "$bindings changed while this ran; it was left alone. Run this again."
  fi
  mv -fT -- "$tmp" "$file"
  say "Updated $bindings (backup: $snap)"
}

reload_hyprland() {
  [[ -n ${HYPRLAND_INSTANCE_SIGNATURE:-} && -z ${W_MANAGER_NO_RELOAD:-} ]] || return 0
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

if [[ $mode == install ]]; then
  # Check the command path before anything changes.
  if exists "$bin" && ! owns_bin; then
    die "$bin already exists and $(describe_bin). Nothing was changed."
  fi
  changed=0
  edit_bindings && changed=1
  if owns_bin; then
    say "$bin already links to this plugin."
  else
    mkdir -p -- "$(dirname -- "$bin")"
    # Without -f: fails rather than replace anything that appeared meanwhile.
    ln -s -- "$target" "$bin" || die "$bin appeared while this ran; it was left alone."
    say "Added the command $bin"
  fi
  ((changed)) && reload_hyprland
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) warn "~/.local/bin is not on your PATH, so type ~/.local/bin/w-manager in a terminal (the keys work either way)." ;;
  esac
else
  changed=0
  edit_bindings && changed=1
  if owns_bin; then
    rm -f -- "$bin"
    say "Removed $bin"
  elif exists "$bin"; then
    warn "$bin is not this plugin's link ($(describe_bin)); it was left alone."
  fi
  ((changed)) && reload_hyprland
  say "Done. Remove the plugin with: omarchy plugin remove eudunitrwe.w-manager"
fi
