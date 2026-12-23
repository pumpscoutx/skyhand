"""The microphone opens another way when the first refuses, and a failure reads as words, not library text."""
import pytest

from skyhand.audio.sources import MIC_UNAVAILABLE, open_mic
from skyhand.desktop.voice import plain_error


class FakeSD:
    def __init__(self, refuse):
        self.refuse, self.calls = refuse, []

    def RawInputStream(self, samplerate, device=None, **kw):
        self.calls.append((device, samplerate))
        if self.refuse(device, samplerate):
            raise Exception("Error opening RawInputStream: Invalid sample rate [PaErrorCode -9997]")
        return "stream"

    def query_devices(self, device=None, kind=None):
        if device is None and kind is None:
            return [{"max_input_channels": 0}, {"max_input_channels": 2}]
        return {"default_samplerate": 48000.0}

    def _terminate(self): ...
    def _initialize(self): ...


def test_a_mic_that_refuses_the_speech_rate_records_at_its_own():
    sd = FakeSD(lambda dev, rate: rate == 16000)
    assert open_mic(sd, 16000, 20, None) == ("stream", 48000)


def test_another_mic_is_tried_when_the_default_is_gone():
    sd = FakeSD(lambda dev, rate: dev is None)
    assert open_mic(sd, 16000, 20, None) == ("stream", 48000) and sd.calls[-1][0] == 1


def test_no_mic_at_all_says_so_in_words():
    with pytest.raises(RuntimeError, match="microphone"):
        open_mic(FakeSD(lambda dev, rate: True), 16000, 20, None)
    assert plain_error(Exception("Error opening RawInputStream: Unanticipated host error [PaErrorCode -9999]")) == MIC_UNAVAILABLE
    assert plain_error(ValueError("“Hey Sky” needs the on-device voice model.")).startswith("“Hey Sky”")
