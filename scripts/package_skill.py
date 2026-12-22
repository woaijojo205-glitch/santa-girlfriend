"""从固定文件清单构建个人技能目录和根层 ZIP，不带外部 API、测试、批次或私有配置。"""
import csv
from io import StringIO
import json
from pathlib import Path
import struct
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
FILES=("SKILL.md","LICENSE","scripts/photos.py","assets/icon.png","assets/people.csv","assets/shots.json",
       "references/usage.md","scripts/board.py","scripts/finish.py","scripts/prepare.py")


def build():
    files={}
    for name in FILES:
        p=ROOT/name
        if p.is_symlink() or p.resolve()!=p or not p.is_file() or p.stat().st_size>2_000_000:
            raise ValueError(f"资源缺失、重定向或过大 {name}")
        files[name]=p.read_bytes()
    skill=files["SKILL.md"].decode("utf8")
    if not skill.startswith("---\nname: santa-girlfriend\n") and not skill.startswith("---\r\nname: santa-girlfriend\r\n"):
        raise ValueError("请检查技能名称、YAML 和 UTF-8 编码")
    png=files["assets/icon.png"]
    if png[:8]!=b"\x89PNG\r\n\x1a\n" or struct.unpack(">II",png[16:24])!=(512,512) or len(png)>500_000:
        raise ValueError("图标需要 512×512 PNG 且不超过 500 KB")
    table=csv.DictReader(StringIO(files["assets/people.csv"].decode("utf-8-sig")))
    if table.fieldnames!=["id","look","image","asset","authorized"] or not (people:=list(table)):
        raise ValueError("请保留示例名单与表头")
    if any(any(row.get(k) for k in ("image","asset","authorized")) for row in people):
        raise ValueError("请勿在发布示例中放入人像路径、素材 ID 或授权记录")
    if len(json.loads(files["assets/shots.json"])["shots"])!=3:
        raise ValueError("需要三段分镜")
    dest=ROOT/"dist"
    if dest.resolve()!=dest or dest.is_symlink():
        raise ValueError("请使用项目内的普通 dist 目录")
    dest.mkdir(exist_ok=True)
    folder=dest/"santa-girlfriend"
    archive=dest/"santa-girlfriend.zip"
    if folder.exists() or archive.exists() or folder.is_symlink() or archive.is_symlink():
        raise ValueError("dist 已有同名结果，请先把原版另存再打包")
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        tree=Path(tmp)/folder.name
        zpath=Path(tmp)/archive.name
        with zipfile.ZipFile(zpath,"x",zipfile.ZIP_DEFLATED) as z:
            for name,data in files.items():
                target=tree/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(data)
                info=zipfile.ZipInfo(name)
                info.compress_type=zipfile.ZIP_DEFLATED
                info.external_attr=0o100644<<16
                z.writestr(info,data)
        with zipfile.ZipFile(zpath) as z:
            if z.testzip() or any(z.read(name)!=data for name,data in files.items()):
                raise ValueError("技能包内容不一致")
        if zpath.stat().st_size>16_000_000 or sum(map(len,files.values()))>16_000_000:
            raise ValueError("技能包超过体积上限")
        tree.rename(folder)
        zpath.rename(archive)
    print("个人端上传文件夹",folder)
    print("ZIP 顶层含 SKILL.md",archive)


if __name__=="__main__":
    try:
        build()
    except (ValueError,OSError,KeyError) as exc:
        raise SystemExit(f"打包失败，{exc}")
