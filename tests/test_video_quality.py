"""Tests for strict post-render technical quality checks."""

from __future__ import annotations

import json

from vcut.stages.video_quality import inspect_rendered_video


def _probe_payload(*, duration: float = 10.0, include_audio: bool = True) -> str:
    streams = [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1920,
            "height": 1080,
            "avg_frame_rate": "30/1",
            "duration": str(duration),
        }
    ]
    if include_audio:
        streams.append(
            {
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "44100",
                "channels": 2,
                "duration": str(duration),
            }
        )
    return json.dumps({"streams": streams, "format": {"duration": str(duration)}})


def _write_output(tmp_path):
    output = tmp_path / "out.mp4"
    output.write_bytes(b"x" * 2048)
    return output


def test_render_quality_passes_complete_decodable_video(monkeypatch, tmp_path) -> None:
    output = _write_output(tmp_path)

    def fake_run(command):
        if "-show_streams" in command:
            return _probe_payload(), ""
        return "", "[Parsed_volumedetect] max_volume: -1.2 dB"

    monkeypatch.setattr("vcut.stages.video_quality._run_media_command", fake_run)
    monkeypatch.setattr("vcut.stages.video_quality.resolve_ffprobe_command", lambda: "ffprobe")
    monkeypatch.setattr("vcut.stages.video_quality.resolve_ffmpeg_command", lambda: "ffmpeg")

    report = inspect_rendered_video(
        output_video=str(output),
        expected_clip_count=4,
        rendered_clip_count=4,
        expected_duration_seconds=10.0,
        render_config={
            "target_fps": 30,
            "target_audio_sample_rate": 44100,
            "target_audio_channels": 2,
        },
    )

    assert report["status"] == "passed"
    assert report["issues"] == []
    assert report["actual"]["has_video"] is True
    assert report["actual"]["has_audio"] is True
    assert report["detections"]["max_volume_db"] == -1.2


def test_render_quality_rejects_missing_audio_and_duration_mismatch(monkeypatch, tmp_path) -> None:
    output = _write_output(tmp_path)

    def fake_run(command):
        assert "-show_streams" in command
        return _probe_payload(duration=6.0, include_audio=False), ""

    monkeypatch.setattr("vcut.stages.video_quality._run_media_command", fake_run)

    report = inspect_rendered_video(
        output_video=str(output),
        expected_clip_count=3,
        rendered_clip_count=2,
        expected_duration_seconds=10.0,
    )

    assert report["status"] == "failed"
    codes = {issue["code"] for issue in report["issues"]}
    assert {"clip_count_mismatch", "audio_stream_missing", "duration_mismatch"} <= codes


def test_render_quality_rejects_long_black_freeze_silence_and_low_volume(
    monkeypatch,
    tmp_path,
) -> None:
    output = _write_output(tmp_path)

    def fake_run(command):
        if "-show_streams" in command:
            return _probe_payload(), ""
        return "", "\n".join(
            [
                "black_start:0 black_end:3.2 black_duration:3.2",
                "freeze_start:1 freeze_duration:5.1 freeze_end:6.1",
                "silence_start:2 silence_end:7.2 silence_duration:5.2",
                "max_volume: -60.0 dB",
            ]
        )

    monkeypatch.setattr("vcut.stages.video_quality._run_media_command", fake_run)

    report = inspect_rendered_video(
        output_video=str(output),
        expected_clip_count=2,
        rendered_clip_count=2,
        expected_duration_seconds=10.0,
    )

    assert report["status"] == "failed"
    codes = {issue["code"] for issue in report["issues"]}
    assert {"long_black", "long_freeze", "long_silence", "audio_too_quiet"} <= codes


def test_render_quality_rejects_probe_or_decode_scan_failure(monkeypatch, tmp_path) -> None:
    output = _write_output(tmp_path)
    calls = {"count": 0}

    def fake_run(_command):
        calls["count"] += 1
        if calls["count"] == 1:
            return _probe_payload(), ""
        raise RuntimeError("decode failed")

    monkeypatch.setattr("vcut.stages.video_quality._run_media_command", fake_run)

    report = inspect_rendered_video(
        output_video=str(output),
        expected_clip_count=1,
        rendered_clip_count=1,
        expected_duration_seconds=10.0,
    )

    assert report["status"] == "failed"
    assert {issue["code"] for issue in report["issues"]} == {"decode_scan_failed"}


def test_render_quality_rejects_missing_output_without_running_tools(monkeypatch, tmp_path) -> None:
    def must_not_run(_command):
        raise AssertionError("must not run")

    monkeypatch.setattr("vcut.stages.video_quality._run_media_command", must_not_run)

    report = inspect_rendered_video(
        output_video=str(tmp_path / "missing.mp4"),
        expected_clip_count=1,
        rendered_clip_count=1,
        expected_duration_seconds=2.0,
    )

    assert report["status"] == "failed"
    assert report["issues"][0]["code"] == "output_missing"
