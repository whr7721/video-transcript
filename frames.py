"""On-demand video keyframe extractor for Shiwen jobs or local video files."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
JOBS_DIR = ROOT / "data" / "jobs"


def parse_timestamp(raw: str) -> float:
    parts = raw.strip().split(":")
    if len(parts) == 1:
        return float(parts[0])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"无法解析时间码: {raw}")


def format_ts(sec: float) -> str:
    sec = max(0.0, sec)
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}h{m:02d}m{s:02d}s"
    return f"{m:02d}m{s:02d}s"


def probe_duration(video: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    info = json.loads(res.stdout)
    duration = float(info.get("format", {}).get("duration", 0))
    if duration <= 0:
        raise RuntimeError(f"无法读取视频时长: {video}")
    return duration


def resolve_target(target: str) -> tuple[Path, Path]:
    candidate = Path(target)
    if candidate.is_file():
        return candidate.resolve(), candidate.resolve().parent / "frames"
    job_dir = JOBS_DIR / target
    if job_dir.is_dir():
        for name in ("original.mp4", "original.mkv", "original.webm", "original.mov"):
            media = job_dir / name
            if media.is_file():
                return media, job_dir / "frames"
        mp4s = sorted(job_dir.glob("*.mp4"))
        if mp4s:
            return mp4s[0], job_dir / "frames"
        raise FileNotFoundError(f"任务目录里未找到视频文件: {job_dir}")
    raise FileNotFoundError(f"未找到视频文件或任务 ID: {target}")


def extract_at(video: Path, out_dir: Path, timestamps: list[float], duration: float) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for ts in timestamps:
        clamped = min(max(0.0, ts), max(0.0, duration - 0.1))
        out_path = out_dir / f"at_{format_ts(clamped)}.jpg"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-ss", f"{clamped:.3f}",
                "-i", str(video),
                "-frames:v", "1", "-q:v", "2",
                str(out_path),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        if out_path.exists():
            saved.append(out_path)
    return saved


def extract_scene(video: Path, out_dir: Path, threshold: float, max_frames: int) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("scene_*.jpg"):
        old.unlink()
    pattern = out_dir / "scene_%03d.jpg"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(video),
            "-vf", f"select='gt(scene,{threshold})'",
            "-vsync", "vfr",
            "-frames:v", str(max_frames),
            "-q:v", "2",
            str(pattern),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    return sorted(out_dir.glob("scene_*.jpg"))


def main() -> int:
    parser = argparse.ArgumentParser(description="按时间码、末尾片段或场景变化从拾文视频中抽取关键帧")
    parser.add_argument("target", help="拾文 job_id 或本地视频路径")
    parser.add_argument("--at", help="指定时间码，逗号分隔，如 01:20,05:15")
    parser.add_argument("--last", type=float, help="抽取视频最后 N 秒的画面")
    parser.add_argument("--step", type=float, default=5.0, help="配合 --last 使用的抽帧间隔（秒），默认 5")
    parser.add_argument("--scene", type=float, help="按画面变化阈值抽帧（如 0.35），未指定其他模式时默认启用")
    parser.add_argument("--max", type=int, default=12, dest="max_frames", help="场景抽帧最多张数，默认 12")
    parser.add_argument("--out", help="自定义输出目录")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args()

    video, default_out = resolve_target(args.target)
    out_dir = Path(args.out).resolve() if args.out else default_out
    duration = probe_duration(video)

    if args.at:
        timestamps = [parse_timestamp(x) for x in args.at.split(",") if x.strip()]
        frames = extract_at(video, out_dir, timestamps, duration)
    elif args.last is not None:
        start = max(0.0, duration - args.last)
        step = max(0.5, args.step)
        timestamps = []
        cur = start
        while cur <= duration - 0.2:
            timestamps.append(cur)
            cur += step
        if not timestamps or (duration - 0.5) - timestamps[-1] > step * 0.4:
            timestamps.append(max(0.0, duration - 0.5))
        frames = extract_at(video, out_dir, timestamps, duration)
    else:
        threshold = args.scene if args.scene is not None else 0.35
        frames = extract_scene(video, out_dir, threshold, args.max_frames)

    if args.json:
        print(json.dumps({"video": str(video), "duration": round(duration, 2), "frames": [str(p) for p in frames]}, ensure_ascii=False))
    else:
        print(f"视频：{video}（{format_ts(duration)}）")
        print(f"已抽取 {len(frames)} 帧 -> {out_dir}")
        for p in frames:
            print(f"  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
