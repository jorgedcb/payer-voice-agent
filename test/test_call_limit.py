import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit.agents import JobRequest
from livekit.protocol import agent as agent_proto

import agent


class _Request(JobRequest):
    def __init__(self, job_id: str):
        self.on_accept = AsyncMock()
        self.on_reject = AsyncMock()
        super().__init__(
            job=agent_proto.Job(id=job_id),
            on_reject=self.on_reject,
            on_accept=self.on_accept,
        )


def _request(job_id: str) -> _Request:
    return _Request(job_id)


async def test_a_worker_below_its_limit_takes_the_call():
    limit = agent.CallsPerWorker(3, lambda: ["job-a", "job-b"])
    request = _request("job-c")
    await limit(request)
    request.on_accept.assert_awaited_once()
    request.on_reject.assert_not_awaited()


async def test_a_full_worker_passes_the_call_to_another_worker():
    limit = agent.CallsPerWorker(2, lambda: ["job-a", "job-b"])
    request = _request("job-c")
    await limit(request)
    request.on_accept.assert_not_awaited()
    request.on_reject.assert_awaited_once_with(False)


async def test_a_burst_of_requests_cannot_overfill_a_worker_while_jobs_launch():
    running: list[str] = []
    launched = asyncio.Event()
    limit = agent.CallsPerWorker(2, lambda: running)

    def launch(job_id: str):
        async def accept(arguments) -> None:
            await launched.wait()
            running.append(job_id)

        return accept

    burst = [_request(f"job-{n}") for n in range(5)]
    for request in burst:
        request.on_accept.side_effect = launch(request.id)
    pending = [asyncio.create_task(limit(request)) for request in burst]
    await asyncio.sleep(0)
    launched.set()
    await asyncio.gather(*pending)

    assert sum(r.on_accept.await_count for r in burst) == 2
    assert sum(r.on_reject.await_count for r in burst) == 3
    assert running == ["job-0", "job-1"]
    assert limit.calls_on_worker() == 2


async def test_an_ended_call_frees_its_place():
    running = ["job-a", "job-b"]
    limit = agent.CallsPerWorker(2, lambda: running)
    running.remove("job-a")
    request = _request("job-c")
    await limit(request)
    request.on_accept.assert_awaited_once()


async def test_an_accept_that_fails_frees_its_place():
    limit = agent.CallsPerWorker(1, lambda: [])
    request = _request("job-a")
    request.on_accept.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await limit(request)
    assert limit.calls_on_worker() == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, agent.DEFAULT_MAX_CALLS_PER_WORKER),
        ("", agent.DEFAULT_MAX_CALLS_PER_WORKER),
        (" 8 ", 8),
    ],
)
def test_the_limit_comes_from_the_environment_or_the_default(value, expected):
    assert agent.max_calls_per_worker(value) == expected


@pytest.mark.parametrize("value", ["0", "-3", "ten", "2.5"])
def test_a_limit_that_is_not_a_positive_whole_number_stops_the_worker(value):
    with pytest.raises(RuntimeError, match="MAX_CALLS_PER_WORKER"):
        agent.max_calls_per_worker(value)


async def test_a_worker_that_cannot_count_its_calls_still_takes_the_call():
    def broken() -> list[str]:
        raise AttributeError("synthetic")

    limit = agent.CallsPerWorker(2, broken)
    request = _request("job-a")
    await limit(request)
    request.on_accept.assert_awaited_once()
    request.on_reject.assert_not_awaited()


async def test_the_worker_counts_the_jobs_its_processes_are_running(monkeypatch):
    def process(job_id: str | None) -> SimpleNamespace:
        running = SimpleNamespace(job=agent_proto.Job(id=job_id)) if job_id else None
        return SimpleNamespace(running_job=running)

    pool = SimpleNamespace(
        processes=[process("job-a"), process(None), process("job-b")]
    )
    monkeypatch.setattr(agent.server, "_proc_pool", pool, raising=False)
    assert agent.call_limit.calls_on_worker() == 2


def test_the_worker_hands_job_requests_to_the_limit():
    assert agent.server._request_fnc is agent.call_limit
