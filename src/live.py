import asyncio
import json
import logging
import time
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, replace
from typing import Final, Literal

from livekit import rtc
from livekit.agents import (
    AgentSession,
    ConversationItemAddedEvent,
    UserInputTranscribedEvent,
    io,
)
from livekit.agents.job import get_job_context

logger = logging.getLogger(__name__)

LIVE_ATTRIBUTE: Final = "call.live"
LINES_TOPIC: Final = "call.lines"
KEYS_TOGETHER_S: Final = 4.0
# External: LiveKit carries at most 15 KiB of user data in one reliable packet.
MAX_PACKET_BYTES: Final = 14_000
MAX_LINE_CHARS: Final = 3_000
SEND_TIMEOUT_S: Final = 5.0
SEND_EVERY_S: Final = 0.2
ANNOUNCE_TIMEOUT_S: Final = 5.0
ANNOUNCE_AGAIN_S: Final = 2.0

CONTEXT_KEY: Final = "live_lines"

Speaker = Literal["payer", "agent", "person", "keys", "hold", "handover"]
MARKED_CHANGES: Final[dict[str, Speaker]] = {
    "hold_agent": "hold",
    "handover_agent": "handover",
}


@dataclass(frozen=True)
class Line:
    id: str
    who: Speaker
    text: str
    at: float
    final: bool


def packets(lines: Iterable[Line]) -> Iterator[str]:
    batch: list[str] = []
    size = 0
    for line in lines:
        written = json.dumps(asdict(line), ensure_ascii=False)
        weight = len(written.encode("utf-8")) + 1
        if batch and size + weight > MAX_PACKET_BYTES:
            yield f'{{"lines":[{",".join(batch)}]}}'
            batch, size = [], 0
        batch.append(written)
        size += weight
    if batch:
        yield f'{{"lines":[{",".join(batch)}]}}'


class LiveLines:
    def __init__(self, room: rtc.Room) -> None:
        self._room = room
        self._lines: dict[str, Line] = {}
        self._open: dict[Speaker, str] = {}
        self._unsent: dict[str, Line] = {}
        self._arrived: list[str] = []
        self._news = asyncio.Event()
        self._sending: asyncio.Task[None] | None = None
        self._announcing: asyncio.Task[None] | None = None
        self._keys = ""
        self._keyed_at = 0.0

    @property
    def lines(self) -> list[Line]:
        return list(self._lines.values())

    async def start(self, *, since: float) -> None:
        self._sending = asyncio.create_task(self._send())
        self._announcing = asyncio.create_task(self._announce(since))
        self._room.on("participant_active", self._catch_up)
        self._room.on("sip_dtmf_received", self._person_pressed)

    async def _announce(self, since: float) -> None:
        while True:
            try:
                async with asyncio.timeout(ANNOUNCE_TIMEOUT_S):
                    await self._room.local_participant.set_attributes(
                        {LIVE_ATTRIBUTE: f"{since:.3f}"}
                    )
                return
            except Exception as exc:
                logger.warning("Could not announce live lines: %s", type(exc).__name__)
            await asyncio.sleep(ANNOUNCE_AGAIN_S)

    async def aclose(self) -> None:
        self._room.off("participant_active", self._catch_up)
        self._room.off("sip_dtmf_received", self._person_pressed)
        for task in (self._sending, self._announcing):
            if task is not None:
                task.cancel()
        self._sending = self._announcing = None

    def follow(self, session: AgentSession) -> None:
        session.on("user_input_transcribed", self._payer_said)
        session.on("conversation_item_added", self._handed_over)

    def hear(self, who: Speaker, text: str, *, final: bool) -> None:
        text = text.strip()[:MAX_LINE_CHARS]
        opened = self._lines.get(self._open.get(who, ""))
        if opened is None:
            if not text:
                return
            opened = Line(uuid.uuid4().hex[:12], who, text, time.time(), final)
        line = replace(opened, text=text or opened.text, final=final)
        if final:
            self._open.pop(who, None)
        else:
            self._open[who] = line.id
        self._keep(line)

    def _keep(self, line: Line) -> None:
        if self._lines.get(line.id) == line:
            return
        self._lines[line.id] = self._unsent[line.id] = line
        self._news.set()

    def settle(self, who: Speaker) -> None:
        if who in self._open:
            self.hear(who, "", final=True)

    def _payer_said(self, event: UserInputTranscribedEvent) -> None:
        self.hear("payer", event.transcript, final=event.is_final)

    def pressed(self, key: str) -> None:
        now = time.time()
        keyed = self._lines.get(self._keys)
        if keyed is None or now - self._keyed_at > KEYS_TOGETHER_S:
            keyed = Line(uuid.uuid4().hex[:12], "keys", key, now, True)
        else:
            keyed = replace(keyed, text=f"{keyed.text} {key}"[:MAX_LINE_CHARS])
        self._keys, self._keyed_at = keyed.id, now
        self._keep(keyed)

    def _person_pressed(self, dtmf: rtc.SipDTMF) -> None:
        sender = dtmf.participant
        standard = rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD
        if sender is not None and sender.kind == standard and dtmf.digit:
            self.pressed(dtmf.digit)

    def _handed_over(self, event: ConversationItemAddedEvent) -> None:
        item = event.item
        if item.type != "agent_handoff":
            return
        if (change := MARKED_CHANGES.get(item.new_agent_id)) is not None:
            self.settle("agent")
            self.hear(change, change, final=True)

    def _catch_up(self, participant: rtc.RemoteParticipant) -> None:
        if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD:
            self._arrived.append(participant.identity)
            self._news.set()

    async def _send(self) -> None:
        while True:
            await self._news.wait()
            self._news.clear()
            arrived, self._arrived = self._arrived, []
            unsent, self._unsent = list(self._unsent.values()), {}
            if arrived:
                await self._publish(self.lines, arrived)
            if unsent:
                await self._publish(unsent, [])
            await asyncio.sleep(SEND_EVERY_S)

    async def _publish(self, lines: list[Line], to: list[str]) -> None:
        for packet in packets(lines):
            try:
                async with asyncio.timeout(SEND_TIMEOUT_S):
                    await self._room.local_participant.publish_data(
                        packet,
                        topic=LINES_TOPIC,
                        destination_identities=to,
                    )
            except Exception as exc:
                logger.warning("Could not send the live lines: %s", type(exc).__name__)


def live_lines() -> LiveLines | None:
    try:
        return getattr(get_job_context(), CONTEXT_KEY, None)
    except RuntimeError:
        return None


class SpokenLines(io.TextOutput):
    def __init__(self, live: LiveLines) -> None:
        super().__init__(label="LiveLines", next_in_chain=None)
        self._live = live
        self._said = ""

    async def capture_text(self, text: str) -> None:
        self._said += text
        self._live.hear("agent", self._said, final=False)

    def flush(self) -> None:
        self._said = ""
        self._live.settle("agent")
