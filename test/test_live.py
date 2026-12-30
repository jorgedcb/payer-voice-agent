import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit import rtc
from livekit.agents import (
    ConversationItemAddedEvent,
    UserInputTranscribedEvent,
    llm,
)

import live
from live import LiveLines, SpokenLines

BROWSER = "person-synthetic"


class Room:
    def __init__(self) -> None:
        self.local_participant = SimpleNamespace(
            set_attributes=AsyncMock(), publish_data=AsyncMock()
        )
        self.handlers: dict[str, list] = {}

    def on(self, event: str, handler) -> None:
        self.handlers.setdefault(event, []).append(handler)

    def off(self, event: str, handler) -> None:
        self.handlers[event].remove(handler)

    def becomes_active(self, identity: str, kind: int) -> None:
        for handler in self.handlers.get("participant_active", []):
            handler(SimpleNamespace(identity=identity, kind=kind))

    def sent(self) -> list[tuple[list[dict], list[str]]]:
        return [
            (json.loads(call.args[0])["lines"], call.kwargs["destination_identities"])
            for call in self.local_participant.publish_data.await_args_list
        ]


@pytest.fixture
async def on_call(monkeypatch):
    monkeypatch.setattr(live, "SEND_EVERY_S", 0)
    room = Room()
    lines = LiveLines(room)
    await lines.start(since=1_750_000_000.5)
    yield SimpleNamespace(room=room, lines=lines)
    await lines.aclose()


async def delivered() -> None:
    await asyncio.sleep(0.01)


def heard(lines: LiveLines) -> list[tuple[str, str, bool]]:
    return [(line.who, line.text, line.final) for line in lines.lines]


async def test_the_call_announces_that_it_sends_live_lines(on_call) -> None:
    await delivered()
    on_call.room.local_participant.set_attributes.assert_awaited_once_with(
        {"call.live": "1750000000.500"}
    )


async def test_a_failed_announcement_does_not_stop_the_call(caplog) -> None:
    room = Room()
    room.local_participant.set_attributes.side_effect = RuntimeError("synthetic detail")
    lines = LiveLines(room)
    await lines.start(since=1.0)
    await delivered()
    await lines.aclose()
    assert "RuntimeError" in caplog.text
    assert "synthetic detail" not in caplog.text


async def test_an_announcement_that_failed_is_made_again(monkeypatch) -> None:
    monkeypatch.setattr(live, "ANNOUNCE_AGAIN_S", 0)
    room = Room()
    announced = room.local_participant.set_attributes
    announced.side_effect = [RuntimeError("synthetic"), TimeoutError(), None]
    lines = LiveLines(room)
    await lines.start(since=1.0)
    await delivered()
    await lines.aclose()
    assert announced.await_count == 3


async def test_a_line_grows_while_it_is_said_and_then_settles(on_call) -> None:
    for transcript, final in (
        ("Thank you", False),
        ("Thank you for calling", False),
        ("Thank you for calling.", True),
        ("How can I help?", True),
    ):
        on_call.lines._payer_said(
            UserInputTranscribedEvent(transcript=transcript, is_final=final)
        )
        await delivered()

    assert heard(on_call.lines) == [
        ("payer", "Thank you for calling.", True),
        ("payer", "How can I help?", True),
    ]
    sent = [lines[0] for lines, _to in on_call.room.sent()]
    assert [line["text"] for line in sent] == [
        "Thank you",
        "Thank you for calling",
        "Thank you for calling.",
        "How can I help?",
    ]
    assert len({line["id"] for line in sent[:3]}) == 1
    assert sent[3]["id"] != sent[0]["id"]
    assert all(to == [] for _lines, to in on_call.room.sent())


