"""可选的火山方舟视频通道。默认只检查，--submit 会联网且可能产生费用。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://ark.cn-beijing.volces.com/api/v3/contents/generations/tasks"
SPECS = {"single": [("raw.mp4", 11)], "shots": [("01.mp4", 4), ("02.mp4", 5), ("03.mp4", 4)]}
TOKEN = r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"


class Stop(Exception):
    """仅包含可以显示的错误说明。"""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def local(parent, name):
    path = parent / name
    if path.is_symlink() or path.resolve() != path:
        raise Stop("检测到路径重定向，请使用普通本地目录和文件")
    return path


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise Stop(f"无法读取 {path.name}，请核对文件，勿直接删除任务记录") from None
    if not isinstance(data, dict):
        raise Stop(f"{path.name} 应为 JSON 对象")
    return data


def task_id(data):
    value = data.get("id")
    if not isinstance(value, str) or not re.fullmatch(TOKEN, value):
        raise Stop("未取得有效任务 ID，已阻止重复提交，请在方舟核对创建记录")
    return value


def plan(args):
    root = args.batch.resolve(strict=True)
    jobs = read_json(local(root, "jobs.json")).get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise Stop("jobs.json 需要非空 jobs 列表")
    seen, selected = set(), False
    for job in jobs:
        key = job.get("id") if isinstance(job, dict) else None
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key)
                or key.lower() in seen or re.fullmatch(r"(?i)con|nul|aux|prn|(?:com|lpt)\d", key)):
            raise Stop("编号无效或重复")
        seen.add(key.lower())
        if args.id is not None and key != args.id:
            continue
        selected = True
        mode, asset = job.get("mode"), job.get("asset", "")
        if mode == "edit" or job.get("image", "") != "":
            print(key, "跳过，方舟脚本不处理 edit 或本地图片")
            continue
        if not isinstance(asset, str) or (asset and not re.fullmatch("asset://" + TOKEN, asset)):
            raise Stop(f"{key} 需要预置或已授权入库的人像图片 ID，格式为 asset://素材ID")
        tasks = job.get("tasks")
        if (mode not in ("single", "shots") or not isinstance(tasks, list)
                or len(tasks) != len(SPECS[mode])):
            raise Stop(f"{key} 模式或镜头数有误")
        folder = local(root, key)
        if folder.exists() and not folder.is_dir():
            raise Stop(f"{key} 需要独立目录")
        for task, (name, seconds) in zip(tasks, SPECS[mode]):
            label = f"{key}/{name}"
            prompt = task.get("prompt") if isinstance(task, dict) else None
            if (not isinstance(prompt, str) or not prompt.strip()
                    or task.get("output") != name or task.get("seconds") != seconds):
                raise Stop(f"{label} 请核对提示词、文件名和时长（{seconds} 秒）")
            content = [{"type": "text", "text": prompt}]
            if asset:
                content.append({"type": "image_url", "image_url": {"url": asset}, "role": "reference_image"})
            payload = dict(model=args.model, content=content, duration=seconds,
                           ratio="4:3", resolution="720p", generate_audio=False)
            body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
            fingerprint = hashlib.sha256(body).hexdigest()
            output = local(folder, name)
            record = local(folder, f"ark-{output.stem}.json")
            existing = None
            if record.exists():
                data = read_json(record)
                if args.model and data.get("sha256") != fingerprint:
                    raise Stop(f"{label} 请求和原记录不同，请核对模型与批次")
                existing = task_id(data)
            if output.exists():
                if not output.is_file() or not output.stat().st_size:
                    raise Stop(f"{label} 目标已存在但不是有效文件，请核对")
                print(label, "已有文件，保留并跳过")
                continue
            print(label, f"{seconds} 秒", "参考图" if asset else "纯文本",
                  "续查" if existing else "待提交", flush=True)
            yield output, record, body, fingerprint, existing
    if not selected:
        raise Stop("未找到指定编号")


def api(key, body=None, ident=None):
    request = Request(API if ident is None else f"{API}/{ident}", data=body,
                      headers={"Content-Type": "application/json"})
    request.add_unredirected_header("Authorization", "Bearer " + key)
    with build_opener(NoRedirect()).open(request, timeout=60) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise Stop("方舟响应格式异常，请核对任务记录")
    return result


def create(key, record, body, fingerprint):
    # 独占创建后再发 POST。断线或崩溃留下没有 ID 的记录时，禁止猜测性重发。
    data = {"sha256": fingerprint, "id": None}
    with record.open("x", encoding="utf-8") as stream:
        json.dump(data, stream)
        stream.flush()
        os.fsync(stream.fileno())
    data["id"] = task_id(api(key, body=body))
    with tempfile.TemporaryDirectory(dir=record.parent) as temp:
        staged = Path(temp) / record.name
        staged.write_text(json.dumps(data), encoding="utf-8")
        staged.replace(record)
    return data["id"]


def poll(key, ident):
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        data = api(key, ident=ident)
        if task_id(data) != ident:
            raise Stop("响应任务 ID 不符")
        status = data.get("status")
        if status == "succeeded":
            content = data.get("content")
            url = content.get("video_url") if isinstance(content, dict) else None
            if isinstance(url, str):
                parts = urlsplit(url)
                if parts.scheme == "https" and parts.hostname and parts.username is None:
                    return url
            raise Stop("未收到有效的 HTTPS 视频地址")
        if status in ("cancelled", "failed", "expired"):
            raise Stop(f"方舟任务状态为 {status}，请在方舟核对，不会自动重提")
        if status not in ("queued", "running"):
            raise Stop("未知任务状态，请在方舟核对")
        time.sleep(10)
    raise Stop("等待超过 30 分钟，保留任务 ID，可稍后用原命令续查")


def download(url, output):
    # 下载请求不附带方舟密钥。先在同卷校验，再以不覆盖方式发布。
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / output.name
        with build_opener(NoRedirect()).open(Request(url), timeout=120) as src, staged.open("x+b") as dst:
            if src.status != 200:
                raise Stop("下载响应异常")
            length = src.headers.get("Content-Length")
            while block := src.read(1024 * 1024):
                dst.write(block)
            if length is not None and dst.tell() != int(length):
                raise Stop("下载长度不符，请用原命令续查")
            dst.seek(0)
            if dst.read(12)[4:8] != b"ftyp":
                raise Stop("返回文件缺少 MP4 标记，请核对任务")
        if os.name == "nt":
            staged.rename(output)
        else:
            os.link(staged, output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("batch", type=Path, help="含 jobs.json 的批次目录")
    parser.add_argument("--id", help="只选指定编号")
    parser.add_argument("--model", default=os.getenv("ARK_MODEL"), help="已开通的模型 ID，默认使用 ARK_MODEL")
    parser.add_argument("--submit", action="store_true", help="允许创建付费任务、续查和下载")
    args = parser.parse_args(argv)
    try:
        if args.model and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", args.model):
            raise Stop("请核对模型 ID")
        todo = list(plan(args))  # 先检查整批，再执行任何可能计费的请求。
        if not args.submit:
            print("仅预检，未联网。待新建", sum(item[-1] is None for item in todo), "个任务")
            return 0
        if not todo:
            print("没有待处理任务")
            return 0
        key = os.getenv("ARK_API_KEY", "")
        if not args.model or not re.fullmatch(r"[!-~]+", key):
            raise Stop("提交需配置 ARK_API_KEY 和 ARK_MODEL，也可用 --model 指定模型")
        for output, record, body, fingerprint, existing in todo:
            print(output.parent.name, output.name, "正在续查" if existing else "正在提交", flush=True)
            output.parent.mkdir(exist_ok=True)
            local(output.parent.parent, output.parent.name)
            ident = existing or create(key, record, body, fingerprint)
            download(poll(key, ident), output)
            print(output.parent.name, output.name, "下载完成", flush=True)
        return 0
    except Stop as exc:
        message = str(exc)
    except HTTPError as exc:
        message = f"HTTP {exc.code}，请核对方舟任务及权限"
    except (OSError, HTTPException, ValueError, RuntimeError):
        message = "文件、网络或响应异常"
    except KeyboardInterrupt:
        message = "用户中断"
    print("已停止。", message, "请保留任务记录，参见 references/ark.md", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
