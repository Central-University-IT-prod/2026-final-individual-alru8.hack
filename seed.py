import json
import uuid
import logging
from datetime import datetime, timedelta

from db import get_connection

logger = logging.getLogger(__name__)


def seed_data():
    db = get_connection()

    existing = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if existing > 0:
        db.close()
        return

    logger.info("seeding_demo_data")

    users = [
        ("admin", "admin", "admin-key-001"),
        ("alice", "experimenter", "exp-key-001"),
        ("bob", "approver", "approver-key-001"),
        ("charlie", "approver", "approver-key-002"),
        ("viewer", "viewer", "viewer-key-001"),
    ]
    for username, role, api_key in users:
        db.execute("INSERT INTO users (username, role, api_key) VALUES (?,?,?)", (username, role, api_key))

    alice_id = db.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()[0]
    bob_id = db.execute("SELECT id FROM users WHERE username = 'bob'").fetchone()[0]
    charlie_id = db.execute("SELECT id FROM users WHERE username = 'charlie'").fetchone()[0]

    group_id = db.execute(
        "INSERT INTO approver_groups (experimenter_id, min_approvals) VALUES (?, ?) RETURNING id", (alice_id, 1)
    ).fetchone()[0]
    db.execute("INSERT INTO approver_group_members (group_id, approver_id) VALUES (?,?)", (group_id, bob_id))
    db.execute("INSERT INTO approver_group_members (group_id, approver_id) VALUES (?,?)", (group_id, charlie_id))

    flags = [
        ("button_color", "string", "green", "Color of the checkout button"),
        ("show_recommendations", "boolean", "false", "Show recommendation block"),
        ("search_algorithm", "string", "v1", "Search algorithm version"),
    ]
    for key, ftype, default, desc in flags:
        db.execute(
            "INSERT INTO feature_flags (key, flag_type, default_value, description) VALUES (?,?,?,?)",
            (key, ftype, default, desc),
        )

    event_types = [
        ("exposure", "Exposure", "User saw a variant", "[]", 0),
        ("click", "Click", "User clicked an element", "[]", 1),
        ("purchase", "Purchase", "User completed purchase", "[]", 1),
        ("error", "Error", "Client error occurred", "[]", 0),
        ("page_load", "Page Load", "Page load timing", '["latency"]', 0),
    ]
    for key, name, desc, req_fields, req_exposure in event_types:
        db.execute(
            "INSERT INTO event_types (key, name, description, required_fields, requires_exposure) VALUES (?,?,?,?,?)",
            (key, name, desc, req_fields, req_exposure),
        )

    metrics = [
        ("exposure_count", "Exposure Count", "Total exposures", "exposure", "count", None, None, None),
        ("click_count", "Click Count", "Total clicks", "click", "count", None, None, None),
        ("conversion_rate", "Conversion Rate", "Purchases / Exposures", None, "ratio", "purchase", "exposure", None),
        ("error_rate", "Error Rate", "Errors / Exposures", None, "ratio", "error", "exposure", None),
        ("avg_latency", "Average Latency", "Average page load time", "page_load", "avg", None, None, "latency"),
        ("p95_latency", "P95 Latency", "95th percentile page load time", "page_load", "p95", None, None, "latency"),
    ]
    for key, name, desc, etype, agg, num_ev, den_ev, val_field in metrics:
        db.execute(
            """INSERT INTO metrics_catalog (key, name, description, event_type, aggregation,
               numerator_event, denominator_event, value_field) VALUES (?,?,?,?,?,?,?,?)""",
            (key, name, desc, etype, agg, num_ev, den_ev, val_field),
        )

    exp_id = db.execute(
        """INSERT INTO experiments (flag_key, name, audience_pct, targeting_rule, created_by, primary_metric_key)
           VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
        ("button_color", "Button Color A/B Test", 20.0, None, alice_id, "conversion_rate"),
    ).fetchone()[0]

    db.execute(
        "INSERT INTO variants (experiment_id, name, value, weight, is_control) VALUES (?,?,?,?,?)",
        (exp_id, "A", "blue", 10.0, 1),
    )
    db.execute(
        "INSERT INTO variants (experiment_id, name, value, weight, is_control) VALUES (?,?,?,?,?)",
        (exp_id, "B", "red", 10.0, 0),
    )

    for mk in ["conversion_rate", "error_rate", "avg_latency"]:
        is_primary = 1 if mk == "conversion_rate" else 0
        db.execute(
            "INSERT INTO experiment_metrics (experiment_id, metric_key, is_primary) VALUES (?,?,?)",
            (exp_id, mk, is_primary),
        )

    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    variants = db.execute("SELECT * FROM variants WHERE experiment_id = ?", (exp_id,)).fetchall()
    snapshot = {
        "experiment": dict(exp),
        "variants": [dict(v) for v in variants],
    }
    db.execute(
        "INSERT INTO experiment_versions (experiment_id, version, config_snapshot) VALUES (?,?,?)",
        (exp_id, 1, json.dumps(snapshot)),
    )

    db.execute(
        "INSERT INTO guardrail_rules (experiment_id, metric_key, threshold, window_seconds, action) VALUES (?,?,?,?,?)",
        (exp_id, "error_rate", 0.1, 600, "pause"),
    )
    db.execute(
        "INSERT INTO guardrail_rules (experiment_id, metric_key, threshold, window_seconds, action) VALUES (?,?,?,?,?)",
        (exp_id, "p95_latency", 2000.0, 600, "rollback_to_control"),
    )

    exp2_id = db.execute(
        """INSERT INTO experiments (flag_key, name, audience_pct, targeting_rule, created_by, primary_metric_key, status)
           VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id""",
        (
            "show_recommendations",
            "Recommendations Test",
            30.0,
            json.dumps({"and": [{"field": "country", "op": "in", "value": ["RU", "KZ"]}]}),
            alice_id,
            "click_count",
            "approved",
        ),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO variants (experiment_id, name, value, weight, is_control) VALUES (?,?,?,?,?)",
        (exp2_id, "control", "false", 15.0, 1),
    )
    db.execute(
        "INSERT INTO variants (experiment_id, name, value, weight, is_control) VALUES (?,?,?,?,?)",
        (exp2_id, "treatment", "true", 15.0, 0),
    )
    for mk in ["click_count", "error_rate"]:
        is_primary = 1 if mk == "click_count" else 0
        db.execute(
            "INSERT INTO experiment_metrics (experiment_id, metric_key, is_primary) VALUES (?,?,?)",
            (exp2_id, mk, is_primary),
        )

    db.execute(
        "INSERT INTO reviews (experiment_id, reviewer_id, action, comment) VALUES (?,?,?,?)",
        (exp2_id, bob_id, "approve", "Looks good, approved."),
    )

    exp2 = db.execute("SELECT * FROM experiments WHERE id = ?", (exp2_id,)).fetchone()
    variants2 = db.execute("SELECT * FROM variants WHERE experiment_id = ?", (exp2_id,)).fetchall()
    snapshot2 = {"experiment": dict(exp2), "variants": [dict(v) for v in variants2]}
    db.execute(
        "INSERT INTO experiment_versions (experiment_id, version, config_snapshot) VALUES (?,?,?)",
        (exp2_id, 1, json.dumps(snapshot2)),
    )

    now = datetime.utcnow()
    for i in range(50):
        subject = f"user-{i:04d}"
        decision_id = str(uuid.uuid4())

        variant_name = "A" if i % 2 == 0 else "B"
        variant_value = "blue" if variant_name == "A" else "red"

        ts = (now - timedelta(hours=i % 24)).isoformat()

        db.execute(
            "INSERT INTO decisions (decision_id, subject_id, flag_key, experiment_id, variant_name, value) VALUES (?,?,?,?,?,?)",
            (decision_id, subject, "button_color", exp_id, variant_name, variant_value),
        )

        db.execute(
            "INSERT INTO events (event_id, event_type, subject_id, decision_id, timestamp, properties) VALUES (?,?,?,?,?,?)",
            (f"ev-exp-{i:04d}", "exposure", subject, decision_id, ts, "{}"),
        )

        if i % 5 != 0:
            db.execute(
                "INSERT INTO events (event_id, event_type, subject_id, decision_id, timestamp, properties) VALUES (?,?,?,?,?,?)",
                (f"ev-click-{i:04d}", "click", subject, decision_id, ts, "{}"),
            )

        if i % 3 == 0:
            db.execute(
                "INSERT INTO events (event_id, event_type, subject_id, decision_id, timestamp, properties) VALUES (?,?,?,?,?,?)",
                (f"ev-purchase-{i:04d}", "purchase", subject, decision_id, ts, "{}"),
            )

        latency = 100 + (i * 37) % 900
        db.execute(
            "INSERT INTO events (event_id, event_type, subject_id, decision_id, timestamp, properties) VALUES (?,?,?,?,?,?)",
            (f"ev-load-{i:04d}", "page_load", subject, decision_id, ts, json.dumps({"latency": latency})),
        )

        if i % 10 == 0:
            db.execute(
                "INSERT INTO events (event_id, event_type, subject_id, decision_id, timestamp, properties) VALUES (?,?,?,?,?,?)",
                (
                    f"ev-error-{i:04d}",
                    "error",
                    subject,
                    decision_id,
                    ts,
                    json.dumps({"error_code": "500", "message": "Internal error"}),
                ),
            )

    db.commit()
    db.close()
    logger.info("seed_data_complete")
