"""Entry point: wires the GPIO, the database and the HTTP API together."""

import logging
import signal
import ssl
import sys

from src.api import create_app
from src.config import app_config
from src.counter import BottleCounter
from src.database import DatabaseManager
from src.gpio_handler import GPIOHandler
from src.logger import setup_logger


class Application:
    def __init__(self):
        self.counter = None
        self.setup_directories()
        setup_logger()
        self.setup_signal_handlers()

    def setup_signal_handlers(self):
        signal.signal(signal.SIGTERM, self.handle_shutdown)
        signal.signal(signal.SIGINT, self.handle_shutdown)

    def setup_directories(self):
        (app_config.base_path / "logs").mkdir(parents=True, exist_ok=True)

    def handle_shutdown(self, signum, frame):
        logging.info("Shutdown signal received (%s)", signum)
        if self.counter:
            self.counter.stop()
        sys.exit(0)

    def _ssl_context(self):
        """Build the TLS context, or return None when no certificate is set up."""
        if not (app_config.cert_path.is_file() and app_config.key_path.is_file()):
            logging.warning(
                "TLS certificate not found at %s - starting without HTTPS",
                app_config.cert_path,
            )
            return None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(
            certfile=str(app_config.cert_path),
            keyfile=str(app_config.key_path),
        )
        return context

    def run(self):
        try:
            gpio_handler = GPIOHandler()
            db_manager = DatabaseManager()
            self.counter = BottleCounter(gpio_handler, db_manager)
            self.counter.start()

            app = create_app(self.counter)
            app.run(
                host=app_config.host,
                port=app_config.port,
                ssl_context=self._ssl_context(),
                use_reloader=False,
                debug=False,
            )
        except Exception as exc:
            logging.error("Fatal application error: %s", exc)
            raise


if __name__ == "__main__":
    Application().run()
