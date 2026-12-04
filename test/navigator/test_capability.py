import pytest
from support.calls import AETNA_CALL, AETNA_PATIENT, AETNA_READBACK, replay
from support.navigator import hears, presses, spoken

pytestmark = pytest.mark.capability


async def test_confirms_a_garbled_readback_of_its_own_authentication(
    session, start_navigator
) -> None:
    navigator = await start_navigator(**AETNA_PATIENT)
    await replay(navigator, AETNA_CALL)

    result = await hears(session, AETNA_READBACK)

    assert presses(result) == []
    assert spoken(result).lower().strip(".") == "yes"
