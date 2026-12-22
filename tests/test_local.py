"""离线自测。在包目录运行 python -B -m unittest discover -s tests -p test_local.py"""
import hashlib
import json
from fractions import Fraction
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
HAS_FFMPEG = all(shutil.which(name) for name in ("ffmpeg", "ffprobe"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class LocalBatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.batch = self.root / "本地 批次"

    def command(self, *args, error=None):
        result = subprocess.run(
            list(map(str, args)), cwd=self.root, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=90,
        )
        stderr = result.stderr.decode("utf-8", "replace")
        if error is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, stderr)
        else:
            self.assertEqual(result.returncode, 0, stderr)
        return result.stdout

    def script(self, name, *args, error=None):
        output = self.command(sys.executable, "-B", "-X", "utf8", SCRIPTS / (name + ".py"),
                              self.batch, *args, error=error)
        return output.decode("utf-8")

    def table(self, rows):
        path = self.root / "名单.csv"
        path.write_text("id,look,image,asset,authorized\n" + rows, encoding="utf-8-sig")
        return path

    def board(self):
        self.script("board")
        return (self.batch / "index.html").read_text(encoding="utf-8")

    def test_default_people_and_existing_batch(self):
        self.script("prepare")
        manifest = self.batch / "jobs.json"
        original = manifest.read_bytes()
        jobs = read_json(manifest)["jobs"]
        self.assertGreaterEqual(len(jobs), 2)
        self.assertEqual(len({j["id"].casefold() for j in jobs}), len(jobs))
        self.assertEqual(len({j["look"] for j in jobs}), len(jobs))
        page = self.board()
        for job in jobs:
            self.assertEqual(job["mode"], "single")
            task, = job["tasks"]
            self.assertEqual((task["seconds"], task["output"]), (11, "raw.mp4"))
            self.assertIn(job["look"], task["prompt"])
            self.assertIn(job["id"] + "/raw.mp4", page)
            prompt = self.batch / job["id"] / "raw.txt"
            self.assertEqual(prompt.read_text(encoding="utf-8").strip(), task["prompt"])
        prompt.write_text("保留手改", encoding="utf-8")
        self.script("prepare", "--mode", "shots", error="批次已存在")
        self.assertEqual(manifest.read_bytes(), original)
        self.assertEqual(prompt.read_text(encoding="utf-8"), "保留手改")

    def test_bad_rows_leave_no_batch(self):
        for rows, error in (
            ("A01,短发,,,\na01,长发,,,\n", "重复"),
            ("A01,短发,,,\nA02,短发。,,,\n", "相同参考或描述"),
            ("A01,,sample.png,,no\n", "授权"),
            ("A01,,sample.png,,yes\n", "无法识别为图片"),
            ("A01,,,asset://example,no\n", "授权"),
            ("A01,十七岁,,,\n", "成年角色"),
            ("A01,17 years old,,,\n", "成年角色"),
        ):
            with self.subTest(rows=rows):
                (self.root / "sample.png").write_bytes(b"invalid")
                self.script("prepare", "--csv", self.table(rows), error=error)
                self.assertFalse(self.batch.exists())

    @unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 与 ffprobe")
    def test_photos_require_authorization_and_track_content(self):
        folder = self.root / "测试图"
        folder.mkdir()
        png = folder / "纯色.png"
        self.command("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                     "color=yellow:s=32x32", "-frames:v", "1", "-update", "1", png)
        self.script("prepare", "--photos", folder, error="--authorized")
        self.assertFalse(self.batch.exists())
        self.script("prepare", "--photos", folder, "--authorized")
        job, = read_json(self.batch / "jobs.json")["jobs"]
        self.assertEqual(Path(job["image"]), png)
        self.assertEqual(job["image_sha256"], hashlib.sha256(png.read_bytes()).hexdigest())
        self.assertIn(png.name, self.board())

    @unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 与 ffprobe")
    def test_missing_and_duplicate_inputs(self):
        self.script("prepare", "--mode", "shots")
        first, second = read_json(self.batch / "jobs.json")["jobs"][:2]
        key = first["id"]
        self.script("finish", "--id", key, error="缺少 01.mp4")
        for job in (first, second):
            (self.batch / job["id"] / "01.mp4").write_bytes(b"same input")
        self.script("finish", "--id", key, error="素材重复")
        self.assertIn("缺 02.mp4、03.mp4", self.board())
        self.assertFalse(list(self.batch.glob("*/final.mp4")))

    @unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 与 ffprobe")
    def test_shots_real_cuts_and_safe_reruns(self):
        self.script("prepare", "--mode", "shots", "--csv", self.table("T01,成年短发女性,,,\n"))
        data = read_json(self.batch / "jobs.json")
        self.assertEqual(data["frames"], [95, 136, 96])
        job, = data["jobs"]
        self.assertEqual(job["mode"], "shots")
        self.assertEqual([(t["output"], t["seconds"]) for t in job["tasks"]],
                         [("01.mp4", 4), ("02.mp4", 5), ("03.mp4", 4)])
        folder = self.batch / "T01"
        # 用 24 fps 色块模拟生成素材，通过像素独立核验变速和拼接后的每一帧。
        for i, (color, seconds) in enumerate((("red", 4), ("lime", 5), ("blue", 4)), 1):
            self.command("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                         f"color={color}:s=160x120:r=24:d={seconds}",
                         "-c:v", "libx264", "-preset", "ultrafast", folder / f"{i:02}.mp4")
        self.assertIn("可合成", self.board())
        self.script("finish")
        video, grid, record = [folder / name for name in ("final.mp4", "check.jpg", "finish.json")]
        streams = json.loads(self.command("ffprobe", "-v", "error", "-count_frames", "-of", "json",
                                         "-show_streams", video))["streams"]
        stream, = streams
        self.assertEqual((stream["codec_name"], stream["width"], stream["height"]), ("h264", 960, 720))
        self.assertEqual(Fraction(stream["avg_frame_rate"]), 30)
        self.assertEqual(int(stream["nb_read_frames"]), 327)
        self.assertAlmostEqual(float(stream["duration"]), 10.9, places=3)
        rgb = self.command("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", video,
                           "-vf", "scale=1:1:flags=area", "-fps_mode", "passthrough",
                           "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1")
        self.assertEqual(len(rgb), 327 * 3)
        for n in range(327):
            pixel = rgb[3*n:3*n+3]
            channel = 0 if n < 95 else 1 if n < 231 else 2
            self.assertGreater(pixel[channel], 210, f"第 {n} 帧 RGB {tuple(pixel)}")
            self.assertLess(sum(pixel) - pixel[channel], 40, f"第 {n} 帧 RGB {tuple(pixel)}")
        self.assertTrue(grid.read_bytes().startswith(b"\xff\xd8\xff"))
        self.assertEqual(read_json(record)["frames"], 327)
        self.assertIn("已合成 1 条", self.board())
        files = (video, grid, record)
        times = [f.stat().st_mtime_ns for f in files]
        self.assertIn("跳过", self.script("finish"))
        self.assertEqual([f.stat().st_mtime_ns for f in files], times)
        grid.write_bytes(b"manual change")
        self.script("finish", error="已有不同或不完整的输出")
        self.assertEqual(grid.read_bytes(), b"manual change")
        self.assertIn("输出待核查", self.board())


if __name__ == "__main__":
    unittest.main()
