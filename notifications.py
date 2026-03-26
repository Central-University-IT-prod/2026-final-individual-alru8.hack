import json
import hashlib
import logging
import threading
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

_notify_lock = threading.Lock()


class BaseChannel:

    def send(self, config, message):
        raise NotImplementedError


class TelegramChannel(BaseChannel):

    def send(self, config, message):
        chat_id = config.get("chat_id", "unknown")
        bot_token = config.get("bot_token", "mock-token")
        logger.info(
            "telegram_notification_sent",
            extra={
                "channel": "telegram",
                "chat_id": chat_id,
                "message_preview": message[:200],
                "bot_token_prefix": bot_token[:8] + "...",
            },
        )
        return True


class SlackChannel(BaseChannel):

    def send(self, config, message):
        webhook_url = config.get("webhook_url", "https://hooks.slack.com/mock")
        slack_channel = config.get("channel", "#experiments")
        logger.info(
            "slack_notification_sent",
            extra={
                "channel": "slack",
                "slack_channel": slack_channel,
                "webhook_prefix": webhook_url[:30] + "...",
                "message_preview": message[:200],
            },
        )
        return True


class WebhookChannel(BaseChannel):

    def send(self, config, message):
        url = config.get("url", "https://example.com/webhook")
        logger.info(
            "webhook_notification_sent",
            extra={
                "channel": "webhook",
                "url_prefix": url[:30] + "...",
                "message_preview": message[:200],
            },
        )
        return True


CHANNEL_ADAPTERS = {
    "telegram": TelegramChannel(),
    "slack": SlackChannel(),
    "webhook": WebhookChannel(),
}


def format_message(template, context):
    if template:
        try:
            return template.format(**context)
        except (KeyError, IndexError):
            pass

    event = context.get("event_trigger", "unknown_event")
    parts = [f"[LOTTY] {event.upper()}"]

    if "experiment_name" in context:
        parts.append(f"Experiment: {context['experiment_name']}")
    if "experiment_id" in context:
        parts.append(f"ID: {context['experiment_id']}")
    if "metric_key" in context:
        parts.append(f"Metric: {context['metric_key']}")
    if "threshold" in context:
        parts.append(f"Threshold: {context['threshold']}")
    if "actual_value" in context:
        parts.append(f"Actual: {context['actual_value']}")
    if "action" in context:
        parts.append(f"Action: {context['action']}")
    if "status" in context:
        parts.append(f"Status: {context['status']}")
    if "details" in context:
        parts.append(f"Details: {context['details']}")

    parts.append(f"Time: {datetime.utcnow().isoformat()}Z")
    return " | ".join(parts)


def _compute_dedup_key(rule_id, event_trigger, context):
    raw = f"{rule_id}:{event_trigger}:{json.dumps(context, sort_keys=True)}"
    return hashlib.md5(raw.encode()).hexdigest()


def send_notification(db, event_trigger, context, severity="info"):
    with _notify_lock:
        try:
            _dispatch_notifications(db, event_trigger, context, severity)
        except Exception as e:
            logger.error(
                "notification_dispatch_error",
                extra={"event_trigger": event_trigger, "error": str(e)},
            )


def _dispatch_notifications(db, event_trigger, context, severity):
    rules = db.execute(
        """SELECT * FROM notification_rules
           WHERE enabled = 1 AND event_trigger = ?
           AND severity IN (?, 'info')
           ORDER BY id""",
        (event_trigger, severity),
    ).fetchall()

    if not rules:

        rules = db.execute(
            """SELECT * FROM notification_rules
               WHERE enabled = 1 AND event_trigger = '*'
               AND severity IN (?, 'info')
               ORDER BY id""",
            (severity,),
        ).fetchall()

    for rule in rules:
        rule = dict(rule)

        if rule["source_type"] == "experiment" and rule["source_id"]:
            if context.get("experiment_id") != rule["source_id"]:
                continue

        if rule["rate_limit_seconds"] > 0:
            cutoff = (datetime.utcnow() - timedelta(seconds=rule["rate_limit_seconds"])).isoformat()
            recent = db.execute(
                """SELECT COUNT(*) FROM notification_log
                   WHERE rule_id = ? AND sent_at > ? AND status = 'sent'""",
                (rule["id"], cutoff),
            ).fetchone()[0]
            if recent > 0:
                _log_notification(
                    db,
                    rule["id"],
                    rule["channel_key"],
                    event_trigger,
                    "rate limited",
                    "rate_limited",
                    None,
                )
                continue

        dedup_key = _compute_dedup_key(rule["id"], event_trigger, context)
        dedup_window = (datetime.utcnow() - timedelta(seconds=max(rule["rate_limit_seconds"], 300))).isoformat()
        existing = db.execute(
            """SELECT COUNT(*) FROM notification_log
               WHERE dedup_key = ? AND sent_at > ? AND status = 'sent'""",
            (dedup_key, dedup_window),
        ).fetchone()[0]
        if existing > 0:
            _log_notification(
                db,
                rule["id"],
                rule["channel_key"],
                event_trigger,
                "deduplicated",
                "deduplicated",
                dedup_key,
            )
            continue

        channel = db.execute(
            "SELECT * FROM notification_channels WHERE key = ? AND enabled = 1",
            (rule["channel_key"],),
        ).fetchone()
        if not channel:
            continue

        channel = dict(channel)
        config = json.loads(channel["config"]) if isinstance(channel["config"], str) else channel["config"]

        context["event_trigger"] = event_trigger
        message = format_message(rule.get("template", ""), context)

        adapter = CHANNEL_ADAPTERS.get(channel["channel_type"])
        if not adapter:
            logger.warning(
                "unknown_channel_type",
                extra={"channel_type": channel["channel_type"]},
            )
            continue

        try:
            success = adapter.send(config, message)
            status = "sent" if success else "failed"
        except Exception as e:
            logger.error(
                "notification_send_error",
                extra={"channel": channel["key"], "error": str(e)},
            )
            status = "failed"

        _log_notification(db, rule["id"], rule["channel_key"], event_trigger, message, status, dedup_key)

    db.commit()


def _log_notification(db, rule_id, channel_key, event_trigger, message, status, dedup_key):
    db.execute(
        """INSERT INTO notification_log
           (rule_id, channel_key, event_trigger, message, status, dedup_key)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (rule_id, channel_key, event_trigger, message[:2000], status, dedup_key),
    )
