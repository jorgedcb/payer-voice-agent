import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from livekit import rtc
from livekit.agents import AgentSession, StopResponse, llm, stt
from support.participants import agent_participant

import live
import navigator
import takeover
from dispatch import sample_spec
from interview import InterviewAgent
from navigator import HoldAgent, NavigatorAgent
from prompts import call_date_today
from takeover import HandoverAgent

PERSON = "person-synthetic"
REP_GREETING = "Provider services, this is Alex. Who am I speaking with?"


def participant(identity: str, kind: int) -> SimpleNamespace:
    return SimpleNamespace(
        identity=identity, kind=kind, attributes={}, track_publications={}
    )


def person(
    identity: str = PERSON, *, microphone: bool = True, takes: bool = False
) -> SimpleNamespace:
    joined = participant(identity, rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD)
    if takes:
        joined.attributes["call.takes"] = "now"
    if microphone:
        joined.track_publications["TR_microphone"] = SimpleNamespace(
            source=rtc.TrackSource.SOURCE_MICROPHONE
        )
    return joined


def payer() -> SimpleNamespace:
    return participant("payer", rtc.ParticipantKind.PARTICIPANT_KIND_SIP)


class Room:
    def __init__(self, *present: SimpleNamespace, connected: bool = True) -> None:
        self.name = "synthetic-call"
        self.remote_participants = {each.identity: each for each in present}
        self.local_participant = SimpleNamespace(set_attributes=AsyncMock())
        self._connected = connected
        self._handlers: dict[str, list] = {}

    def isconnected(self) -> bool:
        return self._connected

    def on(self, event: str, handler) -> None:
        self._handlers.setdefault(event, []).append(handler)

    def off(self, event: str, handler) -> None:
        self._handlers[event].remove(handler)

    def join(self, joined: SimpleNamespace) -> None:
        self.remote_participants[joined.identity] = joined
        for handler in list(self._handlers.get("participant_connected", [])):
            handler(joined)

    def change(self, changed: SimpleNamespace, **attributes: str) -> None:
        changed.attributes.update(attributes)
        for handler in list(self._handlers.get("participant_attributes_changed", [])):
            handler(attributes, changed)

    def announced(self) -> list[dict[str, str]]:
        return [
            call.args[0]
            for call in self.local_participant.set_attributes.await_args_list
        ]

    def leave(self, identity: str) -> None:
        left = self.remote_participants.pop(identity)
        for handler in list(self._handlers.get("participant_disconnected", [])):
            handler(left)


@pytest.fixture
def on_call(monkeypatch):
    def _on_call(room: Room) -> SimpleNamespace:
        ctx = SimpleNamespace(room=room, shutdown=Mock())
        monkeypatch.setattr(takeover, "get_job_context", lambda: ctx)
        return ctx

    return _on_call


def test_the_person_on_the_call_is_the_last_one_who_joined() -> None:
    room = Room(payer(), person("person-first"), agent_participant(), person())
    found = takeover.person_on_call(room)
    assert found is not None
    assert found.identity == PERSON


def test_someone_who_has_not_published_a_microphone_cannot_take_the_call() -> None:
    silent = person("person-without-audio", microphone=False)
    assert takeover.person_on_call(Room(payer(), silent)) is None
    found = takeover.person_on_call(Room(payer(), person(), silent))
    assert found is not None
    assert found.identity == PERSON


def test_a_call_with_only_the_payer_has_no_person() -> None:
    assert takeover.person_on_call(Room(payer(), agent_participant())) is None
    assert takeover.person_on_call(None) is None


async def test_the_phase_is_published_on_the_agents_participant(on_call) -> None:
    room = Room(payer())
    on_call(room)
    await takeover.announce_phase("hold")
    room.local_participant.set_attributes.assert_awaited_once_with(
        {"call.phase": "hold"}
    )


async def test_no_phase_is_published_outside_a_call() -> None:
    await takeover.announce_phase("hold")


async def test_a_failed_publish_does_not_stop_the_call(on_call, caplog) -> None:
    room = Room(payer())
    room.local_participant.set_attributes.side_effect = RuntimeError("synthetic detail")
    on_call(room)
    await takeover.announce_phase("menu")
    assert "synthetic detail" not in caplog.text
    assert "RuntimeError" in caplog.text


def phone_system(phase: str) -> NavigatorAgent | HoldAgent:
    spec = sample_spec(caller_first_name="Greta")
    models = {"menu": Mock(spec=llm.LLM), "hold": Mock(spec=llm.LLM)}
    if phase == "hold":
        return HoldAgent(
            spec=spec, call_date=call_date_today(), llm_model=models["hold"]
        )
    return NavigatorAgent(spec=spec, llm_models=models)


