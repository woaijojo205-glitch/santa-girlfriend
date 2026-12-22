"""用测试色块和合成正弦波复核整片、编辑和配乐，不发网络请求。"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS=Path(__file__).resolve().parents[1]/"scripts"


class OtherModes(unittest.TestCase):
    def run_script(self, script, *args, ok=True):
        proc=subprocess.run([sys.executable, "-B", "-X","utf8",str(SCRIPTS/script),*map(str,args)],
                            capture_output=True,encoding="utf8",timeout=90)
        self.assertEqual(proc.returncode==0,ok,proc.stdout+proc.stderr)
        return proc.stdout+proc.stderr

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 FFmpeg")
    def test_single_and_edit_with_music(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            single, edit=root/"single", root/"编辑"
            self.run_script("prepare.py", single)
            raw=single/"A01/raw.mp4"
            music=root/"测试.wav"
            def fake(*args):
                subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i",*map(str,args)],
                               check=True,timeout=25)
            fake("color=purple:s=160x90:r=25:d=11","-c:v","libx264",raw)
            fake("sine=frequency=330:duration=2",music)
            self.run_script("finish.py",single,"--id","A01")
            short=single/"A01/final.mp4"
            self.assertIn("10.90", self.run_script("prepare.py",edit,"--mode","edit","--source",raw,
                                                   "--authorized",ok=False))
            self.run_script("prepare.py",edit,"--mode","edit","--source",short,"--authorized")
            job=json.loads((edit/"jobs.json").read_text(encoding="utf8"))["jobs"][0]
            self.assertEqual(job["mode"],"edit")
            self.assertEqual(job["source"],str(short))
            self.assertEqual(len(job["source_sha256"]),64)
            shutil.copyfile(short,edit/"A02/raw.mp4")
            self.assertIn("与编辑参考片完全相同",self.run_script("finish.py",edit,"--id","A02",ok=False))
            # 与参考片不同的本地替身充当视频工具的输出。
            fake("color=yellow:s=120x160:r=24:d=11","-c:v","libx264",edit/"A01/raw.mp4")
            self.run_script("finish.py",edit,"--id","A01","--music",music)
            info=json.loads((edit/"A01/finish.json").read_text(encoding="utf8"))
            self.assertEqual(info["frames"],327)
            self.assertTrue(info["checks"]["decode_ok"])
            self.assertTrue(info["music"]["loop"])
            self.assertIn("1/3",self.run_script("board.py",edit))


if __name__=="__main__":
    unittest.main()
