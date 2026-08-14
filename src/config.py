"""Configuration loaded from environment variables.

Every deployment-specific value (hosts, credentials, database, schema and
table names) comes from the environment so that no site-specific detail is
stored in the source tree. See .env.example for the full list.
"""

from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class DatabaseConfig:
    """SQL Server connection settings.

    The application uses two logical databases:

    * the *app* database, owned by this project, holding the production runs
      and their periodic count snapshots;
    * the *ERP* database, read-only, used to look up production orders and
      product data.
    """

    host: str = field(default_factory=lambda: _env("DB_HOST", "localhost"))
    port: int = field(default_factory=lambda: _env_int("DB_PORT", 1433))
    user: str = field(default_factory=lambda: _env("DB_USER"))
    password: str = field(default_factory=lambda: _env("DB_PASSWORD"))

    app_database: str = field(default_factory=lambda: _env("DB_APP_DATABASE", "counter_db"))

    erp_database: str = field(default_factory=lambda: _env("DB_ERP_DATABASE", "erp_db"))
    # Secondary catalog referenced by the ERP order query (cross-database join).
    erp_catalog: str = field(default_factory=lambda: _env("DB_ERP_CATALOG", "erp_catalog"))
    erp_user: str = field(default_factory=lambda: _env("DB_ERP_USER"))
    erp_password: str = field(default_factory=lambda: _env("DB_ERP_PASSWORD"))
    # Company identifier used by the ERP to scope production orders.
    erp_company_id: int = field(default_factory=lambda: _env_int("DB_ERP_COMPANY_ID", 1))

    def __post_init__(self):
        # Fall back to the main credentials when no dedicated ERP user is set.
        self.erp_user = self.erp_user or self.user
        self.erp_password = self.erp_password or self.password


@dataclass
class TableConfig:
    """Physical table names.

    These are interpolated into SQL statements as identifiers, so they must
    come from a trusted source (the deployment's own environment file), never
    from user input.
    """

    runs: str = field(default_factory=lambda: _env("DB_TABLE_RUNS", "counter_runs"))
    readings: str = field(default_factory=lambda: _env("DB_TABLE_READINGS", "counter_readings"))
    erp_orders: str = field(default_factory=lambda: _env("DB_TABLE_ERP_ORDERS", "production_order"))
    erp_products: str = field(default_factory=lambda: _env("DB_TABLE_ERP_PRODUCTS", "product"))


@dataclass
class AppConfig:
    debug: bool = field(default_factory=lambda: _env_bool("DEBUG", False))
    host: str = field(default_factory=lambda: _env("APP_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("APP_PORT", 443))
    base_path: Path = field(default_factory=lambda: Path(_env("BASE_PATH", os.getcwd())))

    # Comma-separated list of origins allowed to call the API.
    cors_origins: list = field(
        default_factory=lambda: [
            origin.strip()
            for origin in _env("CORS_ORIGINS", "https://localhost").split(",")
            if origin.strip()
        ]
    )

    # Default nominal speed (units/hour) used when the ERP has none on file.
    default_rated_speed: int = field(
        default_factory=lambda: _env_int("DEFAULT_RATED_SPEED", 6000)
    )

    log_path: Path = field(init=False)
    cert_path: Path = field(init=False)
    key_path: Path = field(init=False)

    def __post_init__(self):
        self.log_path = self.base_path / "logs" / "app.log"
        self.cert_path = Path(_env("TLS_CERT_PATH", str(self.base_path / "certs" / "server.crt")))
        self.key_path = Path(_env("TLS_KEY_PATH", str(self.base_path / "certs" / "server.key")))


@dataclass
class GPIOConfig:
    """BCM pin assignments and electrical polarity."""

    counter_pin: int = field(default_factory=lambda: _env_int("COUNTER_PIN", 22))
    door_pin: int = field(default_factory=lambda: _env_int("DOOR_PIN", 23))
    # Most relay boards switch on a LOW level.
    door_active_low: bool = field(default_factory=lambda: _env_bool("DOOR_ACTIVE_LOW", True))


@dataclass
class ScheduleConfig:
    """Automatic pauses, as HH:MM values (empty disables the feature)."""

    pause_times: list = field(
        default_factory=lambda: [
            value.strip()
            for value in _env("AUTO_PAUSE_TIMES", "").split(",")
            if value.strip()
        ]
    )


# Global instances
db_config = DatabaseConfig()
table_config = TableConfig()
app_config = AppConfig()
gpio_config = GPIOConfig()
schedule_config = ScheduleConfig()
