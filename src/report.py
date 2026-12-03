"""Save the LiveKit session report; the backend owns consumption and extraction."""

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

# The keys this worker adds to the native report. This one: LiveKit emits no webhook when
# the payer answers: the SIP leg joins the room while still dialing and its
# later switch to "active" is only an attribute update. Only this worker sees
# the answer, when create_sip_participant returns, so it stamps the moment here
# and the backend reads it to date the call's start.
ANSWERED_AT_KEY = "agent_answered_at"
# The closing the interview confirmed on the line: the representative's name,
# the call reference (or the statement that none exists). Stamped by
# InterviewAgent.end_call. Its reason is the model's own: verification_complete
# when it judged every benefit topic settled, which nothing in code checks.
CLOSING_KEY = "agent_closing"
# Where the representative said to call for these benefits instead, when this line
# could not give them: the number as read back, and the department if they named
# one. Stamped by InterviewAgent.record_redirect as soon as it is heard.
REDIRECT_KEY = "agent_redirect"
# Events whose content the report already holds: the running usage total
# (its final value is the report's `usage`) and copies of chat history items.
# The SDK records the usage total on every metrics tick, about once a second,
# so with them calls longer than about 70 minutes wrote reports past the 8 MiB
# the backend reads. Errors, the close event and state changes stay.
DUPLICATE_EVENT_TYPES = frozenset(
    {"session_usage_updated", "conversation_item_added", "function_tools_executed"}
)
# The most of a report the backend reads (its MAX_REPORT_BYTES, which a backend
# test checks against this). A larger report is saved but never read.
MAX_REPORT_BYTES = 8_388_608  # 8 MiB


def mark_answered(ctx: JobContext) -> None:
    """Record that the payer just answered this job's call.

    Kept on the job context so it lives exactly as long as the job: nothing
    to key by room and nothing to clean up if the job never reaches its
    session-end hook.
    """
    setattr(ctx, "answered_at", time.time())


def _upload_report(bucket: str, key: str, body: bytes) -> None:
    endpoint = getenv("S3_ENDPOINT_URL") or None
    # Use the SDK credential chain and retry policy, without a second retry loop.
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

    # The SDK invokes this hook after finalizing the voice pipeline. No dispatch
    # fields or derived transcript are added to the native artifact; the agent's
    # own stamps are the only namespaced additions.
    answered_at = getattr(ctx, "answered_at", None)
    # Named apart from `contextlib.closing`, which `_upload_report` uses.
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
        # Boto3 is synchronous; keep storage I/O off the voice worker's event loop.
        await asyncio.to_thread(_upload_report, bucket, key, body)
    except Exception:
        # Report bodies and SDK exception details may contain sensitive data.
        logger.error("Failed to save session report")
