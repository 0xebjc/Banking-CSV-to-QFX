#!/usr/bin/env bash
# Refresh the vendored Windows build wheels in wheels/.
#
# Run this on an online machine (your Linux VM with bridged networking).
# It re-downloads the latest pyinstaller / pytest / transitives targeted
# at Windows + cp312 so build.bat keeps working on the offline Windows
# host. Commit the resulting wheels/ contents to git after running.
#
# Usage:
#     bash refresh_wheels.sh

set -euo pipefail

cd "$(dirname "$0")"

PY_VERSION="312"
PLATFORM="win_amd64"

echo "Cleaning existing wheels/..."
rm -rf wheels
mkdir -p wheels

echo "Downloading Windows wheels for Python ${PY_VERSION} (platform: ${PLATFORM})..."
python3 -m pip download \
    --dest wheels \
    --platform "${PLATFORM}" \
    --python-version "${PY_VERSION}" \
    --only-binary :all: \
    -r requirements-dev.txt

echo
echo "Vendored wheels:"
ls -lh wheels/
echo
echo "Total size: $(du -sh wheels/ | cut -f1)"
echo
echo "Now: git add wheels/ && git commit -m 'Refresh build wheels'"
