"""Thin wrapper around RPi.GPIO for the sensor input and the door relay."""

import logging
import time

import RPi.GPIO as GPIO

from .config import gpio_config


class GPIOHandler:
    def __init__(self):
        self.counter_pin = gpio_config.counter_pin
        self.door_pin = gpio_config.door_pin
        self.door_active_low = gpio_config.door_active_low
        self.door_state = 0
        self._setup_gpio()
        logging.info(
            "GPIO handler started (counter=%d, door=%d, active_low=%s)",
            self.counter_pin, self.door_pin, self.door_active_low,
        )

    @property
    def _door_off_level(self):
        """Electrical level that leaves the relay de-energised."""
        return GPIO.HIGH if self.door_active_low else GPIO.LOW

    @property
    def _door_on_level(self):
        return GPIO.LOW if self.door_active_low else GPIO.HIGH

    def _setup_gpio(self):
        """Configure the GPIO pins."""
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)

        GPIO.setup(self.door_pin, GPIO.OUT)
        GPIO.setup(self.counter_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

        # Start with the relay off, so the door stays closed on boot.
        GPIO.output(self.door_pin, self._door_off_level)

    def read_counter(self) -> bool:
        """Read the current level of the sensor pin."""
        return bool(GPIO.input(self.counter_pin))

    def set_door(self, open_door: bool):
        """Open or close the door / piston."""
        try:
            level = self._door_on_level if open_door else self._door_off_level
            GPIO.output(self.door_pin, level)
            self.door_state = 1 if open_door else 0
            logging.info(
                "set_door: open=%s pin=%d level=%s",
                open_door, self.door_pin, "HIGH" if level == GPIO.HIGH else "LOW",
            )
            time.sleep(0.1)  # let the relay settle before returning
        except Exception as exc:
            logging.error("Failed to drive the door pin: %s", exc)
            raise

    def get_diagnostics(self) -> dict:
        """Return the live GPIO state, for wiring checks."""
        try:
            pin_level = GPIO.input(self.counter_pin)
        except Exception:
            pin_level = None
        return {
            "backend": "RPi.GPIO",
            "counter_pin": self.counter_pin,
            "door_pin": self.door_pin,
            "door_active_low": self.door_active_low,
            "pin_level": pin_level,
            "door_state": self.door_state,
        }

    def cleanup(self):
        """Release the GPIO pins."""
        GPIO.cleanup()
