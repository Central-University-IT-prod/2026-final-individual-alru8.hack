import json
import uuid
import logging
import threading
import time as _time
from datetime import datetime
from functools import wraps
from collections import defaultdict

from flask import Flask, request, jsonify, g

from db import get_connection, init_db
from decide import make_decisions
from guardrails import start_guardrail_checker
from notifications import send_notification


class JsonFormatter(logging.Formatter):
    def format(self, record):
        log_obj = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "extra"):
            log_obj.update(record.extra)
        return json.dumps(log_obj)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[handler])
logger = logging.getLogger("lotty")


app = Flask(__name__)


_metrics_lock = threading.Lock()
_counters = defaultdict(int)


def inc_counter(name, labels=None):
    key = name if not labels else f"{name}{{{','.join(f'{k}={v}' for k,v in sorted(labels.items()))}}}"
    with _metrics_lock:
        _counters[key] += 1


def get_db():
    if "db" not in g:
        g.db = get_connection()
    return g.db


@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def require_auth(roles=None):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            api_key = request.headers.get("X-API-Key")
            if not api_key:
                return jsonify({"error": "Missing X-API-Key header"}), 401

            db = get_db()
            user = db.execute("SELECT * FROM users WHERE api_key = ?", (api_key,)).fetchone()
            if not user:
                return jsonify({"error": "Invalid API key"}), 401
            if roles and user["role"] not in roles:
                return jsonify({"error": "Forbidden: insufficient role"}), 403
            g.current_user = dict(user)
            return f(*args, **kwargs)

        return decorated

    return decorator


@app.before_request
def before_req():
    g.req_start = _time.time()


@app.after_request
def after_req(response):
    inc_counter(
        "http_requests_total", {"method": request.method, "endpoint": request.path, "status": str(response.status_code)}
    )
    if response.status_code >= 400:
        inc_counter(
            "http_errors_total",
            {"method": request.method, "endpoint": request.path, "status": str(response.status_code)},
        )
    return response


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/ready")
def ready():
    try:
        db = get_db()
        db.execute("SELECT 1")
        return jsonify({"status": "ready"})
    except Exception:
        return jsonify({"status": "not_ready"}), 503


@app.route("/metrics")
def metrics_export():
    lines = []
    with _metrics_lock:
        for key, val in sorted(_counters.items()):
            lines.append(f"{key} {val}")

    try:
        db = get_db()
        decisions_total = db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        events_total = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        lines.append(f"decisions_total {decisions_total}")
        lines.append(f"events_total {events_total}")
    except Exception:
        pass
    return "\n".join(lines) + "\n", 200, {"Content-Type": "text/plain"}


@app.route("/api/users", methods=["POST"])
@require_auth(roles=["admin"])
def create_user():
    data = request.get_json(force=True)
    username = data.get("username")
    role = data.get("role")
    if not username or role not in ("admin", "experimenter", "approver", "viewer"):
        return jsonify({"error": "username and valid role required"}), 400
    api_key = data.get("api_key", f"key-{uuid.uuid4().hex[:12]}")
    db = get_db()
    try:
        db.execute("INSERT INTO users (username, role, api_key) VALUES (?, ?, ?)", (username, role, api_key))
        db.commit()
    except Exception as e:
        return jsonify({"error": f"User already exists: {e}"}), 409
    user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    return jsonify(dict(user)), 201


@app.route("/api/users", methods=["GET"])
@require_auth()
def list_users():
    db = get_db()
    rows = db.execute("SELECT id, username, role, created_at FROM users").fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/users/<int:user_id>", methods=["PUT"])
