import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import Final

from livekit import rtc
from livekit.agents import Agent, AgentSession, AgentTask, StopResponse, llm, stt
from livekit.agents.job import get_job_context

from live import live_lines

logger = logging.getLogger(__name__)

PHASE_ATTRIBUTE: Final = "call.phase"
PERSON_ATTRIBUTE: Final = "call.person"
OPENING_ATTRIBUTE: Final = "call.opening"
TAKES_ATTRIBUTE: Final = "call.takes"
REFUSED_ATTRIBUTE: Final = "call.refused"
TAKES_NOW: Final = "now"
PERSON_PHASE: Final = "person"
INTERVIEW_PHASE: Final = "interview"
CLOSING_PHASE: Final = "closing"
MAX_OPENING_CHARS: Final = 600
ANNOUNCE_TIMEOUT_S: Final = 5.0
PERSON_LEFT: Final = "person left the call"
PERSON_LEFT_GRACE_S: Final = 15.0
PERSON_AUDIO_HZ: Final = 16000


def call_room() -> rtc.Room | None:
    try:
        room = get_job_context().room
    except RuntimeError:
        return None
    return room if room.isconnected() else None


async def announce_phase(phase: str, **more: str) -> None:
    await announce({PHASE_ATTRIBUTE: phase, **more})


async def announce(attributes: dict[str, str]) -> None:
    room = call_room()
    if room is None:
        return
    try:
        async with asyncio.timeout(ANNOUNCE_TIMEOUT_S):
            await room.local_participant.set_attributes(attributes)
    except Exception as exc:
        logger.warning(
            "Could not publish where the call stands: %s", type(exc).__name__
        )


def person_on_call(room: rtc.Room | None) -> rtc.RemoteParticipant | None:
    if room is None:
        return None
    people = [
        participant
        for participant in room.remote_participants.values()
        if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD
        and _has_a_microphone(participant)
    ]
    return people[-1] if people else None


def person_taking_the_call(room: rtc.Room | None) -> rtc.RemoteParticipant | None:
    if room is None:
        return None
    return next(
        (
            participant
            for participant in room.remote_participants.values()
            if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD
            and participant.attributes.get(TAKES_ATTRIBUTE) == TAKES_NOW
            and _has_a_microphone(participant)
        ),
        None,
    )


def _has_a_microphone(participant: rtc.RemoteParticipant) -> bool:
    return any(
        publication.source == rtc.TrackSource.SOURCE_MICROPHONE
        for publication in participant.track_publications.values()
    )


async def transcribe(
    person: rtc.RemoteParticipant,
    model: stt.STT,
    heard: Callable[[str], None],
    hearing: Callable[[str], None] | None = None,
) -> None:
    audio = rtc.AudioStream.from_participant(
        participant=person,
        track_source=rtc.TrackSource.SOURCE_MICROPHONE,
        sample_rate=PERSON_AUDIO_HZ,
        num_channels=1,
    )
    stream = model.stream()

    async def feed() -> None:
        async for event in audio:
            stream.push_frame(event.frame)
        stream.end_input()

    feeding = asyncio.create_task(feed())
    try:
        async for event in stream:
            text = event.alternatives[0].text.strip() if event.alternatives else ""
            if not text:
                continue
            if event.type == stt.SpeechEventType.FINAL_TRANSCRIPT:
                heard(text)
            elif event.type == stt.SpeechEventType.INTERIM_TRANSCRIPT and hearing:
                hearing(text)
    finally:
        feeding.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await feeding
        with contextlib.suppress(Exception):
            await stream.aclose()
        with contextlib.suppress(Exception):
            await audio.aclose()


def _report_failure(task: asyncio.Task[None]) -> None:
    if task.cancelled() or (exc := task.exception()) is None:
        return
    logger.error("Stopped transcribing the person on the call: %s", type(exc).__name__)


