import pytest

from dispatch import sample_spec
from voices import DEFAULT_TTS_VOICE_ID, TTS_MODEL, TTS_VOICE_SETTINGS, tts_chain


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("ELEVEN_API_KEY", "test-key")
    monkeypatch.setenv("LIVEKIT_API_KEY", "test-key")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "test-secret")


def test_the_spec_picks_the_voice() -> None:
    assert tts_chain("BIvP0GN1cAtSRTxNHnWS")[0]._opts.voice_id == "BIvP0GN1cAtSRTxNHnWS"


def test_no_voice_on_the_spec_uses_the_workers_default() -> None:
    assert (
        tts_chain(sample_spec().tts_voice_id)[0]._opts.voice_id == DEFAULT_TTS_VOICE_ID
    )


def test_the_primary_speaks_flash_v2_5() -> None:
    primary = tts_chain(None)[0]
    assert primary._opts.model == TTS_MODEL == "eleven_flash_v2_5"


def test_a_worker_without_a_key_still_has_the_fallbacks(monkeypatch) -> None:
    monkeypatch.delenv("ELEVEN_API_KEY")

    chain = tts_chain("BIvP0GN1cAtSRTxNHnWS")

    assert len(chain) == 2
    assert not any(
        hasattr(tts, "_opts") and hasattr(tts._opts, "voice_id") for tts in chain[:1]
    )


def test_voice_settings_are_pinned_on_every_voice() -> None:
    for voice in (None, "BIvP0GN1cAtSRTxNHnWS"):
        assert tts_chain(voice)[0]._opts.voice_settings == TTS_VOICE_SETTINGS
    assert TTS_VOICE_SETTINGS.stability >= 0.7