@require_auth(roles=["admin"])
def update_user(user_id):
    data = request.get_json(force=True)
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        return jsonify({"error": "User not found"}), 404
    role = data.get("role", user["role"])
    if role not in ("admin", "experimenter", "approver", "viewer"):
        return jsonify({"error": "Invalid role"}), 400
    db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
    db.commit()
    updated = db.execute("SELECT id, username, role, created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    return jsonify(dict(updated))


@app.route("/api/users/<int:user_id>/approver-group", methods=["PUT"])
@require_auth(roles=["admin"])
def set_approver_group(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ? AND role = 'experimenter'", (user_id,)).fetchone()
    if not user:
        return jsonify({"error": "Experimenter not found"}), 404
    data = request.get_json(force=True)
    approver_ids = data.get("approver_ids", [])
    min_approvals = data.get("min_approvals", 1)

    for aid in approver_ids:
        a = db.execute("SELECT * FROM users WHERE id = ? AND role IN ('approver','admin')", (aid,)).fetchone()
        if not a:
            return jsonify({"error": f"User {aid} is not an approver/admin"}), 400

    existing = db.execute("SELECT * FROM approver_groups WHERE experimenter_id = ?", (user_id,)).fetchone()
    if existing:
        db.execute("UPDATE approver_groups SET min_approvals = ? WHERE experimenter_id = ?", (min_approvals, user_id))
        db.execute("DELETE FROM approver_group_members WHERE group_id = ?", (existing["id"],))
        group_id = existing["id"]
    else:
        group_id = db.execute(
            "INSERT INTO approver_groups (experimenter_id, min_approvals) VALUES (?, ?) RETURNING id",
            (user_id, min_approvals),
        ).fetchone()[0]
    for aid in approver_ids:
        db.execute("INSERT INTO approver_group_members (group_id, approver_id) VALUES (?, ?)", (group_id, aid))
    db.commit()
    return jsonify({"experimenter_id": user_id, "approver_ids": approver_ids, "min_approvals": min_approvals})


@app.route("/api/users/<int:user_id>/approver-group", methods=["GET"])
@require_auth()
def get_approver_group(user_id):
    db = get_db()
    group = db.execute("SELECT * FROM approver_groups WHERE experimenter_id = ?", (user_id,)).fetchone()
    if not group:

        approvers = db.execute("SELECT id, username FROM users WHERE role = 'approver'").fetchall()
        return jsonify(
            {
                "experimenter_id": user_id,
                "approver_ids": [a["id"] for a in approvers],
                "min_approvals": 1,
                "fallback": True,
            }
        )
    members = db.execute("SELECT approver_id FROM approver_group_members WHERE group_id = ?", (group["id"],)).fetchall()
    return jsonify(
        {
            "experimenter_id": user_id,
            "approver_ids": [m["approver_id"] for m in members],
            "min_approvals": group["min_approvals"],
            "fallback": False,
        }
    )


@app.route("/api/flags", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def create_flag():
    data = request.get_json(force=True)
    key = data.get("key")
    flag_type = data.get("flag_type")
    default_value = data.get("default_value")
    if not key or flag_type not in ("string", "number", "boolean") or default_value is None:
        return jsonify({"error": "key, flag_type (string/number/boolean) and default_value required"}), 400
    db = get_db()
    try:
        db.execute(
            "INSERT INTO feature_flags (key, flag_type, default_value, description) VALUES (?,?,?,?)",
            (key, flag_type, str(default_value), data.get("description", "")),
        )
        db.commit()
    except Exception:
        return jsonify({"error": "Flag already exists"}), 409
    flag = db.execute("SELECT * FROM feature_flags WHERE key = ?", (key,)).fetchone()
    return jsonify(dict(flag)), 201


@app.route("/api/flags", methods=["GET"])
@require_auth()
def list_flags():
    db = get_db()
    flags = db.execute("SELECT * FROM feature_flags ORDER BY key").fetchall()
    return jsonify({"items": [dict(f) for f in flags], "total": len(flags)})


@app.route("/api/flags/<key>", methods=["GET"])
@require_auth()
def get_flag(key):
    db = get_db()
    flag = db.execute("SELECT * FROM feature_flags WHERE key = ?", (key,)).fetchone()
    if not flag:
        return jsonify({"error": "Flag not found"}), 404
    return jsonify(dict(flag))


@app.route("/api/flags/<key>", methods=["PUT"])
@require_auth(roles=["admin", "experimenter"])
def update_flag(key):
    data = request.get_json(force=True)
    db = get_db()
    flag = db.execute("SELECT * FROM feature_flags WHERE key = ?", (key,)).fetchone()
    if not flag:
        return jsonify({"error": "Flag not found"}), 404
    new_default = data.get("default_value", flag["default_value"])
    description = data.get("description", flag["description"])
    db.execute(
        "UPDATE feature_flags SET default_value = ?, description = ?, updated_at = NOW() WHERE key = ?",
        (str(new_default), description, key),
    )
    db.commit()
    updated = db.execute("SELECT * FROM feature_flags WHERE key = ?", (key,)).fetchone()
    return jsonify(dict(updated))


def _experiment_to_dict(db, exp):
    d = dict(exp)
    variants = db.execute("SELECT * FROM variants WHERE experiment_id = ?", (exp["id"],)).fetchall()
    d["variants"] = [dict(v) for v in variants]
    metrics = db.execute("SELECT * FROM experiment_metrics WHERE experiment_id = ?", (exp["id"],)).fetchall()
    d["metrics"] = [dict(m) for m in metrics]
    guardrails = db.execute("SELECT * FROM guardrail_rules WHERE experiment_id = ?", (exp["id"],)).fetchall()
    d["guardrails"] = [dict(gr) for gr in guardrails]

    domains = db.execute(
        "SELECT domain_key FROM experiment_conflict_domains WHERE experiment_id = ?", (exp["id"],)
    ).fetchall()
    d["conflict_domains"] = [dm["domain_key"] for dm in domains]
    if d.get("targeting_rule"):
        try:
            d["targeting_rule"] = json.loads(d["targeting_rule"])
        except Exception:
            pass
    return d


def _save_version_snapshot(db, experiment_id):
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (experiment_id,)).fetchone()
    variants = db.execute("SELECT * FROM variants WHERE experiment_id = ?", (experiment_id,)).fetchall()
    metrics = db.execute("SELECT * FROM experiment_metrics WHERE experiment_id = ?", (experiment_id,)).fetchall()
    snapshot = {"experiment": dict(exp), "variants": [dict(v) for v in variants], "metrics": [dict(m) for m in metrics]}
    db.execute(
        "INSERT INTO experiment_versions (experiment_id, version, config_snapshot) VALUES (?,?,?)",
        (experiment_id, exp["version"], json.dumps(snapshot)),
    )


@app.route("/api/experiments", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def create_experiment():
    data = request.get_json(force=True)
    flag_key = data.get("flag_key")
    name = data.get("name")
    audience_pct = data.get("audience_pct")
    variants_data = data.get("variants", [])

    if not flag_key or not name or audience_pct is None or not variants_data:
        return jsonify({"error": "flag_key, name, audience_pct, and variants required"}), 400

    db = get_db()
    flag = db.execute("SELECT * FROM feature_flags WHERE key = ?", (flag_key,)).fetchone()
    if not flag:
        return jsonify({"error": "Flag not found"}), 404

    total_weight = sum(v.get("weight", 0) for v in variants_data)
    if abs(total_weight - audience_pct) > 0.01:
        return (
            jsonify({"error": f"Sum of variant weights ({total_weight}) must equal audience_pct ({audience_pct})"}),
            400,
        )

    controls = [v for v in variants_data if v.get("is_control")]
    if len(controls) != 1:
        return jsonify({"error": "Exactly one variant must be marked as control"}), 400

    targeting_rule = data.get("targeting_rule")
    if targeting_rule and isinstance(targeting_rule, dict):
        targeting_rule = json.dumps(targeting_rule)

    exp_id = db.execute(
        """INSERT INTO experiments (flag_key, name, audience_pct, targeting_rule, created_by, primary_metric_key)
           VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
        (flag_key, name, audience_pct, targeting_rule, g.current_user["id"], data.get("primary_metric_key")),
    ).fetchone()[0]

    for v in variants_data:
        db.execute(
            "INSERT INTO variants (experiment_id, name, value, weight, is_control) VALUES (?,?,?,?,?)",
            (exp_id, v["name"], str(v["value"]), v["weight"], 1 if v.get("is_control") else 0),
        )

    for mk in data.get("metric_keys", []):
        is_primary = 1 if mk == data.get("primary_metric_key") else 0
        db.execute(
            "INSERT INTO experiment_metrics (experiment_id, metric_key, is_primary) VALUES (?,?,?)",
            (exp_id, mk, is_primary),
        )

    _save_version_snapshot(db, exp_id)
    db.commit()

    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    logger.info("experiment_created", extra={"experiment_id": exp_id, "flag_key": flag_key})
    return jsonify(_experiment_to_dict(db, exp)), 201


@app.route("/api/experiments", methods=["GET"])
@require_auth()
def list_experiments():
    db = get_db()
    status_filter = request.args.get("status")
    flag_filter = request.args.get("flag_key")
    query = "SELECT * FROM experiments WHERE 1=1"
    params = []
    if status_filter:
        query += " AND status = ?"
        params.append(status_filter)
    if flag_filter:
        query += " AND flag_key = ?"
        params.append(flag_filter)
    query += " ORDER BY id DESC"
    rows = db.execute(query, params).fetchall()
    return jsonify({"items": [_experiment_to_dict(db, r) for r in rows], "total": len(rows)})


@app.route("/api/experiments/<int:exp_id>", methods=["GET"])
@require_auth()
def get_experiment(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    result = _experiment_to_dict(db, exp)

    reviews = db.execute(
        "SELECT r.*, u.username as reviewer_name FROM reviews r JOIN users u ON r.reviewer_id = u.id WHERE r.experiment_id = ? ORDER BY r.created_at",
        (exp_id,),
    ).fetchall()
    result["reviews"] = [dict(r) for r in reviews]

    outcome = db.execute("SELECT * FROM experiment_outcomes WHERE experiment_id = ?", (exp_id,)).fetchone()
    if outcome:
        result["outcome"] = dict(outcome)

    versions = db.execute(
        "SELECT id, version, created_at FROM experiment_versions WHERE experiment_id = ? ORDER BY version", (exp_id,)
    ).fetchall()
    result["versions"] = [dict(v) for v in versions]
    return jsonify(result)


@app.route("/api/experiments/<int:exp_id>", methods=["PUT"])
@require_auth(roles=["admin", "experimenter"])
def update_experiment(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    if exp["status"] not in ("draft",):
        return jsonify({"error": f"Cannot edit experiment in status '{exp['status']}'. Only 'draft' allowed."}), 409

    data = request.get_json(force=True)
    name = data.get("name", exp["name"])
    audience_pct = data.get("audience_pct", exp["audience_pct"])
    targeting_rule = data.get("targeting_rule")
    if targeting_rule is not None and isinstance(targeting_rule, dict):
        targeting_rule = json.dumps(targeting_rule)
    elif targeting_rule is None:
        targeting_rule = exp["targeting_rule"]

    primary_metric_key = data.get("primary_metric_key", exp["primary_metric_key"])

    new_version = exp["version"] + 1

    variants_data = data.get("variants")
    if variants_data:
        total_weight = sum(v.get("weight", 0) for v in variants_data)
        if abs(total_weight - audience_pct) > 0.01:
            return jsonify({"error": f"Sum of weights ({total_weight}) must equal audience_pct ({audience_pct})"}), 400
        controls = [v for v in variants_data if v.get("is_control")]
        if len(controls) != 1:
            return jsonify({"error": "Exactly one variant must be control"}), 400
        db.execute("DELETE FROM variants WHERE experiment_id = ?", (exp_id,))
        for v in variants_data:
            db.execute(
                "INSERT INTO variants (experiment_id, name, value, weight, is_control) VALUES (?,?,?,?,?)",
                (exp_id, v["name"], str(v["value"]), v["weight"], 1 if v.get("is_control") else 0),
            )

    metric_keys = data.get("metric_keys")
    if metric_keys is not None:
        db.execute("DELETE FROM experiment_metrics WHERE experiment_id = ?", (exp_id,))
        for mk in metric_keys:
            is_primary = 1 if mk == primary_metric_key else 0
            db.execute(
                "INSERT INTO experiment_metrics (experiment_id, metric_key, is_primary) VALUES (?,?,?)",
                (exp_id, mk, is_primary),
            )

    db.execute(
        """UPDATE experiments SET name=?, audience_pct=?, targeting_rule=?,
           primary_metric_key=?, version=?, updated_at=NOW() WHERE id=?""",
        (name, audience_pct, targeting_rule, primary_metric_key, new_version, exp_id),
    )
    _save_version_snapshot(db, exp_id)
    db.commit()

    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(_experiment_to_dict(db, exp))


VALID_TRANSITIONS = {
    "draft": ["in_review"],
    "in_review": ["approved", "draft", "rejected"],
    "approved": ["running"],
    "running": ["paused", "completed"],
    "paused": ["running", "completed"],
    "completed": ["archived"],
    "rejected": ["draft"],
    "archived": [],
}


def _transition(db, exp_id, target_status, extra_check=None):
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    current = exp["status"]
    if target_status not in VALID_TRANSITIONS.get(current, []):
        return jsonify({"error": f"Cannot transition from '{current}' to '{target_status}'"}), 409
    if extra_check:
        err = extra_check(db, exp)
        if err:
            return err
    db.execute("UPDATE experiments SET status = ?, updated_at = NOW() WHERE id = ?", (target_status, exp_id))
    db.commit()
    logger.info("experiment_transition", extra={"experiment_id": exp_id, "from": current, "to": target_status})

    try:
        send_notification(
            db,
            f"experiment_{target_status}",
            {
                "experiment_id": exp_id,
                "experiment_name": exp["name"],
                "status": target_status,
                "previous_status": current,
                "details": f"Experiment '{exp['name']}' transitioned from {current} to {target_status}",
            },
            severity="info" if target_status not in ("paused",) else "warning",
        )
    except Exception:
        pass

    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(_experiment_to_dict(db, exp))


@app.route("/api/experiments/<int:exp_id>/submit-review", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def submit_review(exp_id):
    db = get_db()
    return _transition(db, exp_id, "in_review")


@app.route("/api/experiments/<int:exp_id>/approve", methods=["POST"])
@require_auth(roles=["admin", "approver"])
def approve_experiment(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    if exp["status"] != "in_review":
        return jsonify({"error": "Experiment must be in 'in_review' status"}), 409

    user = g.current_user

    group = db.execute("SELECT * FROM approver_groups WHERE experimenter_id = ?", (exp["created_by"],)).fetchone()
    if group:
        member = db.execute(
            "SELECT * FROM approver_group_members WHERE group_id = ? AND approver_id = ?", (group["id"], user["id"])
        ).fetchone()
        if not member and user["role"] != "admin":
            return jsonify({"error": "You are not in the approver group for this experimenter"}), 403
        min_approvals = group["min_approvals"]
    else:

        if user["role"] not in ("approver", "admin"):
            return jsonify({"error": "Only approvers can approve"}), 403
        min_approvals = 1

    already = db.execute(
        "SELECT * FROM reviews WHERE experiment_id = ? AND reviewer_id = ? AND action = 'approve'", (exp_id, user["id"])
    ).fetchone()
    if already:
        return jsonify({"error": "Already approved by this user"}), 409

    comment = request.get_json(force=True).get("comment", "") if request.is_json else ""
    db.execute(
        "INSERT INTO reviews (experiment_id, reviewer_id, action, comment) VALUES (?,?,?,?)",
        (exp_id, user["id"], "approve", comment),
    )

    approvals = db.execute(
        "SELECT COUNT(*) FROM reviews WHERE experiment_id = ? AND action = 'approve'", (exp_id,)
    ).fetchone()[0]

    if approvals >= min_approvals:
        db.execute("UPDATE experiments SET status = 'approved', updated_at = NOW() WHERE id = ?", (exp_id,))
        logger.info("experiment_approved", extra={"experiment_id": exp_id, "approvals": approvals})

    db.commit()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(_experiment_to_dict(db, exp))


@app.route("/api/experiments/<int:exp_id>/reject", methods=["POST"])
@require_auth(roles=["admin", "approver"])
def reject_experiment(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    if exp["status"] != "in_review":
        return jsonify({"error": "Experiment must be in 'in_review' status"}), 409
    comment = request.get_json(force=True).get("comment", "") if request.is_json else ""
    db.execute(
        "INSERT INTO reviews (experiment_id, reviewer_id, action, comment) VALUES (?,?,?,?)",
        (exp_id, g.current_user["id"], "reject", comment),
    )
    db.execute("UPDATE experiments SET status = 'rejected', updated_at = NOW() WHERE id = ?", (exp_id,))
    db.commit()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(_experiment_to_dict(db, exp))


@app.route("/api/experiments/<int:exp_id>/request-changes", methods=["POST"])
@require_auth(roles=["admin", "approver"])
def request_changes(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    if exp["status"] != "in_review":
        return jsonify({"error": "Experiment must be in 'in_review' status"}), 409
    comment = request.get_json(force=True).get("comment", "") if request.is_json else ""
    db.execute(
        "INSERT INTO reviews (experiment_id, reviewer_id, action, comment) VALUES (?,?,?,?)",
        (exp_id, g.current_user["id"], "request_changes", comment),
    )
    db.execute("UPDATE experiments SET status = 'draft', updated_at = NOW() WHERE id = ?", (exp_id,))

    db.execute("DELETE FROM reviews WHERE experiment_id = ? AND action = 'approve'", (exp_id,))
    db.commit()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(_experiment_to_dict(db, exp))


@app.route("/api/experiments/<int:exp_id>/start", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def start_experiment(exp_id):
    db = get_db()

    def check_can_start(db, exp):

        if exp["status"] != "approved":
            return jsonify({"error": "Experiment must be 'approved' to start"}), 409

        conflict = db.execute(
            "SELECT * FROM experiments WHERE flag_key = ? AND status IN ('running','paused') AND id != ?",
            (exp["flag_key"], exp["id"]),
        ).fetchone()
        if conflict:
            return (
                jsonify(
                    {
                        "error": f"Another experiment ({conflict['id']}) is already running/paused for flag '{exp['flag_key']}'"
                    }
                ),
                409,
            )
        return None

    return _transition(db, exp_id, "running", extra_check=check_can_start)


@app.route("/api/experiments/<int:exp_id>/pause", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def pause_experiment(exp_id):
    db = get_db()
    return _transition(db, exp_id, "paused")


@app.route("/api/experiments/<int:exp_id>/resume", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def resume_experiment(exp_id):
    db = get_db()
    return _transition(db, exp_id, "running")


@app.route("/api/experiments/<int:exp_id>/complete", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def complete_experiment(exp_id):
    db = get_db()
    data = request.get_json(force=True)
    outcome = data.get("outcome")
    comment = data.get("comment")
    if outcome not in ("rollout", "rollback", "no_effect"):
        return jsonify({"error": "outcome must be rollout/rollback/no_effect"}), 400
    if not comment:
        return jsonify({"error": "comment is required"}), 400

    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    if exp["status"] not in ("running", "paused"):
        return jsonify({"error": f"Cannot complete from status '{exp['status']}'"}), 409

    winner_variant = data.get("winner_variant")
    db.execute(
        "INSERT INTO experiment_outcomes (experiment_id, outcome, winner_variant, comment, decided_by) VALUES (?,?,?,?,?) ON CONFLICT (experiment_id) DO UPDATE SET outcome=EXCLUDED.outcome, winner_variant=EXCLUDED.winner_variant, comment=EXCLUDED.comment, decided_by=EXCLUDED.decided_by",
        (exp_id, outcome, winner_variant, comment, g.current_user["id"]),
    )
    db.execute("UPDATE experiments SET status = 'completed', updated_at = NOW() WHERE id = ?", (exp_id,))
    db.commit()
    logger.info("experiment_completed", extra={"experiment_id": exp_id, "outcome": outcome})
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(_experiment_to_dict(db, exp))


@app.route("/api/experiments/<int:exp_id>/archive", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def archive_experiment(exp_id):
    db = get_db()
    return _transition(db, exp_id, "archived")


@app.route("/api/experiments/<int:exp_id>/reopen", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def reopen_experiment(exp_id):
    db = get_db()
    return _transition(db, exp_id, "draft")


@app.route("/api/event-types", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def create_event_type():
    data = request.get_json(force=True)
    key = data.get("key")
    name = data.get("name")
    if not key or not name:
        return jsonify({"error": "key and name required"}), 400
    db = get_db()
    required_fields = json.dumps(data.get("required_fields", []))
    requires_exposure = 1 if data.get("requires_exposure") else 0
    try:
        db.execute(
            "INSERT INTO event_types (key, name, description, required_fields, requires_exposure) VALUES (?,?,?,?,?)",
            (key, name, data.get("description", ""), required_fields, requires_exposure),
        )
        db.commit()
    except Exception:
        return jsonify({"error": "Event type already exists"}), 409
    et = db.execute("SELECT * FROM event_types WHERE key = ?", (key,)).fetchone()
    result = dict(et)
    result["required_fields"] = json.loads(result["required_fields"])
    return jsonify(result), 201


@app.route("/api/event-types", methods=["GET"])
@require_auth()
def list_event_types():
    db = get_db()
    rows = db.execute("SELECT * FROM event_types ORDER BY key").fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["required_fields"] = json.loads(d["required_fields"])
        items.append(d)
    return jsonify({"items": items, "total": len(items)})


@app.route("/api/event-types/<key>", methods=["PUT"])
@require_auth(roles=["admin"])
def update_event_type(key):
    db = get_db()
    et = db.execute("SELECT * FROM event_types WHERE key = ?", (key,)).fetchone()
    if not et:
        return jsonify({"error": "Event type not found"}), 404
    data = request.get_json(force=True)
    name = data.get("name", et["name"])
    description = data.get("description", et["description"])
    status = data.get("status", et["status"])
    requires_exposure = data.get("requires_exposure", et["requires_exposure"])
    required_fields = data.get("required_fields")
    if required_fields is not None:
        required_fields = json.dumps(required_fields)
    else:
        required_fields = et["required_fields"]
    db.execute(
        "UPDATE event_types SET name=?, description=?, status=?, requires_exposure=?, required_fields=? WHERE key=?",
        (name, description, status, 1 if requires_exposure else 0, required_fields, key),
    )
    db.commit()
    updated = db.execute("SELECT * FROM event_types WHERE key = ?", (key,)).fetchone()
    result = dict(updated)
    result["required_fields"] = json.loads(result["required_fields"])
    return jsonify(result)


@app.route("/api/events", methods=["POST"])
@require_auth()
def ingest_events():
    data = request.get_json(force=True)
    events_data = data.get("events", [])
    if not isinstance(events_data, list) or not events_data:
        return jsonify({"error": "events array required"}), 400

    db = get_db()
    accepted = 0
    duplicated = 0
    rejected = 0
    errors = []

    def _parse_timestamp(ts):
        if not isinstance(ts, str):
            return None
        raw = ts[:-1] if ts.endswith("Z") else ts
        try:
            return datetime.fromisoformat(raw)
        except Exception:
            return None

    event_types_cache = {}
    for et in db.execute("SELECT * FROM event_types WHERE status = 'active'").fetchall():
        event_types_cache[et["key"]] = dict(et)

    for i, ev in enumerate(events_data):
        if not isinstance(ev, dict):
            rejected += 1
            errors.append({"index": i, "event_id": None, "error": "Event must be an object"})
            continue

        event_id = ev.get("event_id")
        event_type = ev.get("event_type")
        subject_id = ev.get("subject_id")
        timestamp = ev.get("timestamp")
        decision_id = ev.get("decision_id")
        properties = ev.get("properties", {})

        if not event_id or not event_type or not subject_id or not timestamp:
            rejected += 1
            errors.append(
                {
                    "index": i,
                    "event_id": event_id,
                    "error": "Missing required fields (event_id, event_type, subject_id, timestamp)",
                }
            )
            continue

        if not isinstance(event_id, str) or not isinstance(event_type, str) or not isinstance(subject_id, str):
            rejected += 1
            errors.append(
                {
                    "index": i,
                    "event_id": event_id,
                    "error": "Invalid field types: event_id/event_type/subject_id must be strings",
                }
            )
            continue

        if decision_id is not None and not isinstance(decision_id, str):
            rejected += 1
            errors.append(
                {"index": i, "event_id": event_id, "error": "Invalid field type: decision_id must be a string"}
            )
            continue

        if _parse_timestamp(timestamp) is None:
            rejected += 1
            errors.append(
                {"index": i, "event_id": event_id, "error": "Invalid timestamp format: must be ISO 8601 string"}
            )
            continue

        if not isinstance(properties, dict):
            rejected += 1
            errors.append(
                {"index": i, "event_id": event_id, "error": "Invalid field type: properties must be an object"}
            )
            continue

        if event_type not in event_types_cache:
            rejected += 1
            errors.append({"index": i, "event_id": event_id, "error": f"Unknown event type: {event_type}"})
            continue

        et = event_types_cache[event_type]
        req_fields = (
            json.loads(et.get("required_fields", "[]"))
            if isinstance(et.get("required_fields"), str)
            else et.get("required_fields", [])
        )
        missing = [f for f in req_fields if f not in properties]
        if missing:
            rejected += 1
            errors.append({"index": i, "event_id": event_id, "error": f"Missing required properties: {missing}"})
            continue

        existing = db.execute("SELECT id FROM events WHERE event_id = ?", (event_id,)).fetchone()
        if existing:
            duplicated += 1
            continue

        try:
            db.execute(
                "INSERT INTO events (event_id, event_type, subject_id, decision_id, timestamp, properties) VALUES (?,?,?,?,?,?)",
                (event_id, event_type, subject_id, decision_id, timestamp, json.dumps(properties)),
            )
            accepted += 1
            inc_counter("events_ingested", {"event_type": event_type})
        except Exception as e:
            rejected += 1
            errors.append({"index": i, "event_id": event_id, "error": str(e)})

    db.commit()
    logger.info("events_ingested", extra={"accepted": accepted, "duplicated": duplicated, "rejected": rejected})
    return jsonify({"accepted": accepted, "duplicated": duplicated, "rejected": rejected, "errors": errors})


@app.route("/api/metrics", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def create_metric():
    data = request.get_json(force=True)
    key = data.get("key")
    name = data.get("name")
    aggregation = data.get("aggregation")
    if not key or not name or aggregation not in ("count", "sum", "avg", "p95", "ratio"):
        return jsonify({"error": "key, name, and valid aggregation required"}), 400
    db = get_db()
    try:
        db.execute(
            """INSERT INTO metrics_catalog (key, name, description, event_type, aggregation,
               numerator_event, denominator_event, value_field) VALUES (?,?,?,?,?,?,?,?)""",
            (
                key,
                name,
                data.get("description", ""),
                data.get("event_type"),
                aggregation,
                data.get("numerator_event"),
                data.get("denominator_event"),
                data.get("value_field"),
            ),
        )
        db.commit()
    except Exception:
        return jsonify({"error": "Metric already exists"}), 409
    m = db.execute("SELECT * FROM metrics_catalog WHERE key = ?", (key,)).fetchone()
    return jsonify(dict(m)), 201


@app.route("/api/metrics", methods=["GET"])
@require_auth()
def list_metrics():
    db = get_db()
    rows = db.execute("SELECT * FROM metrics_catalog ORDER BY key").fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/metrics/<key>", methods=["GET"])
@require_auth()
def get_metric(key):
    db = get_db()
    m = db.execute("SELECT * FROM metrics_catalog WHERE key = ?", (key,)).fetchone()
    if not m:
        return jsonify({"error": "Metric not found"}), 404
    return jsonify(dict(m))


@app.route("/api/experiments/<int:exp_id>/guardrails", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def add_guardrail(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    data = request.get_json(force=True)
    metric_key = data.get("metric_key")
    threshold = data.get("threshold")
    action = data.get("action")
    if not metric_key or threshold is None or action not in ("pause", "rollback_to_control"):
        return jsonify({"error": "metric_key, threshold, and action (pause/rollback_to_control) required"}), 400
    window_seconds = data.get("window_seconds", 600)
    gr_id = db.execute(
        "INSERT INTO guardrail_rules (experiment_id, metric_key, threshold, window_seconds, action) VALUES (?,?,?,?,?) RETURNING id",
        (exp_id, metric_key, threshold, window_seconds, action),
    ).fetchone()[0]
    db.commit()
    gr = db.execute("SELECT * FROM guardrail_rules WHERE id = ?", (gr_id,)).fetchone()
    return jsonify(dict(gr)), 201


@app.route("/api/experiments/<int:exp_id>/guardrails", methods=["GET"])
@require_auth()
def list_guardrails(exp_id):
    db = get_db()
    rows = db.execute("SELECT * FROM guardrail_rules WHERE experiment_id = ?", (exp_id,)).fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/experiments/<int:exp_id>/guardrail-triggers", methods=["GET"])
@require_auth()
def list_guardrail_triggers(exp_id):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM guardrail_triggers WHERE experiment_id = ? ORDER BY triggered_at DESC", (exp_id,)
    ).fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


def _compute_metric_value(db, metric, experiment_id, variant_name=None, start_time=None, end_time=None):
    def _count_events(event_type, exp_id, var_name, t_start, t_end):
        query = """
            SELECT COUNT(*) FROM events e
            JOIN decisions d ON e.decision_id = d.decision_id
            WHERE d.experiment_id = ? AND e.event_type = ?
        """
        params = [exp_id, event_type]
        if var_name:
            query += " AND d.variant_name = ?"
            params.append(var_name)
        if t_start:
            query += " AND e.timestamp >= ?"
            params.append(t_start)
        if t_end:
            query += " AND e.timestamp < ?"
            params.append(t_end)

        et = db.execute("SELECT requires_exposure FROM event_types WHERE key = ?", (event_type,)).fetchone()
        if et and et["requires_exposure"]:
            query += " AND EXISTS (SELECT 1 FROM events e2 WHERE e2.decision_id = e.decision_id AND e2.event_type = 'exposure')"
        return db.execute(query, params).fetchone()[0]

    def _agg_events(event_type, value_field, agg, exp_id, var_name, t_start, t_end):
        query = """
            SELECT e.properties FROM events e
            JOIN decisions d ON e.decision_id = d.decision_id
            WHERE d.experiment_id = ? AND e.event_type = ?
        """
        params = [exp_id, event_type]
        if var_name:
            query += " AND d.variant_name = ?"
            params.append(var_name)
        if t_start:
            query += " AND e.timestamp >= ?"
            params.append(t_start)
        if t_end:
            query += " AND e.timestamp < ?"
            params.append(t_end)
        rows = db.execute(query, params).fetchall()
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

    m = dict(metric) if not isinstance(metric, dict) else metric

    if m["aggregation"] == "ratio":
        num = _count_events(m["numerator_event"], experiment_id, variant_name, start_time, end_time)
        den = _count_events(m["denominator_event"], experiment_id, variant_name, start_time, end_time)
        return round(num / den, 6) if den > 0 else 0.0
    elif m["aggregation"] == "count":
        return _count_events(m["event_type"], experiment_id, variant_name, start_time, end_time)
    else:
        return round(
            _agg_events(
                m["event_type"], m["value_field"], m["aggregation"], experiment_id, variant_name, start_time, end_time
            ),
            6,
        )


@app.route("/api/experiments/<int:exp_id>/report", methods=["GET"])
@require_auth()
def get_report(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404

    start_time = request.args.get("start")
    end_time = request.args.get("end")

    variants = db.execute("SELECT * FROM variants WHERE experiment_id = ?", (exp_id,)).fetchall()
    exp_metrics = db.execute("SELECT * FROM experiment_metrics WHERE experiment_id = ?", (exp_id,)).fetchall()

    metric_defs = []
    for em in exp_metrics:
        m = db.execute("SELECT * FROM metrics_catalog WHERE key = ?", (em["metric_key"],)).fetchone()
        if m:
            metric_defs.append(dict(m))

    report = {
        "experiment_id": exp_id,
        "experiment_name": exp["name"],
        "flag_key": exp["flag_key"],
        "status": exp["status"],
        "time_window": {"start": start_time, "end": end_time},
        "variants": [],
    }

    for v in variants:
        variant_report = {
            "variant_name": v["name"],
            "is_control": bool(v["is_control"]),
            "weight": v["weight"],
            "metrics": {},
        }
        for m in metric_defs:
            val = _compute_metric_value(db, m, exp_id, v["name"], start_time, end_time)
            variant_report["metrics"][m["key"]] = {
                "value": val,
                "metric_name": m["name"],
                "aggregation": m["aggregation"],
            }

        subjects = db.execute(
            "SELECT COUNT(DISTINCT subject_id) FROM decisions WHERE experiment_id = ? AND variant_name = ?",
            (exp_id, v["name"]),
        ).fetchone()[0]
        variant_report["subjects"] = subjects
        report["variants"].append(variant_report)

    report["overall_metrics"] = {}
    for m in metric_defs:
        val = _compute_metric_value(db, m, exp_id, None, start_time, end_time)
        report["overall_metrics"][m["key"]] = {"value": val, "metric_name": m["name"], "aggregation": m["aggregation"]}

    outcome = db.execute("SELECT * FROM experiment_outcomes WHERE experiment_id = ?", (exp_id,)).fetchone()
    if outcome:
        report["outcome"] = dict(outcome)

    inc_counter("reports_generated")
    return jsonify(report)


@app.route("/api/decide", methods=["POST"])
def decide():
    data = request.get_json(force=True)
    subject_id = data.get("subject_id")
    attributes = data.get("attributes", {})
    flag_keys = data.get("flags", [])

    if not subject_id or not flag_keys:
        return jsonify({"error": "subject_id and flags required"}), 400

    db = get_db()
    results = make_decisions(db, subject_id, attributes, flag_keys)
    inc_counter("decisions_made", {"count": str(len(results))})
    return jsonify({"decisions": results})


@app.route("/api/participation-policy", methods=["GET"])
@require_auth()
def get_participation_policy():
    db = get_db()
    policy = db.execute("SELECT * FROM participation_policy WHERE id = 1").fetchone()
    return jsonify(dict(policy))


@app.route("/api/participation-policy", methods=["PUT"])
@require_auth(roles=["admin"])
def update_participation_policy():
    data = request.get_json(force=True)
    db = get_db()
    max_conc = data.get("max_concurrent_experiments", 3)
    cooldown = data.get("cooldown_seconds", 86400)
    db.execute(
        "UPDATE participation_policy SET max_concurrent_experiments = ?, cooldown_seconds = ? WHERE id = 1",
        (max_conc, cooldown),
    )
    db.commit()
    policy = db.execute("SELECT * FROM participation_policy WHERE id = 1").fetchone()
    return jsonify(dict(policy))


@app.route("/api/experiments/<int:exp_id>/versions", methods=["GET"])
@require_auth()
def list_experiment_versions(exp_id):
    db = get_db()
    rows = db.execute(
        "SELECT id, experiment_id, version, created_at FROM experiment_versions WHERE experiment_id = ? ORDER BY version",
        (exp_id,),
    ).fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/experiments/<int:exp_id>/versions/<int:version>", methods=["GET"])
@require_auth()
def get_experiment_version(exp_id, version):
    db = get_db()
    row = db.execute(
        "SELECT * FROM experiment_versions WHERE experiment_id = ? AND version = ?", (exp_id, version)
    ).fetchone()
    if not row:
        return jsonify({"error": "Version not found"}), 404
    result = dict(row)
    result["config_snapshot"] = json.loads(result["config_snapshot"])
    return jsonify(result)


@app.route("/api/conflict-domains", methods=["POST"])
@require_auth(roles=["admin"])
def create_conflict_domain():
    data = request.get_json(force=True)
    key = data.get("key")
    name = data.get("name")
    if not key or not name:
        return jsonify({"error": "key and name required"}), 400
    db = get_db()
    try:
        db.execute(
            "INSERT INTO conflict_domains (key, name, description) VALUES (?,?,?)",
            (key, name, data.get("description", "")),
        )
        db.commit()
    except Exception:
        return jsonify({"error": "Conflict domain already exists"}), 409
    domain = db.execute("SELECT * FROM conflict_domains WHERE key = ?", (key,)).fetchone()
    return jsonify(dict(domain)), 201


@app.route("/api/conflict-domains", methods=["GET"])
@require_auth()
def list_conflict_domains():
    db = get_db()
    rows = db.execute("SELECT * FROM conflict_domains ORDER BY key").fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/conflict-domains/<key>", methods=["GET"])
@require_auth()
def get_conflict_domain(key):
    db = get_db()
    domain = db.execute("SELECT * FROM conflict_domains WHERE key = ?", (key,)).fetchone()
    if not domain:
        return jsonify({"error": "Conflict domain not found"}), 404

    experiments = db.execute(
        """SELECT e.id, e.name, e.status, e.priority FROM experiments e
           JOIN experiment_conflict_domains ecd ON e.id = ecd.experiment_id
           WHERE ecd.domain_key = ? ORDER BY e.priority DESC, e.id""",
        (key,),
    ).fetchall()
    result = dict(domain)
    result["experiments"] = [dict(e) for e in experiments]
    return jsonify(result)


@app.route("/api/experiments/<int:exp_id>/conflict-domains", methods=["PUT"])
@require_auth(roles=["admin", "experimenter"])
def set_experiment_conflict_domains(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    if exp["status"] in ("running", "paused"):
        return jsonify({"error": "Cannot modify conflict domains after experiment is started"}), 409
    data = request.get_json(force=True)
    domain_keys = data.get("domain_keys", [])
    priority = data.get("priority")

    for dk in domain_keys:
        existing = db.execute("SELECT id FROM conflict_domains WHERE key = ?", (dk,)).fetchone()
        if not existing:
            return jsonify({"error": f"Conflict domain '{dk}' not found"}), 404

    db.execute("DELETE FROM experiment_conflict_domains WHERE experiment_id = ?", (exp_id,))
    for dk in domain_keys:
        db.execute(
            "INSERT INTO experiment_conflict_domains (experiment_id, domain_key) VALUES (?,?)",
            (exp_id, dk),
        )

    if priority is not None:
        db.execute("UPDATE experiments SET priority = ? WHERE id = ?", (priority, exp_id))

    db.commit()

    domains = db.execute(
        "SELECT domain_key FROM experiment_conflict_domains WHERE experiment_id = ?", (exp_id,)
    ).fetchall()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    return jsonify(
        {
            "experiment_id": exp_id,
            "domain_keys": [d["domain_key"] for d in domains],
            "priority": exp["priority"],
        }
    )


@app.route("/api/experiments/<int:exp_id>/conflict-domains", methods=["GET"])
@require_auth()
def get_experiment_conflict_domains(exp_id):
    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404
    domains = db.execute(
        "SELECT domain_key FROM experiment_conflict_domains WHERE experiment_id = ?", (exp_id,)
    ).fetchall()
    return jsonify(
        {
            "experiment_id": exp_id,
            "domain_keys": [d["domain_key"] for d in domains],
            "priority": exp["priority"],
        }
    )


@app.route("/api/learnings", methods=["POST"])
@require_auth(roles=["admin", "experimenter"])
def create_learning():
    data = request.get_json(force=True)
    experiment_id = data.get("experiment_id")
    if not experiment_id:
        return jsonify({"error": "experiment_id required"}), 400

    db = get_db()
    exp = db.execute("SELECT * FROM experiments WHERE id = ?", (experiment_id,)).fetchone()
    if not exp:
        return jsonify({"error": "Experiment not found"}), 404

    existing = db.execute("SELECT id FROM learnings WHERE experiment_id = ?", (experiment_id,)).fetchone()
    if existing:
        return jsonify({"error": "Learning already exists for this experiment. Use PUT to update."}), 409

    hypothesis = data.get("hypothesis", "")
    result_summary = data.get("result_summary", "")
    primary_metric_key = data.get("primary_metric_key", exp["primary_metric_key"])
    guardrails_used = json.dumps(data.get("guardrails_used", []))
    outcome = data.get("outcome")
    context_tags = json.dumps(data.get("context_tags", []))
    segment_info = data.get("segment_info", "")
    report_link = data.get("report_link", "")
    ticket_link = data.get("ticket_link", "")
    notes = data.get("notes", "")

    db.execute(
        """INSERT INTO learnings
           (experiment_id, hypothesis, result_summary, primary_metric_key,
            guardrails_used, outcome, context_tags, segment_info,
            report_link, ticket_link, notes, created_by)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            experiment_id,
            hypothesis,
            result_summary,
            primary_metric_key,
            guardrails_used,
            outcome,
            context_tags,
            segment_info,
            report_link,
            ticket_link,
            notes,
            g.current_user["id"],
        ),
    )
    db.commit()

    learning = db.execute("SELECT * FROM learnings WHERE experiment_id = ?", (experiment_id,)).fetchone()
    result = _learning_to_dict(learning)

    _audit_learning(db, result["id"], g.current_user["id"], "create", None, json.dumps(result))

    logger.info("learning_created", extra={"experiment_id": experiment_id})
    return jsonify(result), 201


@app.route("/api/learnings/<int:learning_id>", methods=["PUT"])
@require_auth(roles=["admin", "experimenter"])
def update_learning(learning_id):
    db = get_db()
    learning = db.execute("SELECT * FROM learnings WHERE id = ?", (learning_id,)).fetchone()
    if not learning:
        return jsonify({"error": "Learning not found"}), 404

    data = request.get_json(force=True)
    old_dict = _learning_to_dict(learning)

    hypothesis = data.get("hypothesis", learning["hypothesis"])
    result_summary = data.get("result_summary", learning["result_summary"])
    primary_metric_key = data.get("primary_metric_key", learning["primary_metric_key"])
    guardrails_used = (
        json.dumps(data.get("guardrails_used")) if "guardrails_used" in data else learning["guardrails_used"]
    )
    outcome = data.get("outcome", learning["outcome"])
    context_tags = json.dumps(data.get("context_tags")) if "context_tags" in data else learning["context_tags"]
    segment_info = data.get("segment_info", learning["segment_info"])
    report_link = data.get("report_link", learning["report_link"])
    ticket_link = data.get("ticket_link", learning["ticket_link"])
    notes = data.get("notes", learning["notes"])

    db.execute(
        """UPDATE learnings SET hypothesis=?, result_summary=?, primary_metric_key=?,
           guardrails_used=?, outcome=?, context_tags=?, segment_info=?,
           report_link=?, ticket_link=?, notes=?, updated_by=?, updated_at=NOW()
           WHERE id=?""",
        (
            hypothesis,
            result_summary,
            primary_metric_key,
            guardrails_used,
            outcome,
            context_tags,
            segment_info,
            report_link,
            ticket_link,
            notes,
            g.current_user["id"],
            learning_id,
        ),
    )
    db.commit()

    updated = db.execute("SELECT * FROM learnings WHERE id = ?", (learning_id,)).fetchone()
    new_dict = _learning_to_dict(updated)

    _audit_learning(db, learning_id, g.current_user["id"], "update", json.dumps(old_dict), json.dumps(new_dict))

    return jsonify(new_dict)


@app.route("/api/learnings", methods=["GET"])
@require_auth()
def list_learnings():
    db = get_db()
    query = "SELECT l.*, e.name as experiment_name, e.flag_key FROM learnings l JOIN experiments e ON l.experiment_id = e.id WHERE 1=1"
    params = []

    flag_key = request.args.get("flag_key")
    if flag_key:
        query += " AND e.flag_key = ?"
        params.append(flag_key)

    outcome_filter = request.args.get("outcome")
    if outcome_filter:
        query += " AND l.outcome = ?"
        params.append(outcome_filter)

    search = request.args.get("q")
    if search:
        search_pattern = f"%{search}%"
        query += " AND (l.hypothesis LIKE ? OR l.notes LIKE ? OR l.result_summary LIKE ? OR e.name LIKE ? OR l.context_tags LIKE ?)"
        params.extend([search_pattern] * 5)

    tag = request.args.get("tag")
    if tag:
        query += " AND l.context_tags LIKE ?"
        params.append(f'%"{tag}"%')

    query += " ORDER BY l.created_at DESC"
    rows = db.execute(query, params).fetchall()
    return jsonify({"items": [_learning_to_dict(r) for r in rows], "total": len(rows)})


@app.route("/api/learnings/<int:learning_id>", methods=["GET"])
@require_auth()
def get_learning(learning_id):
    db = get_db()
    learning = db.execute(
        """SELECT l.*, e.name as experiment_name, e.flag_key
           FROM learnings l JOIN experiments e ON l.experiment_id = e.id
           WHERE l.id = ?""",
        (learning_id,),
    ).fetchone()
    if not learning:
        return jsonify({"error": "Learning not found"}), 404
    result = _learning_to_dict(learning)

    audit = db.execute(
        "SELECT * FROM learning_audit WHERE learning_id = ? ORDER BY changed_at DESC",
        (learning_id,),
    ).fetchall()
    result["audit_trail"] = [dict(a) for a in audit]
    return jsonify(result)


@app.route("/api/learnings/<int:learning_id>/similar", methods=["GET"])
@require_auth()
def find_similar_learnings(learning_id):
    db = get_db()
    learning = db.execute(
        """SELECT l.*, e.flag_key, e.primary_metric_key as exp_primary_metric
           FROM learnings l JOIN experiments e ON l.experiment_id = e.id
           WHERE l.id = ?""",
        (learning_id,),
    ).fetchone()
    if not learning:
        return jsonify({"error": "Learning not found"}), 404

    learning = dict(learning)
    flag_key = learning.get("flag_key", "")
    tags = json.loads(learning.get("context_tags", "[]"))
    primary_metric = learning.get("primary_metric_key", "")

    candidates = db.execute(
        """SELECT l.*, e.name as experiment_name, e.flag_key, e.primary_metric_key as exp_primary_metric
           FROM learnings l JOIN experiments e ON l.experiment_id = e.id
           WHERE l.id != ? ORDER BY l.created_at DESC""",
        (learning_id,),
    ).fetchall()

    scored = []
    for c in candidates:
        c = dict(c)
        score = 0
        reasons = []

        if c.get("flag_key") == flag_key and flag_key:
            score += 3
            reasons.append("same_flag_key")

        c_tags = json.loads(c.get("context_tags", "[]"))
        overlap = set(tags) & set(c_tags)
        if overlap:
            score += len(overlap) * 2
            reasons.append(f"shared_tags:{','.join(overlap)}")

        if c.get("primary_metric_key") == primary_metric and primary_metric:
            score += 2
            reasons.append("same_primary_metric")

        if c.get("outcome") == learning.get("outcome") and learning.get("outcome"):
            score += 1
            reasons.append("same_outcome")

        if score > 0:
            result = _learning_to_dict_basic(c)
            result["similarity_score"] = score
            result["similarity_reasons"] = reasons
            scored.append(result)

    scored.sort(key=lambda x: x["similarity_score"], reverse=True)
    return jsonify({"items": scored[:10], "total": len(scored[:10])})


@app.route("/api/experiments/<int:exp_id>/learning", methods=["GET"])
@require_auth()
def get_experiment_learning(exp_id):
    db = get_db()
    learning = db.execute("SELECT * FROM learnings WHERE experiment_id = ?", (exp_id,)).fetchone()
    if not learning:
        return jsonify({"error": "No learning found for this experiment", "needs_learning": True}), 404
    return jsonify(_learning_to_dict(learning))


def _learning_to_dict(learning):
    d = dict(learning)
    for field in ("guardrails_used", "context_tags"):
        if field in d and isinstance(d[field], str):
            try:
                d[field] = json.loads(d[field])
            except (json.JSONDecodeError, TypeError):
                pass
    return d


def _learning_to_dict_basic(learning):
    d = dict(learning) if not isinstance(learning, dict) else learning.copy()
    for field in ("guardrails_used", "context_tags"):
        if field in d and isinstance(d[field], str):
            try:
                d[field] = json.loads(d[field])
            except (json.JSONDecodeError, TypeError):
                pass
    return d


def _audit_learning(db, learning_id, user_id, change_type, old_value, new_value):
    db.execute(
        "INSERT INTO learning_audit (learning_id, changed_by, change_type, old_value, new_value) VALUES (?,?,?,?,?)",
        (learning_id, user_id, change_type, old_value, new_value),
    )
    db.commit()


@app.route("/api/notification-channels", methods=["POST"])
@require_auth(roles=["admin"])
def create_notification_channel():
    data = request.get_json(force=True)
    key = data.get("key")
    channel_type = data.get("channel_type")
    if not key or channel_type not in ("telegram", "slack", "webhook"):
        return jsonify({"error": "key and channel_type (telegram/slack/webhook) required"}), 400
    config = data.get("config", {})
    db = get_db()
    try:
        db.execute(
            "INSERT INTO notification_channels (key, channel_type, config, enabled) VALUES (?,?,?,?)",
            (key, channel_type, json.dumps(config), 1 if data.get("enabled", True) else 0),
        )
        db.commit()
    except Exception:
        return jsonify({"error": "Channel already exists"}), 409
    ch = db.execute("SELECT * FROM notification_channels WHERE key = ?", (key,)).fetchone()
    result = dict(ch)
    result["config"] = json.loads(result["config"])
    return jsonify(result), 201


@app.route("/api/notification-channels", methods=["GET"])
@require_auth()
def list_notification_channels():
    db = get_db()
    rows = db.execute("SELECT * FROM notification_channels ORDER BY key").fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["config"] = json.loads(d["config"])
        items.append(d)
    return jsonify({"items": items, "total": len(items)})


@app.route("/api/notification-channels/<key>", methods=["PUT"])
@require_auth(roles=["admin"])
def update_notification_channel(key):
    db = get_db()
    ch = db.execute("SELECT * FROM notification_channels WHERE key = ?", (key,)).fetchone()
    if not ch:
        return jsonify({"error": "Channel not found"}), 404
    data = request.get_json(force=True)
    config = json.dumps(data.get("config")) if "config" in data else ch["config"]
    enabled = data.get("enabled", ch["enabled"])
    db.execute(
        "UPDATE notification_channels SET config=?, enabled=? WHERE key=?",
        (config, 1 if enabled else 0, key),
    )
    db.commit()
    updated = db.execute("SELECT * FROM notification_channels WHERE key = ?", (key,)).fetchone()
    result = dict(updated)
    result["config"] = json.loads(result["config"])
    return jsonify(result)


@app.route("/api/notification-rules", methods=["POST"])
@require_auth(roles=["admin"])
def create_notification_rule():
    data = request.get_json(force=True)
    name = data.get("name")
    event_trigger = data.get("event_trigger")
    channel_key = data.get("channel_key")
    if not name or not event_trigger or not channel_key:
        return jsonify({"error": "name, event_trigger, and channel_key required"}), 400

    db = get_db()

    ch = db.execute("SELECT id FROM notification_channels WHERE key = ?", (channel_key,)).fetchone()
    if not ch:
        return jsonify({"error": f"Channel '{channel_key}' not found"}), 404

    severity = data.get("severity", "info")
    if severity not in ("info", "warning", "critical"):
        return jsonify({"error": "severity must be info/warning/critical"}), 400

    rule_id = db.execute(
        """INSERT INTO notification_rules
           (name, source_type, source_id, event_trigger, severity, channel_key,
            template, rate_limit_seconds, enabled) VALUES (?,?,?,?,?,?,?,?,?) RETURNING id""",
        (
            name,
            data.get("source_type", "all"),
            data.get("source_id"),
            event_trigger,
            severity,
            channel_key,
            data.get("template", ""),
            data.get("rate_limit_seconds", 60),
            1 if data.get("enabled", True) else 0,
        ),
    ).fetchone()[0]
    db.commit()
    rule = db.execute("SELECT * FROM notification_rules WHERE id = ?", (rule_id,)).fetchone()
    return jsonify(dict(rule)), 201


@app.route("/api/notification-rules", methods=["GET"])
@require_auth()
def list_notification_rules():
    db = get_db()
    rows = db.execute("SELECT * FROM notification_rules ORDER BY id").fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/notification-rules/<int:rule_id>", methods=["PUT"])
@require_auth(roles=["admin"])
def update_notification_rule(rule_id):
    db = get_db()
    rule = db.execute("SELECT * FROM notification_rules WHERE id = ?", (rule_id,)).fetchone()
    if not rule:
        return jsonify({"error": "Rule not found"}), 404
    data = request.get_json(force=True)
    db.execute(
        """UPDATE notification_rules SET name=?, event_trigger=?, severity=?,
           channel_key=?, template=?, rate_limit_seconds=?, enabled=?,
           source_type=?, source_id=? WHERE id=?""",
        (
            data.get("name", rule["name"]),
            data.get("event_trigger", rule["event_trigger"]),
            data.get("severity", rule["severity"]),
            data.get("channel_key", rule["channel_key"]),
            data.get("template", rule["template"]),
            data.get("rate_limit_seconds", rule["rate_limit_seconds"]),
            1 if data.get("enabled", rule["enabled"]) else 0,
            data.get("source_type", rule["source_type"]),
            data.get("source_id", rule["source_id"]),
            rule_id,
        ),
    )
    db.commit()
    updated = db.execute("SELECT * FROM notification_rules WHERE id = ?", (rule_id,)).fetchone()
    return jsonify(dict(updated))


@app.route("/api/notification-log", methods=["GET"])
@require_auth()
def list_notification_log():
    db = get_db()
    limit = request.args.get("limit", 50, type=int)
    channel = request.args.get("channel")
    status_filter = request.args.get("status")

    query = "SELECT * FROM notification_log WHERE 1=1"
    params = []
    if channel:
        query += " AND channel_key = ?"
        params.append(channel)
    if status_filter:
        query += " AND status = ?"
        params.append(status_filter)
    query += " ORDER BY sent_at DESC LIMIT ?"
    params.append(limit)

    rows = db.execute(query, params).fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": len(rows)})


@app.route("/api/notifications/test", methods=["POST"])
@require_auth(roles=["admin"])
def test_notification():
    data = request.get_json(force=True)
    channel_key = data.get("channel_key")
    if not channel_key:
        return jsonify({"error": "channel_key required"}), 400

    db = get_db()
    send_notification(
        db,
        "test_notification",
        {
            "details": data.get("message", "This is a test notification from LOTTY"),
            "status": "test",
        },
        severity="info",
    )
    return jsonify({"status": "sent", "channel_key": channel_key})


if __name__ == "__main__":
    init_db()
    from seed import seed_data

    seed_data()
    start_guardrail_checker(app)
    logger.info("lotty_started", extra={"port": 80})
    app.run(host="0.0.0.0", port=80, debug=False)
