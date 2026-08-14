"""Watchdog service: restarts the counter service when it dies or when the
Raspberry Pi runs out of CPU or memory.
"""

import logging
import os
import subprocess
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import app_config

SERVICE_NAME = os.getenv("SERVICE_NAME", "bottle-counter")
CHECK_INTERVAL = int(os.getenv("WATCHDOG_INTERVAL", "60"))       # seconds
CPU_THRESHOLD = float(os.getenv("WATCHDOG_CPU_THRESHOLD", "90"))  # percent
FREE_MEMORY_THRESHOLD = int(os.getenv("WATCHDOG_MIN_FREE_MB", "50"))  # MB


class ServiceWatchdog:
    def __init__(self):
        self.service_name = SERVICE_NAME
        self.log_path: Path = app_config.base_path / "logs"
        self.setup_logging()
        self.log = logging.getLogger("watchdog")

    def setup_logging(self):
        """Configure the watchdog logger with file rotation."""
        self.log_path.mkdir(parents=True, exist_ok=True)

        handler = RotatingFileHandler(
            self.log_path / "watchdog.log",
            maxBytes=1024 * 1024,   # 1 MB
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
        )

        watchdog_logger = logging.getLogger("watchdog")
        watchdog_logger.setLevel(logging.INFO)
        watchdog_logger.addHandler(handler)

    def check_service(self) -> bool:
        """Return True when the counter service is active."""
        try:
            result = subprocess.run(
                ["systemctl", "is-active", self.service_name],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return result.stdout.strip() == "active"
        except Exception as exc:
            self.log.error("Failed to check the service: %s", exc)
            return False

    def restart_service(self):
        """Restart the counter service."""
        try:
            subprocess.run(["systemctl", "restart", self.service_name], timeout=60)
            self.log.info("Service restarted")
        except Exception as exc:
            self.log.error("Failed to restart the service: %s", exc)

    def check_system_resources(self):
        """Restart the service when CPU or free memory cross their thresholds."""
        try:
            result_cpu = subprocess.run(
                ["top", "-bn1"], capture_output=True, text=True, timeout=5
            )
            cpu_line = next(
                (line for line in result_cpu.stdout.splitlines()
                 if "Cpu(s)" in line or "%Cpu" in line),
                None,
            )
            cpu_usage = 0.0
            if cpu_line:
                # "Cpu(s):  4.0 us,  1.2 sy ..." or "%Cpu(s):  4.0 us ..."
                try:
                    cpu_usage = float(cpu_line.split()[1].rstrip(","))
                except (IndexError, ValueError):
                    pass

            result_mem = subprocess.run(
                ["free", "-m"], capture_output=True, text=True, timeout=5
            )
            free_memory = 0
            for line in result_mem.stdout.splitlines():
                if line.startswith("Mem:"):
                    parts = line.split()
                    if len(parts) >= 4:
                        try:
                            free_memory = int(parts[3])
                        except ValueError:
                            pass
                    break

            if cpu_usage > CPU_THRESHOLD or free_memory < FREE_MEMORY_THRESHOLD:
                self.log.warning(
                    "Critical resources - CPU: %.1f%%, free memory: %dMB",
                    cpu_usage, free_memory,
                )
                self.restart_service()
        except Exception as exc:
            self.log.error("Failed to check system resources: %s", exc)

    def run(self):
        """Main watchdog loop."""
        self.log.info("Watchdog started for service '%s'", self.service_name)
        while True:
            if not self.check_service():
                self.log.warning("Service is not running")
                self.restart_service()
            self.check_system_resources()
            time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    ServiceWatchdog().run()