async def hears(agent: NavigatorAgent | HoldAgent, *lines: str) -> None:
    heard = llm.ChatContext()
    for line in lines:
        heard.add_message(role="user", content=line)
    await agent.update_chat_ctx(heard)


@pytest.mark.parametrize("phase", ["menu", "hold"])
async def test_a_person_on_the_call_takes_the_representative(
    on_call, phase: str
) -> None:
    on_call(Room(payer(), person()))
    agent = phone_system(phase)
    await hears(agent, "Please hold for an associate.", REP_GREETING)

    next_agent = await agent.representative_answered(opening="Hi Alex, this is Greta.")

    assert isinstance(next_agent, HandoverAgent)
    assert next_agent.person == PERSON
    assert next_agent.id == "handover_agent"
    assert [item.text_content for item in next_agent.chat_ctx.items] == [REP_GREETING]


@pytest.mark.parametrize("phase", ["menu", "hold"])
async def test_without_a_person_the_agent_does_the_interview(
    on_call, phase: str
) -> None:
    on_call(Room(payer()))
    agent = phone_system(phase)
    await hears(agent, REP_GREETING)

    next_agent = await agent.representative_answered(opening="Hi Alex, this is Greta.")

    assert isinstance(next_agent, InterviewAgent)


async def test_outside_a_call_the_agent_does_the_interview() -> None:
    agent = phone_system("menu")
    await hears(agent, REP_GREETING)
    next_agent = await agent.representative_answered(opening="Hi Alex.")
    assert isinstance(next_agent, InterviewAgent)


class Transcripts:
    def __init__(self, *texts: str) -> None:
        self._events: asyncio.Queue[stt.SpeechEvent | None] = asyncio.Queue()
        self.frames = 0
        self.closed = False
        for text in texts:
            self.hear(text)

    def hear(self, text: str, kind=stt.SpeechEventType.FINAL_TRANSCRIPT) -> None:
        self._events.put_nowait(
            stt.SpeechEvent(
                type=kind, alternatives=[stt.SpeechData(language="en", text=text)]
            )
        )

    def push_frame(self, _frame) -> None:
        self.frames += 1

    def end_input(self) -> None:
        self._events.put_nowait(None)

    async def aclose(self) -> None:
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self) -> stt.SpeechEvent:
        event = await self._events.get()
        if event is None:
            raise StopAsyncIteration
        return event


class Microphone:
    def __init__(self, frames: int, *, stays_open: bool) -> None:
        self._frames = frames
        self._stays_open = stays_open
        self._closed = asyncio.Event()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def __aiter__(self):
        return self

    async def __anext__(self) -> SimpleNamespace:
        if self._frames == 0:
            if self._stays_open:
                await self._closed.wait()
            raise StopAsyncIteration
        self._frames -= 1
        return SimpleNamespace(frame=object())

    async def aclose(self) -> None:
        self._closed.set()


@pytest.fixture
def microphone(monkeypatch):
    used = SimpleNamespace(opened=[], stays_open=True)

    def from_participant(*, participant, track_source, **_options) -> Microphone:
        assert track_source == rtc.TrackSource.SOURCE_MICROPHONE
        stream = Microphone(frames=3, stays_open=used.stays_open)
        used.opened.append((participant.identity, stream))
        return stream

    monkeypatch.setattr(
        takeover.rtc.AudioStream, "from_participant", staticmethod(from_participant)
    )
    return used


async def test_only_what_the_person_finished_saying_is_kept(microphone) -> None:
    microphone.stays_open = False
    transcripts = Transcripts()
    transcripts.hear("I am calling", stt.SpeechEventType.INTERIM_TRANSCRIPT)
    transcripts.hear("  I am calling about a member.  ")
    transcripts.hear("   ")
    model = SimpleNamespace(stream=lambda: transcripts)
    heard: list[str] = []

    await takeover.transcribe(person(), model, heard.append)

    assert heard == ["I am calling about a member."]
    assert transcripts.frames == 3
    assert transcripts.closed
    assert [(who, stream.closed) for who, stream in microphone.opened] == [
        (PERSON, True)
    ]


