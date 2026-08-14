#!/usr/bin/env bash
# =============================================================================
# manage_services.sh - Manage the bottle counter systemd units
#
# Usage:
#   sudo ./manage_services.sh                 # install and start the services
#   sudo ./manage_services.sh --install-only  # install/update the units only
#   sudo ./manage_services.sh --status        # show the state of the services
#   sudo ./manage_services.sh --uninstall     # stop, disable and remove them
#
# Any existing unit whose name matches the service prefix is stopped and
# disabled before the current version is installed.
# =============================================================================
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${BASE_DIR}/venv"
LOG_DIR="${BASE_DIR}/logs"

SERVICE_PREFIX="bottle-counter"
COUNTER_SVC="${SERVICE_PREFIX}.service"
WATCHDOG_SVC="${SERVICE_PREFIX}-watchdog.service"

# --- Colours ----------------------------------------------------------------
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
info()    { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*"; }
section() { echo -e "\n${BLUE}--- $* ---${NC}"; }

# --- Arguments --------------------------------------------------------------
MODE="full"
for arg in "$@"; do
    case "$arg" in
        --install-only) MODE="install"   ;;
        --status)       MODE="status"    ;;
        --uninstall)    MODE="uninstall" ;;
    esac
done

if [[ "$EUID" -ne 0 ]]; then
    error "Run with sudo: sudo ./manage_services.sh"
    exit 1
fi

# List every installed unit belonging to this project.
find_services() {
    systemctl list-unit-files --no-legend 2>/dev/null \
        | awk '{print $1}' \
        | grep -i "^${SERVICE_PREFIX}" \
        || true
}

# =============================================================================
# STATUS
# =============================================================================
if [[ "$MODE" == "status" ]]; then
    section "Installed services"
    FOUND=$(find_services)
    if [[ -z "$FOUND" ]]; then
        warn "No service found"
    else
        for svc in $FOUND; do
            echo ""
            echo -e "  ${BLUE}${svc}${NC}"
            systemctl status "$svc" --no-pager -l 2>/dev/null || true
        done
    fi
    exit 0
fi

# =============================================================================
# UNINSTALL
# =============================================================================
if [[ "$MODE" == "uninstall" ]]; then
    section "Removing the services"
    FOUND=$(find_services)
    if [[ -z "$FOUND" ]]; then
        warn "No service found - nothing to remove"
        exit 0
    fi
    for svc in $FOUND; do
        info "Stopping and disabling: $svc"
        systemctl stop    "$svc" 2>/dev/null || true
        systemctl disable "$svc" 2>/dev/null || true
        UNIT_FILE="/etc/systemd/system/${svc}"
        if [[ -f "$UNIT_FILE" ]]; then
            rm -f "$UNIT_FILE"
            info "Removed: $UNIT_FILE"
        fi
    done
    systemctl daemon-reload
    info "All services removed"
    exit 0
fi

# =============================================================================
# FULL / INSTALL-ONLY
# Step 1 - stop any previously installed version
# =============================================================================
section "Looking for previously installed services"

FOUND=$(find_services)

if [[ -z "$FOUND" ]]; then
    info "No previous service found"
else
    for svc in $FOUND; do
        info "Stopping: $svc"
        systemctl stop    "$svc" 2>/dev/null || true
        systemctl disable "$svc" 2>/dev/null || true
    done
fi

# =============================================================================
# Step 2 - write the units
# =============================================================================
section "Installing the systemd units"

mkdir -p "$LOG_DIR"

cat > "/etc/systemd/system/${COUNTER_SVC}" << EOF
[Unit]
Description=Bottle Counter
Documentation=file://${BASE_DIR}/README.md
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=${BASE_DIR}
EnvironmentFile=-${BASE_DIR}/.env
Environment=PYTHONPATH=${BASE_DIR}
Environment=PATH=${VENV_DIR}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=${VENV_DIR}/bin/python ${BASE_DIR}/main.py
ExecReload=/bin/kill -HUP \$MAINPID
Restart=on-failure
RestartSec=5
StartLimitInterval=60s
StartLimitBurst=5
StandardOutput=append:${LOG_DIR}/service.log
StandardError=append:${LOG_DIR}/service.log
SyslogIdentifier=${SERVICE_PREFIX}
LimitNOFILE=65536
MemoryMax=256M

[Install]
WantedBy=multi-user.target
EOF
info "Unit written: /etc/systemd/system/${COUNTER_SVC}"

cat > "/etc/systemd/system/${WATCHDOG_SVC}" << EOF
[Unit]
Description=Bottle Counter Watchdog
Documentation=file://${BASE_DIR}/README.md
After=${COUNTER_SVC}
BindsTo=${COUNTER_SVC}

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=${BASE_DIR}
EnvironmentFile=-${BASE_DIR}/.env
Environment=PYTHONPATH=${BASE_DIR}
Environment=SERVICE_NAME=${SERVICE_PREFIX}
Environment=PATH=${VENV_DIR}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=${VENV_DIR}/bin/python -m src.watchdog
Restart=on-failure
RestartSec=10
StandardOutput=append:${LOG_DIR}/watchdog.log
StandardError=append:${LOG_DIR}/watchdog.log
SyslogIdentifier=${SERVICE_PREFIX}-watchdog

[Install]
WantedBy=multi-user.target
EOF
info "Unit written: /etc/systemd/system/${WATCHDOG_SVC}"

# =============================================================================
# Step 3 - enable and (optionally) start
# =============================================================================
section "Enabling the services"

systemctl daemon-reload
systemctl enable "$COUNTER_SVC"
systemctl enable "$WATCHDOG_SVC"
info "Services enabled at boot"

if [[ "$MODE" == "full" ]]; then
    systemctl start "$COUNTER_SVC"
    systemctl start "$WATCHDOG_SVC"
    info "Services started"

    echo ""
    section "Final state"
    systemctl status "$COUNTER_SVC" --no-pager -l 2>/dev/null || true
    echo ""
    systemctl status "$WATCHDOG_SVC" --no-pager -l 2>/dev/null || true
else
    info "--install-only: units installed but not started"
    info "Start them with: sudo ./start.sh"
fi
