"""更新批次的离线任务页面，仅从同目录读取文件状态。"""
import argparse
from html import escape
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from finish import SPECS, local, digest

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' file:; media-src 'self' file:">
<title>圣诞愿望 · 分镜任务单</title>
<style>
*{box-sizing:border-box}body{background:#f6f2e9;color:#1c3936;font:16px/1.72 system-ui,'Microsoft Yahei',sans-serif;margin:0}
main{max-width:1080px;margin:auto;padding:38px 5%}h1,h2,p{margin:0}h1{font-size:clamp(27px,5vw,42px);letter-spacing:.03em}
header{border-bottom:2px solid #1c3936;padding-bottom:20px}small{color:#ac372d;font-weight:700;letter-spacing:.1em}
nav{display:flex;gap:10px;flex-wrap:wrap;margin:20px 0}a{color:#176052;text-underline-offset:4px}nav a{padding:2px 13px;text-decoration:none;border:1px solid #78958b;border-radius:15px}
article{scroll-margin:18px;background:#fffefb;border:1px solid #dedbd1;margin:16px 0 24px;padding:clamp(14px,3vw,28px);border-radius:16px}
article:target{border-color:#226c5a}b{font-weight:600}.row{display:flex;align-items:center;justify-content:space-between;gap:9px;flex-wrap:wrap}
code{color:#9b332a;font-weight:600;font-size:15px}h2{font-size:22px}.muted{color:#536862;font-size:14px;overflow-wrap:anywhere}
section{border-top:1px solid #e3ded5;margin-top:15px;padding-top:14px}
button{font:inherit;font-size:14px;cursor:pointer;background:#1b5549;color:#fff;padding:6px 15px;border-radius:8px;border:0}
button:hover{background:#90352e}button:focus-visible,a:focus-visible{outline:3px solid #dc9d3c}
.prompt{padding:11px 0 0;text-align:justify;overflow-wrap:anywhere;user-select:all}.media{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:14px 0}
img,video{width:100%;border-radius:7px}.tag{background:#edf2eb;border-radius:8px;padding:4px 11px;font-size:14px}
@media(max-width:620px){.media{grid-template-columns:1fr}main{padding:20px 4%}.prompt{font-size:15px}}
</style><main><header><small>圣诞愿望　/　分镜任务单</small><h1>今天，圣诞老人送谁来？</h1>
<p>屋顶烟囱　→　电梯门镜　→　暖灯长廊</p></header>"""
END = """<a href="#top">回到顶部 ↑</a></main>
<script>
async function copyPrompt(btn){
 const el=btn.closest('section').querySelector('.prompt');
 const sel=getSelection();sel.removeAllRanges();const range=document.createRange();range.selectNodeContents(el);sel.addRange(range);
 try{await navigator.clipboard.writeText(el.textContent);btn.textContent='已复制'}
 catch(e){btn.textContent=document.execCommand('copy')?'已复制':'已选中，请手动复制'}
 setTimeout(()=>btn.textContent='复制提示词',2200)
}
</script></html>"""


def make_board(root, data):
    root = root.resolve(strict=True)
    nav, cards = [], []
    total = ready = 0
    for job in data["jobs"]:
        key, mode = job["id"], job["mode"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key) or mode not in SPECS:
            raise ValueError("批次编号或模式不合法")
        folder = local(root, key)
        tasks = job["tasks"]
        if [t["output"] for t in tasks] != [s[0] for s in SPECS[mode]]:
            raise ValueError(f"{key} 任务清单不一致")
        nav.append(f'<a href="#{key}">{key}</a>')
        look = escape(job["look"] or "按授权参考图保持人物特征")
        ref = ("图片1 · " + escape(Path(job["image"]).name) if job["image"] else
               "图片1 · 方舟授权素材" if job["asset"] else "虚构角色 · 纯文字")
        if mode == "edit":
            ref += "　视频1 · " + escape(Path(job["source"]).name)
        items = []
        missing = []
        for task in tasks:
            total += 1
            name = task["output"]
            file = local(folder,name)
            if file.is_file() and file.stat().st_size:
                state = f'<a href="{key}/{name}">查看素材</a>'
            else:
                missing.append(name)
                state = "待生成"
            items.append(f'<section><div class="row"><b><code>{key}/{name}</code>　{task["seconds"]} 秒　{state}</b>'
                         f'<button onclick="copyPrompt(this)">复制提示词</button></div>'
                         f'<p class="prompt">{escape(task["prompt"])}</p></section>')
        status = "缺 " + "、".join(missing) if missing else "可合成"
        media = ""
        mp4, jpg, meta = [local(folder,n) for n in ("final.mp4","check.jpg","finish.json")]
        if any(p.exists() for p in (mp4,jpg,meta)):
            status = "输出待核查"
            if all(p.is_file() for p in (mp4,jpg,meta)):
                rec = json.loads(meta.read_text(encoding="utf-8-sig"))
                if (not missing and rec.get("mode")==mode and rec.get("id")==key
                    and rec.get("sha256")=={p.name:digest(p) for p in (mp4,jpg)}
                    and [s.get("sha256") for s in rec["sources"]]==[digest(local(folder,t["output"])) for t in tasks]):
                    ready += 1
                    status = "已合成 · 待看画面"
                media = (f'<div class="media"><video controls preload="metadata" src="{key}/final.mp4"></video>'
                         f'<a href="{key}/check.jpg"><img loading="lazy" alt="{key} 九宫格" src="{key}/check.jpg"></a></div>')
        cards.append(f'<article id="{key}"><div class="row"><h2>{key}</h2><span class="tag">{status}</span></div>'
                     f'<p>{look}</p><p class="muted">{ref}</p>{media}{"".join(items)}</article>')
    summary = (f'<nav>{"".join(nav)}</nav><b>{len(cards)} 位女主　·　{total} 个生成任务　·　已合成 {ready} 条</b>'
               '<p class="muted">本页只显示本地排单和素材状态。复制提示词后，在视频工具中绑定对应参考并生成。'
               '素材放回编号目录，再按说明合成。运行 board.py 更新状态后刷新此页。</p>')
    target = local(root,"index.html")
    with tempfile.TemporaryDirectory(dir=root) as temp:
        file=Path(temp)/"index.html"
        file.write_text(PAGE+summary+"".join(cards)+END,encoding="utf-8")
        os.replace(file,target)
    return ready


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    try:
        batch=parser.parse_args().batch.resolve(strict=True)
        d=json.loads(local(batch,"jobs.json").read_text(encoding="utf-8-sig"))
        print(f'已合成并匹配素材 {make_board(batch,d)}/{len(d["jobs"])}，请打开 {batch/"index.html"}')
    except (ValueError,KeyError,TypeError,OSError) as e:
        sys.exit(f"更新任务单失败，{e}")
