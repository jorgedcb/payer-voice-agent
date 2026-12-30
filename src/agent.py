import asyncio
import logging
import random
import time
from collections.abc import Callable, Iterable
from os import getenv
from typing import Final

from dotenv import load_dotenv
from google.protobuf import duration_pb2
from livekit import agents, api, rtc
from livekit.agents import (
    NOT_GIVEN,
    AgentServer,
    AgentSession,
    JobContext,
    JobRequest,
    NotGiven,
    STTContextOptions,
    TurnHandlingOptions,
    inference,
    llm,
    room_io,
    stt,
    tts,
)
from livekit.agents.inference.llm import ReasoningEffort
from livekit.plugins import noise_cancellation, silero

import call_reference
import interview
import line_guard
import live
import navigator
import prompts
import report
from dispatch import load_sample_spec, parse_dispatch
from models import tool_calling_llm
from navigator import NavigatorAgent
from recording import start_recording
from report import on_session_end as save_session_report
from takeover import Takeover
from tracing import setup_langfuse
from voices import tts_chain

logger = logging.getLogger(__name__)

PRIMARY_LLM = "openai/gpt-6-sol"
PRIMARY_LLM_REASONING: Final = "none"
FALLBACK_LLM = navigator.NAVIGATOR_FALLBACK_LLM


def primary_llm(
    model: str = PRIMARY_LLM,
    reasoning: ReasoningEffort | NotGiven = PRIMARY_LLM_REASONING,
) -> llm.LLM:
    if isinstance(reasoning, NotGiven):
        return inference.LLM(model=model)
    return tool_calling_llm(model, reasoning)


PAYER_IDENTITY = "payer"
RINGING_TIMEOUT_S = 45
DIAL_ATTEMPTS = 4
REFUSED_BEFORE_RINGING_S = 5.0
REDIAL_WAIT_S = (2.0, 8.0)
TRUNK_REFUSED_SIP_STATUS = 503
SIP_CALL_STATUS_ATTRIBUTE = "sip.callStatus"
SIP_CALL_ENDED = "hangup"
PAYER_ALREADY_ON_CALL = "payer already on the call"
PAYER_LEFT = "payer left the call"
ROOM_KEPT = "room_kept"
DEFAULT_MAX_CALLS_PER_WORKER = 12


def max_calls_per_worker(value: str | None) -> int:
    if value is None or not value.strip():
        return DEFAULT_MAX_CALLS_PER_WORKER
    try:
        limit = int(value)
    except ValueError:
        raise RuntimeError("MAX_CALLS_PER_WORKER must be a whole number") from None
    if limit < 1:
        raise RuntimeError("MAX_CALLS_PER_WORKER must be at least 1")
    return limit


class CallsPerWorker:
    def __init__(self, limit: int, running_job_ids: Callable[[], Iterable[str]]):
        self.limit = limit
        self._running_job_ids = running_job_ids
        self._accepting: set[str] = set()

    def calls_on_worker(self) -> int:
        return len(set(self._running_job_ids()) | self._accepting)

    def _full(self) -> bool:
        try:
            calls = self.calls_on_worker()
        except Exception as exc:
            logger.error(
                "Could not count this worker's calls (%s); taking the job",
                type(exc).__name__,
            )
            return False
        if calls < self.limit:
            return False
        logger.warning(
            "Worker already holds %d calls (limit %d); passing the job to another worker",
            calls,
            self.limit,
        )
        return True

    async def __call__(self, request: JobRequest) -> None:
        if self._full():
            # External: LiveKit's reject(terminate=True) ends the job; False offers it to another worker.
            await request.reject(terminate=False)
            return
        self._accepting.add(request.id)
        try:
            await request.accept()
        finally:
            self._accepting.discard(request.id)


load_dotenv(override=True)

VOICE_CALL_AGENT_NAME = getenv("VOICE_CALL_AGENT_NAME", "voice-agent").strip()
if not VOICE_CALL_AGENT_NAME:
    raise RuntimeError("VOICE_CALL_AGENT_NAME must not be blank for the worker")
SIP_CALL_LIMIT_S = (
    line_guard.MAX_CALL_MINUTES + line_guard.SIP_LIMIT_MARGIN_MINUTES
) * 60
server = AgentServer(session_end_timeout=60, shutdown_process_timeout=60)
call_limit = CallsPerWorker(
    max_calls_per_worker(getenv("MAX_CALLS_PER_WORKER")),
    lambda: [running.job.id for running in server.active_jobs],
)


