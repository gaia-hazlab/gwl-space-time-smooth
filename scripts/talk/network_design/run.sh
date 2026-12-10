#!/usr/bin/env bash
# run.sh: rebuild the network-design slides. Fetch public station locations and relief, run the
# linear-Gaussian design (sens.py), convert to text and grids (prep.py), draw with GMT (maps.py),
# then copy the PNGs, lossless, into docs/assets/talk/slides/networks/ (a 256-colour palette shifts
# the teal GNSS markers toward the probe blue and bands the colour bars). Each step is its own process:
# GMT must not share one with pyarrow or GDAL (see prep.py). Produced with AI assistance (Claude Code).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
PY="${PY:-$REPO/.pixi/envs/default/bin/python}"
export NETMAP_WORK="${NETMAP_WORK:-$REPO/data/processed/talk/netmap}"
mkdir -p "$NETMAP_WORK"
"$PY" "$HERE/fetch_inputs.py"
"$PY" "$HERE/sens.py"
"$PY" "$HERE/prep.py"
"$PY" "$HERE/maps.py"
DEST="$REPO/docs/assets/talk/slides/networks"
mkdir -p "$DEST"
"$PY" - "$NETMAP_WORK/png" "$DEST" <<'PYEOF'
import sys, glob, os
from PIL import Image
src, dest = sys.argv[1], sys.argv[2]
for f in sorted(glob.glob(os.path.join(src, "network_*.png"))):
    im = Image.open(f).convert("RGB")
    if im.size != (3840, 2160):                   # GMT's crop can leave a pixel either way
        im = im.resize((3840, 2160), Image.LANCZOS)
    im.save(os.path.join(dest, os.path.basename(f)), optimize=True)
    print("->", os.path.join(dest, os.path.basename(f)))
PYEOF