@pytest.fixture
async def handed_over(on_call, microphone):
    room = Room(payer(), person())
    ctx = on_call(room)
    transcripts = Transcripts()
    agent = HandoverAgent(
        person=PERSON,
        opening_heard=f"  {REP_GREETING}  ",
        speech_to_text=SimpleNamespace(stream=lambda: transcripts),
        left_grace_s=0.05,
    )
    async with AgentSession() as session:
        await session.start(agent)
        yield SimpleNamespace(
            agent=agent, session=session, room=room, ctx=ctx, transcripts=transcripts
        )


def said(session: AgentSession) -> list[tuple[str, str | None]]:
    return [
        (item.role, item.text_content)
        for item in session.history.items
        if item.type == "message"
    ]


async def test_the_hand_over_names_the_person_and_what_they_were_asked(
    handed_over,
) -> None:
    handed_over.room.local_participant.set_attributes.assert_awaited_once_with(
        {
            "call.phase": "person",
            "call.person": PERSON,
            "call.opening": REP_GREETING,
        }
    )
    assert handed_over.agent.llm is None
    assert handed_over.agent.tts is None


async def test_both_sides_of_the_conversation_reach_the_transcript(handed_over) -> None:
    asked = llm.ChatMessage(role="user", content=["Can I have the member ID?"])
    with pytest.raises(StopResponse):
        await handed_over.agent.on_user_turn_completed(llm.ChatContext(), asked)
    handed_over.transcripts.hear("It is W one two three.")
    await asyncio.sleep(0.01)

    assert said(handed_over.session) == [
        ("user", "Can I have the member ID?"),
        ("assistant", "It is W one two three."),
    ]
    assert [
        item.new_agent_id
        for item in handed_over.session.history.items
        if item.type == "agent_handoff"
    ] == ["handover_agent"]


async def test_the_call_ends_when_the_person_does_not_come_back(handed_over) -> None:
    handed_over.room.leave(PERSON)
    await asyncio.sleep(0.15)
    handed_over.ctx.shutdown.assert_called_once_with(reason="person left the call")


async def test_the_call_goes_on_when_the_person_comes_back(
    handed_over, microphone
) -> None:
    handed_over.room.leave(PERSON)
    handed_over.room.join(person())
    await asyncio.sleep(0.15)
    handed_over.ctx.shutdown.assert_not_called()
    assert [who for who, _stream in microphone.opened] == [PERSON, PERSON]


async def test_someone_else_leaving_does_not_end_the_call(handed_over) -> None:
    handed_over.room.join(person("person-other"))
    handed_over.room.leave("person-other")
    await asyncio.sleep(0.15)
    handed_over.ctx.shutdown.assert_not_called()


async def test_a_person_who_left_before_the_hand_over_ends_the_call(
    on_call, microphone
) -> None:
    ctx = on_call(Room(payer()))
    agent = HandoverAgent(person=PERSON, opening_heard=REP_GREETING, left_grace_s=0.05)
    async with AgentSession() as session:
        await session.start(agent)
        await asyncio.sleep(0.15)
    ctx.shutdown.assert_called_once_with(reason="person left the call")
    assert microphone.opened == []


async def test_each_phase_of_the_call_is_published(on_call) -> None:
    room = Room(payer())
    on_call(room)
    for agent, phase in (
        (phone_system("menu"), "menu"),
        (phone_system("hold"), "hold"),
        (InterviewAgent(spec=sample_spec()), "interview"),
    ):
        room.local_participant.set_attributes.reset_mock()
        async with AgentSession() as session:
            await session.start(agent)
        room.local_participant.set_attributes.assert_awaited_once_with(
            {"call.phase": phase}
        )


@pytest.fixture
async def with_the_agent(on_call, microphone):
    sessions = []

    async def _with(agent, *present: SimpleNamespace) -> SimpleNamespace:
        room = Room(payer(), *present)
        ctx = on_call(room)
        monitored = AgentSession()
        sessions.append(monitored)
        await monitored.start(agent)
        takeover_watch = takeover.Takeover(room, monitored)
        takeover_watch.start()
        await asyncio.sleep(0.05)
        return SimpleNamespace(
            room=room, session=monitored, ctx=ctx, watch=takeover_watch
        )

    yield _with
    for each in sessions:
        await each.aclose()


def agents() -> list:
    return [
        phone_system("menu"),
        phone_system("hold"),
        InterviewAgent(spec=sample_spec()),
    ]


@pytest.mark.parametrize("which", [0, 1, 2])
async def test_a_person_who_joins_to_talk_takes_the_call_at_once(
    with_the_agent, which: int
) -> None:
    call = await with_the_agent(agents()[which])
    call.session.history.add_message(role="user", content=REP_GREETING)

    call.room.join(person(takes=True))
    await asyncio.sleep(0.05)

    assert isinstance(call.session.current_agent, HandoverAgent)
    assert call.room.announced()[-1] == {
        "call.phase": "person",
        "call.person": PERSON,
        "call.opening": REP_GREETING,
    }


