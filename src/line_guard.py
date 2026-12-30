import asyncio
import logging
import time
from collections.abc import Callable

from livekit.agents import (
    AgentSession,
    JobContext,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
)

import report

logger = logging.getLogger(__name__)

SILENT_LINE_MINUTES = 90
MAX_CALL_MINUTES = 240
SIP_LIMIT_MARGIN_MINUTES = 5
CHECK_EVERY_S = 30.0
SILENT_LINE = "payer line silent"
CALL_TIME_LIMIT = "call time limit"


class LineGuard:
    def __init__(
        self,
        *,
        silent_line_s: float = SILENT_LINE_MINUTES * 60,
        max_call_s: float = MAX_CALL_MINUTES * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._silent_line_s = silent_line_s
        self._max_call_s = max_call_s
        self._clock = clock
        self._answered = clock()
        self._heard = self._answered

    def on_user_state_changed(self, event: UserStateChangedEvent) -> None:
        if "speaking" in (event.old_state, event.new_state):
            self._heard = self._clock()

    def on_user_input_transcribed(self, event: UserInputTranscribedEvent) -> None:
        if event.transcript.strip():
            self._heard = self._clock()

    def reason_to_hang_up(self) -> str | None:
        now = self._clock()
        if now - self._answered >= self._max_call_s:
            return CALL_TIME_LIMIT
        if now - self._heard >= self._silent_line_s:
            return SILENT_LINE
        return None


async def hang_up_when_due(
    ctx: JobContext,
    session: AgentSession,
    guard: LineGuard,
    *,
    check_every_s: float = CHECK_EVERY_S,
) -> None:
    session.on("user_state_changed", guard.on_user_state_changed)
    session.on("user_input_transcribed", guard.on_user_input_transcribed)
    try:
        while (reason := guard.reason_to_hang_up()) is None:
            await asyncio.sleep(check_every_s)
    finally:
        session.off("user_state_changed", guard.on_user_state_changed)
        session.off("user_input_transcribed", guard.on_user_input_transcribed)
    logger.warning("Hanging up: %s", reason)
    report.mark_hung_up(ctx, reason)
    ctx.shutdown(reason=reason)


def report_failure(task: asyncio.Task[None]) -> None:
    if task.cancelled() or (exc := task.exception()) is None:
        return
    logger.error(
        "Line guard stopped; only LiveKit's call limit is left: %s",
        type(exc).__name__,
    )
