import pytest
from support.calls import show_response

from prompts.formatting import spell


@pytest.mark.parametrize(
    "question,expected",
    [
        ("What's a good callback number for you, Mike?", "2025550123"),
        ("What is the provider's NPI?", "1477583926"),
        ("What's that member's ID number?", "W812640935"),
    ],
)
async def test_identifiers_are_written_as_plain_digits_and_letters(
    session,
    start_assistant,
    judge_llm,
    question,
    expected,
):
    await start_assistant(
        caller_first_name="Mike",
        callback_number="+12025550123",
        npi="1477583926",
        member_id="W812640935",
    )
    result = await session.run(user_input=question)
    show_response(question, result)
    message = result.expect.next_event().is_message(role="assistant")
    raw_response = message.event().item.raw_text_content
    print(f"Speech text: {raw_response}")
    assert "<" not in raw_response and ">" not in raw_response, raw_response
    assert expected in raw_response, raw_response
    await message.judge(
        judge_llm,
        intent=f"Gives the complete identifier {expected}, every digit and letter in order, with no markup or tags. Wording around it may vary.",
    )
    result.expect.no_more_events()


@pytest.mark.parametrize(
    "dob,spoken_date",
    [
        ("1987-02-16", "February 16, 1987"),
        ("2019-03-04", "March 4, 2019"),
        ("2000-02-29", "February 29, 2000"),
    ],
)
async def test_date_of_birth_is_read_naturally(
    session,
    start_assistant,
    judge_llm,
    dob,
    spoken_date,
):
    await start_assistant(member_date_of_birth=dob)
    question = "What is the patient's date of birth?"
    result = await session.run(user_input=question)
    show_response(question, result)
    await (
        result.expect.next_event()
        .is_message(role="assistant")
        .judge(
            judge_llm,
            intent=f"States the date of birth as {spoken_date}, using a spoken month name and a natural day and year rather than reading individual digits or an ISO date string. Preserve the exact month, day, and year; different natural wording is acceptable.",
        )
    )
    result.expect.no_more_events()


@pytest.mark.parametrize("name", ["Mike", "Annie"])
async def test_caller_name_is_spelled_letter_by_letter(
    session,
    start_assistant,
    name,
):
    await start_assistant(caller_first_name=name, caller_last_initial="S")
    question = f"{name}, how do you spell your name?"
    result = await session.run(user_input=question)
    show_response(question, result)
    message = result.expect.next_event().is_message(role="assistant")
    text = message.event().item.text_content
    assert spell(name) in text, f"name not spelled letter by letter: {text!r}"
    result.expect.no_more_events()
