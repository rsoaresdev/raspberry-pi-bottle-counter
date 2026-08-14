"""Database access for the bottle counter.

Two connections are used: a read/write one against the application database
and a read-only one against the ERP. Table and database names come from the
configuration, so no site-specific schema is hardcoded here.
"""

import logging
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Optional

import pymssql

from .config import app_config, db_config, table_config

# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

_CONNECT_TIMEOUT = 10   # seconds
_RETRY_ATTEMPTS = 3
_RETRY_DELAY = 2        # seconds (multiplied by the attempt number)


def _connect(database: str, user: str, password: str):
    """Open a pymssql connection with explicit timeouts."""
    return pymssql.connect(
        server=db_config.host,
        port=db_config.port,
        user=user,
        password=password,
        database=database,
        timeout=_CONNECT_TIMEOUT,
        login_timeout=_CONNECT_TIMEOUT,
    )


@contextmanager
def _app_conn():
    """Context manager for the read/write application database."""
    conn = _connect(db_config.app_database, db_config.user, db_config.password)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _erp_conn():
    """Context manager for the read-only ERP database."""
    conn = _connect(db_config.erp_database, db_config.erp_user, db_config.erp_password)
    try:
        yield conn
    finally:
        conn.close()


def _retry(fn, label: str = "operation"):
    """Execute *fn*, retrying with a linear backoff on OperationalError."""
    last_exc: Optional[Exception] = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            return fn()
        except pymssql.OperationalError as exc:
            last_exc = exc
            if attempt < _RETRY_ATTEMPTS - 1:
                wait = _RETRY_DELAY * (attempt + 1)
                logging.warning(
                    "DB retry %d/%d on '%s': %s (waiting %ds)",
                    attempt + 1, _RETRY_ATTEMPTS, label, exc, wait,
                )
                time.sleep(wait)
        except Exception:
            raise
    raise last_exc  # type: ignore[misc]


# ---------------------------------------------------------------------------
# SQL statements
#
# Table and database names are interpolated as identifiers (they cannot be
# bound as parameters). They come from the deployment's environment file and
# are never derived from request data. All values remain bound parameters.
# ---------------------------------------------------------------------------

_SQL_ERP_ORDER = f"""
    SELECT
        o.id,
        o.product_code,
        o.product_description,
        ISNULL(p.rated_speed, %s) AS rated_speed
    FROM {table_config.erp_orders} o
    INNER JOIN {db_config.erp_catalog}.dbo.{table_config.erp_products} p
           ON o.product_code = p.code
    WHERE o.company_id = %s
      AND o.order_number = REPLACE(%s, '-', '/')
"""

_SQL_INSERT_RUN = f"""
    INSERT INTO {table_config.runs}
        (started_on, active, order_number, target_quantity, product_code)
    VALUES (%s, %s, %s, %s, %s)
"""

_SQL_INSERT_READING = f"""
    INSERT INTO {table_config.readings}
        (run_id, current_count, target, read_at)
    VALUES (%s, %s, %s, %s)
"""

_SQL_CLOSE_RUN = f"""
    UPDATE {table_config.runs}
    SET active          = 0,
        final_quantity  = %s,
        rejects         = %s,
        average_output  = %s,
        started_at      = %s,
        finished_at     = %s
    WHERE active = 1
      AND order_number = %s
"""

_SQL_LATEST_RUN = f"""
    SELECT TOP 1
        id, product_code, target_quantity, final_quantity,
        rejects, average_output, started_at, finished_at
    FROM {table_config.runs}
    WHERE order_number = %s
    ORDER BY id DESC
"""

_SQL_RUN_READINGS = f"""
    SELECT current_count, target, read_at
    FROM (
        SELECT TOP %d current_count, target, read_at
        FROM {table_config.readings}
        WHERE run_id = %d
        ORDER BY read_at DESC
    ) sub
    ORDER BY read_at ASC
"""

_SQL_ERP_ORDER_SUMMARY = f"""
    SELECT o.product_description, ISNULL(p.rated_speed, %s)
    FROM {table_config.erp_orders} o
    INNER JOIN {db_config.erp_catalog}.dbo.{table_config.erp_products} p
           ON o.product_code = p.code
    WHERE o.company_id = %s
      AND o.order_number = REPLACE(%s, '-', '/')
"""

_SQL_DEACTIVATE_RUNS = f"UPDATE {table_config.runs} SET active = 0 WHERE active = 1"


# ---------------------------------------------------------------------------
# DatabaseManager
# ---------------------------------------------------------------------------

