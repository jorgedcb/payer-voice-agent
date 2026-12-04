import asyncio
import json
import logging
import time
from contextlib import closing
from os import getenv
from urllib.parse import quote

import boto3
from botocore.config import Config
from livekit.agents import JobContext

logger = logging.getLogger(__name__)

# External: LiveKit sends no webhook when a SIP callee answers; only create_sip_participant returning shows it.
ANSWERED_AT_KEY = "agent_answered_at"
CLOSING_KEY = "agent_closing"
REDIRECT_KEY = "agent_redirect"
DUPLICATE_EVENT_TYPES = frozenset(
    {"session_usage_updated", "conversation_item_added", "function_tools_executed"}
)
MAX_REPORT_BYTES = 8_388_608


def mark_answered(ctx: JobContext) -> None:
    setattr(ctx, "answered_at", time.time())


def _upload_report(bucket: str, key: str, body: bytes) -> None:
    endpoint = getenv("S3_ENDPOINT_URL") or None
    with closing(
        boto3.client(
            "s3",
            endpoint_url=endpoint,
            config=Config(
                s3={"addressing_style": "path" if endpoint else "auto"},
                connect_timeout=3,
                read_timeout=5,
                retries={"mode": "standard", "total_max_attempts": 3},
            ),
        )
    ) as client:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
        )


async def on_session_end(ctx: JobContext) -> None:
    if ctx.is_fake_job():
        return
    bucket = getenv("SESSION_REPORT_BUCKET", "")
    if not bucket:
        logger.info("SESSION_REPORT_BUCKET not configured; report upload disabled")
        return

    answered_at = getattr(ctx, "answered_at", None)
    closing_stamp = getattr(ctx, "closing", None)
    redirect = getattr(ctx, "redirect", None)
    try:
        report = ctx.make_session_report().to_dict()
        report["events"] = [
            event
            for event in report.get("events", [])
            if event.get("type") not in DUPLICATE_EVENT_TYPES
        ]
        if answered_at is not None:
            report[ANSWERED_AT_KEY] = answered_at
        if closing_stamp is not None:
            report[CLOSING_KEY] = closing_stamp
        if redirect is not None:
            report[REDIRECT_KEY] = redirect
        body = json.dumps(report, ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_REPORT_BYTES:
            logger.warning(
                "Session report is %d bytes, over the %d the backend reads",
                len(body),
                MAX_REPORT_BYTES,
            )
        key = f"calls/{quote(ctx.room.name, safe='')}/report.json"
        await asyncio.to_thread(_upload_report, bucket, key, body)
    except Exception:
        logger.error("Failed to save session report")
