"""Application-wide logging setup."""

import logging
from logging.handlers import RotatingFileHandler

from .config import app_config


def setup_logger():
    """Configure the root logger with a rotating file handler (1 MB x 5 files),
    plus a console handler when running in debug mode.
    """
    app_config.log_path.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s;%(levelname)s;%(name)s;%(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        str(app_config.log_path),
        maxBytes=1024 * 1024,   # 1 MB
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(file_handler)

    if app_config.debug:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)
