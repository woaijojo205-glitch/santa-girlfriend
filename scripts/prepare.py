"""从人物表或已获授权的照片目录生成豆包任务单。仅写本地文件。"""
import argparse
import csv
import json
import hashlib
from pathlib import Path
import re
import sys
import tempfile

from finish import digest, probe
from board import make_board

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FIELDS = ["id", "look", "image", "asset", "authorized"]
PICTURES = {".jpg", ".jpeg", ".png", ".webp"}


def picture(path):
    if path.is_symlink() or not path.is_file() or path.suffix.lower() not in PICTURES:
        raise ValueError(f"请检查图片 {path.name}，支持 JPG、PNG 或 WebP")
    with path.open("rb") as f:
        head = f.read(16)
    if not (head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or
            (head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
        raise ValueError(f"{path.name} 无法识别为图片")
    return str(path.resolve()), digest(path)


def rows(args):
    if args.photos:
        if not args.authorized:
            raise ValueError("请先确认目录中的每张图都是获授权的成年人单人参考，确认后再加 --authorized")
        root = args.photos.resolve(strict=True)
        photos = sorted((p for p in root.iterdir() if not p.name.startswith(".") and
                         p.suffix.lower() in PICTURES), key=lambda p: p.name.casefold())
        for i, photo in enumerate(photos, 1):
            yield f"A{i:02}", "", photo, "", "yes"
        return
    table = (args.csv or ASSETS / "people.csv").resolve(strict=True)
    with table.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != FIELDS:
            raise ValueError("请保留 CSV 表头 " + ",".join(FIELDS))
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"名单第 {reader.line_num} 行列数不对，含英文逗号的字段请加英文双引号")
            key, look, img, asset, ok = (row[k].strip() for k in FIELDS)
            if not any((key, look, img, asset, ok)):
                continue
            yield key, look, table.parent / img if img else None, asset, ok


def build(args):
    style = json.loads((ASSETS / "shots.json").read_text(encoding="utf-8-sig"))
    shots = style["shots"]
    if len(shots) != 3 or not all(isinstance(s, str) and s.strip() for s in shots):
        raise ValueError("shots.json 需要三个有效镜头")
    source, src_hash = "", ""
    if args.mode == "edit":
        if not args.source or not args.authorized:
            raise ValueError("edit 需要本人有权改编的三镜正片 --source 和明确授权 --authorized")
        src = args.source.resolve(strict=True)
        if src.suffix.lower() != ".mp4" or not 10.85 <= float(probe(src).get("duration", "nan")) <= 10.95:
            raise ValueError("edit 只接受约 10.90 秒的授权 MP4 正片，排除分享尾页")
        source, src_hash = str(src), digest(src)
    elif args.source:
        raise ValueError("仅 edit 支持 --source，其他模式无需上传视频")
    jobs, keys, identifiers = [], set(), {}
    for key, look, photo, asset, ok in rows(args):
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key)
                or key.casefold() in keys or re.fullmatch(r"(?i)con|nul|aux|prn|(?:com|lpt)\d", key)):
            raise ValueError(f"编号无效或重复 {key!r}，请使用 A01 这样的唯一编号")
        keys.add(key.casefold())
        if photo and asset:
            raise ValueError(f"{key} 只填一种人物参考")
        if asset and (args.mode == "edit" or not re.fullmatch(r"asset://[A-Za-z0-9][A-Za-z0-9_-]{0,127}", asset)):
            raise ValueError(f"{key} 的 asset 仅限 single/shots 的有效方舟素材 ID")
        if (photo or asset) and ok.casefold() not in {"yes", "是", "true", "1"}:
            raise ValueError(f"{key} 需先确认成年人肖像使用授权，在 authorized 栏填写 yes")
        if not (photo or asset or look):
            raise ValueError(f"{key} 缺少成年角色外貌或授权参考")
        if len(look) > 72 or re.search(r"[\x00-\x1f]", look):
            raise ValueError(f"{key} 外貌请用一行描述，不超过 72 字")
        ages = [int(a) for a in re.findall(r"(?i)(\d+)\s*[- ]?\s*(?:岁|歲|years?[- ]?old\b|y/?o\b)", look)]
        young = r"(?<![零一二两三四五六七八九十百])(?:十[一二三四五六七]?|[零一二两三四五六七八九])\s*[岁歲]"
        if any(age < 18 for age in ages) or re.search(young + r"|未成年|小学生|初中生|幼女|儿童",look):
            raise ValueError(f"{key} 仅用于成年角色")
        image, sha = picture(photo) if photo else ("", "")
        identity = sha or asset or hashlib.sha256(re.sub(r"[\s，。,.、]", "", look.casefold()).encode()).hexdigest()
        if identity in identifiers:
            raise ValueError(f"{key} 与 {identifiers[identity]} 使用相同参考或描述，请检查人物名单")
        identifiers[identity] = key
        if photo or asset:
            who = "图片1中的成年女性为唯一女主，保持她的脸型、五官和发型。" + (look + "。" if look else "")
        else:
            who = f"唯一女主为虚构成年女性，{look}。"
        tasks = []
        def add(prompt, seconds, output):
            if len(prompt) > 500:
                raise ValueError(f"{key} 提示词共 {len(prompt)} 字，请精简外貌或镜头描述至总长 500 字内")
            tasks.append(dict(prompt=prompt, seconds=seconds, output=output))
        if args.mode == "edit":
            add("编辑视频1，只替换每个镜头中被横抱或坐在地上的成年女性。" + who +
                "保持原有服装、圣诞老人、三处场景、机位、光线、硬切位置、抱姿和视线变化。"
                "第一镜帽球最后消失，第二镜右下坐地后老人敲门，第三镜恢复横抱并转脸看镜头。"
                "逐帧保持脸与帽檐、手套、衣领的自然遮挡。仅输出三镜正片。", 11, "raw.mp4")
        elif args.mode == "single":
            add(who + style["world"] + "三镜硬切，每镜从横抱开始，第二镜稍长。" +
                "".join(f"镜头{i}，{s}" for i,s in enumerate(shots, 1)) + style["end"], 11, "raw.mp4")
        else:
            for i,(shot,duration) in enumerate(zip(shots, (4,5,4)),1):
                add(who + style["world"] + "单个连续镜头。" + shot + style["end"], duration, f"{i:02}.mp4")
        jobs.append(dict(id=key, mode=args.mode, look=look, image=image, image_sha256=sha, asset=asset,
                         source=source, source_sha256=src_hash, tasks=tasks))
    if not jobs:
        raise ValueError("未找到人物，请检查名单或照片目录")
    return {"version":1, "fps":30, "frames":[95,136,96], "ratio":"4:3", "jobs":jobs}


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("batch",type=Path,help="新的输出目录")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--csv",type=Path,help="UTF-8 人物表，默认 assets/people.csv")
    group.add_argument("--photos",type=Path,help="按文件名排序，每张照片建立一个任务")
    p.add_argument("--mode",choices=["single","shots","edit"],default="single")
    p.add_argument("--source",type=Path,help="edit 的授权三镜正片")
    p.add_argument("--authorized",action="store_true",help="确认拥有这些成年人物及素材的使用与改编授权")
    args=p.parse_args()
    root=args.batch.absolute()
    if root.exists() or root.is_symlink():
        raise ValueError("批次已存在，请直接续用 jobs.json 或指定新目录")
    data=build(args)
    root.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as temp:
        stage=Path(temp)/"batch"
        stage.mkdir()
        (stage/"jobs.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        for job in data["jobs"]:
            folder=stage/job["id"]
            folder.mkdir()
            for task in job["tasks"]:
                (folder/(Path(task["output"]).stem+".txt")).write_text(task["prompt"]+"\n",encoding="utf8")
        make_board(stage,data)
        stage.rename(root)
    print(f"已准备 {len(data['jobs'])} 人、{sum(len(j['tasks']) for j in data['jobs'])} 个视频任务，仅本地排单。")
    print(root/"index.html")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.exit(f"排单失败，{e}")
