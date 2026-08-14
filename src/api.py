"""HTTP API exposed to the line's operator panel.

Control endpoints accept both POST (preferred) and GET, so that the panel can
drive them from a plain link while newer clients use a proper verb.
"""

import logging
import math
from datetime import datetime, timedelta

from flask import Flask, jsonify
from flask_cors import CORS

from .config import app_config
from .counter import BottleCounter, STATE_RUNNING, STATE_STOPPED

_CONTROL_METHODS = ["GET", "POST"]


def create_app(counter: BottleCounter) -> Flask:
    app = Flask(__name__)
    CORS(app, origins=app_config.cors_origins)

    # ── Helpers ────────────────────────────────────────────────────────────

    def _mean(values: list) -> int:
        return int(sum(values) / len(values)) if values else 0

    def _fmt(moment) -> str:
        return moment.strftime("%Y-%m-%d %H:%M:%S") if moment else ""

    # ── Door / piston control ──────────────────────────────────────────────

    @app.route("/door/open", methods=_CONTROL_METHODS)
    def open_door():
        counter.set_door(True)
        return jsonify({"status": "OK"}), 200

    @app.route("/door/close", methods=_CONTROL_METHODS)
    def close_door():
        counter.set_door(False)
        return jsonify({"status": "OK"}), 200

    # ── Count control ──────────────────────────────────────────────────────

    @app.route("/counting/start", methods=_CONTROL_METHODS)
    def start_counting():
        try:
            counter.start_counting()
            return jsonify({"status": "OK"}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            logging.error("Failed to start counting: %s", exc)
            return jsonify({"error": "Failed to start counting"}), 500

    @app.route("/counting/stop", methods=_CONTROL_METHODS)
    def stop_counting():
        counter.stop_counting()
        return jsonify({"status": "OK"}), 200

    @app.route("/counting/pause", methods=_CONTROL_METHODS)
    def pause_counting():
        counter.pause_counting()
        return jsonify({"status": "OK"}), 200

    @app.route("/counting/resume", methods=_CONTROL_METHODS)
    def resume_counting():
        counter.resume_counting()
        return jsonify({"status": "OK"}), 200

    @app.route("/rejects/<int:quantity>", methods=_CONTROL_METHODS)
    def add_rejects(quantity):
        try:
            if counter.state.state != STATE_RUNNING:
                return jsonify({"error": "Counter is not running"}), 400
            counter.add_rejects(quantity)
            return jsonify({"status": "OK"}), 200
        except Exception as exc:
            logging.error("Failed to register rejects: %s", exc)
            return jsonify({"error": "Failed to register rejects"}), 500

    # ── Setup ──────────────────────────────────────────────────────────────

    @app.route("/setup/<string:order>/<int:quantity>", methods=_CONTROL_METHODS)
    def setup_run(order, quantity):
        try:
            data = counter.db.find_production_order(order)
            if not data:
                return jsonify({"error": "Order not found or already finished"}), 404

            counter.configure_order(
                {
                    "product_code": data["product_code"],
                    "product_description": data["product_description"],
                    "rated_speed": data["rated_speed"],
                    "target_count": quantity,
                    "order": order,
                    "run_id": data["id"],
                }
            )
            counter.db.create_run(order, quantity, data["product_code"])
            return jsonify(
                {"message": f"Order {order} configured with {quantity} units"}
            ), 200
        except Exception as exc:
            logging.error("Failed to configure the run: %s", exc)
            return jsonify({"error": "Failed to configure the run"}), 500

    @app.route("/reset", methods=_CONTROL_METHODS)
    def reset_counter():
        if counter.state.state != STATE_STOPPED:
            return jsonify({"error": "Counter is not stopped"}), 400
        try:
            counter.reset()
            return jsonify({"status": "OK"}), 200
        except Exception as exc:
            logging.error("Failed to reset the counter: %s", exc)
            return jsonify({"error": "Failed to reset the counter"}), 500

    # ── Status endpoints ───────────────────────────────────────────────────

    @app.route("/status", methods=["GET"])
    def status():
        s = counter.state
        return jsonify({
            "data": {
                "order": s.order,
                "productCode": s.product_code,
                "productDescription": s.product_description,
                "ratedSpeed": s.rated_speed,
                "startedAt": _fmt(s.started_at),
                "finishedAt": _fmt(s.finished_at),
                "currentCount": s.current_count,
                "targetCount": s.target_count,
                "averageOutput": _mean(s.throughput_history),
                "throughput": s.current_throughput,
                "rejects": s.rejects,
                "doorState": counter.gpio.door_state,
                "counterState": s.state,
                "configured": s.configured,
                "runId": s.run_id,
            }
        }), 200

    @app.route("/api/info", defaults={"num_points": 180, "order": None}, methods=["GET"])
    @app.route("/api/info/<int:num_points>/<string:order>", methods=["GET"])
    def api_info(num_points, order):
        s = counter.state

        # ── Historical order: read it back from the database ──────────────
        if order and order != s.order:
            try:
                history = counter.db.find_run_history(order, num_points)
            except Exception as exc:
                logging.error("Failed to load history: %s", exc)
                return jsonify({"error": "Failed to access the history"}), 500

            if not history:
                return jsonify({"error": f"Order '{order}' not found"}), 404

            return jsonify({
                "timestamp": _fmt(datetime.now()),
                "order": order,
                "productCode": history["product_code"],
                "productDescription": history["description"],
                "ratedSpeed": history["rated_speed"],
                "startedAt": _fmt(history["started_at"]),
                "finishedAt": _fmt(history["finished_at"]),
                "currentCount": history["final_count"],
                "targetCount": history["target_quantity"],
                "averageOutput": history["average_output"],
                "estimatedFinish": None,
                "throughputSeries": history["throughput_list"],
                "stopSeries": history["stop_list"],
                "rejects": history["rejects"],
                "doorState": 0,
                "counterState": STATE_STOPPED,
                "configured": False,
                "averageSeries": history["average_list"],
                "ratedSpeedSeries": history["rated_speed_list"],
                "timeSeries": history["time_list"],
                "runId": history["run_id"],
            }), 200

        # ── Active order: return the live in-memory state ──────────────────
        average = _mean(s.throughput_history)
        estimated_finish = None

        if average > 0 and s.state == STATE_RUNNING:
            minutes = math.ceil((s.target_count - s.current_count) * 60 / average)
            estimated_finish = _fmt(datetime.now() + timedelta(minutes=minutes))

        return jsonify({
            "timestamp": _fmt(datetime.now()),
            "order": s.order,
            "productCode": s.product_code,
            "productDescription": s.product_description,
            "ratedSpeed": s.rated_speed,
            "startedAt": _fmt(s.started_at),
            "finishedAt": _fmt(s.finished_at),
            "currentCount": s.current_count,
            "targetCount": s.target_count,
            "averageOutput": average,
            "estimatedFinish": estimated_finish,
            "throughputSeries": s.throughput_history,
            "stopSeries": s.stops,
            "rejects": s.rejects,
            "doorState": counter.gpio.door_state,
            "counterState": s.state,
            "configured": s.configured,
            "averageSeries": s.average_history,
            "ratedSpeedSeries": s.rated_speed_history,
            "timeSeries": s.time_history,
            "runId": s.run_id,
        }), 200

    # ── Diagnostics (development / maintenance) ───────────────────────────

    @app.route("/debug/gpio", methods=["GET"])
    def debug_gpio():
        """Live GPIO diagnostics, to check the sensor wiring.

        pin_level: 1 = HIGH (beam clear, no bottle)
                   0 = LOW  (beam broken, bottle present)
                   null = could not be read
        """
        diagnostics = counter.gpio.get_diagnostics()
        diagnostics["current_count"] = counter.state.current_count
        diagnostics["counter_state"] = counter.state.state
        return jsonify(diagnostics), 200

    # ── Error handlers ─────────────────────────────────────────────────────

    @app.errorhandler(404)
    def not_found(error):
        return jsonify({"error": "Route not found"}), 404

    @app.errorhandler(500)
    def server_error(error):
        logging.error("Unhandled server error: %s", error)
        return jsonify({"error": "Internal server error"}), 500

    return app
