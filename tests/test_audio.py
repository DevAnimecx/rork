from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from rork.audio import SCORE_PRESETS, note_to_freq, synthesize_score, synthesize_to
from rork.util import RorkError, read_json


def test_note_to_freq():
    assert abs(note_to_freq("A4") - 440.0) < 1e-6
    assert abs(note_to_freq("A2") - 110.0) < 1e-6
    assert abs(note_to_freq("C4") - 261.6256) < 0.01
    assert abs(note_to_freq("Bb1") - 58.2705) < 0.01
    assert abs(note_to_freq("F#3") - 184.9972) < 0.01
    with pytest.raises(RorkError):
        note_to_freq("H4")
    with pytest.raises(RorkError):
        note_to_freq("")


@pytest.mark.parametrize("preset", sorted(SCORE_PRESETS))
def test_presets_valid_shape(preset):
    p = SCORE_PRESETS[preset]
    assert p["bpm"] > 0 and p["chords"]
    for chord in p["chords"]:
        for note in chord:
            assert note_to_freq(note) > 20


def test_short_score_wav_format_and_determinism(tmp_path: Path):
    spec = {"preset": "aurora_pulse", "duration": 2.0, "sample_rate": 24000, "bpm": 120, "seed": 7}
    wav1 = tmp_path / "a.wav"
    wav2 = tmp_path / "b.wav"
    meta = synthesize_to(spec, wav1, tmp_path / "a.json")
    synthesize_score(spec, wav2)
    assert wav1.read_bytes() == wav2.read_bytes()
    with wave.open(str(wav1), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() == 2 * 24000
        raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").reshape(-1, 2)
    peak = np.max(np.abs(raw.astype(np.int32))) / 32767.0
    assert 0.8 <= peak <= 1.0
    assert np.max(np.abs(raw)) > 1000  # not silence
    meta2 = read_json(tmp_path / "a.json")
    assert meta2["preset"] == "aurora_pulse" and meta2["channels"] == 2 and meta2["sample_rate"] == 24000
    assert meta["rms_dbfs"] < 0 and meta["peak_dbfs"] <= 0.1
    kinds = {e["type"] for e in meta["events"]}
    assert {"chord", "impact"} <= kinds
    # different seed → different tail (noise-driven layers)
    wav3 = tmp_path / "c.wav"
    synthesize_score({**spec, "seed": 8}, wav3)
    assert wav3.read_bytes() != wav1.read_bytes()


def test_custom_sections_and_bad_preset(tmp_path: Path):
    spec = {
        "preset": "clean_minimal", "duration": 1.5, "sample_rate": 24000, "seed": 3,
        "sections": [{"start": 0.0, "end": 0.75, "chord": ["C3", "G3", "E4"], "density": 0.9},
                     {"start": 0.75, "end": 1.5, "chord": ["A2", "E3", "C4"], "density": 0.4}],
    }
    meta = synthesize_score(spec, tmp_path / "s.wav")
    assert [s["chord"] for s in meta["sections"]] == [["C3", "G3", "E4"], ["A2", "E3", "C4"]]
    with pytest.raises(RorkError):
        synthesize_score({"preset": "nope", "duration": 1.0}, tmp_path / "x.wav")
