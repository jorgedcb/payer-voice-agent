from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

from livekit.agents import (
    NOT_GIVEN,
    AgentTask,
    NotGivenOr,
    ToolError,
    function_tool,
    llm,
)

from dispatch import CallSpec
from prompts import instructions
from prompts.formatting import (
    NATO_ALPHABET,
    PAUSE,
    date_digits,
    date_words,
    nato_spell,
    speak_code,
)

logger = logging.getLogger(__name__)

PROMPT = "call_reference"

_WRITTEN_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}")


def _single_letter(word: str) -> bool:
    return len(word) == 1 and word.isalpha()


def _said_initial(heard: str, first_name: str, initial: str) -> bool:
    letter = re.escape(initial)
    word = NATO_ALPHABET.get(initial.lower())
    return bool(
        re.search(rf"(?<![\w'’]){letter}(?![\w'’])", heard, re.I)
        or (word and re.search(rf"\b{word}\b", heard, re.I))
        or re.search(rf"\b{re.escape(first_name)}[,.]?\s+{letter}\w", heard, re.I)
    )


@dataclass
class CallReferenceResult:
    reference: str | None

    unavailable_statement: str | None = None

    representative_name: str | None = None


class CallReferenceTask(AgentTask[CallReferenceResult]):
    def __init__(
        self,
        spec: CallSpec,
        *,
        call_date: date,
        chat_ctx: NotGivenOr[llm.ChatContext] = NOT_GIVEN,
    ) -> None:
        super().__init__(
            instructions=instructions(PROMPT, spec),
            chat_ctx=chat_ctx,
        )
        self._call_date = call_date
        self._current: str | None = None
        self._reference_date: date | None = None
        self._dated_code: str | None = None
        self._first_name: str | None = None
        self._initial: str | None = None
        self._initial_asked = False
        self._name_asked_at_confirm = False

    async def on_enter(self) -> None:
        self.session.generate_reply(
            instructions=(
                "Ask for the representative's name: first name and last initial. Anything they "
                "already gave earlier in this conversation, record with the matching tool "
                "instead of asking again, and move on to what is still missing."
            )
        )

    @property
    def current_reference(self) -> str | None:
        return self._current

    @property
    def representative_name(self) -> str | None:
        if self._first_name is None:
            return None
        return " ".join(filter(None, (self._first_name, self._initial)))

    def _heard(self) -> str:
        return "\n".join(
            item.text_content or ""
            for item in self.chat_ctx.items
            if item.type == "message" and item.role == "user"
        )

    @function_tool()
    async def update_representative_name(
        self, first_name: str, last_initial: str | None = None
    ) -> str:
        """Record the representative's name as they gave it.

        Args:
            first_name: Their first name only, e.g. "Jamie".
            last_initial: The letter of their last name they said, e.g. "R". Leave it
                out when they have not said one; an initial recorded earlier is kept.
        """
        words = first_name.split()
        if not words:
            raise ToolError("Empty name. Ask the representative for their first name.")
        if _single_letter(words[-1]):
            raise ToolError(
                "first_name takes the first name only; pass a last initial the "
                "representative said in last_initial."
            )
        initial = re.sub(r"[\s.]", "", last_initial or "").upper()
        if initial and not _single_letter(initial):
            raise ToolError(
                "last_initial is one letter. Leave it out if the representative did "
                "not give one."
            )
        name = " ".join(words)
        if initial and not _said_initial(self._heard(), name, initial):
            raise ToolError(
                f"The representative has not said {initial} as their last initial. "
                "Record the first name alone unless they give an initial."
            )
        self._first_name = name
        if initial:
            self._initial = initial
        logger.info("Representative name recorded")
        if self._reference_date is not None and self._dated_code is None:
            written, spoken = self._name_lead(name)
            if f"{written} {date_digits(self._reference_date)}" == self._current:
                return "Recorded. The reference is unchanged."
            read_back = await self._record_dated(self._reference_date, written, spoken)
            return f"Recorded. The reference changed with the name. {read_back}"
        if self._initial or self._initial_asked:
            return "Recorded. Now the call reference, if you do not have it yet."
        self._initial_asked = True
        return (
            "Recorded. If you have not asked for their last initial, ask for it once, "
            "together with the call reference if you do not have that yet. Record the "
            "name again only if they give the initial."
        )

    @function_tool()
    async def update_call_reference(self, reference: str) -> str:
        """Record a call reference code exactly as the representative gave it. A
        reference that is their name or a code followed by a date goes to
        reference_with_todays_date instead.

        Args:
            reference: The complete code, e.g. "AB73921".
        """
        reference = reference.strip()
        if not reference:
            raise ToolError(
                "Empty reference. Ask the representative for the call reference."
            )
        words = reference.upper().split()
        if _WRITTEN_DATE.search(reference) or (
            self._first_name is not None and self._first_name.upper() in words
        ):
            raise ToolError(
                "A reference made of the representative's name or a code followed by "
                "a date is recorded with reference_with_todays_date, which adds the "
                "name and the date."
            )
        self._reference_date = self._dated_code = None
        await self._record(reference)
        return (
            "Recorded. Say this to the representative word for word, keeping every "
            f"'as in' phrase: \"The reference I have is {speak_code(reference)}. Is that "
            'correct?" Do not call confirm_call_reference until they confirm.'
        )

    @function_tool()
    async def reference_with_todays_date(
        self, code: str | None = None, other_date: str | None = None
    ) -> str:
        """Record the reference only when the representative says it is their name,
        or a code they give, followed by today's date. Their name and the date are
        added here. Never on your own, and not while they look one up.

        Args:
            code: The code they gave to go before the date, e.g. "AB123". Leave it
                out when the reference is their name and the date.
            other_date: Only if the representative said the reference's date is
                not today's: that date as MM/DD/YYYY. Leave it out otherwise.
        """
        day = self._call_date
        if other_date:
            try:
                day = datetime.strptime(other_date.strip(), "%m/%d/%Y").date()
            except ValueError:
                raise ToolError("other_date is written as MM/DD/YYYY.") from None
            if abs((day - self._call_date).days) > 1:
                raise ToolError(
                    f"Today is {date_digits(self._call_date)}. Leave other_date out "
                    "unless the representative says the reference's date is another."
                )
        code = (code or "").strip()
        if _WRITTEN_DATE.search(code):
            raise ToolError("code is the part before the date; the date is added here.")
        if code:
            self._dated_code = code
            written, spoken = code, speak_code(code) + PAUSE.rstrip()
        elif self._first_name is not None:
            self._dated_code = None
            written, spoken = self._name_lead(self._first_name)
        else:
            raise ToolError(
                "Record the representative's name with update_representative_name "
                "first (ask for it if they have not given it), then call "
                "reference_with_todays_date again."
            )
        self._reference_date = day
        return f"Recorded. {await self._record_dated(day, written, spoken)}"

    def _name_lead(self, first_name: str) -> tuple[str, str]:
        if not self._initial:
            return first_name, f"your name, {first_name},"
        spoken = nato_spell(self._initial) or self._initial
        return f"{first_name} {self._initial}", f"your name, {first_name}, {spoken},"

    async def _record_dated(self, day: date, written: str, spoken: str) -> str:
        await self._record(f"{written} {date_digits(day)}")
        on = "today's date" if day == self._call_date else "the date"
        return (
            "Say this to the representative word for word: "
            f'"The reference I have is {spoken} and {on}, {date_words(day)}. Is that '
            'correct?" Do not call confirm_call_reference until they confirm.'
        )

    async def _record(self, reference: str) -> None:
        self._current = reference
        confirm = self._build_confirm_tool(reference)
        await self.update_tools(
            [t for t in self.tools if t.id != confirm.id] + [confirm]
        )
        logger.info("Call reference recorded, awaiting confirmation")

    def _build_confirm_tool(self, reference: str) -> llm.FunctionTool:
        @function_tool()
        async def confirm_call_reference() -> str | None:
            """Call only after the representative confirms the read-back is correct."""
            if reference != self._current:
                return (
                    "The reference changed since the read-back. Read the current one back "
                    "and ask the representative to confirm it."
                )
            if self._first_name is None and not self._name_asked_at_confirm:
                self._name_asked_at_confirm = True
                return (
                    "Not confirmed yet: record the representative's name as they gave it "
                    "with update_representative_name first (ask for it if they have not "
                    "given it), then call confirm_call_reference again."
                )
            if not self.done():
                logger.info("Call reference confirmed")
                self.complete(
                    CallReferenceResult(
                        reference=reference,
                        representative_name=self.representative_name,
                    )
                )
            return None

        return confirm_call_reference

    @function_tool()
    async def no_reference_available(self, statement: str) -> None:
        """Only when the representative explicitly states that no reference can be provided.

        A reference still being generated, a goodbye, or "anything else?" is not that.

        Args:
            statement: The representative's words saying no reference can be provided.
        """
        if not self.done():
            logger.info("Representative stated no reference is available")
            self.complete(
                CallReferenceResult(
                    reference=None,
                    unavailable_statement=statement,
                    representative_name=self.representative_name,
                )
            )
