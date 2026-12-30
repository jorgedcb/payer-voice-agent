import asyncio
import logging
import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Literal

from livekit.agents import (
    Agent,
    RunContext,
    StopResponse,
    ToolError,
    function_tool,
    llm,
)
from livekit.agents.beta.tools import EndCallTool
from livekit.agents.job import get_job_context

from call_reference import CallReferenceResult, CallReferenceTask
from dispatch import CallSpec
from prompts import END_CALL_DESCRIPTION, call_date_today, instructions
from prompts.formatting import phone_digits
from takeover import (
    CLOSING_PHASE,
    INTERVIEW_PHASE,
    announce_phase,
    call_room,
    person_taking_the_call,
)

logger = logging.getLogger(__name__)

PROMPT = "verification"

EndReason = Literal["verification_complete", "call_cannot_continue"]


@dataclass
class Redirect:
    phone_number: str

    department: str | None = None


_US_PHONE = re.compile(r"[2-9][0-9]{2}[2-9][0-9]{6}")


def _us_phone_digits(phone_number: str) -> str | None:
    digits = phone_digits(phone_number)
    return digits if _US_PHONE.fullmatch(digits) else None


def _not_a_phone_number(phone_number: str) -> str:
    if re.search(r"[A-Za-z]", phone_number):
        return "Pass only the number's ten digits."
    return "Not a ten-digit US phone number: ask the representative to repeat it."


class InterviewAgent(Agent):
    def __init__(
        self,
        spec: CallSpec,
        chat_ctx: llm.ChatContext | None = None,
        *,
        call_date: date | None = None,
        opening: str | None = None,
    ) -> None:
        self._end_call_tool = EndCallTool(
            delete_room=True,
            end_instructions="Thank the representative for their time and say goodbye.",
        )
        if not callable(getattr(self._end_call_tool, "_end_call", None)):
            raise RuntimeError("livekit-agents EndCallTool no longer exposes _end_call")
        super().__init__(instructions=instructions(PROMPT, spec), chat_ctx=chat_ctx)
        self._spec = spec
        self._opening = (opening or "").strip()
        self._call_reference: CallReferenceResult | None = None
        self._closing = False
        self._redirect: Redirect | None = None
        self._call_date = call_date or call_date_today()

    @property
    def call_reference(self) -> CallReferenceResult | None:
        return self._call_reference

    @property
    def call_date(self) -> date:
        return self._call_date

    @property
    def redirect(self) -> Redirect | None:
        return self._redirect

    @property
    def closing(self) -> bool:
        return self._closing or self._call_reference is not None

    @function_tool()
    async def wait(self) -> None:
        """Stay silent as the only action when the line needs no reply from you.

        Choose silence when the representative needs time to look up information,
        type, finish speaking, or complete a hold or transfer. If a brief spoken
        acknowledgment is appropriate, say it and finish the response instead.
        Never combine wait with speech or another tool in the same turn.
        Finishing a spoken response already gives the representative the floor.
        Do not narrate silence.
        Questions, permission requests (including extending a hold), and
        presence checks need spoken answers, even during a wait. Resume
        verification when the representative is ready.
        """

    @function_tool()
    async def record_redirect(
        self, phone_number: str, department: str | None = None
    ) -> str:
        """Record the number to call when this line can't give these benefits because
        another department, plan or company handles them. Not when they keep giving
        benefits and the number is only for one thing, like prior authorization. Call it
        again if they correct the read-back.

        Args:
            phone_number: Ten digits, e.g. "8005550123".
            department: Who it reaches, if they said, e.g. "behavioral health".
        """
        digits = _us_phone_digits(phone_number)
        if digits is None:
            raise ToolError(_not_a_phone_number(phone_number))
        self._redirect = Redirect(
            phone_number=digits, department=(department or "").strip() or None
        )
        self._stamp_redirect(self._redirect)
        logger.info("Redirect number recorded")
        return f'Recorded. Read it back: "That\'s {digits}. Is that right?"'

    @staticmethod
    def _stamp_redirect(redirect: Redirect) -> None:
        try:
            setattr(get_job_context(), "redirect", asdict(redirect))
        except RuntimeError:
            pass

    @function_tool(name="end_call", description=END_CALL_DESCRIPTION)
    async def end_call(self, ctx: RunContext, reason: EndReason) -> Any:
        """
        Args:
            reason: verification_complete once every topic is settled and the
                closing question is answered; call_cannot_continue when the
                representative refuses to help, cannot verify, or says the call
                cannot go on.
        """
        if not self.closing and person_taking_the_call(call_room()) is not None:
            raise StopResponse()
        logger.info("end_call: %s", reason)
        if self._call_reference is None:
            if self._closing:
                raise ToolError("The closing is already in progress.")
            self._closing = True
            announcing = asyncio.create_task(announce_phase(CLOSING_PHASE))
            try:
                self._call_reference = await self._collect_call_reference()
            finally:
                await announcing
                self._closing = False
                if self._call_reference is None:
                    await announce_phase(INTERVIEW_PHASE)
            self._stamp_report(self._call_reference, reason)
        return await self._end_call_tool._end_call(ctx)

    async def _collect_call_reference(self) -> CallReferenceResult:
        return await CallReferenceTask(
            self._spec,
            call_date=self._call_date,
            chat_ctx=self.chat_ctx.copy(
                exclude_function_call=True, exclude_instructions=True
            ),
        )

    @staticmethod
    def _stamp_report(result: CallReferenceResult, reason: EndReason) -> None:
        try:
            setattr(get_job_context(), "closing", asdict(result) | {"reason": reason})
        except RuntimeError:
            pass

    async def on_enter(self) -> None:
        logger.info(
            "Interview entered; opening written at handoff: %s", bool(self._opening)
        )
        if person_taking_the_call(call_room()) is not None:
            return
        if self._opening:
            self.session.say(self._opening, add_to_chat_ctx=True)
        await announce_phase(INTERVIEW_PHASE)