@pytest.mark.parametrize("which", [0, 1, 2])
async def test_someone_who_only_listens_never_takes_the_call(
    with_the_agent, which: int
) -> None:
    agent = agents()[which]
    call = await with_the_agent(agent)
    call.room.join(person("person-listening", microphone=False))
    call.room.join(person("person-without-audio", microphone=False, takes=True))
    await asyncio.sleep(0.05)
    assert call.session.current_agent is agent


async def test_a_person_waiting_on_hold_takes_the_call_when_they_ask(
    with_the_agent,
) -> None:
    waiting = person()
    agent = phone_system("hold")
    call = await with_the_agent(agent, waiting)
    assert call.session.current_agent is agent

    call.room.change(waiting, **{"call.takes": "now"})
    await asyncio.sleep(0.05)

    assert isinstance(call.session.current_agent, HandoverAgent)


async def test_someone_who_joined_while_it_dialed_takes_it_once_it_is_watched(
    with_the_agent,
) -> None:
    call = await with_the_agent(phone_system("menu"), person(takes=True))
    assert isinstance(call.session.current_agent, HandoverAgent)


async def test_only_the_first_of_two_people_takes_the_call(with_the_agent) -> None:
    call = await with_the_agent(InterviewAgent(spec=sample_spec()))
    call.room.join(person("person-first", takes=True))
    call.room.join(person("person-second", takes=True))
    await asyncio.sleep(0.05)

    assert call.session.current_agent.person == "person-first"
    call.room.join(person("person-second", takes=True))
    await asyncio.sleep(0.05)
    assert call.session.current_agent.person == "person-first"


async def test_the_agent_keeps_a_call_it_is_already_closing(with_the_agent) -> None:
    agent = InterviewAgent(spec=sample_spec())
    call = await with_the_agent(agent)
    agent._closing = True
    call.room.join(person(takes=True))
    await asyncio.sleep(0.05)

    assert call.session.current_agent is agent
    assert call.room.announced()[-1] == {"call.refused": PERSON}


async def test_a_refusal_is_forgotten_once_that_person_leaves(with_the_agent) -> None:
    agent = InterviewAgent(spec=sample_spec())
    call = await with_the_agent(agent)
    agent._closing = True
    call.room.join(person(takes=True))
    call.room.join(person("person-second", microphone=False))
    await asyncio.sleep(0.05)

    call.room.leave("person-second")
    await asyncio.sleep(0.05)
    assert call.room.announced()[-1] == {"call.refused": PERSON}

    call.room.leave(PERSON)
    await asyncio.sleep(0.05)
    assert call.room.announced()[-1] == {"call.refused": ""}


async def test_an_agent_that_starts_after_the_hand_over_gives_the_call_back(
    with_the_agent,
) -> None:
    call = await with_the_agent(phone_system("hold"))
    call.room.join(person(takes=True))
    await asyncio.sleep(0.05)
    call.session.update_agent(InterviewAgent(spec=sample_spec(), opening=None))
    await asyncio.sleep(0.1)
    assert isinstance(call.session.current_agent, HandoverAgent)


async def test_the_agent_says_nothing_when_someone_joins_as_the_rep_answers(
    with_the_agent, monkeypatch
) -> None:
    call = await with_the_agent(phone_system("hold"))
    said = Mock()
    monkeypatch.setattr(call.session, "say", said)
    call.session.update_agent(
        InterviewAgent(spec=sample_spec(), opening="Hi Alex, this is Greta.")
    )
    call.room.join(person(takes=True))
    await asyncio.sleep(0.1)
    said.assert_not_called()
    assert isinstance(call.session.current_agent, HandoverAgent)
    assert {"call.phase": "interview"} not in call.room.announced()


async def test_no_more_keys_are_sent_once_someone_takes_the_call(
    on_call, monkeypatch
) -> None:
    room = Room(payer())
    ctx = on_call(room)
    ctx.live_lines = Mock()
    monkeypatch.setattr(live, "get_job_context", lambda: ctx)
    sent = []

    async def send(_ctx, events) -> None:
        sent.extend(event.value for event in events)
        if len(sent) == 2:
            room.join(person(takes=True))

    monkeypatch.setattr(navigator, "sdk_send_dtmf_events", send)
    result = await navigator.send_dtmf_events(Mock(), ["1", "2", "3", "4"])
    assert sent == ["1", "2"]
    assert result.output == navigator.NOT_KEYED
    assert [call.args for call in ctx.live_lines.pressed.call_args_list] == [
        ("1",),
        ("2",),
    ]