async def on_session_end(ctx: JobContext) -> None:
    if not ctx.is_fake_job() and not getattr(ctx, ROOM_KEPT, False):
        try:
            async with asyncio.timeout(10):
                await ctx.delete_room()
        except Exception:
            logger.error("Call room cleanup failed; continuing with session report")
    await save_session_report(ctx)


@server.rtc_session(
    agent_name=VOICE_CALL_AGENT_NAME,
    on_request=call_limit,
    on_session_end=on_session_end,
)
async def entrypoint(ctx: JobContext):
    if ctx.is_fake_job() and not ctx.job.metadata:
        spec = load_sample_spec()
        payer_phone = None
    else:
        spec = parse_dispatch(ctx.job.metadata)
        payer_phone = spec.payer_phone_number

    if payer_phone:
        await ctx.connect()
        if payer_already_on_call(ctx.room):
            leave_live_call(ctx)
            return

    prompts.instructions(navigator.PROMPT, spec)
    prompts.instructions(interview.PROMPT, spec)
    prompts.instructions(call_reference.PROMPT, spec)

    trace_provider = setup_langfuse(session_id=ctx.room.name)
    if trace_provider is not None:

        async def flush_traces():
            await asyncio.to_thread(trace_provider.force_flush)

        ctx.add_shutdown_callback(flush_traces)

    logger.info("Starting call session")

    session: AgentSession = AgentSession(
        # External: LiveKit's FallbackAdapter switches only on provider errors (timeouts, 4xx/5xx, drops).
        llm=llm.FallbackAdapter(
            [
                primary_llm(),
                inference.LLM(model=FALLBACK_LLM),
            ]
        ),
        stt=stt.FallbackAdapter(
            [
                inference.STT.from_model_string("deepgram/flux-general-en"),
                inference.STT.from_model_string("assemblyai/universal-streaming:en"),
            ]
        ),
        tts=tts.FallbackAdapter(tts_chain(spec.tts_voice_id)),
        stt_context_options=STTContextOptions(
            keyterms=[spec.member_name, spec.caller_first_name],
        ),
        vad=silero.VAD.load(min_silence_duration=0.25),
        turn_handling=TurnHandlingOptions(
            turn_detection=inference.TurnDetector(),
            endpointing={
                "max_delay": 1.5,
            },
            preemptive_generation={
                "enabled": True,
                "preemptive_tts": True,
            },
        ),
    )

    spoken: live.SpokenLines | None = None
    if payer_phone:
        await start_recording(ctx)
        lines = live.LiveLines(ctx.room)
        setattr(ctx, live.CONTEXT_KEY, lines)
        lines.follow(session)
        await lines.start(since=time.time())
        ctx.add_shutdown_callback(lines.aclose)
        spoken = live.SpokenLines(lines)

    started = asyncio.create_task(
        session.start(
            agent=NavigatorAgent(spec=spec),
            room=ctx.room,
            room_options=room_io.RoomOptions(
                participant_identity=PAYER_IDENTITY if payer_phone else NOT_GIVEN,
                audio_input=room_io.AudioInputOptions(
                    noise_cancellation=noise_cancellation.BVCTelephony(),
                ),
                text_output=room_io.TextOutputOptions(next_in_chain=spoken),
            ),
        )
    )
    if not payer_phone:
        await started
        return

    if not await dial(ctx, payer_phone):
        return
    guard_line(ctx, session)
    await started
    if PAYER_IDENTITY not in ctx.room.remote_participants:
        logger.error("Payer answered but left the room before the session linked")
        ctx.shutdown(reason="payer left before the session linked")
        return
    end_when_the_payer_leaves(ctx)
    let_people_take_the_call(ctx, session)


def end_when_the_payer_leaves(ctx: JobContext) -> None:
    def on_left(participant: rtc.RemoteParticipant) -> None:
        if participant.identity == PAYER_IDENTITY:
            logger.info("Ending the call: %s", PAYER_LEFT)
            ctx.shutdown(reason=PAYER_LEFT)

    ctx.room.on("participant_disconnected", on_left)


