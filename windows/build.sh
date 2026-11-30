#!/bin/bash
# Build the Windows installer with NSIS (pacman -S nsis): dist/ArchD-WManager-Setup-<version>.exe
set -euo pipefail
cd "$(dirname "$0")"
version=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' ../bin/arch-d-wmanager.py)
mkdir -p ../dist
makensis -V2 -DVERSION="$version" -DOUTFILE="../dist/ArchD-WManager-Setup-$version.exe" installer.nsi
echo "../dist/ArchD-WManager-Setup-$version.exe" | sed "s#^\.\./#$(cd .. && pwd)/#"
