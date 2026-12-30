import asyncio
from types import SimpleNamespace

import pytest
from livekit.agents import UserInputTranscribedEvent, UserStateChangedEvent

import line_guard
import report

MINUTE = 60.0


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now += minutes * MINUTE


def guard(clock: Clock) -> line_guard.LineGuard:
    return line_guard.LineGuard(
        silent_line_s=20 * MINUTE, max_call_s=240 * MINUTE, clock=clock
    )


def test_a_line_may_hold_in_silence_longer_than_any_answered_call_did():
    clock = Clock()
    line = line_guard.LineGuard(clock=clock)
    clock.advance(60)
    assert line.reason_to_hang_up() is None
    clock.advance(line_guard.SILENT_LINE_MINUTES - 60)
    assert line.reason_to_hang_up() == line_guard.SILENT_LINE


def state(old: str, new: str) -> UserStateChangedEvent:
    return UserStateChangedEvent(old_state=old, new_state=new)


def words(text: str) -> UserInputTranscribedEvent:
    return UserInputTranscribedEvent(transcript=text, is_final=True)


def test_a_line_heard_from_within_the_limit_stays_up():
    clock = Clock()
    line = guard(clock)
    for _ in range(12):
        clock.advance(15)
        line.on_user_state_changed(state("listening", "speaking"))
        line.on_user_state_changed(state("speaking", "listening"))
    assert line.reason_to_hang_up() is None


def test_a_silent_line_is_hung_up():
    clock = Clock()
    line = guard(clock)
    clock.advance(19.5)
    assert line.reason_to_hang_up() is None
    clock.advance(0.5)
    assert line.reason_to_hang_up() == line_guard.SILENT_LINE


def test_silence_counts_from_when_the_payer_stopped_speaking():
    clock = Clock()
    line = guard(clock)
    line.on_user_state_changed(state("listening", "speaking"))
    clock.advance(15)
    line.on_user_input_transcribed(words("your call is important to us"))
    clock.advance(15)
    assert line.reason_to_hang_up() is None
    line.on_user_state_changed(state("speaking", "listening"))
    clock.advance(19)
    assert line.reason_to_hang_up() is None
    clock.advance(1)
    assert line.reason_to_hang_up() == line_guard.SILENT_LINE


def test_a_leg_that_stops_mid_word_is_still_hung_up():
    clock = Clock()
    line = guard(clock)
    line.on_user_state_changed(state("listening", "speaking"))
    clock.advance(20)
    assert line.reason_to_hang_up() == line_guard.SILENT_LINE


def test_going_away_is_not_hearing_the_payer():
    clock = Clock()
    line = guard(clock)
    clock.advance(10)
    line.on_user_state_changed(state("listening", "away"))
    clock.advance(10)
    assert line.reason_to_hang_up() == line_guard.SILENT_LINE


def test_transcribed_words_count_as_hearing_the_payer():
    clock = Clock()
    line = guard(clock)
    clock.advance(15)
    line.on_user_input_transcribed(words(" "))
    line.on_user_input_transcribed(words("please continue to hold"))
    clock.advance(15)
    assert line.reason_to_hang_up() is None


def test_a_call_past_its_time_limit_is_hung_up_while_the_payer_talks():
    clock = Clock()
    line = guard(clock)
    for _ in range(239):
        clock.advance(1)
        line.on_user_input_transcribed(words("one moment"))
    assert line.reason_to_hang_up() is None
    clock.advance(1)
    assert line.reason_to_hang_up() == line_guard.CALL_TIME_LIMIT


class Session:
    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}

    def on(self, event: str, handler: object) -> None:
        self.handlers[event] = handler

    def off(self, event: str, handler: object) -> None:
        assert self.handlers.pop(event) == handler


async def test_hanging_up_marks_the_report_and_ends_the_job():
    clock = Clock()
    line = guard(clock)
    reasons: list[str] = []
    ctx = SimpleNamespace(shutdown=lambda reason: reasons.append(reason))
    session = Session()
    watch = asyncio.create_task(
        line_guard.hang_up_when_due(ctx, session, line, check_every_s=0)
    )
    await asyncio.sleep(0)
    assert set(session.handlers) == {"user_state_changed", "user_input_transcribed"}
    assert not watch.done()
    clock.advance(20)
    await asyncio.wait_for(watch, timeout=1)
    assert reasons == [line_guard.SILENT_LINE]
    assert ctx.hung_up == line_guard.SILENT_LINE
    assert session.handlers == {}


async def test_a_cancelled_watch_lets_go_of_the_session():
    session = Session()
    watch = asyncio.create_task(
        line_guard.hang_up_when_due(SimpleNamespace(), session, guard(Clock()))
    )
    await asyncio.sleep(0)
    watch.cancel()
    with pytest.raises(asyncio.CancelledError):
        await watch
    assert session.handlers == {}


async def test_the_report_names_why_the_agent_hung_up(monkeypatch):
    monkeypatch.setenv("SESSION_REPORT_BUCKET", "synthetic-bucket")
    uploads: list[bytes] = []
    monkeypatch.setattr(
        report, "_upload_report", lambda bucket, key, body: uploads.append(body)
    )
    ctx = SimpleNamespace(
        is_fake_job=lambda: False,
        room=SimpleNamespace(name="synthetic-call"),
        make_session_report=lambda: SimpleNamespace(
            to_dict=lambda: {"events": [], "chat_history": {"items": []}}
        ),
    )
    report.mark_hung_up(ctx, line_guard.CALL_TIME_LIMIT)
    await report.on_session_end(ctx)
    assert b'"agent_hung_up": "call time limit"' in uploads[0]


async def test_the_watch_stops_when_the_job_shuts_down(monkeypatch):
    import agent

    callbacks = []
    ctx = SimpleNamespace(add_shutdown_callback=callbacks.append)
    started = asyncio.Event()

    async def watch(ctx, session, guard):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(line_guard, "hang_up_when_due", watch)
    agent.guard_line(ctx, Session())
    await asyncio.wait_for(started.wait(), timeout=1)
    task = next(t for t in asyncio.all_tasks() if t.get_coro().__name__ == "watch")
    await callbacks[0]()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_watch_that_breaks_is_logged(monkeypatch, caplog):
    import agent

    async def watch(ctx, session, guard):
        raise ValueError("synthetic")

    monkeypatch.setattr(line_guard, "hang_up_when_due", watch)
    agent.guard_line(SimpleNamespace(add_shutdown_callback=lambda _: None), Session())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert "Line guard stopped" in caplog.text
    assert "ValueError" in caplog.text
    assert "synthetic" not in caplog.text
