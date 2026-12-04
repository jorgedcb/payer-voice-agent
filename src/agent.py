import asyncio
import logging
from os import getenv
from typing import Final

from dotenv import load_dotenv
from google.protobuf import duration_pb2
from livekit import agents, api
from livekit.agents import (
    NOT_GIVEN,
    AgentServer,
    AgentSession,
    JobContext,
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
import navigator
import prompts
import report
from dispatch import load_sample_spec, parse_dispatch
from models import tool_calling_llm
from navigator import NavigatorAgent
from recording import start_recording
from report import on_session_end as save_session_report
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


load_dotenv(override=True)

VOICE_CALL_AGENT_NAME = getenv("VOICE_CALL_AGENT_NAME", "voice-agent").strip()
if not VOICE_CALL_AGENT_NAME:
    raise RuntimeError("VOICE_CALL_AGENT_NAME must not be blank for the worker")
server = AgentServer(session_end_timeout=60, shutdown_process_timeout=60)


async def on_session_end(ctx: JobContext) -> None:
    if not ctx.is_fake_job():
        try:
            async with asyncio.timeout(10):
                await ctx.delete_room()
        except Exception:
            logger.error("Call room cleanup failed; continuing with session report")
    await save_session_report(ctx)


@server.rtc_session(agent_name=VOICE_CALL_AGENT_NAME, on_session_end=on_session_end)
async def entrypoint(ctx: JobContext):
    if ctx.is_fake_job() and not ctx.job.metadata:
        spec = load_sample_spec()
        payer_phone = None
    else:
        spec = parse_dispatch(ctx.job.metadata)
        payer_phone = spec.payer_phone_number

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

    if payer_phone:
        await ctx.connect()
        await start_recording(ctx)

    started = asyncio.create_task(
        session.start(
            agent=NavigatorAgent(spec=spec),
            room=ctx.room,
            room_options=room_io.RoomOptions(
                participant_identity=PAYER_IDENTITY if payer_phone else NOT_GIVEN,
                audio_input=room_io.AudioInputOptions(
                    noise_cancellation=noise_cancellation.BVCTelephony(),
                ),
            ),
        )
    )
    if not payer_phone:
        await started
        return

    if not await dial(ctx, payer_phone):
        return
    await started
    if PAYER_IDENTITY not in ctx.room.remote_participants:
        logger.error("Payer answered but left the room before the session linked")
        ctx.shutdown(reason="payer left before the session linked")


async def dial(ctx: JobContext, payer_phone: str) -> bool:
    trunk = getenv("SIP_TRUNK_ID")
    if not trunk:
        raise RuntimeError("SIP_TRUNK_ID is not set; the agent cannot dial")

    try:
        await ctx.api.sip.create_sip_participant(
            api.CreateSIPParticipantRequest(
                sip_trunk_id=trunk,
                sip_call_to=payer_phone,
                room_name=ctx.room.name,
                participant_identity=PAYER_IDENTITY,
                wait_until_answered=True,
                ringing_timeout=duration_pb2.Duration(seconds=RINGING_TIMEOUT_S),
            )
        )
    except api.ServerError as exc:
        sip = exc.sip_status_code if isinstance(exc, api.SipCallError) else None
        allowed = {
            value for name, value in vars(api.ServerErrorCode).items() if name.isupper()
        }
        code = exc.code if exc.code in allowed else "unknown"
        if sip is not None and 100 <= sip <= 699:
            code = f"sip_{sip}"
        logger.error("Dial failed: %s", code)
        ctx.shutdown(reason=f"dial failed: {code}")
        return False
    except TimeoutError:
        logger.error("Dial timed out waiting on the API")
        ctx.shutdown(reason="dial failed: request timeout")
        return False
    report.mark_answered(ctx)
    return True


if __name__ == "__main__":
    agents.cli.run_app(server)
