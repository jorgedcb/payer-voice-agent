import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from livekit import rtc

import agent
from dispatch import sample_spec

WATCHER = "person-synthetic-watch"


class Room:
    name = "synthetic-call"

    def __init__(self) -> None:
        self.remote_participants: dict[str, SimpleNamespace] = {}
        self.local_participant = SimpleNamespace(set_attributes=AsyncMock())
        self._handlers: dict[str, list] = {}

    def isconnected(self) -> bool:
        return True

    def on(self, event: str, handler) -> None:
        self._handlers.setdefault(event, []).append(handler)

    def off(self, event: str, handler) -> None:
        self._handlers[event].remove(handler)

    def join(self, identity: str, kind: int) -> None:
        self.remote_participants[identity] = SimpleNamespace(
            identity=identity, kind=kind, attributes={}, track_publications={}
        )

    def leave(self, identity: str) -> None:
        left = self.remote_participants.pop(identity)
        for handler in list(self._handlers.get("participant_disconnected", [])):
            handler(left)


@pytest.fixture
async def answered_call(monkeypatch) -> SimpleNamespace:
    room = Room()

    async def answer(_request) -> None:
        room.join(agent.PAYER_IDENTITY, rtc.ParticipantKind.PARTICIPANT_KIND_SIP)

    for models in ("inference", "llm", "noise_cancellation", "silero", "stt", "tts"):
        monkeypatch.setattr(agent, models, MagicMock())
    session = MagicMock(start=AsyncMock())
    monkeypatch.setattr(agent, "AgentSession", Mock(return_value=session))
    monkeypatch.setattr(agent, "NavigatorAgent", Mock())
    monkeypatch.setattr(agent, "primary_llm", Mock())
    monkeypatch.setattr(agent, "tts_chain", Mock())
    monkeypatch.setattr(agent, "setup_langfuse", Mock(return_value=None))
    monkeypatch.setattr(agent, "start_recording", AsyncMock())
    monkeypatch.setattr(agent, "guard_line", Mock())
    monkeypatch.setattr(
        agent.live,
        "LiveLines",
        Mock(return_value=MagicMock(start=AsyncMock(), aclose=AsyncMock())),
    )
    monkeypatch.setattr(agent.room_io, "RoomOptions", Mock())
    monkeypatch.setattr(agent.room_io, "AudioInputOptions", Mock())
    monkeypatch.setattr(agent.room_io, "TextOutputOptions", Mock())
    monkeypatch.setenv("SIP_TRUNK_ID", "synthetic-trunk")

    spec = sample_spec().model_copy(update={"payer_phone_number": "+12025550100"})
    ctx = SimpleNamespace(
        is_fake_job=lambda: False,
        job=SimpleNamespace(metadata=json.dumps(spec.model_dump(mode="json"))),
        connect=AsyncMock(),
        room=room,
        shutdown=Mock(),
        add_shutdown_callback=Mock(),
        api=SimpleNamespace(
            sip=SimpleNamespace(create_sip_participant=AsyncMock(side_effect=answer))
        ),
    )
    await agent.entrypoint(ctx)
    ctx.shutdown.assert_not_called()
    room.join(WATCHER, rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD)
    return ctx


async def test_the_call_ends_when_the_payer_hangs_up_while_a_page_watches(
    answered_call,
) -> None:
    answered_call.room.leave(agent.PAYER_IDENTITY)
    assert WATCHER in answered_call.room.remote_participants
    answered_call.shutdown.assert_called_once_with(reason="payer left the call")


async def test_a_page_that_stops_watching_does_not_end_the_call(answered_call) -> None:
    answered_call.room.leave(WATCHER)
    answered_call.shutdown.assert_not_called()
