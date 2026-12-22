"""离线照片成片。每张顶层照片单独成片，每组 01、02、03 三张分镜图合成一条。"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from finish import FPS, SECONDS, SPECS, TOTAL, digest, local, probe, run, verify_output
from prepare import PICTURES, picture


def groups(root):
    """单图与分镜目录一起排序，只查看输入目录及其下一层。"""
    if not root.is_dir():
        raise ValueError("请指定包含照片的输入目录")
    for item in sorted(root.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        if item.name.startswith("."):
            continue
        local(root, item.name)
        if item.is_dir():
            images = sorted((p for p in item.iterdir() if not p.name.startswith(".")
                             and p.suffix.lower() in PICTURES), key=lambda p: p.name)
            if not images:
                continue
            if [p.stem for p in images] != ["01", "02", "03"]:
                raise ValueError(f"{item.name} 内应恰好有 01、02、03 三张分镜图，每个编号一张")
            yield images
        elif item.suffix.lower() in PICTURES:
            yield [item]


def plan(root):
    jobs = []
    for n, images in enumerate(groups(root), 1):
        lengths = [s[1] for s in SPECS["shots"]] if len(images) == 3 else [TOTAL]
        sources = []
        for i, (p, frames) in enumerate(zip(images, lengths)):
            _, sha = picture(p)
            sources.append({"path": p.relative_to(root).as_posix(), "sha256": sha,
                            "frames": frames, "motion": "pull" if i == 1 else "push"})
        jobs.append({"id": f"A{n:02}", "sources": sources})
    if not jobs:
        raise ValueError("未找到 JPG、JPEG、PNG 或 WebP 照片")
    return jobs


def motion(i, clip):
    # 先合成带柔焦衬底的完整静帧，再围绕中心作等比亚像素缩放，避免整数裁切抖动。
    # 前景起始最大 912×684，四周各留 2.5%，放大到最满时仍能保留原图边缘。
    last = clip["frames"] - 1
    t = f"on/{last}" if clip["motion"] == "push" else f"(1-on/{last})"
    inset = f"(0.0125*(1-cos(PI*{t})))"
    near, far = inset, f"(1-{inset})"
    corners = [(near, near), (far, near), (near, far), (far, far)]
    coords = ":".join(f"x{j}=W*{x}:y{j}=H*{y}" for j, (x, y) in enumerate(corners))
    return (
        f"[{i}:v:0]trim=end_frame=1,setsar=1,split[bg{i}][fg{i}];"
        f"[bg{i}]scale=320:240:force_original_aspect_ratio=increase:out_range=tv,crop=320:240,"
        f"format=yuv420p,gblur=sigma=14,eq=brightness=-0.08,scale=960:720,setsar=1[b{i}];"
        f"[fg{i}]scale=912:684:force_original_aspect_ratio=decrease:force_divisible_by=2:"
        f"flags=lanczos:out_range=tv,setsar=1[f{i}];"
        f"[b{i}][f{i}]overlay=(W-w)/2:(H-h)/2:shortest=1,format=yuv420p,"
        f"loop=loop={last}:size=1:start=0,settb=1/{FPS},setpts=N,"
        f"perspective={coords}:sense=source:eval=frame:interpolation=linear,"
        f"setparams=range=limited[v{i}]"
    )


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def make_video(root, folder, job, music, music_info):
    folder.mkdir()
    target, grid = folder / "final.mp4", folder / "check.jpg"
    clips = job["sources"]
    args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n"]
    filters = []
    for i, clip in enumerate(clips):
        args.extend(["-protocol_whitelist", "file", "-f", "image2", "-pattern_type", "none",
                     "-framerate", FPS, "-i", root / clip["path"]])
        filters.append(motion(i, clip))
    count = len(clips)
    labels = "".join(f"[v{i}]" for i in range(count))
    filters.append(f"{labels}concat=n={count}:v=1:a=0,settb=1/{FPS},setpts=N[out]")
    if music:
        args.extend(["-protocol_whitelist", "file", "-stream_loop", "-1", "-i", music])
        filters.append(f"[{count}:a:0]aresample=48000,asetpts=N/SR/TB,atrim=duration={SECONDS},"
                       f"afade=t=out:st={SECONDS - 0.5}:d=0.5[audio]")
    args.extend(["-filter_complex", ";".join(filters), "-map", "[out]"])
    args.extend(["-map", "[audio]", "-c:a", "aac", "-b:a", "160k"] if music else ["-an"])
    run(*args, "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
        "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p", "-color_range", "tv",
        "-r", FPS, "-t", SECONDS, "-movflags", "+faststart", target)
    checks = verify_output(target, grid, music)
    checks["visual_review"] = "请查看九宫格和视频，核对照片顺序、边缘与推拉效果"
    save(folder / "finish.json", {
        **job, "mode": "photos", "fps": FPS, "frames": TOTAL, "seconds": SECONDS,
        "music": music_info, "checks": checks,
        "sha256": {p.name: digest(p) for p in (target, grid)},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_folder", type=Path, help="已获授权的照片目录")
    parser.add_argument("output_batch", type=Path, help="输入目录外的新批次，不能已存在")
    parser.add_argument("--music", type=Path, help="授权本地配乐，循环并在末尾淡出。默认静音")
    args = parser.parse_args()
    root = args.input_folder.resolve(strict=True)
    batch = args.output_batch.resolve()
    if batch == root or root in batch.parents or batch in root.parents:
        raise ValueError("输入与输出目录不能相同或相互包含")
    if os.path.lexists(args.output_batch):
        raise ValueError("输出批次已存在，请使用新目录")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise ValueError(f"请将 {tool} 加入 PATH")
    jobs = plan(root)
    music = music_info = None
    if args.music:
        music = args.music.resolve(strict=True)
        probe(music, "a:0")
        music_info = {"file": music.name, "sha256": digest(music), "loop": True, "fade_out": 0.5}
    batch.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=batch.parent) as tmp:
        stage = Path(tmp) / "batch"
        stage.mkdir()
        for i, job in enumerate(jobs, 1):
            print(f"{i}/{len(jobs)} 正在合成 {job['id']}", flush=True)
            make_video(root, stage / job["id"], job, music, music_info)
        save(stage / "photos.json", {"version": 1, "mode": "photos", "fps": FPS,
                                     "frames": TOTAL, "music": music_info, "jobs": jobs})
        if os.path.lexists(batch):
            raise ValueError("输出批次已存在，请使用新目录")
        stage.rename(batch)
    print(f"已完成 {len(jobs)} 条照片视频，请逐条查看 final.mp4 和 check.jpg。")
    print(batch)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"照片成片失败，{exc}")
