import asyncio
import contextlib
import logging
from collections.abc import Mapping
from datetime import date
from typing import Final, Literal

from livekit.agents import (
    Agent,
    RunContext,
    TurnHandlingOptions,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
    function_tool,
    llm,
)
from livekit.agents.beta.tools import EndCallTool
from livekit.agents.beta.tools import send_dtmf_events as sdk_send_dtmf_events
from livekit.agents.beta.workflows.utils import DtmfEvent
from livekit.agents.inference.llm import ReasoningEffort

from dispatch import CallSpec
from interview import InterviewAgent
from live import live_lines
from models import tool_calling_llm
from prompts import Phase, call_date_today, instructions
from takeover import (
    HandoverAgent,
    announce_phase,
    call_room,
    person_on_call,
    person_taking_the_call,
)

logger = logging.getLogger(__name__)

PROMPT = "navigator"

NAVIGATOR_LLM = "openai/gpt-6-sol"
PHASE_REASONING: Final[dict[Phase, ReasoningEffort]] = {
    "menu": "medium",
    "hold": "none",
}
NAVIGATOR_FALLBACK_LLM = "google/gemini-3.8-flash"

MENU_TURN_HANDLING = TurnHandlingOptions(
    preemptive_generation={"enabled": False},
    endpointing={"min_delay": 1.5, "max_delay": 3.0},
)

HOLD_TURN_HANDLING = TurnHandlingOptions(
    preemptive_generation={"enabled": True, "preemptive_tts": False},
)


def navigator_primary_llm(phase: Phase, model: str = NAVIGATOR_LLM) -> llm.LLM:
    return tool_calling_llm(model, PHASE_REASONING[phase])


def navigator_llm(phase: Phase) -> llm.LLM:
    return llm.FallbackAdapter(
        [
            navigator_primary_llm(phase),
            tool_calling_llm(NAVIGATOR_FALLBACK_LLM, PHASE_REASONING[phase]),
        ]
    )


def navigator_llms() -> dict[Phase, llm.LLM]:
    return {"menu": navigator_llm("menu"), "hold": navigator_llm("hold")}


LINE_NOISE_WAIT_S: Final = 5.0

NOT_SAID = (
    "Not said: the line said more before you spoke, so nothing reached it. Answer "
    "what it asks once it has finished."
)

NOT_KEYED = "Stopped: a person took the call, so the rest was not keyed."


class LineSpeech:
    def __init__(self, *, noise_wait_s: float = LINE_NOISE_WAIT_S) -> None:
        self._noise_wait_s = noise_wait_s
        self._speaking = False
        self._words_unseen = False
        self._given_up = False
        self._changed = asyncio.Event()

    def join(self, *, speaking: bool) -> None:
        self._speaking = speaking

    def on_user_state_changed(self, event: UserStateChangedEvent) -> None:
        self._speaking = event.new_state == "speaking"
        self._changed.set()

    def on_user_input_transcribed(self, event: UserInputTranscribedEvent) -> None:
        if event.transcript.strip():
            self._words_unseen = True
            self._changed.set()

    def planning(self) -> None:
        self._words_unseen = False

    def give_up(self) -> None:
        self._given_up = True
        self._changed.set()

    async def answerable(self) -> bool:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self._noise_wait_s):
                while self._speaking and not self._words_unseen and not self._given_up:
                    self._changed.clear()
                    await self._changed.wait()
        return not self._words_unseen and not self._given_up


