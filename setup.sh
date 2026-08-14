#!/usr/bin/env bash
# =============================================================================
# setup.sh - One-time installation of the bottle counter
#
# Usage:
#   sudo ./setup.sh              # normal installation
#   sudo ./setup.sh --force      # reinstall even if already installed
#
# Run this once on the first boot.
# Use manage_services.sh to manage the systemd units.
# Use start.sh to start, stop or inspect the services.
# =============================================================================
set -euo pipefail

# --- Configuration ----------------------------------------------------------
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SENTINEL="${BASE_DIR}/.installed"
VENV_DIR="${BASE_DIR}/venv"
LOG_DIR="${BASE_DIR}/logs"
CERTS_DIR="${BASE_DIR}/certs"
ENV_FILE="${BASE_DIR}/.env"
PYTHON_MIN="3.11"

FORCE=0
for arg in "$@"; do
    [[ "$arg" == "--force" ]] && FORCE=1
done

# --- Colours ----------------------------------------------------------------
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; }

# --- Preconditions ----------------------------------------------------------
if [[ "$EUID" -ne 0 ]]; then
    error "Run with sudo: sudo ./setup.sh"
    exit 1
fi

if [[ -f "$SENTINEL" ]] && [[ "$FORCE" -eq 0 ]]; then
    warn "Already installed on $(cat "$SENTINEL")."
    warn "To reinstall: sudo ./setup.sh --force"
    exit 0
fi

info "=== Bottle counter - initial installation ==="
info "Base directory: $BASE_DIR"

# --- System dependencies ----------------------------------------------------
info "Installing system dependencies..."
apt-get update -qq
apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    python3-venv \
    python3-rpi.gpio \
    freetds-dev \
    libssl-dev \
    ca-certificates

PYTHON_BIN="$(command -v python3)"
PYTHON_VER="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if ! "$PYTHON_BIN" -c "import sys; sys.exit(0 if sys.version_info >= (${PYTHON_MIN/./,}) else 1)"; then
    error "Python ${PYTHON_MIN}+ required (found ${PYTHON_VER})"
    exit 1
fi
info "Python ${PYTHON_VER} OK"

# --- Virtual environment ----------------------------------------------------
info "Setting up the virtual environment..."
if [[ -d "$VENV_DIR" ]] && [[ "$FORCE" -eq 1 ]]; then
    rm -rf "$VENV_DIR"
fi

"$PYTHON_BIN" -m venv --system-site-packages "$VENV_DIR"
"${VENV_DIR}/bin/pip" install --upgrade pip --quiet
"${VENV_DIR}/bin/pip" install -r "${BASE_DIR}/requirements.txt" --quiet
info "Python dependencies installed"

# --- Directories ------------------------------------------------------------
info "Creating directories..."
mkdir -p "$LOG_DIR" "$CERTS_DIR"

# --- Environment file -------------------------------------------------------
if [[ ! -f "$ENV_FILE" ]]; then
    info "Creating .env from .env.example..."
    cp "${BASE_DIR}/.env.example" "$ENV_FILE"
    warn "Edit ${ENV_FILE} and fill in the database credentials before starting."
else
    warn ".env already exists - left untouched"
fi

# --- Permissions ------------------------------------------------------------
info "Setting permissions..."
chown -R root:root "$BASE_DIR"
chmod 755 "$BASE_DIR"
chmod 750 "$LOG_DIR"
chmod 750 "$CERTS_DIR"
chmod 600 "$ENV_FILE"
find "$CERTS_DIR" -name '*.key' -exec chmod 600 {} +
find "$CERTS_DIR" -name '*.crt' -exec chmod 644 {} +

# --- Install the systemd units ----------------------------------------------
info "Installing systemd services..."
"${BASE_DIR}/manage_services.sh" --install-only

date -Iseconds > "$SENTINEL"

echo ""
info "=== Installation finished ==="
info "Start the services with: sudo ./start.sh"
info "Check their state with:  sudo ./start.sh status"
