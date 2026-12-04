"""Verify the Echo encoding, cache and SSML helpers."""

from __future__ import annotations

import pytest


def test_normalize(audio):
    cmd = audio.ffmpeg_normalize_cmd("my recording.mp3", "normalized.wav", lead_in=0.7)
    assert cmd[:4] == ["ffmpeg", "-y", "-v", "error"]
    assert "my recording.mp3" in cmd
    filters = cmd[cmd.index("-af") + 1]
    assert "loudnorm=I=-16:TP=-1.5" in filters and filters.endswith("adelay=700:all=1")
    assert cmd[-5:] == ["-ar", "24000", "-ac", "1", "normalized.wav"]
    assert "adelay" not in " ".join(audio.ffmpeg_normalize_cmd("a", "b", -14))


@pytest.mark.parametrize(
    ("duration", "count"), [(1, 1), (239.5, 1), (240, 2), (460, 2), (461, 3), (7200, 32)],
)
def test_split_plan(audio, duration, count):
    parts = audio.split_plan(duration)
    assert len(parts) == count
    for index, (start, seconds) in enumerate(parts):
        assert start == pytest.approx(index * duration / count)
        assert seconds == pytest.approx(duration / count)
    assert sum(length for _, length in parts) == pytest.approx(duration)


def test_encode_and_hash(audio):
    cmd = audio.ffmpeg_encode_part_cmd("normalized.wav", "clip.mp3", 230, 115.25)
    assert cmd[:4] == ["ffmpeg", "-y", "-v", "error"]
    for flag, arg in (
        ("-ss", "230.000000"), ("-t", "115.250000"), ("-c:a", "libmp3lame"),
        ("-b:a", "48k"), ("-ar", "24000"), ("-ac", "1"), ("-write_xing", "0"),
    ):
        assert cmd[cmd.index(flag) + 1] == arg
    assert audio.hashed_name("fajr", b"abc") == "fajr_90015098.mp3"
    assert audio.hashed_name("fajr", b"abd") != audio.hashed_name("fajr", b"abc")


def test_ssml(audio):
    assert audio.ssml_audio('https://example.test/a?<b>&c="') == (
        '<audio src="https://example.test/a?&lt;b&gt;&amp;c=&quot;"/>'
    )
    assert audio.ssml_chime() == '<break time="10ms"/>'


def test_probe_and_manifest(audio):
    probe = {
        "codec_name": "mp3", "sample_rate": "24000", "channels": 1,
        "bit_rate": "48000", "duration": "240",
    }
    assert audio.is_echo_compatible(probe)
    assert audio.is_echo_compatible({**probe, "sample_rate": 16000, "channels": 2})
    assert audio.is_echo_compatible({"streams": [probe], "format": {}})
    for field, value in [
        ("codec_name", "aac"), ("sample_rate", 44100), ("channels", 3),
        ("bit_rate", "48001"), ("duration", "240.1"), ("duration", "NaN"),
        ("duration", None),
    ]:
        assert not audio.is_echo_compatible({**probe, field: value})
    assert not audio.is_echo_compatible({})
    manifest = {"fajr_azan": [audio.Part("one_01.mp3", 100), audio.Part("two_02.mp3", 101)]}
    assert audio.manifest_from_json(audio.manifest_to_json(manifest)) == manifest
