import json
import threading
import time
import logging
from datetime import datetime, timedelta

from db import get_connection

logger = logging.getLogger(__name__)

CHECK_INTERVAL = 30


_notifications_module = None


def _get_notifications():
    global _notifications_module
    if _notifications_module is None:
        try:
            import notifications

            _notifications_module = notifications
        except ImportError:
            _notifications_module = None
    return _notifications_module


def compute_metric_value(db, metric, experiment_id, window_seconds):

    now = datetime.utcnow()
    start_time = (now - timedelta(seconds=window_seconds)).isoformat()

    def count_events(event_type):
        row = db.execute(
            """SELECT COUNT(*) FROM events e
               JOIN decisions d ON e.decision_id = d.decision_id
               WHERE d.experiment_id = ? AND e.event_type = ? AND e.timestamp >= ?""",
            (experiment_id, event_type, start_time),
        ).fetchone()
        return row[0] if row else 0

    def agg_events(event_type, value_field, agg):
        rows = db.execute(
            """SELECT e.properties FROM events e
               JOIN decisions d ON e.decision_id = d.decision_id
               WHERE d.experiment_id = ? AND e.event_type = ? AND e.timestamp >= ?""",
            (experiment_id, event_type, start_time),
        ).fetchall()
        values = []
        for r in rows:
            try:
                props = json.loads(r["properties"])
                val = props.get(value_field)
                if val is not None:
                    values.append(float(val))
            except Exception:
                pass
        if not values:
            return 0.0
        if agg == "sum":
            return sum(values)
        elif agg == "avg":
            return sum(values) / len(values)
        elif agg == "p95":
            values.sort()
            idx = int(len(values) * 0.95)
            return values[min(idx, len(values) - 1)]
        return 0.0

    m = dict(metric)

    if m["aggregation"] == "ratio":
        num = count_events(m["numerator_event"])
        den = count_events(m["denominator_event"])
        return round(num / den, 6) if den > 0 else 0.0
    elif m["aggregation"] == "count":
        return count_events(m["event_type"])
    else:
        return round(agg_events(m["event_type"], m["value_field"], m["aggregation"]), 6)


def check_guardrails_once(app):
    try:
        db = get_connection()
        experiments = db.execute(
            "SELECT * FROM experiments WHERE status = 'running' AND rollback_to_control = 0"
        ).fetchall()

        for exp in experiments:
            guardrails = db.execute("SELECT * FROM guardrail_rules WHERE experiment_id = ?", (exp["id"],)).fetchall()

            for gr in guardrails:
                metric = db.execute("SELECT * FROM metrics_catalog WHERE key = ?", (gr["metric_key"],)).fetchone()
                if not metric:
                    continue

                actual_value = compute_metric_value(db, metric, exp["id"], gr["window_seconds"])

                if actual_value > gr["threshold"]:

                    action = gr["action"]
                    logger.warning(
                        "guardrail_triggered",
                        extra={
                            "experiment_id": exp["id"],
                            "metric_key": gr["metric_key"],
                            "threshold": gr["threshold"],
                            "actual_value": actual_value,
                            "action": action,
                        },
                    )

                    db.execute(
                        """INSERT INTO guardrail_triggers
                           (experiment_id, guardrail_id, metric_key, threshold, actual_value, window_seconds, action)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (
                            exp["id"],
                            gr["id"],
                            gr["metric_key"],
                            gr["threshold"],
                            actual_value,
                            gr["window_seconds"],
                            action,
                        ),
                    )

                    if action == "pause":
                        db.execute(
                            "UPDATE experiments SET status = 'paused', updated_at = NOW() WHERE id = ?",
                            (exp["id"],),
                        )
                        logger.info("experiment_paused_by_guardrail", extra={"experiment_id": exp["id"]})
                    elif action == "rollback_to_control":
                        db.execute(
                            "UPDATE experiments SET rollback_to_control = 1, updated_at = NOW() WHERE id = ?",
                            (exp["id"],),
                        )
                        logger.info("experiment_rolled_back_by_guardrail", extra={"experiment_id": exp["id"]})

                    db.commit()

                    notif = _get_notifications()
                    if notif:
                        try:
                            notif.send_notification(
                                db,
                                "guardrail_triggered",
                                {
                                    "experiment_id": exp["id"],
                                    "experiment_name": exp["name"],
                                    "metric_key": gr["metric_key"],
                                    "threshold": gr["threshold"],
                                    "actual_value": round(actual_value, 4),
                                    "action": action,
                                    "details": (
                                        f"Guardrail triggered for '{exp['name']}': "
                                        f"{gr['metric_key']}={round(actual_value, 4)} > {gr['threshold']} → {action}"
                                    ),
                                },
                                severity="critical",
                            )
                        except Exception:
                            pass

                    break

        db.close()
    except Exception as e:
        logger.error("guardrail_check_error", extra={"error": str(e)})


def _guardrail_loop(app):
    while True:
        time.sleep(CHECK_INTERVAL)
        check_guardrails_once(app)


def start_guardrail_checker(app):
    t = threading.Thread(target=_guardrail_loop, args=(app,), daemon=True)
    t.start()
    logger.info("guardrail_checker_started", extra={"interval_seconds": CHECK_INTERVAL})
