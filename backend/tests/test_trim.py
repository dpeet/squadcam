"""Source trim tests (clip-reanalyze 5.5/5.10): keyframe snap + stream-copy cut.

The `slow` half cuts a real lavfi source (testsrc at 30 fps keyed every 15 frames,
so keyframes land every 0.5s like the NVIDIA captures, plus two sine tracks like
their game + mic audio) in tmp_path. The fast half monkeypatches `subprocess.run`
for the validation branches, and exercises the shared source guard.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from squadcam_backend import trim
from squadcam_backend.clip_delete import SourceCaptureRefused, guarded_source_path
from squadcam_backend.config import Settings
from squadcam_backend.models import Clip, User
from squadcam_backend.trim import TrimFailed, cut_source, snap_start

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not on PATH",
)


def _make_source(path: Path) -> None:
    """6s of 30 fps testsrc keyed every 0.5s, plus two audio tracks."""
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc=size=160x120:rate=30:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=6",
         "-map", "0:v", "-map", "1:a", "-map", "2:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "15", "-keyint_min", "15",
         "-sc_threshold", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        check=True, capture_output=True,
    )


@pytest.fixture
def source(tmp_path) -> Path:
    src = tmp_path / "drop" / "Devon" / "Battlefield 6 2026.08.21 - 21.22.04.01.DVR.mp4"
    src.parent.mkdir(parents=True)
    _make_source(src)
    os.chmod(src, 0o640)
    return src


@pytest.mark.slow
@needs_ffmpeg
def test_snap_start_snaps_to_the_closest_half_second(source):
    assert snap_start(source, 2.1, latest_s=5.0) == pytest.approx(2.0, abs=0.01)
    assert snap_start(source, 2.4, latest_s=5.0) == pytest.approx(2.5, abs=0.01)
    assert snap_start(source, 0.2, latest_s=5.0) == 0.0  # within 0.25s of the first keyframe


@pytest.mark.slow
@needs_ffmpeg
def test_cut_source_keeps_the_span_every_stream_and_the_mode(source, tmp_path):
    backup = tmp_path / "media" / "trim_originals" / "1-1.mp4"
    before = source.read_bytes()
    ino = source.stat().st_ino

    got = cut_source(source, 2.0, 4.0, trim.probe_duration(source), expected_ino=ino, backup=backup)

    assert got == pytest.approx(2.0, abs=0.25)
    assert trim.probe_duration(source) == pytest.approx(2.0, abs=0.25)
    assert trim._stream_count(source) == 3
    assert oct(source.stat().st_mode & 0o777) == oct(0o640)
    assert source.stat().st_ino != ino  # replaced, not rewritten in place
    assert not list(source.parent.glob("*.kftrim.part"))
    # The recovery link holds the pre-cut bytes.
    assert backup.read_bytes() == before


@pytest.mark.slow
@needs_ffmpeg
def test_cut_source_to_the_end_omits_the_duration_limit(source, tmp_path):
    duration = trim.probe_duration(source)
    got = cut_source(
        source, 4.0, duration, duration,
        expected_ino=source.stat().st_ino, backup=tmp_path / "b.mp4",
    )
    assert got == pytest.approx(duration - 4.0, abs=0.25)


@pytest.mark.slow
@needs_ffmpeg
def test_a_failed_ffmpeg_leaves_the_source_byte_identical(source, tmp_path):
    before = source.read_bytes()
    with pytest.raises(TrimFailed):
        # A start past the end: ffmpeg writes nothing usable and validation fails.
        cut_source(source, 50.0, 60.0, 6.0, expected_ino=source.stat().st_ino,
                   backup=tmp_path / "b.mp4")
    assert source.read_bytes() == before
    assert not list(source.parent.glob("*.kftrim.part"))
    assert not (tmp_path / "b.mp4").exists()


@pytest.mark.slow
@needs_ffmpeg
def test_a_source_replaced_mid_cut_is_left_alone(source, tmp_path, monkeypatch):
    ino = source.stat().st_ino
    real_run = subprocess.run
    replacement = b"the owner's new file"

    def _run_then_replace(cmd, *a, **k):
        out = real_run(cmd, *a, **k)
        if cmd[0] == "ffmpeg":
            # Between the probe and the swap, a different file takes the name.
            source.unlink()
            source.write_bytes(replacement)
        return out

    monkeypatch.setattr(trim.subprocess, "run", _run_then_replace)
    with pytest.raises(TrimFailed, match="source changed"):
        cut_source(source, 2.0, 4.0, 6.0, expected_ino=ino, backup=tmp_path / "b.mp4")
    assert source.read_bytes() == replacement
    assert not list(source.parent.glob("*.kftrim.part"))


@pytest.mark.slow
@needs_ffmpeg
def test_a_leftover_backup_link_from_a_crash_does_not_block_the_rerun(source, tmp_path):
    backup = tmp_path / "trim_originals" / "1-1.mp4"
    backup.parent.mkdir()
    os.link(source, backup)  # a crash between the link and the replace
    got = cut_source(source, 2.0, 4.0, 6.0, expected_ino=source.stat().st_ino, backup=backup)
    assert got == pytest.approx(2.0, abs=0.25)
    assert trim.probe_duration(backup) == pytest.approx(6.0, abs=0.1)


# --- fast: validation branches with subprocess.run stubbed ---------------------


class _Done:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "") -> None:
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


def _stub_ffmpeg(monkeypatch, *, part_duration: float, part_streams: int, src_streams: int = 3):
    """ffmpeg 'writes' the part; ffprobe answers per file."""

    def _run(cmd, *a, **k):
        target = Path(cmd[-1])
        if cmd[0] == "ffmpeg":
            target.write_bytes(b"part")
            return _Done()
        is_part = target.name.endswith(trim.PART_SUFFIX)
        if "format=duration" in cmd:
            return _Done(f'{{"format": {{"duration": "{part_duration}"}}}}')
        streams = part_streams if is_part else src_streams
        return _Done(json.dumps({"streams": [{"index": i} for i in range(streams)]}))

    monkeypatch.setattr(trim.subprocess, "run", _run)


def test_a_part_of_the_wrong_length_is_discarded(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"original")
    _stub_ffmpeg(monkeypatch, part_duration=5.0, part_streams=3)
    with pytest.raises(TrimFailed, match="expected 2.00s"):
        cut_source(src, 2.0, 4.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b.mp4")
    assert src.read_bytes() == b"original"
    assert not (tmp_path / ("clip.mp4" + trim.PART_SUFFIX)).exists()


def test_a_part_that_lost_a_stream_is_discarded(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"original")
    _stub_ffmpeg(monkeypatch, part_duration=2.0, part_streams=2)
    with pytest.raises(TrimFailed, match="lost a stream"):
        cut_source(src, 2.0, 4.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b.mp4")
    assert src.read_bytes() == b"original"


def test_a_source_whose_inode_is_not_the_committed_one_is_refused(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"original")
    _stub_ffmpeg(monkeypatch, part_duration=2.0, part_streams=3)
    with pytest.raises(TrimFailed, match="source changed"):
        cut_source(src, 2.0, 4.0, 6.0, expected_ino=src.stat().st_ino + 1,
                   backup=tmp_path / "b.mp4")
    assert src.read_bytes() == b"original"


def test_the_cut_command_seeks_past_the_keyframe_and_omits_bounds_at_the_ends(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    cmds: list[list[str]] = []

    def _run(cmd, *a, **k):
        if cmd[0] == "ffmpeg":
            cmds.append(cmd)
            Path(cmd[-1]).write_bytes(b"part")
            return _Done()
        if "format=duration" in cmd:
            return _Done('{"format": {"duration": "4.0"}}')  # both cuts keep 4s
        return _Done('{"streams": [{"index": 0}]}')

    monkeypatch.setattr(trim.subprocess, "run", _run)
    src.write_bytes(b"original")
    cut_source(src, 2.0, 6.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b1.mp4")
    assert cmds[-1][cmds[-1].index("-ss") + 1] == "2.001"
    assert "-t" not in cmds[-1]  # the end is the source's end: keep the tail

    src.write_bytes(b"original")
    cut_source(src, 0.0, 4.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b2.mp4")
    assert "-ss" not in cmds[-1]  # a start of 0 needs no seek
    assert cmds[-1][cmds[-1].index("-t") + 1] == "4.000"


def test_snap_start_without_keyframes_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(
        trim.subprocess, "run",
        lambda *a, **k: _Done('{"packets": [{"pts_time": "0.0", "flags": "__"}]}'),
    )
    with pytest.raises(TrimFailed, match="no_keyframes"):
        snap_start(tmp_path / "clip.mp4", 2.0, latest_s=5.0)


def _keyframes(monkeypatch, times: list[float]) -> None:
    packets = [{"pts_time": str(t), "flags": "K__"} for t in times]
    monkeypatch.setattr(
        trim.subprocess, "run",
        lambda *a, **k: _Done(json.dumps({"packets": packets, "format": {"start_time": "0.0"}})),
    )


@pytest.mark.parametrize(
    ("ask", "latest", "expected"),
    [
        (13.0, 17.0, 10.77),  # nearest is 14.97, 2s past the ask: keep extra instead
        (15.1, 17.0, 14.97),  # within 0.25s: the nearest, either way
        (14.8, 14.9, 10.77),  # nearest is past the latest start that keeps 1s
        (0.7, 5.0, 0.0),  # 1.05 is 0.35s off: the keyframe before is the file start
    ],
)
def test_snap_start_never_cuts_asked_for_footage_on_sparse_keyframes(
    tmp_path, monkeypatch, ask, latest, expected
):
    # The -share.mp4 sources key 1-10s apart (a prod clip's real spacing).
    _keyframes(monkeypatch, [0.0, 1.05, 5.57, 10.77, 14.97])
    assert snap_start(tmp_path / "clip.mp4", ask, latest_s=latest) == expected


def test_cut_source_replaces_a_planted_part_link_instead_of_writing_through_it(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"original")
    victim = tmp_path / "victim.db"
    victim.write_bytes(b"precious")
    (tmp_path / ("clip.mp4" + trim.PART_SUFFIX)).symlink_to(victim)
    _stub_ffmpeg(monkeypatch, part_duration=2.0, part_streams=3)

    cut_source(src, 2.0, 4.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b.mp4")

    assert victim.read_bytes() == b"precious"
    assert not src.is_symlink() and src.read_bytes() == b"part"


def test_cut_source_refuses_a_part_that_is_not_a_regular_file(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"original")
    victim = tmp_path / "victim.db"
    victim.write_bytes(b"precious")

    def _run(cmd, *a, **k):
        target = Path(cmd[-1])
        if cmd[0] == "ffmpeg":
            victim.write_bytes(b"part")
            target.symlink_to(victim)  # a link appears where ffmpeg wrote
            return _Done()
        if "format=duration" in cmd:
            return _Done('{"format": {"duration": "2.0"}}')
        return _Done('{"streams": [{"index": 0}]}')

    monkeypatch.setattr(trim.subprocess, "run", _run)
    with pytest.raises(TrimFailed, match="not a regular file"):
        cut_source(src, 2.0, 4.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b.mp4")
    assert src.read_bytes() == b"original" and not src.is_symlink()


# --- the shared source guard (5.4) ---------------------------------------------


def _owner() -> User:
    return User(gamertag="WolfRunner", real_name="Devon", tz="UTC", resilio_folder="Devon")


def test_the_guard_refuses_a_symlinked_source_for_a_trim(tmp_path):
    drop = tmp_path / "drop" / "Devon"
    drop.mkdir(parents=True)
    real = drop / "real.mp4"
    real.write_bytes(b"x")
    link = drop / "link.mp4"
    link.symlink_to(real)
    clip = Clip(owner_user_id=1, original_filename="link.mp4", original_path=str(link))
    with pytest.raises(SourceCaptureRefused, match="refusing to trim"):
        guarded_source_path(clip, _owner(), Settings(resilio_root=tmp_path / "drop"), action="trim")


def test_the_guard_refuses_a_source_outside_the_owners_drop_for_a_trim(tmp_path):
    outside = tmp_path / "elsewhere" / "clip.mp4"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    clip = Clip(owner_user_id=1, original_filename="clip.mp4", original_path=str(outside))
    with pytest.raises(SourceCaptureRefused, match="outside the drop; refusing to trim"):
        guarded_source_path(clip, _owner(), Settings(resilio_root=tmp_path / "drop"), action="trim")


def test_a_failed_cut_keeps_ffmpegs_longer_stderr_tail_for_the_record(tmp_path, monkeypatch):
    # The copy shows 200 chars; the persisted detail (errors.describe) the longer tail.
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"original")
    stderr = "x" * 300 + "\n[mp4 @ 0x1] Could not find tag for codec pcm_s16le\n"

    def _run(cmd, *a, **k):
        if cmd[0] == "ffmpeg":
            return _Done(returncode=1, stderr=stderr)
        return _Done(json.dumps({"streams": [{"index": 0}]}))

    monkeypatch.setattr(trim.subprocess, "run", _run)
    with pytest.raises(TrimFailed) as err:
        cut_source(src, 2.0, 4.0, 6.0, expected_ino=src.stat().st_ino, backup=tmp_path / "b.mp4")
    assert len(err.value.detail) < len(stderr.strip())
    from squadcam_backend.errors import describe

    assert describe(err.value)["stderr"].endswith("Could not find tag for codec pcm_s16le")
    assert len(describe(err.value)["stderr"]) > 200


# --- restore_source (Undo trim) --------------------------------------------------


@pytest.fixture
def restorable(tmp_path, monkeypatch):
    """A trimmed source ("cut", 0o640, an old mtime) and its backup ("original"),
    with ffprobe reading 45s for the original and 8s for anything else."""
    src = tmp_path / "drop" / "clip.mp4"
    src.parent.mkdir()
    src.write_bytes(b"cut")
    os.chmod(src, 0o640)
    backup = tmp_path / "media" / "trim_originals" / "1-1.mp4"
    backup.parent.mkdir(parents=True)
    backup.write_bytes(b"original")
    os.chmod(backup, 0o600)
    os.utime(backup, (1_000_000, 1_000_000))
    monkeypatch.setattr(trim, "probe_duration", lambda p: 45.0 if p.read_bytes() == b"original" else 8.0)
    return src, backup


def _restore(src, backup, **kw):
    if "expected_ino" not in kw:
        kw["expected_ino"] = src.stat().st_ino
    if "backup_ino" not in kw:
        kw["backup_ino"] = backup.stat().st_ino
    kw.setdefault("expected_duration_s", 45.0)
    return trim.restore_source(src, backup, **kw)


def test_restore_source_puts_the_original_back_through_an_atomic_replace(restorable):
    src, backup = restorable
    assert _restore(src, backup) == 45.0
    assert src.read_bytes() == b"original"
    assert src.stat().st_ino == backup.stat().st_ino  # a link, not a copy
    assert oct(src.stat().st_mode & 0o777) == oct(0o640)  # the source's mode, not the backup's
    assert src.stat().st_mtime > 1_000_000  # newer than the trimmed copy for Resilio
    assert not list(src.parent.glob("*.kftrim.part"))


def test_restore_source_refuses_a_source_that_is_not_the_pinned_one(restorable):
    src, backup = restorable
    with pytest.raises(TrimFailed, match="source changed"):
        _restore(src, backup, expected_ino=src.stat().st_ino + 1)
    assert src.read_bytes() == b"cut"


def test_restore_source_refuses_a_swapped_or_missing_backup(restorable):
    src, backup = restorable
    with pytest.raises(TrimFailed, match="the original changed"):
        _restore(src, backup, backup_ino=backup.stat().st_ino + 1)
    backup.unlink()
    backup.symlink_to(src)
    with pytest.raises(TrimFailed, match="the original changed"):
        _restore(src, backup, backup_ino=backup.lstat().st_ino)
    backup.unlink()
    with pytest.raises(TrimFailed, match="the original is gone"):
        _restore(src, backup, backup_ino=1)
    assert src.read_bytes() == b"cut"


def test_restore_source_refuses_a_backup_swapped_after_its_check(restorable, monkeypatch):
    src, backup = restorable
    pinned = backup.stat().st_ino
    real_link = os.link

    def _swap_then_link(a, b, **kw):
        swap = backup.with_name("swap.mp4")
        swap.write_bytes(b"original")  # the right length, the wrong file
        os.replace(swap, backup)
        return real_link(a, b, **kw)

    monkeypatch.setattr(os, "link", _swap_then_link)
    with pytest.raises(TrimFailed, match="the original changed"):
        _restore(src, backup, backup_ino=pinned)
    assert src.read_bytes() == b"cut"
    assert not list(src.parent.glob("*.kftrim.part"))


def test_restore_source_refuses_an_original_of_the_wrong_length(restorable):
    src, backup = restorable
    with pytest.raises(TrimFailed, match="expected 30.00s"):
        _restore(src, backup, expected_duration_s=30.0)
    assert src.read_bytes() == b"cut"
    assert not list(src.parent.glob("*.kftrim.part"))


def test_restore_source_replaces_a_planted_part_link_instead_of_writing_through_it(restorable, tmp_path):
    src, backup = restorable
    victim = tmp_path / "victim.db"
    victim.write_bytes(b"precious")
    src.with_name(src.name + trim.PART_SUFFIX).symlink_to(victim)
    _restore(src, backup)
    assert victim.read_bytes() == b"precious"
    assert src.read_bytes() == b"original" and not src.is_symlink()
