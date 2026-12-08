#!/usr/bin/env bash
# Rerun the USGS SE Puget Sound steady-state model (SIR 2024-5026) in MODFLOW-NWT, issue #295.
#
# 1. Build MODFLOW-NWT once (the prebuilt MODFLOW-ORG binaries need glibc >= 2.34; this RHEL 8
#    host has 2.28, so we compile from the official source with the system gfortran):
#      git clone --depth 1 https://github.com/MODFLOW-ORG/mfnwt.git /tmp/mfnwt
#      cd /tmp/mfnwt && FC=/usr/bin/gfortran pixi exec --spec meson --spec ninja -- \
#        bash -c "meson setup builddir --buildtype=release --prefix=\$PWD/inst && meson install -C builddir"
#      cp /tmp/mfnwt/inst/bin/mfnwt <repo>/.local/bin/        (.local/ is gitignored)
# 2. Run this script from the repo root. It copies the archive's SES_ss and externalfiles folders
#    into data/processed/usgs_sepuget_nwt/ (gitignored), converts the Windows path separators in
#    the copies only, and runs mfnwt. The archive itself is not modified.
# 3. Or pass a prepared simulation folder, and the script runs mfnwt in it and nothing else:
#      scripts/run_sepuget_nwt.sh <work-dir>/nwt_tr_p3/model/SES_tr
#    `convert_sepuget_to_mf6.py --sim tr --max-periods 3 --work-dir <work-dir>` writes that folder:
#    the transient model cut to its first 3 stress periods, with HOB left out (write_nwt_copy).
#    MFNWT=<path> overrides the executable.
# Produced with AI assistance (Claude Code).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RAW=$ROOT/data/raw/usgs_sepuget_model/model
W=$ROOT/data/processed/usgs_sepuget_nwt
EXE=${MFNWT:-$ROOT/.local/bin/mfnwt}
[ -x "$EXE" ] || { echo "build mfnwt first (see header)"; exit 1; }
if [ $# -ge 1 ]; then
  cd "$1" && exec "$EXE" "$(basename "$1").nam"
fi
[ -d "$RAW/SES_ss" ] || { echo "extract the archive first: pixi run python scripts/convert_sepuget_to_mf6.py --sim ss --no-run"; exit 1; }
mkdir -p "$W/model" "$W/output/output.SES_ss"
rm -rf "$W/model/SES_ss" "$W/model/externalfiles"
cp -r "$RAW/SES_ss" "$RAW/externalfiles" "$W/model/"
sed -i 's#\\#/#g' "$W/model/SES_ss/SES_ss.nam"
cd "$W/model/SES_ss" && "$EXE" SES_ss.nam
