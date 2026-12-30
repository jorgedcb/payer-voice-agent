from os import getenv

import pytest
from livekit.agents import NOT_GIVEN, AgentSession, inference, mock_tools

import agent
import navigator
from dispatch import sample_spec
from interview import InterviewAgent
from navigator import HoldAgent, NavigatorAgent
from prompts import call_date_today

TEST_MODEL = getenv("LK_TEST_MODEL")
TEST_REASONING = getenv("LK_TEST_REASONING")
NAVIGATOR_TEST_MODEL = getenv("LK_NAVIGATOR_TEST_MODEL")
JUDGE_MODEL = "openai/gpt-6-sol"


def pytest_addoption(parser):
    parser.addoption(
        "--offline", action="store_true", help="Skip tests that use LiveKit inference"
    )


MODEL_FIXTURES = {
    "judge_llm",
    "llm",
    "navigator_llm",
    "session",
    "start_assistant",
    "start_navigator",
}


def pytest_collection_modifyitems(config, items):
    for item in items:
        if MODEL_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.live)
    if "capability" in config.getoption("-m"):
        return
    skip = pytest.mark.skip(reason="capability probe; run with -m capability")
    for item in items:
        if "capability" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def instant_redial(monkeypatch) -> None:
    monkeypatch.setattr(agent, "REDIAL_WAIT_S", (0.0, 0.0))


@pytest.fixture
def inference_credentials(monkeypatch) -> None:
    monkeypatch.setenv("LIVEKIT_API_KEY", "test-key")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "test-secret-of-thirty-two-bytes-!!")


@pytest.fixture
async def llm(request):
    if request.config.getoption("--offline"):
        pytest.skip("requires LiveKit inference")
    if TEST_MODEL is None and TEST_REASONING is None:
        model = agent.primary_llm()
    else:
        model = agent.primary_llm(
            model=TEST_MODEL or agent.PRIMARY_LLM,
            reasoning=TEST_REASONING or NOT_GIVEN,
        )
    async with model:
        yield model


@pytest.fixture
async def judge_llm(request):
    if request.config.getoption("--offline"):
        pytest.skip("requires LiveKit inference")
    async with inference.LLM(model=JUDGE_MODEL) as model:
        yield model


@pytest.fixture
async def session(llm):
    async with AgentSession(llm=llm) as s:
        yield s


@pytest.fixture
async def start_assistant(session):
    async def _start(**overrides) -> InterviewAgent:
        under_test = InterviewAgent(spec=sample_spec(**overrides))
        await session.start(under_test)
        return under_test

    return _start


@pytest.fixture
async def navigator_llm(request):
    if request.config.getoption("--offline"):
        pytest.skip("requires LiveKit inference")
    model = NAVIGATOR_TEST_MODEL or navigator.NAVIGATOR_LLM
    async with (
        navigator.navigator_primary_llm("menu", model) as menu,
        navigator.navigator_primary_llm("hold", model) as hold,
    ):
        yield {"menu": menu, "hold": hold}


def _send_dtmf_events(_ctx, events) -> None:
    return None


@pytest.fixture
async def start_navigator(navigator_llm, session):
    for phase in (NavigatorAgent, HoldAgent):
        mock_tools(phase, {"send_dtmf_events": _send_dtmf_events}, session=session)

    async def _start(*, phase: str = "menu", **overrides) -> NavigatorAgent | HoldAgent:
        spec = sample_spec(**overrides)
        under_test: NavigatorAgent | HoldAgent = (
            HoldAgent(
                spec=spec, call_date=call_date_today(), llm_model=navigator_llm["hold"]
            )
            if phase == "hold"
            else NavigatorAgent(spec=spec, llm_models=navigator_llm)
        )
        await session.start(under_test)
        return under_test

    return _start