PhoneKey = Literal["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "*", "#"]


@function_tool(description=sdk_send_dtmf_events.info.description)
async def send_dtmf_events(ctx: RunContext, events: list[PhoneKey]) -> llm.ToolResult:
    live = live_lines()
    for sent, key in enumerate(events):
        if person_taking_the_call(call_room()) is not None:
            logger.info(
                "A person takes the call; %d keys left unsent", len(events) - sent
            )
            return llm.ToolResult(NOT_KEYED, reply_required=False)
        await sdk_send_dtmf_events(ctx, [DtmfEvent(key)])
        if live is not None:
            live.pressed(key)
    return llm.ToolResult(
        f"Successfully sent DTMF events: {', '.join(events)}", reply_required=False
    )


class _PhoneSystemAgent(Agent):
    def __init__(
        self,
        *,
        spec: CallSpec,
        phase: Phase,
        turn_handling: TurnHandlingOptions,
        call_date: date,
        llm_model: llm.LLM,
        chat_ctx: llm.ChatContext | None = None,
    ) -> None:
        end_call_tool = EndCallTool(
            extra_description=(
                "For this call, the line cannot reach a person: a voicemail greeting or "
                "a beep asking you to leave a message, a fax tone, or a recording that "
                "the office is closed with no option to hold."
            ),
            delete_room=True,
            end_instructions=None,
        )
        super().__init__(
            instructions=instructions(PROMPT, spec, phase=phase),
            llm=llm_model,
            turn_handling=turn_handling,
            chat_ctx=chat_ctx,
            tools=[send_dtmf_events, *end_call_tool.tools],
        )
        self._spec = spec
        self._phase = phase
        self._call_date = call_date
        self._llm_model = llm_model
        self._line = LineSpeech()

    async def on_enter(self) -> None:
        self._line.join(speaking=self.session.user_state == "speaking")
        self.session.on("user_state_changed", self._line.on_user_state_changed)
        self.session.on("user_input_transcribed", self._line.on_user_input_transcribed)
        await announce_phase(self._phase)

    def step_aside(self) -> None:
        self._line.give_up()

    async def on_exit(self) -> None:
        self.session.off("user_state_changed", self._line.on_user_state_changed)
        self.session.off("user_input_transcribed", self._line.on_user_input_transcribed)

    async def llm_node(self, chat_ctx, tools, model_settings):
        self._line.planning()
        async with self._llm_model.chat(
            chat_ctx=chat_ctx,
            tools=tools,
            tool_choice="required",
            parallel_tool_calls=False,
            conn_options=self.session.conn_options.llm_conn_options,
        ) as stream:
            async for chunk in stream:
                yield chunk

    @function_tool()
    async def wait(self) -> None:
        """Stay silent as the only action this turn.

        Use it while the system is still talking or listing options, is looking
        up an entry you just gave it, or, once you are holding for a
        representative, is playing hold music or announcing a wait time. Never acknowledge a recording out loud.
        Never use it when the system says it did not hear you, asks whether you
        are there, or asks for a response: it is waiting on you, so answer again.
        Do not combine this with speech or another tool. After another action,
        finish the turn; the session already listens for the line's response.
        """

    @function_tool()
    async def speak(self, text: str) -> llm.ToolResult | None:
        """Say these exact words into the line: a choice or an answer in words.

        A choice the system names no key for is answered only with this tool.
        Numbers are keyed instead, unless the system heard nothing when they were.
        If the line says more before they go out, they are not said.

        Args:
            text: Only the words the menu asked for, e.g. "benefits and
                eligibility" where it lists that option; a choice or an answer to
                an open question in a few words, such as "representative".
                For a value, use THIS CALL; write identifiers digit by digit with
                spaces ("0 0 1 2") so they are read as digits, and a date as a date.
        """
        if not await self._line.answerable():
            logger.info("The line talked over a pending answer; leaving it unsaid")
            return llm.ToolResult(NOT_SAID, reply_required=False)
        self.session.say(text, add_to_chat_ctx=False)
        return None

    @function_tool()
    async def representative_answered(
        self, opening: str
    ) -> InterviewAgent | HandoverAgent:
        """Hand off only after a live human speaks, not when the IVR offers or starts a transfer.

        Args:
            opening: Your reply to the representative, spoken the moment you hand
                off, following WHEN A PERSON ANSWERS.
        """
        pickup = _from_the_pickup(self.chat_ctx)
        person = person_on_call(call_room())
        if person is not None:
            logger.info("Representative answered; a person on the call takes over")
            return HandoverAgent(
                person=person.identity,
                opening_heard=_said_at(pickup),
                chat_ctx=pickup,
            )
        logger.info("Representative answered; handing off to the interview")
        return InterviewAgent(
            spec=self._spec,
            chat_ctx=pickup,
            call_date=self._call_date,
            opening=opening,
        )


def _from_the_pickup(chat_ctx: llm.ChatContext) -> llm.ChatContext:
    said: list[llm.ChatItem] = [
        item
        for item in chat_ctx.items
        if item.type == "message" and item.role == "user"
    ]
    return llm.ChatContext(said[-1:])


def _said_at(pickup: llm.ChatContext) -> str:
    return " ".join(
        item.text_content or "" for item in pickup.items if item.type == "message"
    )


class HoldAgent(_PhoneSystemAgent):
    def __init__(
        self,
        *,
        spec: CallSpec,
        call_date: date,
        llm_model: llm.LLM,
        chat_ctx: llm.ChatContext | None = None,
    ) -> None:
        super().__init__(
            spec=spec,
            phase="hold",
            turn_handling=HOLD_TURN_HANDLING,
            call_date=call_date,
            llm_model=llm_model,
            chat_ctx=chat_ctx,
        )


class NavigatorAgent(_PhoneSystemAgent):
    def __init__(
        self,
        spec: CallSpec,
        *,
        llm_models: Mapping[Phase, llm.LLM] | None = None,
    ) -> None:
        llm_models = llm_models or navigator_llms()
        super().__init__(
            spec=spec,
            phase="menu",
            turn_handling=MENU_TURN_HANDLING,
            call_date=call_date_today(),
            llm_model=llm_models["menu"],
        )
        self._hold_llm_model = llm_models["hold"]

    @function_tool()
    async def hold_for_representative(self) -> HoldAgent:
        """Start waiting for a person, once the system has finished with you.

        Call this when the system says a representative is coming (it is
        transferring you, connecting you, putting you in line, or asking you to
        stay on the line until a representative is with you) and it is no
        longer asking you for anything. Do not call it while a menu is still
        listing options or waiting for an entry, or when it says it is
        connecting you to another phone system, such as another plan's.
        """
        logger.info(
            "In the queue; waiting for a representative on the interview's timing"
        )
        return HoldAgent(
            spec=self._spec,
            chat_ctx=self.chat_ctx.copy(exclude_instructions=True),
            call_date=self._call_date,
            llm_model=self._hold_llm_model,
        )
