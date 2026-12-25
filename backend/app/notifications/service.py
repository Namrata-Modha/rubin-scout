"""
Notification Service.

Sends alerts through Slack webhooks, email, or generic webhooks
when new transients match a subscription's filter criteria.
"""

import logging
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.models import Object, Subscription, real_score, tns_classified

logger = logging.getLogger(__name__)
settings = get_settings()

# The codes SIMBAD's guide groups as variable stars, matched exactly. Codes
# ending in "?" are only candidates, so they are not excluded.
# https://simbad.cds.unistra.fr/guide/otypes_desc.htx
VARIABLE_STAR_TYPES = frozenset({
    "V*", "bC*", "Or*", "SX*", "gD*", "dS*", "RR*", "WV*", "Ce*", "cC*", "LP*", "Mi*", "RV*",
    "a2*", "RC*", "El*", "EB*", "BY*", "RS*", "CV*", "No*", "Ir*", "Er*", "Ro*", "Pu*",
})


def _score(obj: Object) -> Optional[float]:
    return real_score(obj.broker_source, obj.classification_probability)


def _describe(obj: Object) -> str:
    """The class with its ALeRCE score, or what the source says instead of one."""
    source = (obj.broker_source or "").lower()
    if source == "tns":
        if not tns_classified(
            obj.broker_source, obj.classification, obj.sub_classification, obj.classifier_name
        ):
            return "not yet classified"
        return f"{obj.classification or obj.sub_classification} (classified)"
    if source == "chimefrb":
        return f"{obj.classification} (listed in CHIME/FRB Catalog 1)"
    label = obj.classification or "no class stored"
    score = _score(obj)
    return label if score is None else f"{label} ({score * 100:.0f}%)"


def _alerce_url(obj: Object) -> Optional[str]:
    """ALeRCE only has pages for its own objects."""
    if (obj.broker_source or "").lower() != "alerce":
        return None
    return f"https://alerce.online/object/{obj.oid}"


class NotificationService:
    """Evaluates subscriptions and dispatches notifications."""

    async def check_and_notify(self, session: AsyncSession, new_objects: list[Object]):
        """
        For each active subscription, check if any new objects match
        the filter criteria. Send notifications for matches.
        """
        if not new_objects:
            return

        result = await session.execute(
            select(Subscription).where(Subscription.active)
        )
        subscriptions = result.scalars().all()

        for sub in subscriptions:
            matching = self._filter_objects(new_objects, sub.filter_config)
            if not matching:
                continue

            try:
                await self._dispatch(sub, matching)

                await session.execute(
                    update(Subscription)
                    .where(Subscription.id == sub.id)
                    .values(last_notified_at=datetime.now(timezone.utc))
                )
                logger.info(
                    f"Notified subscription '{sub.name}' ({sub.notification_method}) "
                    f"with {len(matching)} alerts"
                )
            except Exception as e:
                logger.error(f"Notification failed for subscription {sub.id}: {e}")

        await session.commit()

    def _filter_objects(self, objects: list[Object], filter_config: dict) -> list[Object]:
        """Apply a subscription's filter config to a list of objects."""
        matched = []

        classes = filter_config.get("classification")
        min_prob = filter_config.get("min_probability", 0)
        exclude_known = filter_config.get("exclude_known_variables", False)

        for obj in objects:
            # Classification filter
            if classes and obj.classification not in classes:
                continue

            # Only ALeRCE rows have a score; the others are never filtered by it
            score = _score(obj)
            if score is not None and score < min_prob:
                continue

            if exclude_known and obj.cross_match_type in VARIABLE_STAR_TYPES:
                continue

            matched.append(obj)

        return matched

    async def _dispatch(self, sub: Subscription, objects: list[Object]):
        """Route notification to the right channel."""
        method = sub.notification_method

        if method == "slack" and (sub.webhook_url or settings.slack_webhook_url):
            await self._send_slack(
                sub.webhook_url or settings.slack_webhook_url, sub.name, objects
            )
        elif method == "email" and sub.user_email:
            self._send_email(sub.user_email, sub.name, objects)
        elif method == "webhook" and sub.webhook_url:
            await self._send_webhook(sub.webhook_url, sub.name, objects)
        else:
            logger.warning(f"No valid delivery method for subscription {sub.id}")

    async def _send_slack(self, webhook_url: str, sub_name: str, objects: list[Object]):
        """Send a Slack notification with alert summaries."""
        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"Rubin Scout: {len(objects)} new alert(s)",
                },
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"Subscription: *{sub_name}*",
                    }
                ],
            },
            {"type": "divider"},
        ]

        for obj in objects[:10]:  # Cap at 10 to avoid huge messages
            alerce_url = _alerce_url(obj)
            name = f"<{alerce_url}|{obj.oid}>" if alerce_url else obj.oid

            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*{name}* — {_describe(obj)}\n"
                        f"RA: `{obj.ra:.4f}` Dec: `{obj.dec:.4f}` | "
                        f"{obj.n_detections} detections"
                        + (f" | Near: {obj.cross_match_name}" if obj.cross_match_name else "")
                    ),
                },
            })

        if len(objects) > 10:
            blocks.append({
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": f"_...and {len(objects) - 10} more_"}
                ],
            })

        payload = {"blocks": blocks}

        async with httpx.AsyncClient() as client:
            response = await client.post(webhook_url, json=payload, timeout=10)
            response.raise_for_status()

    def _send_email(self, to_email: str, sub_name: str, objects: list[Object]):
        """Send an email digest of new alerts."""
        if not settings.smtp_host:
            logger.warning("SMTP not configured, skipping email notification")
            return

        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"Rubin Scout: {len(objects)} new transient alert(s)"
        msg["From"] = settings.notification_from_email
        msg["To"] = to_email

        # Plain text version
        lines = [
            f"Rubin Scout Alert — Subscription: {sub_name}",
            f"{len(objects)} new object(s) matched your filters.\n",
        ]
        for obj in objects[:20]:
            alerce_url = _alerce_url(obj)
            lines.append(
                f"  {obj.oid}  {_describe(obj)}  "
                f"RA={obj.ra:.4f} Dec={obj.dec:.4f}"
                + (f"  {alerce_url}" if alerce_url else "")
            )

        lines.append("\nView all alerts on your Rubin Scout dashboard.")
        text_body = "\n".join(lines)
        msg.attach(MIMEText(text_body, "plain"))

        try:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as server:
                server.starttls()
                if settings.smtp_user:
                    server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
        except Exception as e:
            logger.error(f"Email send failed: {e}")
            raise

    async def _send_webhook(self, url: str, sub_name: str, objects: list[Object]):
        """Send a generic JSON webhook with alert data."""
        payload = {
            "subscription": sub_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "count": len(objects),
            "alerts": [
                {
                    "oid": obj.oid,
                    "ra": obj.ra,
                    "dec": obj.dec,
                    "classification": obj.classification,
                    "probability": _score(obj),
                    "n_detections": obj.n_detections,
                    "last_detection": obj.last_detection.isoformat() if obj.last_detection else None,
                    "cross_match": obj.cross_match_name,
                    "alerce_url": _alerce_url(obj),
                }
                for obj in objects
            ],
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(url, json=payload, timeout=10)
            response.raise_for_status()
