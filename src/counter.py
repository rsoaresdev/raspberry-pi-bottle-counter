"""Counting engine: reads the sensor, keeps live statistics and persists them."""

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, time as clock_time
from typing import Any, Dict, List, Optional

from .config import app_config, schedule_config
from .database import DatabaseManager
from .gpio_handler import GPIOHandler

# Counter states
STATE_STOPPED = 0
STATE_RUNNING = 1
STATE_PAUSED = 2


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

@dataclass
class CounterState:
    """Live state of a production run."""

    product_code: str = "NA"
    product_description: str = "NA"
    rated_speed: int = field(default_factory=lambda: app_config.default_rated_speed)
    current_count: int = 0
    target_count: int = 0
    rejects: int = 0
    state: int = STATE_STOPPED
    door_state: int = 0  # 0: closed, 1: open
    order: str = "NA"
    configured: bool = False
    run_id: int = 0

    # Statistics
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    throughput_history: List[float] = field(default_factory=list)   # units/hour samples
    average_history: List[float] = field(default_factory=list)      # rolling average
    current_throughput: float = 0
    time_history: List[str] = field(default_factory=list)
    rated_speed_history: List[int] = field(default_factory=list)
    stops: List[str] = field(default_factory=list)
    pending_stop: bool = False
    auto_paused: bool = False