class DatabaseManager:
    """All database interactions for the bottle counter."""

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def find_production_order(self, order: str) -> Optional[Dict[str, Any]]:
        """Fetch production-order details from the ERP database."""
        def _query():
            with _erp_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _SQL_ERP_ORDER,
                        (app_config.default_rated_speed, db_config.erp_company_id, order),
                    )
                    row = cur.fetchone()
                    if row:
                        return {
                            "id": row[0],
                            "product_code": row[1],
                            "product_description": row[2],
                            "rated_speed": row[3],
                        }
                    return None

        try:
            return _retry(_query, f"find_production_order({order})")
        except Exception as exc:
            logging.error("Failed to look up order '%s': %s", order, exc)
            raise

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def create_run(self, order: str, quantity: int, product_code: str):
        """Insert a new active production run."""
        def _query():
            with _app_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _SQL_INSERT_RUN,
                        (
                            datetime.now().replace(microsecond=0),
                            1,
                            order,
                            quantity,
                            product_code,
                        ),
                    )

        try:
            _retry(_query, f"create_run({order})")
        except Exception as exc:
            logging.error("Failed to create run for order '%s': %s", order, exc)
            raise

    # ------------------------------------------------------------------
    # Periodic count recording
    # ------------------------------------------------------------------

    def save_reading(self, run_id: int, count: int, target: int):
        """Persist a partial count snapshot.

        Failures are logged but NOT re-raised, so that counting keeps running
        when the database is momentarily unavailable.
        """
        def _query():
            with _app_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _SQL_INSERT_READING,
                        (run_id, count, target, datetime.now()),
                    )

        try:
            _retry(_query, "save_reading")
        except Exception as exc:
            # Intentionally swallowed: telemetry must not stop production.
            logging.error("Failed to save partial count: %s", exc)

    # ------------------------------------------------------------------
    # Final close-out
    # ------------------------------------------------------------------

    def close_run(self, state):
        """Update the active run record with the final production data."""
        average = state.average_history[-1] if state.average_history else 0

        def _query():
            with _app_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _SQL_CLOSE_RUN,
                        (
                            int(state.current_count),
                            int(state.rejects),
                            int(average),
                            state.started_at,
                            state.finished_at,
                            str(state.order),
                        ),
                    )

        try:
            _retry(_query, "close_run")
        except Exception as exc:
            logging.error("Failed to save final run data: %s", exc)
            raise

    # ------------------------------------------------------------------
    # Historical lookup
    # ------------------------------------------------------------------

    def find_run_history(self, order: str, num_points: int) -> Optional[Dict[str, Any]]:
        """Fetch historical production data for a completed or active order."""
        def _query():
            with _app_conn() as conn:
                with conn.cursor() as cur:
                    # Most recent run for this order
                    cur.execute(_SQL_LATEST_RUN, (order,))
                    row = cur.fetchone()
                    if not row:
                        return None

                    (run_id, product_code, target_quantity, final_quantity,
                     rejects, average_output, started_at, finished_at) = row

                    # Time-series snapshots: last num_points rows, chronological
                    cur.execute(_SQL_RUN_READINGS, (num_points, run_id))
                    rows = cur.fetchall()

            # Description and rated speed come from the ERP
            description = ""
            rated_speed = app_config.default_rated_speed
            try:
                with _erp_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            _SQL_ERP_ORDER_SUMMARY,
                            (app_config.default_rated_speed, db_config.erp_company_id, order),
                        )
                        erp_row = cur.fetchone()
                        if erp_row:
                            description = erp_row[0] or ""
                            rated_speed = erp_row[1] or app_config.default_rated_speed
            except Exception as exc:
                # ERP unavailable: degrade gracefully rather than fail the request.
                logging.warning("ERP lookup failed for order '%s': %s", order, exc)

            # Derive throughput, rolling average, rated speed and stops
            throughput_list, time_list, average_list = [], [], []
            rated_speed_list, stop_list = [], []
            for i in range(1, len(rows)):
                prev_count, _, prev_time = rows[i - 1]
                curr_count, _, curr_time = rows[i]
                delta_t = (curr_time - prev_time).total_seconds()
                throughput = int(((curr_count - prev_count) / delta_t) * 3600) if delta_t > 0 else 0
                throughput_list.append(throughput)
                time_list.append(curr_time.strftime("%H:%M:%S"))
                rated_speed_list.append(rated_speed)
                # A stop is a throughput that dropped to zero after production started
                stop_list.append("0" if throughput == 0 and i > 1 else "null")

            for i in range(len(throughput_list)):
                window = throughput_list[max(0, i - 9): i + 1]
                average_list.append(int(sum(window) / len(window)))

            return {
                "run_id": run_id,
                "product_code": product_code or "NA",
                "description": description,
                "rated_speed": rated_speed,
                "target_quantity": target_quantity or 0,
                "final_quantity": final_quantity or 0,
                "rejects": rejects or 0,
                "average_output": int(average_output or 0),
                "started_at": started_at,
                "finished_at": finished_at,
                "throughput_list": throughput_list,
                "time_list": time_list,
                "average_list": average_list,
                "rated_speed_list": rated_speed_list,
                "stop_list": stop_list,
                "target": rows[-1][1] if rows else (target_quantity or 0),
                "final_count": rows[-1][0] if rows else (final_quantity or 0),
            }

        try:
            return _retry(_query, f"find_run_history({order})")
        except Exception as exc:
            logging.error("Failed to load history for order '%s': %s", order, exc)
            raise

    # ------------------------------------------------------------------
    # Reset
    # ------------------------------------------------------------------

    def deactivate_active_runs(self):
        """Deactivate every currently active production run."""
        def _query():
            with _app_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(_SQL_DEACTIVATE_RUNS)

        try:
            _retry(_query, "deactivate_active_runs")
        except Exception as exc:
            logging.error("Failed to deactivate active runs: %s", exc)
            raise
