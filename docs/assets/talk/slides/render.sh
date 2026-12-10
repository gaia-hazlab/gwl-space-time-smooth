#!/usr/bin/env bash
# render.sh: write png/slide_N.png (3840 x 2160) for every slide in index.html, with headless
# Firefox, the page scaled 2x in a 3840 x 2160 window; full-image slides are copied. Usage:
# bash docs/assets/talk/slides/render.sh [N]   (N: render slide N only)
# Produced with AI assistance (Claude Code).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
N=$(grep -c '<section class="slide' "$HERE/index.html")
PROFILE="$(mktemp -d)"
trap 'rm -rf "$PROFILE"' EXIT
: # no profile prefs needed; the page scales itself
mkdir -p "$HERE/png"
# slides that are one full-slide image (data-png="...") are copied, not screenshotted
mapfile -t IMG < <(grep -o '<section class="slide[^"]*"[^>]*>' "$HERE/index.html" |
                   sed -n 's/.*data-png="\([^"]*\)".*/\1/p; t; s/.*/-/p')
ONLY="${1:-}"
for s in $(seq 1 "$N"); do
  [ -n "$ONLY" ] && [ "$s" != "$ONLY" ] && continue
  if [ "${IMG[$((s - 1))]}" != "-" ]; then
    cp "$HERE/${IMG[$((s - 1))]}" "$HERE/png/slide_$s.png"
    echo "slide $s -> png/slide_$s.png (copied from ${IMG[$((s - 1))]})"
    continue
  fi
  firefox --headless --no-remote --profile "$PROFILE" --window-size 3840,2160 \
    --screenshot "$HERE/png/slide_$s.png" "file://$HERE/index.html?s=$s&export=1&scale=2" >/dev/null 2>&1
  echo "slide $s -> png/slide_$s.png"
done
