"""Still frames from a video file, for checking which film it really is.

Uses the ffmpeg that ships with Jellyfin (or one on the PATH). Frames are
cached in data/frames, so each is only made once.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

POINTS = (0.12, 0.3, 0.5, 0.7, 0.88)


def find_ffmpeg(cfg: dict) -> str | None:
    jf = cfg.get("jellyfin", {})
    if jf.get("ffmpeg") and Path(jf["ffmpeg"]).is_file():
        return jf["ffmpeg"]
    sc = jf.get("start_command")
    if sc:
        for parent in list(Path(sc).parents)[:3]:
            f = parent / "ffmpeg.exe"
            if f.is_file():
                return str(f)
    return shutil.which("ffmpeg")


def grab(ffmpeg: str, video: str, seconds: float, width: int = 480, timeout: int = 30) -> bytes | None:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{max(seconds, 0):.1f}", "-i", video,
           "-frames:v", "1", "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=flags)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return r.stdout if r.returncode == 0 and r.stdout else None


def frame(cache_dir: Path, ffmpeg: str, jf_id: str, video: str, runtime_min: float | None, index: int) -> bytes | None:
    index = max(0, min(index, len(POINTS) - 1))
    f = cache_dir / jf_id[:2] / f"{jf_id}-{index}.jpg"
    if f.is_file():
        return f.read_bytes()
    total = (runtime_min or 90) * 60
    data = grab(ffmpeg, video, total * POINTS[index])
    if data:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return data