def let_people_take_the_call(ctx: JobContext, session: AgentSession) -> None:
    takeover = Takeover(ctx.room, session)
    takeover.start()

    async def stop() -> None:
        takeover.stop()

    ctx.add_shutdown_callback(stop)


def guard_line(ctx: JobContext, session: AgentSession) -> None:
    watch = asyncio.create_task(
        line_guard.hang_up_when_due(ctx, session, line_guard.LineGuard())
    )
    watch.add_done_callback(line_guard.report_failure)

    async def stop_watching() -> None:
        watch.cancel()

    ctx.add_shutdown_callback(stop_watching)


def payer_already_on_call(room: rtc.Room) -> bool:
    return any(
        participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP
        and participant.attributes.get(SIP_CALL_STATUS_ATTRIBUTE) != SIP_CALL_ENDED
        for participant in room.remote_participants.values()
    )


def another_agent_on_call(room: rtc.Room) -> bool:
    return any(
        participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT
        for participant in room.remote_participants.values()
    )


def leave_live_call(ctx: JobContext) -> None:
    if another_agent_on_call(ctx.room):
        logger.error("A payer call in this room still has its agent; leaving it alone")
        setattr(ctx, ROOM_KEPT, True)
        report.skip_report(ctx)
    else:
        logger.error("A payer call in this room has no agent; hanging it up")
        report.mark_left_live_call(ctx, PAYER_ALREADY_ON_CALL)
    ctx.shutdown(reason=PAYER_ALREADY_ON_CALL)


_SERVER_ERROR_CODES = frozenset(
    value for name, value in vars(api.ServerErrorCode).items() if name.isupper()
)


def _dial_failure_code(exc: api.ServerError) -> str:
    sip = exc.sip_status_code if isinstance(exc, api.SipCallError) else None
    if sip is not None and 100 <= sip <= 699:
        return f"sip_{sip}"
    return exc.code if exc.code in _SERVER_ERROR_CODES else "unknown"


def _trunk_refused(exc: api.ServerError, elapsed_s: float) -> bool:
    return (
        isinstance(exc, api.SipCallError)
        and exc.sip_status_code == TRUNK_REFUSED_SIP_STATUS
        and elapsed_s < REFUSED_BEFORE_RINGING_S
    )


async def dial(ctx: JobContext, payer_phone: str) -> bool:
    trunk = getenv("SIP_TRUNK_ID")
    if not trunk:
        raise RuntimeError("SIP_TRUNK_ID is not set; the agent cannot dial")

    code = "unknown"
    for attempt in range(1, DIAL_ATTEMPTS + 1):
        if attempt > 1:
            await asyncio.sleep(random.uniform(*REDIAL_WAIT_S))
            if not ctx.room.isconnected():
                logger.error("Room closed while waiting to redial")
                ctx.shutdown(reason="dial failed: room closed")
                return False
        started = time.monotonic()
        try:
            await ctx.api.sip.create_sip_participant(
                api.CreateSIPParticipantRequest(
                    sip_trunk_id=trunk,
                    sip_call_to=payer_phone,
                    room_name=ctx.room.name,
                    participant_identity=PAYER_IDENTITY,
                    wait_until_answered=True,
                    ringing_timeout=duration_pb2.Duration(seconds=RINGING_TIMEOUT_S),
                    max_call_duration=duration_pb2.Duration(seconds=SIP_CALL_LIMIT_S),
                )
            )
        except api.ServerError as exc:
            code = _dial_failure_code(exc)
            if _trunk_refused(exc, time.monotonic() - started):
                logger.warning(
                    "Trunk refused the dial (%s), attempt %d of %d",
                    code,
                    attempt,
                    DIAL_ATTEMPTS,
                )
                continue
            logger.error("Dial failed: %s", code)
            ctx.shutdown(reason=f"dial failed: {code}")
            return False
        except TimeoutError:
            logger.error("Dial timed out waiting on the API")
            ctx.shutdown(reason="dial failed: request timeout")
            return False
        except Exception as exc:
            logger.error("Dial failed reaching the API: %s", type(exc).__name__)
            ctx.shutdown(reason="dial failed: transport")
            return False
        report.mark_answered(ctx)
        return True
    logger.error("Dial failed: %s", code)
    ctx.shutdown(reason=f"dial failed: {code}")
    return False


if __name__ == "__main__":
    agents.cli.run_app(server)
