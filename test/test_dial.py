from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from livekit import api, rtc
from support.participants import agent_participant

import agent


def _sip_failure(status: int) -> api.SipCallError:
    return api.SipCallError(
        "unavailable",
        "synthetic",
        status=503,
        metadata={"sip_status_code": str(status)},
    )


def _trunk_refusal() -> api.SipCallError:
    return _sip_failure(agent.TRUNK_REFUSED_SIP_STATUS)


def _sip_leg(call_status: str) -> SimpleNamespace:
    return SimpleNamespace(
        identity=agent.PAYER_IDENTITY,
        kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP,
        attributes={agent.SIP_CALL_STATUS_ATTRIBUTE: call_status},
    )


def _call(
    create_sip_participant: AsyncMock,
    *,
    room_connected: bool = True,
    participants: tuple[SimpleNamespace, ...] = (),
) -> SimpleNamespace:
    return SimpleNamespace(
        room=SimpleNamespace(
            name="synthetic-call",
            isconnected=lambda: room_connected,
            remote_participants={p.identity: p for p in participants},
        ),
        shutdown=Mock(),
        api=SimpleNamespace(
            sip=SimpleNamespace(create_sip_participant=create_sip_participant)
        ),
    )


@pytest.fixture(autouse=True)
def trunk(monkeypatch) -> None:
    monkeypatch.setenv("SIP_TRUNK_ID", "synthetic-trunk")


async def test_a_dial_the_trunk_refuses_before_ringing_is_placed_again():
    create = AsyncMock(side_effect=[_trunk_refusal(), _trunk_refusal(), None])
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is True
    assert create.await_count == 3
    ctx.shutdown.assert_not_called()


async def test_a_trunk_that_keeps_refusing_ends_the_call_after_the_last_attempt():
    create = AsyncMock(side_effect=_trunk_refusal())
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == agent.DIAL_ATTEMPTS
    ctx.shutdown.assert_called_once_with(reason="dial failed: sip_503")


@pytest.mark.parametrize("status", [404, 484, 486, 603])
async def test_a_payer_line_that_answers_busy_or_declines_is_not_called_again(status):
    create = AsyncMock(side_effect=_sip_failure(status))
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == 1
    ctx.shutdown.assert_called_once_with(reason=f"dial failed: sip_{status}")


async def test_an_api_error_without_a_sip_status_is_not_dialed_again():
    create = AsyncMock(
        side_effect=api.ServerError("unavailable", "synthetic", status=503)
    )
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == 1


async def test_a_refusal_after_ringing_is_not_placed_again(monkeypatch):
    monkeypatch.setattr(agent, "REFUSED_BEFORE_RINGING_S", 0.0)
    create = AsyncMock(side_effect=_trunk_refusal())
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == 1


async def test_a_room_that_closed_during_the_wait_is_not_dialed_again():
    create = AsyncMock(side_effect=[_trunk_refusal(), None])
    ctx = _call(create, room_connected=False)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == 1
    ctx.shutdown.assert_called_once_with(reason="dial failed: room closed")


async def test_a_dial_that_times_out_is_not_placed_again():
    create = AsyncMock(side_effect=TimeoutError())
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == 1


async def test_a_transport_failure_ends_the_job_cleanly_without_a_redial():
    create = AsyncMock(side_effect=aiohttp.ClientConnectionError("synthetic host"))
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is False
    assert create.await_count == 1
    ctx.shutdown.assert_called_once_with(reason="dial failed: transport")


def _room(*participants: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        name="synthetic-call",
        remote_participants={p.identity: p for p in participants},
    )


@pytest.mark.parametrize("call_status", ["dialing", "ringing", "active"])
def test_a_payer_leg_that_has_not_hung_up_is_a_live_call(call_status):
    assert agent.payer_already_on_call(_room(_sip_leg(call_status)))


def test_a_leg_that_hung_up_or_another_agent_is_not_a_live_call():
    assert not agent.payer_already_on_call(
        _room(_sip_leg("hangup"), agent_participant())
    )


async def test_a_job_that_finds_the_payer_on_the_call_ends_before_it_dials(monkeypatch):
    class SessionBuilt(Exception):
        pass

    recording = AsyncMock()
    monkeypatch.setattr(agent, "start_recording", recording)
    monkeypatch.setattr(agent, "setup_langfuse", Mock(side_effect=SessionBuilt))
    monkeypatch.setattr(agent.llm, "FallbackAdapter", Mock(side_effect=SessionBuilt))
    create = AsyncMock()
    ctx = SimpleNamespace(
        is_fake_job=lambda: False,
        job=SimpleNamespace(metadata=agent.load_sample_spec().model_dump_json()),
        room=_room(_sip_leg("active")),
        connect=AsyncMock(),
        shutdown=Mock(),
        api=SimpleNamespace(sip=SimpleNamespace(create_sip_participant=create)),
    )
    await agent.entrypoint(ctx)
    ctx.connect.assert_awaited_once()
    ctx.shutdown.assert_called_once_with(reason=agent.PAYER_ALREADY_ON_CALL)
    recording.assert_not_awaited()
    create.assert_not_awaited()


def test_a_live_call_with_no_agent_is_hung_up_with_a_report_of_why():
    ctx = SimpleNamespace(room=_room(_sip_leg("active")), shutdown=Mock())
    agent.leave_live_call(ctx)
    assert ctx.left_live_call == agent.PAYER_ALREADY_ON_CALL
    assert not getattr(ctx, agent.ROOM_KEPT, False)
    ctx.shutdown.assert_called_once_with(reason=agent.PAYER_ALREADY_ON_CALL)


def test_a_live_call_another_agent_still_holds_is_left_alone():
    ctx = SimpleNamespace(
        room=_room(_sip_leg("active"), agent_participant()), shutdown=Mock()
    )
    agent.leave_live_call(ctx)
    assert getattr(ctx, agent.ROOM_KEPT) is True
    assert ctx.report_skipped is True
    ctx.shutdown.assert_called_once_with(reason=agent.PAYER_ALREADY_ON_CALL)


async def test_a_refused_leg_still_listed_in_the_room_does_not_stop_the_redial():
    async def refuse_once_then_answer(request):
        if create.await_count == 1:
            ctx.room.remote_participants[request.participant_identity] = _sip_leg(
                "dialing"
            )
            raise _trunk_refusal()

    create = AsyncMock(side_effect=refuse_once_then_answer)
    ctx = _call(create)
    assert await agent.dial(ctx, "+12025550100") is True
    assert create.await_count == 2
    ctx.shutdown.assert_not_called()


async def test_livekit_ends_the_call_shortly_after_the_agents_own_limit():
    create = AsyncMock(return_value=None)
    assert await agent.dial(_call(create), "+12025550100") is True
    limit = create.await_args.args[0].max_call_duration.seconds
    assert limit == agent.SIP_CALL_LIMIT_S
    assert 0 < limit - agent.line_guard.MAX_CALL_MINUTES * 60 <= 10 * 60
