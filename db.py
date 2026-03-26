import psycopg2
import psycopg2.extras
import os
import threading
import logging
from datetime import datetime, date

logger = logging.getLogger(__name__)

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://lotty:lotty@localhost:5432/lotty")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','experimenter','approver','viewer')),
    api_key TEXT UNIQUE NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS approver_groups (
    id SERIAL PRIMARY KEY,
    experimenter_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    min_approvals INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS approver_group_members (
    group_id INTEGER NOT NULL REFERENCES approver_groups(id),
    approver_id INTEGER NOT NULL REFERENCES users(id),
    PRIMARY KEY (group_id, approver_id)
);

CREATE TABLE IF NOT EXISTS feature_flags (
    id SERIAL PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    flag_type TEXT NOT NULL CHECK(flag_type IN ('string','number','boolean')),
    default_value TEXT NOT NULL,
    description TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS experiments (
    id SERIAL PRIMARY KEY,
    flag_key TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','in_review','approved','running','paused','completed','archived','rejected')),
    version INTEGER NOT NULL DEFAULT 1,
    audience_pct REAL NOT NULL,
    targeting_rule TEXT,
    created_by INTEGER NOT NULL,
    primary_metric_key TEXT,
    rollback_to_control INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS experiment_versions (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    config_snapshot TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS variants (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    weight REAL NOT NULL,
    is_control INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS experiment_metrics (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL,
    metric_key TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS guardrail_rules (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL,
    metric_key TEXT NOT NULL,
    threshold REAL NOT NULL,
    window_seconds INTEGER NOT NULL DEFAULT 600,
    action TEXT NOT NULL CHECK(action IN ('pause','rollback_to_control'))
);

CREATE TABLE IF NOT EXISTS event_types (
    id SERIAL PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    required_fields TEXT DEFAULT '[]',
    requires_exposure INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived'))
);

CREATE TABLE IF NOT EXISTS events (
    id SERIAL PRIMARY KEY,
    event_id TEXT UNIQUE NOT NULL,
    event_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    decision_id TEXT,
    timestamp TEXT NOT NULL,
    properties TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS decisions (
    id SERIAL PRIMARY KEY,
    decision_id TEXT UNIQUE NOT NULL,
    subject_id TEXT NOT NULL,
    flag_key TEXT NOT NULL,
    experiment_id INTEGER,
    variant_name TEXT,
    value TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reviews (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL,
    reviewer_id INTEGER NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('approve','reject','request_changes')),
    comment TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS experiment_outcomes (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL UNIQUE,
    outcome TEXT NOT NULL CHECK(outcome IN ('rollout','rollback','no_effect')),
    winner_variant TEXT,
    comment TEXT NOT NULL,
    decided_by INTEGER NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS guardrail_triggers (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL,
    guardrail_id INTEGER NOT NULL,
    metric_key TEXT NOT NULL,
    threshold REAL NOT NULL,
    actual_value REAL NOT NULL,
    window_seconds INTEGER NOT NULL,
    action TEXT NOT NULL,
    triggered_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS metrics_catalog (
    id SERIAL PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    event_type TEXT,
    aggregation TEXT NOT NULL CHECK(aggregation IN ('count','sum','avg','p95','ratio')),
    numerator_event TEXT,
    denominator_event TEXT,
    value_field TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS subject_participation (
    id SERIAL PRIMARY KEY,
    subject_id TEXT NOT NULL,
    experiment_id INTEGER NOT NULL,
    enrolled_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(subject_id, experiment_id)
);

CREATE TABLE IF NOT EXISTS participation_policy (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    max_concurrent_experiments INTEGER NOT NULL DEFAULT 3,
    cooldown_seconds INTEGER NOT NULL DEFAULT 86400
);

CREATE TABLE IF NOT EXISTS conflict_domains (
    id SERIAL PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS experiment_conflict_domains (
    experiment_id INTEGER NOT NULL REFERENCES experiments(id),
    domain_key TEXT NOT NULL,
    PRIMARY KEY (experiment_id, domain_key)
);

CREATE TABLE IF NOT EXISTS learnings (
    id SERIAL PRIMARY KEY,
    experiment_id INTEGER NOT NULL UNIQUE REFERENCES experiments(id),
    hypothesis TEXT NOT NULL DEFAULT '',
    result_summary TEXT NOT NULL DEFAULT '',
    primary_metric_key TEXT,
    guardrails_used TEXT DEFAULT '[]',
    outcome TEXT,
    context_tags TEXT DEFAULT '[]',
    segment_info TEXT DEFAULT '',
    report_link TEXT DEFAULT '',
    ticket_link TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_by INTEGER NOT NULL,
    updated_by INTEGER,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS learning_audit (
    id SERIAL PRIMARY KEY,
    learning_id INTEGER NOT NULL REFERENCES learnings(id),
    changed_by INTEGER NOT NULL,
    change_type TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    changed_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS notification_channels (
    id SERIAL PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    channel_type TEXT NOT NULL CHECK(channel_type IN ('telegram','slack','webhook')),
    config TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS notification_rules (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'all',
    source_id INTEGER,
    event_trigger TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info' CHECK(severity IN ('info','warning','critical')),
    channel_key TEXT NOT NULL,
    template TEXT DEFAULT '',
    rate_limit_seconds INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS notification_log (
    id SERIAL PRIMARY KEY,
    rule_id INTEGER NOT NULL,
    channel_key TEXT NOT NULL,
    event_trigger TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent' CHECK(status IN ('sent','failed','rate_limited','deduplicated')),
    dedup_key TEXT,
    sent_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_events_decision_id ON events(decision_id);
CREATE INDEX IF NOT EXISTS idx_events_type_ts ON events(event_type, timestamp);
CREATE INDEX IF NOT EXISTS idx_events_subject ON events(subject_id);
CREATE INDEX IF NOT EXISTS idx_decisions_experiment ON decisions(experiment_id, created_at);
CREATE INDEX IF NOT EXISTS idx_decisions_subject_flag ON decisions(subject_id, flag_key);
CREATE INDEX IF NOT EXISTS idx_decisions_decision_id ON decisions(decision_id);
CREATE INDEX IF NOT EXISTS idx_experiments_flag_status ON experiments(flag_key, status);
CREATE INDEX IF NOT EXISTS idx_subject_part_subject ON subject_participation(subject_id);
CREATE INDEX IF NOT EXISTS idx_variants_experiment ON variants(experiment_id);
CREATE INDEX IF NOT EXISTS idx_reviews_experiment ON reviews(experiment_id);
CREATE INDEX IF NOT EXISTS idx_notification_log_rule ON notification_log(rule_id, sent_at);
CREATE INDEX IF NOT EXISTS idx_notification_log_dedup ON notification_log(dedup_key, sent_at);
CREATE INDEX IF NOT EXISTS idx_learnings_experiment ON learnings(experiment_id);
CREATE INDEX IF NOT EXISTS idx_exp_conflict_domain ON experiment_conflict_domains(domain_key);
"""

_local = threading.local()


def _convert_val(v):
    """Convert datetime/date values to ISO strings like SQLite returned."""
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return v


class _RowProxy(dict):
    """Dict-like row that auto-converts datetime values to strings at creation."""

    def __init__(self, data):
        converted = {k: _convert_val(v) for k, v in data.items()}
        super().__init__(converted)
        self._keys_list = list(converted.keys())

    def __getitem__(self, key):
        if isinstance(key, int):
            actual_key = self._keys_list[key]
            return super().__getitem__(actual_key)
        return super().__getitem__(key)


class _CursorWrapper:
    """Wraps psycopg2 cursor to convert datetime values in results."""

    def __init__(self, cur):
        self._cur = cur

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        if isinstance(row, dict):
            return _RowProxy(row)
        return tuple(_convert_val(v) for v in row)

    def fetchall(self):
        rows = self._cur.fetchall()
        result = []
        for row in rows:
            if isinstance(row, dict):
                result.append(_RowProxy(row))
            else:
                result.append(tuple(_convert_val(v) for v in row))
        return result

    @property
    def lastrowid(self):
        return self._cur.fetchone()[0] if self._cur.description else None

    def __getattr__(self, name):
        return getattr(self._cur, name)


class PgConnectionWrapper:
    """Wraps psycopg2 connection to provide sqlite3-like API."""

    def __init__(self, dsn):
        self._conn = psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor)

    def execute(self, sql, params=None):
        sql = sql.replace("?", "%s")
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params)
        except Exception:
            self._conn.rollback()
            raise
        return _CursorWrapper(cur)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        if not self._conn.closed:
            self._conn.close()

    @property
    def closed(self):
        return self._conn.closed


def get_connection():
    return PgConnectionWrapper(DATABASE_URL)


def get_db():
    if not hasattr(_local, "db") or _local.db is None or _local.db.closed:
        _local.db = get_connection()
    return _local.db


def close_db():
    if hasattr(_local, "db") and _local.db is not None:
        _local.db.close()
        _local.db = None


def init_db():
    conn = psycopg2.connect(DATABASE_URL)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(SCHEMA)
    cur.execute(
        "INSERT INTO participation_policy (id, max_concurrent_experiments, cooldown_seconds) "
        "VALUES (1, 3, 86400) ON CONFLICT (id) DO NOTHING"
    )
    conn.close()
    logger.info("database_initialized")
