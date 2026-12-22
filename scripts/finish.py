"""豆包工作生成素材的离线整片器。仅使用 Python 标准库、ffmpeg 与 ffprobe。"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction

FPS, TOTAL = 30, 327
SECONDS = TOTAL / FPS
SAMPLES = (0, 1.6, 3.1, 3.2, 6.1, 7.2, 7.75, 9.6, 10.8)
SPECS = {
    "shots": [("01.mp4", 95, 3, 6), ("02.mp4", 136, 4, 7), ("03.mp4", 96, 3, 6)],
    "single": [("raw.mp4", TOTAL, 9, 12.5)],
    "edit": [("raw.mp4", TOTAL, 9, 12.5)],
}


def run(*args):
    result = subprocess.run(list(map(str, args)), capture_output=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip()[-1000:] or
                         f"{args[0]} 退出码 {result.returncode}")
    return result.stdout


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def local(parent, name):
    path = parent / name
    if path.resolve() != path:
        raise ValueError(f"路径重定向，拒绝读取或写入 {path}")
    return path


def probe(path, track="v:0", count=False):
    if not path.is_file():
        raise ValueError(f"缺少文件 {path.name}")
    raw = run("ffprobe", "-v", "error", "-protocol_whitelist", "file",
              *(["-count_frames"] if count else []), "-select_streams", track,
              "-show_entries", "stream=codec_name,duration,width,height,pix_fmt,avg_frame_rate,nb_read_frames",
              "-of", "json", path)
    streams = json.loads(raw)["streams"]
    if not streams:
        raise ValueError(f"{path.name} 缺少{('视频' if track.startswith('v') else '音频')}轨")
    return streams[0]


def render(src, music, target, grid):
    args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n"]
    filters, labels = [], []
    for n, clip in enumerate(src):
        args.extend(["-protocol_whitelist", "file", "-i", clip["path"]])
        # 以原时间戳等比变速，再分别限制帧数，避免上个镜头的舍入影响下个切点。
        filters.append(
            f"[{n}:v:0]settb=AVTB,setpts=(PTS-STARTPTS)/{clip['speed']:.12f},"
            f"fps={FPS},tpad=stop_mode=clone:stop_duration=0.15,trim=end_frame={clip['frames']},"
            "scale=w='if(gte(dar,4/3),960,max(2,trunc(720*dar/2)*2))':"
            "h='if(gte(dar,4/3),max(2,trunc(960/dar/2)*2),720)':flags=lanczos,"
            f"setsar=1,pad=960:720:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p,settb=1/{FPS},setpts=N[v{n}]"
        )
        labels.append(f"[v{n}]")
    filters.append("".join(labels) + f"concat=n={len(src)}:v=1:a=0,settb=1/{FPS},setpts=N[out]")
    if music:
        args.extend(["-protocol_whitelist", "file", "-stream_loop", "-1", "-i", music])
        filters.append(f"[{len(src)}:a:0]aresample=48000,asetpts=N/SR/TB,atrim=duration={SECONDS},"
                       f"afade=t=out:st={SECONDS - 0.5}:d=0.5[audio]")
    args.extend(["-filter_complex", ";".join(filters), "-map", "[out]"])
    args.extend(["-map", "[audio]", "-c:a", "aac", "-b:a", "160k"] if music else ["-an"])
    run(*args, "-map_metadata", "-1", "-map_chapters", "-1", "-metadata", "comment=AI-generated video",
        "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
        "-r", FPS, "-t", SECONDS, "-movflags", "+faststart", target)
    return verify_output(target, grid, music)


def verify_output(target, grid, music):
    info = probe(target, count=True)
    if not (
        int(info["nb_read_frames"]) == TOTAL and info["codec_name"] == "h264"
        and info["pix_fmt"] == "yuv420p" and (info["width"], info["height"]) == (960, 720)
        and Fraction(info["avg_frame_rate"]) == FPS and abs(float(info["duration"]) - SECONDS) < 0.001
    ):
        raise ValueError(f"输出规格异常 {info}")
    if music:
        sound = probe(target, "a:0")
        if sound["codec_name"] != "aac" or abs(float(sound["duration"]) - SECONDS) > 0.05:
            raise ValueError(f"音频时长或格式异常 {sound}")
    run("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", target, "-map", "0", "-f", "null", "-")
    indices = [math.floor(s * FPS + 0.5) for s in SAMPLES]
    select = "+".join(f"eq(n,{i})" for i in indices)
    run("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-i", target, "-an",
        "-vf", f"select='{select}',scale=320:240,tile=3x3:padding=2:color=white",
        "-frames:v", "1", "-q:v", "2", "-update", "1", grid)
    if not grid.is_file() or not grid.stat().st_size:
        raise ValueError("九宫格提取失败")
    return {"video": info, "decode_ok": True, "check_frames_zero_based": indices,
            "visual_review": "待人工核对九宫格与实际视频中的角色、手部、动作及剪点"}


def finish(folder, mode, sources, music, music_info):
    outputs = [local(folder, name) for name in ("final.mp4", "check.jpg", "finish.json")]
    record = {"id": folder.name, "mode": mode, "music": music_info, "sources": [
        {**clip, "path": clip["path"].name} for clip in sources
    ]}
    if all(p.is_file() for p in outputs):
        old = json.loads(outputs[-1].read_text(encoding="utf-8-sig"))
        if (isinstance(old, dict) and all(old.get(k) == v for k, v in record.items())
                and old.get("sha256") == {p.name: digest(p) for p in outputs[:2]}):
            return "已完成，文件校验一致，跳过"
    if any(os.path.lexists(p) for p in outputs):
        raise ValueError("已有不同或不完整的输出，请另建批次或先备份并移走旧输出")
    with tempfile.TemporaryDirectory(prefix="finish-", dir=folder) as temp:
        staged = [Path(temp) / p.name for p in outputs]
        result = render(sources, music, *staged[:2])
        record.update({"fps": FPS, "frames": TOTAL, "seconds": SECONDS, "checks": result,
                       "sha256": {p.name: digest(p) for p in staged[:2]}})
        staged[2].write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for source, dest in zip(staged, outputs):
            with source.open("rb") as inp, dest.open("xb") as out:
                shutil.copyfileobj(inp, out)
    return "已输出 final.mp4、check.jpg、finish.json，待看图验收"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path, help="含 jobs.json 的批次目录")
    parser.add_argument("--id", help="仅处理指定编号")
    parser.add_argument("--music", type=Path, help="本地授权音频，循环并在末尾淡出。缺省静音")
    args = parser.parse_args()
    for name in ("ffprobe", "ffmpeg"):
        if not shutil.which(name):
            raise ValueError(f"请将 {name} 加入 PATH")
    root = args.batch.resolve(strict=True)
    data = json.loads(local(root, "jobs.json").read_text(encoding="utf-8-sig"))
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("jobs.json 需要非空 jobs 列表")
    modes, seen, reference_hashes = {}, set(), set()
    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError("任务必须是对象")
        key, mode = job.get("id"), job.get("mode")
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key)
                or key.lower() in seen or key.lower() in {"con", "nul", "aux", "prn"}
                or re.fullmatch(r"(?i)(com|lpt)\d", key)):
            raise ValueError(f"无效或重复编号 {key!r}")
        if not isinstance(mode, str) or mode not in SPECS:
            raise ValueError(f"{key} 未知模式 {mode!r}")
        seen.add(key.lower())
        modes[key] = mode
        if mode == "edit" and job.get("source_sha256"):
            reference_hashes.add(job["source_sha256"])
    if args.id is not None and args.id not in modes:
        raise ValueError(f"找不到任务 {args.id}")
    music, music_info = None, None
    if args.music:
        music = args.music.resolve(strict=True)
        probe(music, "a:0")
        music_info = {"file": music.name, "sha256": digest(music), "loop": True, "fade_out": 0.5}

    # 即使指定 --id，也核对其他已放入的素材。相同字节的文件不会重复输出。
    hashes, owners = {}, {}
    for key, mode in modes.items():
        folder = local(root, key)
        for name, *_ in SPECS[mode]:
            path = local(folder, name)
            if path.is_file():
                hashes[path] = digest(path)
                owners.setdefault(hashes[path], []).append(f"{key}/{name}")

    failed = 0
    for key, mode in modes.items():
        if args.id is not None and key != args.id:
            continue
        try:
            folder, sources = local(root, key), []
            for name, frames, low, high in SPECS[mode]:
                path = local(folder, name)
                if path not in hashes:
                    raise ValueError(f"缺少 {name}")
                if hashes[path] in reference_hashes:
                    raise ValueError(f"{name} 与编辑参考片完全相同，请放入实际生成的文件")
                same = owners[hashes[path]]
                if len(same) != 1:
                    raise ValueError("素材重复 " + "、".join(same))
                duration = float(probe(path).get("duration", "nan"))
                if not low <= duration <= high:
                    raise ValueError(f"{name} 时长 {duration:.3f} 秒，应为 {low}–{high} 秒，请检查片尾和生成设置")
                sources.append({"path": path, "sha256": hashes[path], "seconds": duration,
                                "speed": duration * FPS / frames, "frames": frames})
            print(key, finish(folder, mode, sources, music, music_info), flush=True)
        except (ValueError, OSError, KeyError, ZeroDivisionError) as exc:
            failed += 1
            print(key, exc, file=sys.stderr, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError) as error:
        sys.exit(f"无法处理批次，{error}")
