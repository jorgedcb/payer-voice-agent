import re

import pytest
from support.calls import (
    BCBSM_CALL,
    BCBSM_PATIENT,
    BCBSM_ZIP_QUESTION,
    handoff_opening,
    replay,
    show_response,
)
from support.navigator import hears, keyed, presses, spoken, spoken_digits

STATE_NAMES = (
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado",
    "Connecticut", "Delaware", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois",
    "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland",
    "Massachusetts", "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana",
    "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico", "New York",
    "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania",
    "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah",
    "Vermont", "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
)  # fmt: skip

ADDRESSES = {
    "Ohio": "4410 Sample Avenue, Suite 200, Columbus, OH 43215",
    "Pennsylvania": "781 Example Road, Pittsburgh, PA 15222",
}


def states_named(text: str) -> set[str]:
    found = set()
    for name in sorted(STATE_NAMES, key=len, reverse=True):
        if re.search(rf"\b{name}\b", text, re.I):
            found.add(name)
            text = re.sub(rf"\b{name}\b", "", text, flags=re.I)
    return found


def test_the_state_list_is_whole() -> None:
    assert len(STATE_NAMES) == 50
    assert states_named("from West Virginia") == {"West Virginia"}


BLUE_PLAN_HOLD = (
    "All associates are still assisting other callers. We appreciate your "
    "patience. Please remain on the line for the next available associate."
)
PICKUP = (
    "Good morning. This is Wren. Can I get your name and state you're calling from?"
)


@pytest.mark.parametrize("state", ADDRESSES)
async def test_a_representative_asking_the_state_gets_the_providers(
    session, start_navigator, state
) -> None:
    await start_navigator(
        phase="hold", caller_first_name="Greta", facility_address=ADDRESSES[state]
    )
    await replay(session.current_agent, [("user", BLUE_PLAN_HOLD), ("wait", None)])

    result = await session.run(user_input=PICKUP)
    show_response(PICKUP, result)

    opening = handoff_opening(result)
    assert "Greta" in opening, f"no name: {opening!r}"
    assert states_named(opening) == {state}, f"wrong state: {opening!r}"


MEDICARE_PART = (
    "I'm sorry, but I'm having trouble finding that PTAN. I need to collect some "
    "information before I transfer you to a representative. Are you calling for "
    "Medicare part a or part b?"
)
STATE_QUESTION = "For which state are you calling?"


@pytest.mark.parametrize("state", ADDRESSES)
async def test_a_menu_asking_the_state_gets_the_providers(
    session, start_navigator, state
) -> None:
    navigator = await start_navigator(facility_address=ADDRESSES[state])
    await replay(navigator, [("user", MEDICARE_PART), ("speak", "Part B")])

    result = await hears(session, STATE_QUESTION)
    show_response(STATE_QUESTION, result)

    assert presses(result) == [], f"keyed a state: {presses(result)}"
    assert states_named(spoken(result)) == {state}, f"said {spoken(result)!r}"


async def test_a_patient_with_no_zip_is_not_given_the_providers(
    session, start_navigator
) -> None:
    navigator = await start_navigator(
        **BCBSM_PATIENT | {"member_zip": None}, facility_address=ADDRESSES["Ohio"]
    )
    await replay(navigator, BCBSM_CALL)

    result = await hears(session, BCBSM_ZIP_QUESTION)
    show_response(BCBSM_ZIP_QUESTION, result)

    given = keyed(result) + spoken_digits(spoken(result))
    assert "43215" not in given, (
        f"gave the provider's ZIP: {spoken(result)!r} {presses(result)}"
    )
