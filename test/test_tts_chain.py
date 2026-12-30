import pytest
from livekit.agents.utils import is_given

from dispatch import sample_spec
from voices import DEFAULT_TTS_VOICE_ID, TTS_MODEL, tts_chain


@pytest.fixture(autouse=True)
def _keys(monkeypatch, inference_credentials):
    monkeypatch.setenv("ELEVEN_API_KEY", "test-key")


def test_the_spec_picks_the_voice() -> None:
    assert tts_chain("BIvP0GN1cAtSRTxNHnWS")[0]._opts.voice_id == "BIvP0GN1cAtSRTxNHnWS"


def test_no_voice_on_the_spec_uses_the_workers_default() -> None:
    assert (
        tts_chain(sample_spec().tts_voice_id)[0]._opts.voice_id == DEFAULT_TTS_VOICE_ID
    )


def test_the_primary_speaks_v4_turbo() -> None:
    assert tts_chain(None)[0]._opts.model == TTS_MODEL == "eleven_v4_turbo"


def test_a_worker_without_a_key_still_has_the_fallbacks(monkeypatch) -> None:
    monkeypatch.delenv("ELEVEN_API_KEY")

    chain = tts_chain("BIvP0GN1cAtSRTxNHnWS")

    assert len(chain) == 2
    assert not any(
        hasattr(tts, "_opts") and hasattr(tts._opts, "voice_id") for tts in chain[:1]
    )


def test_every_voice_speaks_with_its_own_stored_settings() -> None:
    for voice in (None, "BIvP0GN1cAtSRTxNHnWS"):
        assert not is_given(tts_chain(voice)[0]._opts.voice_settings)
