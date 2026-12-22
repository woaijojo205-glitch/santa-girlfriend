"""仅用临时色块图与合成信号测试照片成片，不读取人物照片或请求服务。"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "photos.py"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 FFmpeg")
class PhotoBatch(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.root = Path(context.name).resolve()
        self.photos = self.root / "测试 照片"
        self.photos.mkdir()
        self.batch = self.root / "新 批次"

    def command(self, *args, error=None):
        result = subprocess.run(list(map(str, args)), cwd=self.root, capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=120)
        stderr = result.stderr.decode("utf-8", "replace")
        if error is None:
            self.assertEqual(result.returncode, 0, stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, stderr)
        return result.stdout

    def render(self, *args, dest=None, error=None):
        self.command(sys.executable, "-B", "-X", "utf8", SCRIPT, self.photos,
                     dest or self.batch, *args, error=error)

    def image(self, path, pattern):
        self.command("ffmpeg", "-v", "error", "-f", "lavfi", "-i", pattern,
                     "-frames:v", "1", "-update", "1", path)

    def check_video(self, key, music=False):
        folder = self.batch / key
        video = folder / "final.mp4"
        record = read(folder / "finish.json")
        self.assertTrue((folder / "check.jpg").read_bytes().startswith(b"\xff\xd8\xff"))
        self.assertTrue(record["checks"]["decode_ok"])
        self.assertEqual(record["sha256"]["final.mp4"], hashlib.sha256(video.read_bytes()).hexdigest())
        self.assertNotIn(str(self.root).encode("utf-8"), video.read_bytes())
        result = json.loads(self.command("ffprobe", "-v", "error", "-of", "json",
                                         "-show_streams", "-show_format", video))
        streams = result["streams"]
        self.assertEqual([s["codec_name"] for s in streams], ["h264", "aac"] if music else ["h264"])
        meta = streams[0]
        self.assertEqual((meta["width"], meta["height"], meta["pix_fmt"]), (960, 720, "yuv420p"))
        self.assertEqual((meta["avg_frame_rate"], int(meta["nb_frames"])), ("30/1", 327))
        for stream in streams:
            self.assertAlmostEqual(float(stream["duration"]), 10.9, delta=.05)
        return video

    def test_single_portrait_zoom_and_no_overwrite(self):
        photo = self.photos / "竖图.PNG"
        self.image(photo, "color=blue:s=120x240,drawbox=x=45:y=105:w=30:h=30:c=white:t=fill")
        original = photo.read_bytes()
        self.render()
        video = self.check_video("A01")
        jobs = read(self.batch / "photos.json")["jobs"]
        self.assertEqual([s["path"] for s in jobs[0]["sources"]], [photo.name])
        # 以白色正方形的中线宽度核对推近，边缘蓝色衬底不应变成黑边。
        raw = self.command("ffmpeg", "-v", "error", "-i", video,
                           "-vf", "crop=960:2:0:360", "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
        stride = 960 * 2 * 3
        self.assertEqual(len(raw), 327 * stride)
        self.assertGreater(raw[2], 130)
        widths = [sum(r > 200 for r in raw[n*stride:n*stride+960*3:3]) for n in (0, 163, 326)]
        self.assertAlmostEqual(widths[0], 85.5, delta=2)
        self.assertAlmostEqual(widths[2], 90, delta=2)
        self.assertLess(widths[0], widths[1])
        self.assertLess(widths[1], widths[2])
        original_video = video.read_bytes()
        self.render(error="已存在")
        self.assertEqual(photo.read_bytes(), original)
        self.assertEqual(video.read_bytes(), original_video)

    def test_three_cuts_with_music(self):
        group = self.photos / "场景"
        group.mkdir()
        for name, pattern in (("01.JPG", "red:s=160x120"), ("02.jpeg", "lime:s=90x160"),
                              ("03.webp", "blue:s=160x90")):
            self.image(group / name, "color=" + pattern)
        music = self.root / "配乐.wav"
        self.command("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", music)
        self.render("--music", music)
        video = self.check_video("A01", music=True)
        record = read(video.parent / "finish.json")
        self.assertEqual([s["frames"] for s in record["sources"]], [95, 136, 96])
        self.assertEqual([s["motion"] for s in record["sources"]], ["push", "pull", "push"])
        self.assertTrue(record["music"]["loop"])
        rgb = self.command("ffmpeg", "-v", "error", "-i", video, "-an",
                           "-vf", "scale=1:1:flags=area", "-fps_mode", "passthrough",
                           "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
        self.assertEqual(len(rgb), 327 * 3)
        channels = [max(range(3), key=rgb[i:i+3].__getitem__) for i in range(0, len(rgb), 3)]
        self.assertEqual(channels, [0]*95 + [1]*136 + [2]*96)

    def test_empty_incomplete_corrupt_and_overlapping_paths(self):
        self.render(dest=self.photos, error="相互包含")
        self.render(dest=self.photos / "输出", error="相互包含")
        self.render(error="未找到")
        group = self.photos / "缺片"
        group.mkdir()
        (group / "01.png").write_bytes(b"invalid")
        self.render(error="01、02、03")
        for name in ("02.png", "03.webp"):
            (group / name).write_bytes(b"invalid")
        self.render(error="无法识别")
        (group / "01.jpg").write_bytes(b"duplicate")
        self.render(error="每个编号一张")
        self.assertFalse(self.batch.exists())


if __name__ == "__main__":
    unittest.main()
