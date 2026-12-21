#!/bin/bash
# Build the source archive the Arch updater installs: dist/w-manager-<version>.tar.gz
# (from the committed HEAD). Upload it to the release next to the Windows
# Setup.exe; GitHub records each asset's SHA-256, and the updater refuses an
# archive or installer that does not match it.
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' bin/w_manager.py)
[[ -z $(git status --porcelain --untracked-files=no) ]] || { echo "commit your changes first" >&2; exit 1; }
mkdir -p dist
git archive --format=tar.gz --prefix="w-manager-$version/" -o "dist/w-manager-$version.tar.gz" HEAD
echo "$(pwd)/dist/w-manager-$version.tar.gz"