class BottleCounter:
    """Owns the sensor loop, the statistics loop and the scheduled-pause loop."""

    # How often a partial count is written to the database, in seconds.
    _SAVE_INTERVAL = 10
    # Sampling window used to compute throughput, in seconds.
    _STATS_INTERVAL = 10
    # Pulses buffered before the shared counter is updated.
    _COUNT_BUFFER_SIZE = 10
    # Number of samples in the rolling average.
    _AVERAGE_WINDOW = 10

    def __init__(self, gpio_handler: GPIOHandler, db_manager: DatabaseManager):
        self.state = CounterState()
        self.gpio = gpio_handler
        self.db = db_manager
        self._running = False
        self._threads: List[threading.Thread] = []
        self._last_count = 0
        self._last_time = time.time()
        self._pause_times = self._parse_pause_times(schedule_config.pause_times)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_pause_times(values: List[str]) -> List[clock_time]:
        """Parse "HH:MM" strings into time objects, skipping invalid entries."""
        parsed = []
        for value in values:
            try:
                hour, minute = (int(part) for part in value.split(":", 1))
                parsed.append(clock_time(hour, minute))
            except (ValueError, TypeError):
                logging.warning("Ignoring invalid auto-pause time: %r", value)
        return parsed

    def start(self):
        """Start every worker thread."""
        if self._running:
            return
        self._running = True
        self._threads = [
            threading.Thread(target=self._count_loop, name="count", daemon=True),
            threading.Thread(target=self._stats_loop, name="stats", daemon=True),
        ]
        if self._pause_times:
            self._threads.append(
                threading.Thread(target=self._scheduled_pause_loop, name="pause", daemon=True)
            )
        for thread in self._threads:
            logging.info("Starting thread: %s", thread.name)
            thread.start()

    def stop(self):
        """Stop every worker thread and release the GPIO pins."""
        self._running = False
        for thread in self._threads:
            thread.join(timeout=5)
        self.gpio.cleanup()

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def start_counting(self):
        """Begin counting for the configured order."""
        if not self.state.configured:
            raise ValueError("Counter is not configured")
        self.state.state = STATE_RUNNING
        self.state.started_at = datetime.now()
        self.state.throughput_history = []
        self.state.average_history = []
        self.state.time_history = []
        self.state.stops = []
        self._last_count = self.state.current_count
        self._last_time = time.time()
        self.gpio.set_door(True)

    def stop_counting(self):
        """Finish the run and persist the final data."""
        try:
            if self.state.state != STATE_STOPPED:  # avoid stopping twice
                self.state.state = STATE_STOPPED
                self.state.configured = False
                self.state.finished_at = datetime.now()
                self.gpio.set_door(False)
                self.db.close_run(self.state)
        except Exception as exc:
            logging.error("Failed to stop counting: %s", exc)

    def pause_counting(self):
        if self.state.state == STATE_RUNNING:
            self.state.state = STATE_PAUSED
            self.state.pending_stop = True
            self.gpio.set_door(False)

    def resume_counting(self):
        if self.state.state == STATE_PAUSED:
            self.state.state = STATE_RUNNING
            self.state.auto_paused = False
            self.gpio.set_door(True)

    def configure_order(self, data: Dict[str, Any]):
        """Configure a new production order."""
        self.state.product_code = data["product_code"]
        self.state.product_description = data["product_description"]
        self.state.rated_speed = int(data["rated_speed"])
        self.state.target_count = int(data["target_count"])
        self.state.order = data["order"]
        self.state.run_id = int(data["run_id"])
        self.state.configured = True
        self.state.current_count = 0
        self.state.rejects = 0

    def add_rejects(self, quantity: int):
        """Register rejected units, which raise the number of units to count."""
        self.state.rejects += quantity

    def reset(self):
        """Reset the counter to its initial state."""
        try:
            self.db.deactivate_active_runs()
            self.state = CounterState()
            self.gpio.set_door(False)
        except Exception as exc:
            logging.error("Failed to reset counter: %s", exc)
            raise

    def set_door(self, open_door: bool):
        """Open or close the door / piston."""
        self.gpio.set_door(open_door)
        self.state.door_state = 1 if open_door else 0

    def get_status(self) -> Dict[str, Any]:
        """Return a compact snapshot of the current state."""
        s = self.state
        return {
            "product_code": s.product_code,
            "description": s.product_description,
            "rated_speed": s.rated_speed,
            "count": s.current_count,
            "target": s.target_count,
            "rejects": s.rejects,
            "state": s.state,
            "door": s.door_state,
            "order": s.order,
            "configured": s.configured,
            "statistics": {
                "throughput": s.throughput_history[-1] if s.throughput_history else 0,
                "average": s.average_history[-1] if s.average_history else 0,
                "current": s.current_throughput,
            },
        }

    # ------------------------------------------------------------------
    # Worker loops
    # ------------------------------------------------------------------

    def _count_loop(self):
        """Count rising edges on the sensor pin."""
        previous_level = False
        buffered = 0
        last_flush = time.time()

        while self._running:
            if self.state.state == STATE_RUNNING:
                level = self.gpio.read_counter()
                if level and not previous_level:
                    buffered += 1

                # Flush every _COUNT_BUFFER_SIZE pulses or once per second
                now = time.time()
                if buffered and (buffered >= self._COUNT_BUFFER_SIZE or now - last_flush >= 1):
                    self.state.current_count += buffered
                    buffered = 0
                    last_flush = now
                    if self.state.current_count >= self.state.target_count + self.state.rejects:
                        self.stop_counting()

                previous_level = level
            else:
                previous_level = False
            time.sleep(0.0001)  # keep CPU usage down without missing pulses

    def _stats_loop(self):
        """Compute throughput statistics and persist partial counts."""
        last_save = time.time()

        while self._running:
            if self.state.state == STATE_RUNNING:
                now = time.time()

                if now - last_save >= self._SAVE_INTERVAL:
                    self.db.save_reading(
                        self.state.run_id,
                        self.state.current_count,
                        self.state.target_count,
                    )
                    last_save = now

                current_count = self.state.current_count
                delta_time = now - self._last_time
                delta_count = current_count - self._last_count

                if delta_time >= self._STATS_INTERVAL:
                    throughput = int((delta_count / delta_time) * 3600)

                    self.state.throughput_history.append(throughput)
                    self.state.current_throughput = throughput

                    window = self.state.throughput_history[-self._AVERAGE_WINDOW:]
                    self.state.average_history.append(int(sum(window) / len(window)))

                    self.state.time_history.append(datetime.now().strftime("%H:%M:%S"))
                    self.state.rated_speed_history.append(self.state.rated_speed)

                    # Mark a stop on the chart if one was requested since the last sample
                    if self.state.pending_stop:
                        self.state.stops.append("0")
                        self.state.pending_stop = False
                    else:
                        self.state.stops.append("null")

                    self._last_count = current_count
                    self._last_time = now

            time.sleep(1)

    def _scheduled_pause_loop(self):
        """Pause the counter automatically at the configured times of day."""
        while self._running:
            try:
                now = datetime.now().time()

                if self.state.state == STATE_RUNNING and not self.state.auto_paused:
                    for pause_at in self._pause_times:
                        if now.hour == pause_at.hour and now.minute == pause_at.minute:
                            logging.info("Automatic pause at %02d:%02d",
                                         pause_at.hour, pause_at.minute)
                            self.state.auto_paused = True
                            self.pause_counting()
                            break

                time.sleep(30)
            except Exception as exc:
                logging.error("Error in the scheduled-pause loop: %s", exc)
                time.sleep(60)
