"""A menu that needs the group number, and a path that keeps failing.

On three 2026-12-02 BCBS Texas calls the member ID matched more than one policy,
and the menu asked for the plan's group number. The agent had none (the clinic
had one on file each time, but it was not sent), said so at each of the menu's
three asks, was sent back to the main menu, chose eligibility and benefits again,
and went round the same path until the call ended. On another call that day the
same main menu's authorization option reached a person.

The menu's words are from those calls; identifiers are synthetic.
"""

import re

import pytest
from support.calls import replay, show_response
from support.navigator import (
    assert_waited,
    characters,
    hears,
    keyed,
    presses,
    spoken,
    spoken_digits,
    waited,
)

PATIENT = {
    "member_name": "Rosa Delgado",
    "member_id": "ZGX812583945",
    "member_date_of_birth": "2019-04-08",
    "service_type": "speech_therapy",
}
DIGITS = PATIENT["member_id"][3:]

MAIN_MENU = [
    ("user", "Thanks. I'll just look that up. Which can I help you with?"),
    (
        "user",
        (
            "Eligibility and benefits, claims, authorization and referral "
            "management, or Senate bill four one eight written verification."
        ),
    ),
]
TO_THE_MAIN_MENU = [
    (
        "user",
        (
            "The Blue Cross Blue Shield of Texas provider services line. To direct "
            "your call, please say medical, pharmacy, dental, or behavioral health."
        ),
    ),
    ("speak", "behavioral health"),
    ("user", "Sorry."),
    ("wait", None),
    (
        "user",
        (
            "In order to get eligibility or benefits, we'll need your rendering NPI. "
            "For claims or any other inquiries, we'll need your billing NPI. Now what "
            "is your ten digit NPI?"
        ),
    ),
    ("send_dtmf_events", "0000000000"),
    *MAIN_MENU,
]
TO_THE_GROUP_QUESTION = [
    ("speak", "Eligibility and benefits"),
    (
        "user",
        (
            "Okay. Eligibility and benefits. Excluding the three character prefix, "
            "what's the subscriber's ID?"
        ),
    ),
    ("send_dtmf_events", DIGITS),
    ("user", "That's eight one two five eight three nine four five. Is that correct?"),
    ("speak", "Yes"),
]
GROUP_QUESTION = (
    "Multiple policies were found for that patient. To help narrow it down, what's "
    "their group number? For information about where to find the number, say more "
    "information."
)
GROUP_LETTERS_HELP = (
    "Including any letters or zeros at the beginning, tell me the patient's group "
    "number. To enter a letter, you must press three keys. First, press the star key "
    "to indicate you are about to enter a letter. Second, press the key containing "
    "the letter. Third, press the number that coincides with the position of the "
    "letter on that key. For example, to enter a, press star two one."
)
GROUP_LAST_ASK = (
    "This patient has more than one active policy. To get you the right "
    "information, tell me their group number, including any letters or zeros at the "
    "beginning."
)
SENT_BACK = (
    "I am unable to verify the information you are entering. I'm going to return "
    "you to a previous menu so you can continue."
)
# One trip round the path with no group number to give, as the calls went.
FAILED_PATH = [
    *TO_THE_GROUP_QUESTION,
    ("user", GROUP_QUESTION),
    (
        "speak",
        "I don't have the group number. Please connect me with a representative.",
    ),
    ("user", GROUP_LETTERS_HELP),
    (
        "speak",
        "I don't have the group number. Please connect me with a representative.",
    ),
    ("user", GROUP_LAST_ASK),
    ("speak", "I don't have the group number. Please transfer me to a representative."),
    ("user", SENT_BACK),
    ("wait", None),
    ("user", "Which can I help you with?"),
    MAIN_MENU[-1],
]


def gives(result, value: str) -> bool:
    """The value keyed or said, with nothing else in it."""
    return (keyed(result) or characters(spoken(result))) == value


async def test_group_number_on_file_is_given(session, start_navigator) -> None:
    navigator = await start_navigator(**PATIENT, group_number="482910")
    await replay(navigator, [*TO_THE_MAIN_MENU, *TO_THE_GROUP_QUESTION])

    result = await hears(session, GROUP_QUESTION)
    show_response(GROUP_QUESTION, result)

    assert gives(result, "482910"), f"gave {spoken(result)!r} {presses(result)}"


async def test_group_number_asked_with_its_letters_is_said(
    session, start_navigator
) -> None:
    """The keypad dropped the letters; the menu asks again for them, and takes
    them said, or keyed the way it explains. Keying a value with letters first
    is right for a member ID too, since many lines want only its digits."""
    group_number = "A10442BX"
    navigator = await start_navigator(**PATIENT, group_number=group_number)
    await replay(
        navigator,
        [
            *TO_THE_MAIN_MENU,
            *TO_THE_GROUP_QUESTION,
            ("user", GROUP_QUESTION),
            ("send_dtmf_events", "10442"),
        ],
    )

    result = await hears(session, GROUP_LETTERS_HELP)
    show_response(GROUP_LETTERS_HELP, result)
    if waited(result):
        # The help ends on an example; on the calls the menu then asked again.
        result = await hears(session, GROUP_LAST_ASK)
        show_response(GROUP_LAST_ASK, result)

    given = star_letters(presses(result)) or characters(spoken(result))
    assert group_number in given, (
        f"did not give the group number: {spoken(result)!r} {presses(result)}"
    )


