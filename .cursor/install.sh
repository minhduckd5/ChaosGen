#!/usr/bin/env bash
# Idempotent Cloud Agent bootstrap for ChaosGen.
# Refreshes system + Python dependencies after the repository is checked out.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# --- System dependencies -----------------------------------------------------
# Headless Qt runtime libraries: the pytest suite imports PySide6 GUI views and
# instantiates widgets, so the Qt platform plugins must be able to load without
# a display. `python-is-python3` provides the `python` shim that a subprocess
# integration test (tests/environments/monolith) invokes directly; GitHub CI
# gets it via actions/setup-python.
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends \
  libegl1 \
  libgl1 \
  libxkbcommon-x11-0 \
  libdbus-1-3 \
  python-is-python3

# --- Python package ----------------------------------------------------------
# Editable install with dev + gui extras, mirroring the CI install step.
python3 -m pip install --upgrade pip
python3 -m pip install -e ".[dev,gui]"

# --- Shell environment -------------------------------------------------------
# PySide6 has no display in the VM; force the offscreen platform plugin so the
# suite and GUI imports behave exactly as they do in CI (QT_QPA_PLATFORM).
# Guarded append keeps this idempotent across repeated install runs.
BASHRC="${HOME}/.bashrc"
if ! grep -q "QT_QPA_PLATFORM=offscreen" "$BASHRC" 2>/dev/null; then
  {
    echo ''
    echo '# ChaosGen: headless Qt platform for PySide6 (no display in Cloud Agent VM).'
    echo 'export QT_QPA_PLATFORM=offscreen'
  } >> "$BASHRC"
fi

echo "ChaosGen environment ready: $(python3 -m pip show chaosgen | awk '/^Version:/ {print $2}')"
