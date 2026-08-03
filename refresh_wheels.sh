#!/usr/bin/env bash
# Refresh the vendored Windows build wheels in wheels/.
#
# Run this on an online machine (your VM with bridged networking, or
# any host with internet). It re-downloads pyinstaller / pytest / pip /
# wheel + transitives, plus the Windows-only conditional deps that pip
# doesn't pick up automatically when downloading cross-platform from a
# non-Windows host.
#
# Commit the resulting wheels/ contents to git after running.
#
# Usage:
#     bash refresh_wheels.sh

set -euo pipefail

cd "$(dirname "$0")"

PY_VERSION="313"
PLATFORM="win_amd64"

# Conditional deps that have markers like `sys_platform == "win32"`. pip
# evaluates those markers against the HOST during download and silently
# omits them on Linux/macOS, even with --platform win_amd64. Listing them
# explicitly forces the download.
WINDOWS_ONLY_EXTRAS=(
    colorama          # pytest's color-output dep on Windows
    pefile            # pyinstaller's PE-file analyser
    pywin32-ctypes    # pyinstaller's Win32 API ctypes shims
)

echo "Cleaning existing wheels/..."
rm -rf wheels
mkdir -p wheels

echo "Downloading Windows wheels for Python ${PY_VERSION} (platform: ${PLATFORM})..."
python3 -m pip download \
    --dest wheels \
    --platform "${PLATFORM}" \
    --python-version "${PY_VERSION}" \
    --only-binary :all: \
    -r requirements-dev.txt pip wheel

echo
echo "Downloading Windows-only conditional deps..."
python3 -m pip download \
    --dest wheels \
    --platform "${PLATFORM}" \
    --python-version "${PY_VERSION}" \
    --only-binary :all: \
    "${WINDOWS_ONLY_EXTRAS[@]}"

echo
echo "Vendored wheels:"
ls -lh wheels/
echo
echo "Total size: $(du -sh wheels/ | cut -f1)"
echo
echo "Now: git add wheels/ && git commit -m 'Refresh build wheels'"