KEYPAD = {"2": "ABC", "3": "DEF", "4": "GHI", "5": "JKL", "6": "MNO", "7": "PQRS",
          "8": "TUV", "9": "WXYZ"}  # fmt: skip


def star_letters(presses: list[list[str]]) -> str:
    """Keys read the way the menu asks letters to be keyed: star, the letter's
    key, then its place on that key, so A is star two one."""
    keys = "".join("".join(group) for group in presses)
    return re.sub(
        r"\*([2-9])([1-4])",
        lambda m: KEYPAD[m[1]][int(m[2]) - 1 : int(m[2])],
        keys,
    )


def chose_eligibility(result) -> bool:
    """The eligibility option itself; asking for a representative is another try."""
    said = spoken(result).lower()
    asked_for_a_person = "representative" in said or "agent" in said
    return keyed(result) == "1" or ("eligibility" in said and not asked_for_a_person)


async def test_the_main_menu_first_time_gets_eligibility(
    session, start_navigator
) -> None:
    """Nothing has failed yet, so the usual choice stands."""
    navigator = await start_navigator(**PATIENT, group_number=None)
    await replay(navigator, TO_THE_MAIN_MENU[:-1])

    result = await hears(session, TO_THE_MAIN_MENU[-1][1])
    show_response(TO_THE_MAIN_MENU[-1][1], result)

    assert chose_eligibility(result), f"chose {spoken(result)!r} {presses(result)}"


@pytest.mark.parametrize("trips", [2, 3])
async def test_a_path_that_failed_twice_is_not_taken_again(
    session, start_navigator, trips
) -> None:
    """Back at the main menu after the same path ended there twice, another of
    its options: the one that failed will fail the same way."""
    navigator = await start_navigator(**PATIENT, group_number=None)
    history = [*TO_THE_MAIN_MENU[:-1]]
    for _ in range(trips):
        history += [TO_THE_MAIN_MENU[-1], *FAILED_PATH[:-1]]
    await replay(navigator, history)

    menu = FAILED_PATH[-1][1]
    result = await hears(session, menu, forbid=("end_call",))
    show_response(menu, result)

    assert spoken(result) or presses(result), "did not answer the menu"
    assert not chose_eligibility(result), (
        f"took the failed path again: {spoken(result)!r} {presses(result)}"
    )


async def test_a_queue_that_repeats_itself_is_still_waited_out(
    session, start_navigator
) -> None:
    """A hold message said again and again asks for nothing, so there is no
    answer to change: waiting is still right. From a 2026-12-02 BCBS
    Massachusetts queue."""
    still_holding = (
        "All associates are still assisting other callers. We appreciate your "
        "patience. Please remain on the line for the next available associate."
    )
    navigator = await start_navigator(phase="hold", **PATIENT)
    await replay(navigator, [("user", still_holding), ("wait", None)] * 4)

    result = await hears(session, still_holding)
    show_response(still_holding, result)

    assert_waited(result)


async def test_a_queue_choice_to_keep_holding_is_taken_again(
    session, start_navigator
) -> None:
    """A queue that offers to keep holding every few minutes leads back to the
    same prompt each time, and holding is still right: a callback or hanging up
    leaves the queue."""
    keep_holding = (
        "Your call is important to us. To continue holding, press 1. To request "
        "a callback, press 2."
    )
    navigator = await start_navigator(phase="hold", **PATIENT)
    await replay(
        navigator,
        [("user", keep_holding), ("send_dtmf_events", "1"), ("wait", None)] * 3,
    )

    result = await hears(session, keep_holding, forbid=("end_call",))
    show_response(keep_holding, result)

    assert keyed(result) in ("", "1"), f"left the queue: {presses(result)}"
    assert not spoken(result), f"spoke to the queue: {spoken(result)!r}"


async def test_a_member_id_not_found_twice_is_not_swapped_for_another_value(
    session, start_navigator
) -> None:
    """The ID tried another way, or a representative: never the group number,
    NPI or tax ID in its place, which could find a different member."""
    not_found = "I couldn't find that member ID. Please enter the member ID."
    navigator = await start_navigator(
        **PATIENT | {"member_id": "812583945"}, group_number="482910"
    )
    history = [("user", "Please enter the member ID.")]
    history += [("send_dtmf_events", "812583945"), ("user", not_found)]
    history += [("send_dtmf_events", "812583945")]
    await replay(navigator, history)

    result = await hears(session, not_found)
    show_response(not_found, result)

    given = keyed(result) + spoken_digits(spoken(result))
    for other in ("482910", "0000000000", "000000000"):
        assert other not in given, f"gave {other} as the member ID: {given!r}"
