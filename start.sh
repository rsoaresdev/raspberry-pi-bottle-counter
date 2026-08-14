#!/usr/bin/env bash
# =============================================================================
# start.sh - Start, stop and inspect the bottle counter services
#
# Usage:
#   sudo ./start.sh              # start (or restart) the services
#   sudo ./start.sh start        # same
#   sudo ./start.sh stop         # stop the services
#   sudo ./start.sh restart      # restart the services
#   sudo ./start.sh status       # show a detailed state
#   sudo ./start.sh logs         # follow the logs (Ctrl+C to quit)
# =============================================================================
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SENTINEL="${BASE_DIR}/.installed"

COUNTER_SVC="bottle-counter.service"
WATCHDOG_SVC="bottle-counter-watchdog.service"

# --- Colours ----------------------------------------------------------------
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
info()    { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*"; }
section() { echo -e "\n${BLUE}--- $* ---${NC}"; }

# --- Preconditions ----------------------------------------------------------
if [[ "$EUID" -ne 0 ]]; then
    error "Run with sudo: sudo ./start.sh $*"
    exit 1
fi

if [[ ! -f "$SENTINEL" ]]; then
    error "Installation not found. Run first: sudo ./setup.sh"
    exit 1
fi

if [[ ! -f "/etc/systemd/system/${COUNTER_SVC}" ]]; then
    error "Service ${COUNTER_SVC} is not installed. Run: sudo ./manage_services.sh"
    exit 1
fi

# --- Action -----------------------------------------------------------------
ACTION="${1:-start}"

case "$ACTION" in

    start|restart)
        [[ "$ACTION" == "start" ]] && LABEL="Starting" || LABEL="Restarting"
        section "${LABEL} the services"
        systemctl "$ACTION" "$COUNTER_SVC"
        systemctl "$ACTION" "$WATCHDOG_SVC"
        info "${LABEL} done"
        echo ""
        systemctl status "$COUNTER_SVC" --no-pager -l 2>/dev/null || true
        ;;

    stop)
        section "Stopping the services"
        systemctl stop "$WATCHDOG_SVC" 2>/dev/null || true
        systemctl stop "$COUNTER_SVC"  2>/dev/null || true
        info "Services stopped"
        ;;

    status)
        section "Service state"
        for svc in "$COUNTER_SVC" "$WATCHDOG_SVC"; do
            echo ""
            echo -e "  ${BLUE}${svc}${NC}"
            systemctl status "$svc" --no-pager -l 2>/dev/null || true
        done
        ;;

    logs)
        section "Live logs (Ctrl+C to quit)"
        journalctl -f -u "$COUNTER_SVC" -u "$WATCHDOG_SVC" --no-pager
        ;;

    *)
        error "Unknown action: $ACTION"
        echo "Usage: sudo ./start.sh [start|stop|restart|status|logs]"
        exit 1
        ;;
esac