async def test_a_long_line_is_sent_as_it_stands_and_not_once_per_word(
    on_call, monkeypatch
) -> None:
    monkeypatch.setattr(live, "SEND_EVERY_S", 0.05)
    spoken = SpokenLines(on_call.lines)
    for _ in range(live.MAX_LINE_CHARS // 5 + 50):
        await spoken.capture_text("word ")
    await delivered()
    assert len(on_call.room.sent()) == 1
    await spoken.capture_text("past the limit")
    await asyncio.sleep(0.1)
    assert len(on_call.room.sent()) == 1

    spoken.flush()
    await delivered()
    [_first, ([line], _to)] = on_call.room.sent()
    assert (len(line["text"]), line["final"]) == (live.MAX_LINE_CHARS, True)


async def test_two_people_talking_at_once_keep_their_own_lines(on_call) -> None:
    on_call.lines.hear("payer", "The deduct", final=False)
    on_call.lines.hear("person", "Sorry", final=False)
    on_call.lines.hear("payer", "The deductible is met.", final=True)
    on_call.lines.hear("person", "Sorry, go on.", final=True)
    assert heard(on_call.lines) == [
        ("payer", "The deductible is met.", True),
        ("person", "Sorry, go on.", True),
    ]


async def test_silence_adds_no_line(on_call) -> None:
    on_call.lines.hear("payer", "   ", final=False)
    on_call.lines.hear("payer", "", final=True)
    assert on_call.lines.lines == []


async def test_what_the_agent_says_follows_its_voice(on_call) -> None:
    spoken = SpokenLines(on_call.lines)
    await spoken.capture_text("Hi, this is ")
    await spoken.capture_text("Greta.")
    assert heard(on_call.lines) == [("agent", "Hi, this is Greta.", False)]
    spoken.flush()
    spoken.flush()
    await spoken.capture_text("One more thing.")
    spoken.flush()
    assert heard(on_call.lines) == [
        ("agent", "Hi, this is Greta.", True),
        ("agent", "One more thing.", True),
    ]


async def test_keys_pressed_together_are_one_line_and_later_ones_another(
    on_call, monkeypatch
) -> None:
    now = 1_750_000_000.0
    monkeypatch.setattr(live.time, "time", lambda: now)
    on_call.lines.pressed("2")
    now += 1
    on_call.lines.pressed("#")
    now += live.KEYS_TOGETHER_S + 1
    on_call.lines.pressed("9")
    assert heard(on_call.lines) == [("keys", "2 #", True), ("keys", "9", True)]


async def test_the_keys_a_person_presses_are_a_line_and_the_payers_are_not(
    on_call,
) -> None:
    [handler] = on_call.room.handlers["sip_dtmf_received"]
    for digit, kind in (
        ("1", rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD),
        ("5", rtc.ParticipantKind.PARTICIPANT_KIND_SIP),
    ):
        sender = SimpleNamespace(identity=BROWSER, kind=kind)
        handler(rtc.SipDTMF(code=int(digit), digit=digit, participant=sender))
    handler(rtc.SipDTMF(code=7, digit="7"))
    assert heard(on_call.lines) == [("keys", "1", True)]


async def test_the_call_does_not_wait_for_the_announcement() -> None:
    room = Room()
    room.local_participant.set_attributes.side_effect = lambda _: asyncio.sleep(60)
    lines = LiveLines(room)
    async with asyncio.timeout(1):
        await lines.start(since=1.0)
        await lines.aclose()


async def test_hold_and_the_hand_over_are_marked_where_they_happen(on_call) -> None:
    on_call.lines.hear("agent", "Could you tell me the", final=False)
    for new_agent in ("hold_agent", "interview_agent", "handover_agent"):
        on_call.lines._handed_over(
            ConversationItemAddedEvent(item=llm.AgentHandoff(new_agent_id=new_agent))
        )
    assert heard(on_call.lines) == [
        ("agent", "Could you tell me the", True),
        ("hold", "hold", True),
        ("handover", "handover", True),
    ]


async def test_a_browser_that_opens_late_gets_every_earlier_line(on_call) -> None:
    said = [f"{index}: " + "benefits " * 40 for index in range(120)]
    for text in said:
        on_call.lines.hear("payer", text, final=True)
    await delivered()
    on_call.room.local_participant.publish_data.reset_mock()

    on_call.room.becomes_active(BROWSER, rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD)
    on_call.room.becomes_active("payer", rtc.ParticipantKind.PARTICIPANT_KIND_SIP)
    await delivered()

    sent = on_call.room.sent()
    assert len(sent) > 1
    assert all(to == [BROWSER] for _lines, to in sent)
    assert [line["text"] for lines, _to in sent for line in lines] == [
        text.strip() for text in said
    ]
    for call in on_call.room.local_participant.publish_data.await_args_list:
        assert len(call.args[0].encode()) <= live.MAX_PACKET_BYTES + 20
        assert call.kwargs["topic"] == "call.lines"


async def test_a_line_that_could_not_be_sent_does_not_stop_the_next(
    on_call, caplog
) -> None:
    publish = on_call.room.local_participant.publish_data
    publish.side_effect = [RuntimeError("synthetic detail"), None]
    on_call.lines.hear("payer", "First.", final=True)
    await delivered()
    on_call.lines.hear("payer", "Second.", final=True)
    await delivered()
    assert publish.await_count == 2
    assert "synthetic detail" not in caplog.text


def test_outside_a_call_there_are_no_live_lines() -> None:
    assert live.live_lines() is None