class HandoverAgent(Agent):
    def __init__(
        self,
        *,
        person: str,
        opening_heard: str,
        chat_ctx: llm.ChatContext | None = None,
        speech_to_text: stt.STT | None = None,
        left_grace_s: float = PERSON_LEFT_GRACE_S,
    ) -> None:
        super().__init__(
            instructions="A person on the call talks with the representative.",
            chat_ctx=chat_ctx,
            llm=None,
            tts=None,
        )
        self._person = person
        self._opening_heard = opening_heard.strip()[:MAX_OPENING_CHARS]
        self._speech_to_text = speech_to_text
        self._left_grace_s = left_grace_s
        self._room: rtc.Room | None = None
        self._call: AgentSession | None = None
        self._listening: asyncio.Task[None] | None = None
        self._leaving: asyncio.Task[None] | None = None

    @property
    def person(self) -> str:
        return self._person

    async def on_enter(self) -> None:
        logger.info("A person on the call takes it from here")
        self._call = self.session
        await announce_phase(
            PERSON_PHASE,
            **{PERSON_ATTRIBUTE: self._person, OPENING_ATTRIBUTE: self._opening_heard},
        )
        self._room = call_room()
        if self._room is None:
            return
        self._room.on("participant_connected", self._on_joined)
        self._room.on("participant_disconnected", self._on_left)
        if self._person in self._room.remote_participants:
            self._listen()
        else:
            self._wait_for_return()

    async def on_exit(self) -> None:
        if self._room is not None:
            self._room.off("participant_connected", self._on_joined)
            self._room.off("participant_disconnected", self._on_left)
        for task in (self._listening, self._leaving):
            if task is not None:
                task.cancel()

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        self.session.history.insert(new_message)
        raise StopResponse()

    def _saying(self, text: str) -> None:
        if (live := live_lines()) is not None:
            live.hear("person", text, final=False)

    def _said(self, text: str) -> None:
        if (live := live_lines()) is not None:
            live.hear("person", text, final=True)
        if self._call is not None:
            self._call.history.add_message(
                role="assistant", content=text, created_at=time.time()
            )

    def _listen(self) -> None:
        if self._room is None or self._call is None:
            return
        person = self._room.remote_participants.get(self._person)
        model = self._speech_to_text or self._call.stt
        if person is None or model is None:
            return
        if self._listening is not None:
            self._stop_listening()
        self._listening = asyncio.create_task(
            transcribe(person, model, self._said, self._saying)
        )
        self._listening.add_done_callback(_report_failure)

    def _stop_listening(self) -> None:
        if self._listening is not None:
            self._listening.cancel()
            self._listening = None
        if (live := live_lines()) is not None:
            live.settle("person")

    def _wait_for_return(self) -> None:
        if self._leaving is None or self._leaving.done():
            self._leaving = asyncio.create_task(self._end_unless_back())

    def _on_joined(self, participant: rtc.RemoteParticipant) -> None:
        if participant.identity != self._person:
            return
        if self._leaving is not None:
            self._leaving.cancel()
            self._leaving = None
        self._listen()

    def _on_left(self, participant: rtc.RemoteParticipant) -> None:
        if participant.identity != self._person:
            return
        self._stop_listening()
        self._wait_for_return()

    async def _end_unless_back(self) -> None:
        await asyncio.sleep(self._left_grace_s)
        logger.warning("Hanging up: %s", PERSON_LEFT)
        get_job_context().shutdown(reason=PERSON_LEFT)


class Takeover:
    def __init__(self, room: rtc.Room, session: AgentSession) -> None:
        self._room = room
        self._session = session
        self._refusing: set[asyncio.Task[None]] = set()
        self._refused = ""

    def start(self) -> None:
        self._room.on("participant_connected", self._check)
        self._room.on("participant_attributes_changed", self._check)
        self._room.on("track_published", self._check)
        self._room.on("participant_disconnected", self._forget)
        self._session.on("conversation_item_added", self._check)
        self._check()

    def stop(self) -> None:
        self._room.off("participant_connected", self._check)
        self._room.off("participant_attributes_changed", self._check)
        self._room.off("track_published", self._check)
        self._room.off("participant_disconnected", self._forget)
        self._session.off("conversation_item_added", self._check)

    def _check(self, *_event: object) -> None:
        person = person_taking_the_call(self._room)
        if person is None:
            return
        agent = self._session.current_agent
        if isinstance(agent, HandoverAgent):
            if agent.person != person.identity:
                self._refuse(person.identity)
            return
        if isinstance(agent, AgentTask) or getattr(agent, "closing", False):
            self._refuse(person.identity)
            return
        logger.info("A person takes the call from the agent")
        if (step_aside := getattr(agent, "step_aside", None)) is not None:
            step_aside()
        self._session.interrupt(force=True)
        self._session.update_agent(
            HandoverAgent(
                person=person.identity, opening_heard=self._last_heard(), chat_ctx=None
            )
        )

    def _last_heard(self) -> str:
        return next(
            (
                item.text_content or ""
                for item in reversed(self._session.history.items)
                if item.type == "message" and item.role == "user"
            ),
            "",
        )

    def _forget(self, participant: rtc.RemoteParticipant) -> None:
        if participant.identity == self._refused:
            self._refuse("")

    def _refuse(self, identity: str) -> None:
        self._refused = identity
        task = asyncio.create_task(announce({REFUSED_ATTRIBUTE: identity}))
        self._refusing.add(task)
        task.add_done_callback(self._refusing.discard)