async def test_a_key_that_fails_is_not_reported_as_sent(on_call, monkeypatch) -> None:
    room = Room(payer())
    ctx = on_call(room)
    ctx.live_lines = Mock()
    monkeypatch.setattr(live, "get_job_context", lambda: ctx)
    publish = AsyncMock(side_effect=[None, RuntimeError("synthetic")])
    line = SimpleNamespace(local_participant=SimpleNamespace(publish_dtmf=publish))
    run = Mock()
    run.session.room_io.room = line
    with pytest.raises(llm.ToolError):
        await navigator.send_dtmf_events(run, ["1", "2", "3"])
    assert publish.await_count == 2
    assert [call.args for call in ctx.live_lines.pressed.call_args_list] == [("1",)]


async def test_a_pending_answer_is_dropped_the_moment_someone_takes_the_call(
    with_the_agent,
) -> None:
    agent = phone_system("menu")
    call = await with_the_agent(agent)
    agent._line.join(speaking=True)
    answering = asyncio.create_task(agent._line.answerable())
    await asyncio.sleep(0.01)
    call.room.join(person(takes=True))
    async with asyncio.timeout(1):
        assert await answering is False


async def test_what_a_person_was_saying_settles_when_their_page_reloads(
    on_call, microphone, monkeypatch
) -> None:
    room = Room(payer(), person())
    ctx = on_call(room)
    ctx.live_lines = live.LiveLines(room)
    monkeypatch.setattr(live, "get_job_context", lambda: ctx)
    transcripts = Transcripts()
    agent = HandoverAgent(
        person=PERSON,
        opening_heard="",
        speech_to_text=SimpleNamespace(stream=lambda: transcripts),
    )
    async with AgentSession() as session:
        await session.start(agent)
        ctx.live_lines.hear("person", "The member's name is", final=False)
        room.leave(PERSON)
        ctx.live_lines.hear("payer", "Are you there?", final=True)
        room.join(person())
        ctx.live_lines.hear("person", "Sorry, I am back.", final=False)
        lines = [(line.who, line.text) for line in ctx.live_lines.lines]
    assert lines == [
        ("person", "The member's name is"),
        ("payer", "Are you there?"),
        ("person", "Sorry, I am back."),
    ]


async def test_the_agent_does_not_hang_up_on_someone_taking_the_call(on_call) -> None:
    on_call(Room(payer(), person(takes=True)))
    with pytest.raises(StopResponse):
        await InterviewAgent(spec=sample_spec()).end_call(
            Mock(), reason="verification_complete"
        )


async def test_the_closing_is_published_and_undone_when_it_fails(
    on_call, monkeypatch
) -> None:
    room = Room(payer())
    on_call(room)
    agent = InterviewAgent(spec=sample_spec())
    monkeypatch.setattr(
        agent,
        "_collect_call_reference",
        AsyncMock(side_effect=RuntimeError("synthetic")),
    )
    with pytest.raises(RuntimeError):
        await agent.end_call(Mock(), reason="verification_complete")
    assert room.announced() == [{"call.phase": "closing"}, {"call.phase": "interview"}]
    assert agent.closing is False


async def test_what_the_person_is_saying_reaches_the_live_lines(
    on_call, microphone, monkeypatch
) -> None:
    ctx = on_call(Room(payer(), person()))
    ctx.live_lines = Mock()
    monkeypatch.setattr(live, "get_job_context", lambda: ctx)
    transcripts = Transcripts()
    transcripts.hear("The member", stt.SpeechEventType.INTERIM_TRANSCRIPT)
    transcripts.hear("The member ID is W one.")
    agent = HandoverAgent(
        person=PERSON,
        opening_heard="",
        speech_to_text=SimpleNamespace(stream=lambda: transcripts),
    )
    async with AgentSession() as session:
        await session.start(agent)
        await asyncio.sleep(0.02)
    assert [
        (call.args, call.kwargs) for call in ctx.live_lines.hear.call_args_list
    ] == [
        (("person", "The member"), {"final": False}),
        (("person", "The member ID is W one."), {"final": True}),
    ]


def test_the_navigator_module_uses_the_shared_room_lookup() -> None:
    assert navigator.call_room is takeover.call_room
