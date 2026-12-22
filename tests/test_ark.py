"""离线运行 python -B -m unittest discover -s tests -p test_ark.py"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ark

KEY = "offline-secret"
URL = "https://example.invalid/fake.mp4?signature=private"
VIDEO = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32


def response(data):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    obj = io.BytesIO(body)
    obj.status = 200
    obj.headers = {"Content-Length": str(len(body))}
    return obj


def success(ident="cgt-01", url=URL):
    return response({"id": ident, "status": "succeeded", "content": {"video_url": url}})


def job(key="A01", mode="single", **fields):
    tasks = [{"output": name, "seconds": n, "prompt": f"图片1，镜头 {name}"}
             for name, n in ark.SPECS.get(mode, [])]
    return dict(id=key, mode=mode, tasks=tasks, **fields)


class Offline(unittest.TestCase):
    def setUp(self):
        context = contextlib.ExitStack()
        self.addCleanup(context.close)
        self.root = Path(context.enter_context(tempfile.TemporaryDirectory()))
        self.settings = {"ARK_MODEL": "offline-model", "ARK_API_KEY": KEY}
        context.enter_context(patch.object(ark.os, "getenv", side_effect=self.settings.get))
        context.enter_context(patch.object(ark.time, "sleep"))
        self.http = context.enter_context(patch.object(ark, "build_opener")).return_value.open
        self.folder = self.root / "A01"
        self.out = self.folder / "raw.mp4"
        self.record = self.folder / "ark-raw.json"
        self.jobs(job())

    def jobs(self, *items):
        (self.root / "jobs.json").write_text(json.dumps({"jobs": items}), encoding="utf-8-sig")

    def invoke(self, *args, code=0):
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            result = ark.main([str(self.root), *args])
        self.assertEqual(code, result, log.getvalue())
        self.assertNotIn(KEY, log.getvalue())
        self.assertNotIn(URL, log.getvalue())
        return log.getvalue()

    def test_dry_run_and_no_partial_submit_flag(self):
        self.settings.clear()
        self.assertIn("未联网", self.invoke())
        self.invoke("--submit", code=1)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.invoke("--sub")
        self.http.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_filter_and_skip(self):
        self.jobs(job("B02", "edit"), job("C03", image="private.jpg"), job())
        self.assertEqual(self.invoke().count("跳过"), 2)
        self.invoke("--id", "B02", "--submit")
        self.invoke("--id", "C03", "--submit")
        self.invoke("--id", "D04", "--submit", code=1)
        self.http.assert_not_called()

    def test_single_resume_after_download_failure(self):
        self.http.side_effect = [response({"id": "cgt-01"}), success(), OSError(KEY + URL),
                                 success(), response(VIDEO)]
        self.invoke("--submit", code=1)
        self.assertFalse(self.out.exists())
        data = self.record.read_text()
        self.assertNotIn(KEY, data)
        self.assertNotIn(URL, data)
        self.assertEqual(json.loads(data)["id"], "cgt-01")
        self.invoke("--submit")
        self.invoke("--submit")
        self.invoke("--submit", "--model", "other", code=1)
        self.assertEqual(self.out.read_bytes(), VIDEO)
        calls = [c.args[0] for c in self.http.call_args_list]
        self.assertEqual([r.get_method() for r in calls], ["POST", "GET", "GET", "GET", "GET"])
        self.assertEqual(calls[0].full_url, ark.API)
        self.assertEqual(calls[1].full_url, ark.API + "/cgt-01")
        self.assertEqual(calls[0].get_header("Authorization"), "Bearer " + KEY)
        self.assertIsNone(calls[2].get_header("Authorization"))
        self.assertEqual(len(json.loads(calls[0].data)["content"]), 1)

    def test_shots_with_authorized_asset(self):
        self.jobs(job(mode="shots", asset="asset://asset-test"), job("B02"))
        responses = []
        for ident in ("cgt-01", "cgt-02", "cgt-03"):
            responses.extend([response({"id": ident}), response({"id": ident, "status": "running"}),
                              success(ident), response(VIDEO)])
        self.http.side_effect = responses
        self.invoke("--submit", "--model", "chosen", "--id", "A01")
        for i, duration in enumerate([4, 5, 4]):
            payload = json.loads(self.http.call_args_list[i*4].args[0].data)
            self.assertEqual(payload["model"], "chosen")
            self.assertEqual(payload["duration"], duration)
            self.assertEqual(payload["resolution"], "720p")
            self.assertEqual(payload["ratio"], "4:3")
            self.assertIs(payload["generate_audio"], False)
            self.assertEqual(payload["content"][1], {"type": "image_url", "role": "reference_image",
                                                     "image_url": {"url": "asset://asset-test"}})
            self.assertEqual((self.folder / f"{i+1:02}.mp4").read_bytes(), VIDEO)
        self.assertFalse((self.root / "B02").exists())

    def test_ambiguous_creation_blocks_retry(self):
        self.http.side_effect = TimeoutError(KEY + URL)
        self.invoke("--submit", code=1)
        self.invoke("--submit", code=1)
        self.assertIsNone(json.loads(self.record.read_text())["id"])
        self.assertEqual(self.http.call_count, 1)

    def test_terminal_state_and_unsafe_or_truncated_download(self):
        short = response(VIDEO)
        short.headers["Content-Length"] = "1000"
        self.http.side_effect = [response({"id": "cgt-01"}), response({"id": "cgt-01", "status": "failed"}),
                                 success(url="file:///invalid"), success(), short, success(), response(b"HTML")]
        for _ in range(4):
            self.invoke("--submit", code=1)
            self.assertFalse(self.out.exists())
        self.assertEqual(sum(c.args[0].get_method() == "POST" for c in self.http.call_args_list), 1)

    def test_preflight_and_no_overwrite(self):
        for bad in (job("../bad"), job("a01"), job("NUL"), job("B02", asset=URL)):
            self.jobs(job(), bad)
            self.invoke("--submit", code=1)
        bad = job("B02")
        bad["tasks"][0]["output"] = "../untrusted.mp4"
        self.jobs(job(), bad)
        self.invoke("--submit", code=1)
        self.jobs(job())
        self.folder.mkdir()
        self.out.write_bytes(b"existing")
        self.invoke("--submit")
        self.assertEqual(self.out.read_bytes(), b"existing")
        self.http.assert_not_called()


if __name__ == "__main__":
    unittest.main()
