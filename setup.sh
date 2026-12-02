#!/usr/bin/env bash
# Create or update the Python virtual environment for AdlerAuge.
#
# Safe to run again at any time:
#   no venv yet      -> creates .venv and installs requirements.txt
#   venv exists      -> only installs what is missing or has a wrong version
#   venv is broken   -> rebuilds it (e.g. after a system Python upgrade)
#
# Usage: ./setup.sh [--upgrade] [--recreate] [--help]
#   --upgrade    also upgrade pip and all packages to the newest allowed version
#   --recreate   delete .venv and build it from scratch
#
# Environment overrides: PYTHON (default: python3), VENV_DIR (default: .venv)

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

PYTHON="${PYTHON:-python3}"
VENV_DIR="${VENV_DIR:-.venv}"
REQUIREMENTS="requirements.txt"
UPGRADE=0
RECREATE=0

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

for arg in "$@"; do
    case "$arg" in
        --upgrade)  UPGRADE=1 ;;
        --recreate) RECREATE=1 ;;
        -h|--help)  usage; exit 0 ;;
        *)          usage >&2; die "unknown option: $arg" ;;
    esac
done

remove_venv() {
    # Only ever delete something that really is a virtual environment.
    [[ -f "$VENV_DIR/pyvenv.cfg" ]] || die "$VENV_DIR does not look like a venv, not deleting it"
    info "Removing $VENV_DIR"
    rm -rf -- "$VENV_DIR"
}

command -v "$PYTHON" >/dev/null 2>&1 \
    || die "$PYTHON not found (Debian/Ubuntu: sudo apt install python3)"

# Debian/Ubuntu (incl. the Orange Pi images) ship venv support as a separate package.
if ! "$PYTHON" -c 'import venv, ensurepip' >/dev/null 2>&1; then
    command -v apt-get >/dev/null 2>&1 \
        || die "$PYTHON cannot create venvs - install your distro's python venv package"
    info "Python venv support is missing - installing python3-venv (needs sudo)"
    sudo apt-get update
    sudo apt-get install -y python3-venv
fi

if [[ $RECREATE -eq 1 && -e "$VENV_DIR" ]]; then
    remove_venv
fi

# A venv breaks when the system Python it was built from is upgraded or removed.
if [[ -e "$VENV_DIR" ]] && ! "$VENV_DIR/bin/python" -c 'import pip' >/dev/null 2>&1; then
    warn "$VENV_DIR is broken (system Python changed?) - rebuilding it"
    remove_venv
fi

FRESH=0
if [[ ! -e "$VENV_DIR" ]]; then
    info "Creating virtual environment in $VENV_DIR ($("$PYTHON" --version))"
    "$PYTHON" -m venv "$VENV_DIR"
    FRESH=1
fi

PIP=("$VENV_DIR/bin/python" -m pip --disable-pip-version-check)

if [[ $FRESH -eq 1 || $UPGRADE -eq 1 ]]; then
    info "Upgrading pip"
    "${PIP[@]}" install --upgrade pip
fi

[[ -f "$REQUIREMENTS" ]] || die "$REQUIREMENTS not found"
if [[ $UPGRADE -eq 1 ]]; then
    info "Installing and upgrading packages from $REQUIREMENTS"
    "${PIP[@]}" install --upgrade -r "$REQUIREMENTS"
else
    info "Installing missing packages from $REQUIREMENTS"
    "${PIP[@]}" install -r "$REQUIREMENTS"
fi

"${PIP[@]}" check || warn "pip reports dependency conflicts (see above)"

info "Done."
cat <<EOF
    Activate the venv:   source $VENV_DIR/bin/activate
    Pan/tilt (Pi):       sudo $VENV_DIR/bin/python src/manual_control.py
    Pan/tilt (no hw):    $VENV_DIR/bin/python src/manual_control.py --dummy
    System monitor:      sudo $VENV_DIR/bin/python src/system_monitor.py
EOF
