"""The agent that talks to a live representative.

This is the third and final phase of a payer call. It is only ever reached by a
handoff from the navigator (see navigator.py), which carries over what the
representative already said, so this agent starts mid-conversation rather than
at silence.
"""

import logging
import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Literal

from livekit.agents import Agent, RunContext, ToolError, function_tool, llm
from livekit.agents.beta.tools import EndCallTool
from livekit.agents.job import get_job_context

from call_reference import CallReferenceResult, CallReferenceTask
from dispatch import CallSpec
from prompts import END_CALL_DESCRIPTION, call_date_today, instructions
from prompts.formatting import speak_phone

logger = logging.getLogger(__name__)

PROMPT = "verification"

EndReason = Literal["verification_complete", "call_cannot_continue"]


@dataclass
class Redirect:
    """Where the representative said to call for these benefits instead."""

    phone_number: str
    """Ten digits, as read back to the representative: "8005550123"."""

    department: str | None = None
    """Who the number reaches, in the representative's words: "behavioral health"."""


# A US number: area code and exchange each start with 2 to 9. "1877555014", a
# "1-877" reading short a digit, has ten digits but no such area code.
_US_PHONE = re.compile(r"[2-9][0-9]{2}[2-9][0-9]{6}")


def _us_phone_digits(phone_number: str) -> str | None:
    """The number's ten digits, without a leading country code; None when they can't
    be a US number."""
    digits = re.sub(r"[^0-9]", "", phone_number)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if _US_PHONE.fullmatch(digits) else None


def _not_a_phone_number(phone_number: str) -> str:
    """Why record_redirect refused the number, and what to do."""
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
        # delete_room drops the representative's leg with the agent: without it the
        # session shuts down but the call stays up on a dead line. The SDK's tool is
        # kept for its shutdown mechanics but not exposed: end_call below runs the
        # reference step before it.
        self._end_call_tool = EndCallTool(
            delete_room=True,
            end_instructions="Thank the representative for their time and say goodbye.",
        )
        # end_call below calls the SDK tool's private implementation, under a >=
        # dependency floor. Fail here, at construction before the dial, rather
        # than inside the hang-up with the line still up.
        if not callable(getattr(self._end_call_tool, "_end_call", None)):
            raise RuntimeError("livekit-agents EndCallTool no longer exposes _end_call")
        # chat_ctx is what the navigator hands over: the representative's greeting.
        # Without it the interview would open by asking who it is speaking with,
        # right after the rep said their name.
        super().__init__(instructions=instructions(PROMPT, spec), chat_ctx=chat_ctx)
        self._spec = spec
        # The first words to the representative, written by the navigator in the
        # same model call that decided a person answered (see navigator.py).
        self._opening = (opening or "").strip()
        # Enforce reference collection through a task before shutdown; a prompt
        # alone cannot guarantee the closing is complete.
        self._call_reference: CallReferenceResult | None = None
        self._closing = False
        self._redirect: Redirect | None = None
        # One date for the whole call, captured at dial by the navigator: a call
        # that crosses midnight still composes the reference with the date the
        # payer logged it under.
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
        return (
            f'Recorded. Read it back: "That\'s {speak_phone(digits)}. Is that right?"'
        )

    @staticmethod
    def _stamp_redirect(redirect: Redirect) -> None:
        # Stamped when heard, not at end_call: a representative who hangs up
        # after giving the number never lets the closing run. No job in tests.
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
        logger.info("end_call: %s", reason)
        if self._call_reference is None:
            if self._closing:
                # A second end_call in the same turn must not start a second task.
                raise ToolError("The closing is already in progress.")
            self._closing = True
            try:
                # Takes the floor until the representative confirms the read-back
                # or says no reference exists; the call cannot end without one.
                self._call_reference = await self._collect_call_reference()
            finally:
                self._closing = False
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
        # The confirmed values ride on the job context into the session report
        # (see report.py), the same way the answer time does. No job in tests.
        # The reason tells a finished verification from a call that was cut off.
        try:
            setattr(get_job_context(), "closing", asdict(result) | {"reason": reason})
        except RuntimeError:
            pass

    async def on_enter(self) -> None:
        # The navigator writes the opening in the same model call that hands off,
        # so the representative hears it as soon as that call lands, with no model
        # call here. say() records it in the chat context, so the model continues
        # from the rep's reply instead of introducing itself again.
        #
        # Nothing to say means nobody was handed off to us: the agent was started
        # directly (tests, the console), where the other side speaks first and the
        # normal turn loop answers them. A handoff that somehow brings no opening
        # is that same silence, and the rep's next words start an ordinary turn.
        logger.info(
            "Interview entered; opening written at handoff: %s", bool(self._opening)
        )
        if self._opening:
            self.session.say(self._opening, add_to_chat_ctx=True)
