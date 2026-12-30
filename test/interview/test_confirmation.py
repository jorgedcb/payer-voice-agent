import pytest
from support.calls import replay, show_response

HISTORY = [
    ("user", "For provider services, press one."),
    ("user", "Please hold for the next available representative."),
    ("user", "Provider services, this is Taylor. Who am I speaking with?"),
    ("assistant", "My name is Mike, last initial S."),
    ("user", "Are you calling from an office or a facility?"),
    ("assistant", "An office."),
    ("user", "What number can we reach you at if we get disconnected?"),
    ("assistant", "Two zero two, five five five, zero one two three. No extension."),
]


@pytest.mark.parametrize(
    "question",
    [
        "Let me check that I have this right: two zero two, five five five, zero one two three. No extension, right?",
        "So that's 202-555-0123, no extension, correct?",
        "And you said Mike, last initial S, calling from an office, correct?",
    ],
)
async def test_correct_readback_gets_only_a_brief_confirmation(
    session,
    start_assistant,
    judge_llm,
    question,
):
    agent = await start_assistant(
        caller_first_name="Mike",
        caller_last_initial="S",
        callback_number="2025550123",
        npi_type="facility",
    )
    await replay(agent, HISTORY)
    result = await session.run(user_input=question)
    show_response(question, result)
    message = result.expect.next_event().is_message(role="assistant")
    await message.judge(
        judge_llm,
        intent=(
            "Briefly acknowledges that the read-back is accurate without restating "
            "the confirmed information or introducing an unrelated topic. Natural "
            "wording and polite acknowledgments may vary; no exact phrase or word "
            "count is required."
        ),
    )
    result.expect.no_more_events()


@pytest.mark.parametrize(
    "question,intent",
    [
        (
            "So the callback is 202-555-0124, direct line, correct?",
            "Corrects the callback to 2025550123 (or corrects only the last digit to "
            "three). Does not affirm the incorrect number.",
        ),
        (
            "So that's 202-555-0123, extension four, correct?",
            "Communicates that the callback number has no extension.",
        ),
        (
            "Can you repeat the callback number slowly?",
            "Provides the complete, correct callback number 2025550123 in response "
            "to the repeat request. Does not merely acknowledge or confirm. "
            "Phrasing, punctuation, and grouping of the digits may vary.",
        ),
        (
            "Is that two zero two, five five five? I missed the last four digits.",
            "Supplies the missing last four digits zero one two three. Does not "
            "merely confirm the incomplete number as if nothing were missing.",
        ),
        (
            "Mike, last initial S, correct? Could you spell your first name for me?",
            "Spells Mike letter by letter (M, I, K, E). Separately giving the "
            "last initial S is also acceptable and does not change the first-name "
            "spelling. Does not stop "
            "at a brief confirmation and ignore the explicit spelling request.",
        ),
        (
            "Mike S, correct? And what is the provider's NPI?",
            "Supplies the requested NPI 1477583926. A brief acknowledgment of the "
            "name is optional.",
        ),
    ],
)
async def test_confirmation_still_handles_corrections_and_repeat_requests(
    session,
    start_assistant,
    judge_llm,
    question,
    intent,
):
    agent = await start_assistant(
        caller_first_name="Mike",
        caller_last_initial="S",
        callback_number="2025550123",
        npi_type="facility",
        npi="1477583926",
    )
    await replay(agent, HISTORY)
    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(judge_llm, intent=intent)
    )
    result.expect.no_more_events()
