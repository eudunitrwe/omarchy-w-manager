#!/bin/bash
# Build the Windows installer with NSIS (pacman -S nsis): dist/W_Manager-Setup-<version>.exe
set -euo pipefail
cd "$(dirname "$0")"
version=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' ../bin/w_manager.py)
mkdir -p ../dist
makensis -V2 -DVERSION="$version" -DOUTFILE="../dist/W_Manager-Setup-$version.exe" installer.nsi
echo "../dist/W_Manager-Setup-$version.exe" | sed "s#^\.\./#$(cd .. && pwd)/#"
