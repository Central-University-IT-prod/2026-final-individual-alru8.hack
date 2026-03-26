import hashlib
import json
import uuid
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


def compute_bucket(subject_id, experiment_id, version):
    key = f"{subject_id}:{experiment_id}:{version}"
    h = hashlib.sha256(key.encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


def evaluate_targeting(rule, attributes):
    if rule is None:
        return True
    if isinstance(rule, str):
        rule = json.loads(rule)
    if not rule:
        return True

    if "and" in rule:
        return all(evaluate_targeting(sub, attributes) for sub in rule["and"])
    if "or" in rule:
        return any(evaluate_targeting(sub, attributes) for sub in rule["or"])
    if "not" in rule:
        return not evaluate_targeting(rule["not"], attributes)

    field = rule.get("field")
    op = rule.get("op")
    expected = rule.get("value")

    if field not in attributes:
        return False

    actual = attributes[field]

    if op == "==":
        return actual == expected
    elif op == "!=":
        return actual != expected
    elif op == "in":
        return actual in expected
    elif op == "not_in":
        return actual not in expected
    elif op in (">", ">=", "<", "<="):
        return _compare_op(actual, expected, op)

    return False


def _compare_op(a, b, op):
    cmp = _compare(a, b)
    if op == ">":
        return cmp > 0
    elif op == ">=":
        return cmp >= 0
    elif op == "<":
        return cmp < 0
    elif op == "<=":
        return cmp <= 0
    return False


def _compare(a, b):
    try:
        fa, fb = float(a), float(b)
        if fa < fb:
            return -1
        elif fa > fb:
            return 1
        return 0
    except (ValueError, TypeError):
        pass
    sa, sb = str(a), str(b)
    if sa < sb:
        return -1
    elif sa > sb:
        return 1
    return 0


def cast_value(value, flag_type):
    if flag_type == "boolean":
        return value.lower() in ("true", "1", "yes")
    elif flag_type == "number":
        try:
            if "." in str(value):
                return float(value)
            return int(value)
        except (ValueError, TypeError):
            return value
    return value


def make_decisions(db, subject_id, attributes, flag_keys):
    results = []
    won_domains = {}

    for flag_key in flag_keys:
        result = decide_single(db, subject_id, attributes, flag_key, won_domains)
        if result:
            results.append(result)
    return results


def decide_single(db, subject_id, attributes, flag_key, won_domains=None):
    if won_domains is None:
        won_domains = {}

    flag = db.execute("SELECT * FROM feature_flags WHERE key = ?", (flag_key,)).fetchone()
    if not flag:
        return None

    default_value = flag["default_value"]
    flag_type = flag["flag_type"]
    decision_id = str(uuid.uuid4())

    experiment = db.execute(
        "SELECT * FROM experiments WHERE flag_key = ? AND status = 'running'", (flag_key,)
    ).fetchone()

    if not experiment:
        _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
        return {
            "flag_key": flag_key,
            "value": cast_value(default_value, flag_type),
            "decision_id": decision_id,
            "reason": "default",
        }

    exp_domains = db.execute(
        "SELECT domain_key FROM experiment_conflict_domains WHERE experiment_id = ?",
        (experiment["id"],),
    ).fetchall()
    exp_domain_keys = [d["domain_key"] for d in exp_domains]

    for dk in exp_domain_keys:
        if dk in won_domains and won_domains[dk] != experiment["id"]:

            _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
            return {
                "flag_key": flag_key,
                "value": cast_value(default_value, flag_type),
                "decision_id": decision_id,
                "reason": "conflict_domain_blocked",
                "blocked_by_experiment": won_domains[dk],
                "domain": dk,
            }

    if exp_domain_keys:
        for dk in exp_domain_keys:
            competitors = db.execute(
                """SELECT e.* FROM experiments e
                   JOIN experiment_conflict_domains ecd ON e.id = ecd.experiment_id
                   WHERE ecd.domain_key = ? AND e.status = 'running' AND e.id != ?
                   ORDER BY e.priority DESC, e.id ASC""",
                (dk, experiment["id"]),
            ).fetchall()

            for comp in competitors:

                winner_id = _resolve_conflict(subject_id, experiment, comp)
                if winner_id != experiment["id"]:

                    won_domains[dk] = winner_id
                    _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
                    return {
                        "flag_key": flag_key,
                        "value": cast_value(default_value, flag_type),
                        "decision_id": decision_id,
                        "reason": "conflict_domain_lost",
                        "won_by_experiment": winner_id,
                        "domain": dk,
                    }

        for dk in exp_domain_keys:
            won_domains[dk] = experiment["id"]

    if experiment["rollback_to_control"]:
        control = db.execute(
            "SELECT * FROM variants WHERE experiment_id = ? AND is_control = 1", (experiment["id"],)
        ).fetchone()
        if control:
            _save_decision(db, decision_id, subject_id, flag_key, experiment["id"], control["name"], control["value"])
            return {
                "flag_key": flag_key,
                "value": cast_value(control["value"], flag_type),
                "variant": control["name"],
                "experiment_id": experiment["id"],
                "decision_id": decision_id,
                "reason": "rollback_to_control",
            }

    if experiment["targeting_rule"]:
        try:
            rule = json.loads(experiment["targeting_rule"])
            if not evaluate_targeting(rule, attributes):
                _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
                return {
                    "flag_key": flag_key,
                    "value": cast_value(default_value, flag_type),
                    "decision_id": decision_id,
                    "reason": "targeting_miss",
                }
        except (json.JSONDecodeError, Exception):
            pass

    enrollment = db.execute(
        "SELECT * FROM subject_participation WHERE subject_id = ? AND experiment_id = ?", (subject_id, experiment["id"])
    ).fetchone()
    was_enrolled = enrollment is not None

    if not was_enrolled:

        policy = db.execute("SELECT * FROM participation_policy WHERE id = 1").fetchone()
        if policy:
            active_count = db.execute(
                """SELECT COUNT(DISTINCT sp.experiment_id) FROM subject_participation sp
                   JOIN experiments e ON sp.experiment_id = e.id
                   WHERE sp.subject_id = ? AND e.status IN ('running', 'paused')""",
                (subject_id,),
            ).fetchone()[0]

            if active_count >= policy["max_concurrent_experiments"]:
                _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
                return {
                    "flag_key": flag_key,
                    "value": cast_value(default_value, flag_type),
                    "decision_id": decision_id,
                    "reason": "participation_limit",
                }

            last_completed = db.execute(
                """SELECT MAX(sp.enrolled_at) as last_time FROM subject_participation sp
                   JOIN experiments e ON sp.experiment_id = e.id
                   WHERE sp.subject_id = ? AND e.status IN ('completed', 'archived')""",
                (subject_id,),
            ).fetchone()
            if last_completed and last_completed["last_time"]:
                try:
                    last_time = datetime.fromisoformat(last_completed["last_time"])
                    cooldown = timedelta(seconds=policy["cooldown_seconds"])
                    if datetime.utcnow() - last_time < cooldown:
                        _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
                        return {
                            "flag_key": flag_key,
                            "value": cast_value(default_value, flag_type),
                            "decision_id": decision_id,
                            "reason": "cooldown",
                        }
                except Exception:
                    pass

    variants = db.execute(
        "SELECT * FROM variants WHERE experiment_id = ? ORDER BY name", (experiment["id"],)
    ).fetchall()

    hash_val = compute_bucket(subject_id, experiment["id"], experiment["version"])

    cumulative = 0.0
    selected_variant = None
    for v in variants:
        cumulative += v["weight"] / 100.0
        if hash_val < cumulative:
            selected_variant = v
            break

    if not selected_variant:
        _save_decision(db, decision_id, subject_id, flag_key, None, None, default_value)
        return {
            "flag_key": flag_key,
            "value": cast_value(default_value, flag_type),
            "decision_id": decision_id,
            "reason": "audience_miss",
        }

    if not was_enrolled:
        db.execute(
            "INSERT INTO subject_participation (subject_id, experiment_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (subject_id, experiment["id"]),
        )

    _save_decision(
        db, decision_id, subject_id, flag_key, experiment["id"], selected_variant["name"], selected_variant["value"]
    )
    db.commit()

    logger.info(
        "decision_made",
        extra={
            "subject_id": subject_id,
            "flag_key": flag_key,
            "experiment_id": experiment["id"],
            "variant": selected_variant["name"],
        },
    )

    return {
        "flag_key": flag_key,
        "value": cast_value(selected_variant["value"], flag_type),
        "variant": selected_variant["name"],
        "experiment_id": experiment["id"],
        "decision_id": decision_id,
        "reason": "experiment",
    }


def _resolve_conflict(subject_id, exp_a, exp_b):
    pri_a = exp_a["priority"] if exp_a["priority"] is not None else 0
    pri_b = exp_b["priority"] if exp_b["priority"] is not None else 0

    if pri_a > pri_b:
        return exp_a["id"]
    elif pri_b > pri_a:
        return exp_b["id"]

    ids = sorted([exp_a["id"], exp_b["id"]])
    raw = f"{subject_id}:conflict:{ids[0]}:{ids[1]}"
    h = hashlib.sha256(raw.encode()).hexdigest()

    if int(h[0], 16) % 2 == 0:
        return ids[0]
    return ids[1]


def _save_decision(db, decision_id, subject_id, flag_key, experiment_id, variant_name, value):
    db.execute(
        """INSERT INTO decisions (decision_id, subject_id, flag_key, experiment_id, variant_name, value)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (decision_id, subject_id, flag_key, experiment_id, variant_name, value),
    )
    db.commit()
