#!/usr/bin/env bash
# Optional user-level fonts. Fetch pinned upstream OFL assets once.
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo "Run as the OpenSurround user"; exit 1; }
dest="$HOME/.local/share/opensurround/fonts"
mkdir -p "$dest"
base="https://raw.githubusercontent.com/google/fonts/38f49ace70adb7c6cfa5953562eba3fd59a01cb7/ofl"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fetch() { curl --fail --silent --show-error --location --max-time 60 "$1" -o "$tmp/$2"; }
fetch "$base/manrope/Manrope%5Bwght%5D.ttf" manrope.ttf
fetch "$base/inter/Inter%5Bopsz%2Cwght%5D.ttf" inter.ttf
fetch "$base/ibmplexmono/IBMPlexMono-Regular.ttf" ibm-plex-mono.ttf
fetch "$base/jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf" jetbrains-mono.ttf
for family in manrope inter ibmplexmono jetbrainsmono; do
    fetch "$base/$family/OFL.txt" "$family-OFL.txt"
done
install -m 0644 "$tmp/"* "$dest/"
echo "OpenSurround fonts installed. Reload the dashboard."
