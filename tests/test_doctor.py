"""0.6.2 ``--doctor`` 单测：每项检查都能给出可执行的下一步。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.config import Config  # noqa: E402
from helper import doctor  # noqa: E402


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = Config(setting_dir=str(self.dir), state_dir=str(self.dir))
        self.cfg.http_enabled = False

    def tearDown(self):
        self.tmp.cleanup()

    def names(self, checks):
        return {c.name: c for c in checks}

    # ---- 配置 / 目录 ----
    def test_missing_config_is_warn_not_fail(self):
        checks = doctor.check_config(self.cfg)
        cfg_check = checks[0]
        self.assertEqual(cfg_check.name, "配置文件")
        self.assertEqual(cfg_check.status, doctor.WARN)
        self.assertTrue(cfg_check.hint)

    def test_broken_config_is_fail(self):
        Path(self.cfg.config_path).write_text("{oops", encoding="utf-8")
        cfg_check = doctor.check_config(self.cfg)[0]
        self.assertEqual(cfg_check.status, doctor.FAIL)
        self.assertIn("删掉坏文件", cfg_check.hint)

    def test_dirs_ok_and_no_probe_left(self):
        checks = doctor.check_dirs(self.cfg)
        self.assertTrue(all(c.status == doctor.OK for c in checks), checks)
        leftovers = [p.name for p in self.dir.rglob(".doctor-*")]
        self.assertEqual(leftovers, [])

    # ---- Macast ----
    def test_macast_missing_setting_is_fail(self):
        got = self.names(doctor.check_macast(self.cfg))
        self.assertEqual(got["Macast 设置"].status, doctor.FAIL)
        self.assertIn("渲染器", got["Macast 渲染器"].name)

    def test_macast_renderer_wrong_name(self):
        (self.dir / "macast_setting.json").write_text(
            json.dumps({"Macast_Renderer": "mpv"}), encoding="utf-8")
        got = self.names(doctor.check_macast(self.cfg))
        self.assertEqual(got["Macast 设置"].status, doctor.OK)
        self.assertEqual(got["Macast 渲染器"].status, doctor.FAIL)
        self.assertIn("DanmuDock", got["Macast 渲染器"].hint)

    def test_macast_all_good(self):
        (self.dir / "macast_setting.json").write_text(
            json.dumps({"Macast_Renderer": doctor.RENDERER_NAME}), encoding="utf-8")
        rd = self.dir / "renderer"
        rd.mkdir()
        (rd / doctor.RENDERER_FILE).write_text("# renderer", encoding="utf-8")
        got = self.names(doctor.check_macast(self.cfg))
        self.assertEqual(got["Macast 渲染器"].status, doctor.OK)
        self.assertEqual(got["渲染器文件"].status, doctor.OK)
        self.assertIn("md5", got["渲染器文件"].detail)

    def test_renderer_file_missing(self):
        (self.dir / "macast_setting.json").write_text(
            json.dumps({"Macast_Renderer": doctor.RENDERER_NAME}), encoding="utf-8")
        got = self.names(doctor.check_macast(self.cfg))
        self.assertEqual(got["渲染器文件"].status, doctor.FAIL)
        self.assertIn("bili_danmaku.py", got["渲染器文件"].hint)

    # ---- PotPlayer ----
    def test_potplayer_found(self):
        with mock.patch.object(doctor, "find_potplayer", return_value=r"C:\P\PotPlayerMini64.exe"):
            got = doctor.check_potplayer(self.cfg)[0]
        self.assertEqual(got.status, doctor.OK)
        self.assertIn("PotPlayerMini64", got.detail)

    def test_potplayer_missing_gives_hint(self):
        with mock.patch.object(doctor, "find_potplayer", return_value=None):
            got = doctor.check_potplayer(self.cfg)[0]
        self.assertEqual(got.status, doctor.FAIL)
        self.assertIn("PotPlayerPath", got.hint)

    # ---- 进程 / HTTP ----
    def test_no_instance(self):
        got = doctor.check_instance(self.cfg)[0]
        self.assertEqual(got.status, doctor.OK)
        self.assertIn("没有在运行", got.detail)

    def test_stale_lock_is_warn(self):
        Path(self.cfg.lock_path).write_text("999999", encoding="utf-8")
        with mock.patch.object(doctor, "process_alive", return_value=False):
            got = doctor.check_instance(self.cfg)[0]
        self.assertEqual(got.status, doctor.WARN)
        self.assertIn("残留", got.detail)

    def test_http_disabled_is_ok(self):
        got = doctor.check_http(self.cfg)
        self.assertEqual(got[0].status, doctor.OK)
        self.assertIn("已关闭", got[0].detail)

    def test_http_short_token_is_fail(self):
        self.cfg.http_enabled = True
        self.cfg.http_token = "abc"
        self.cfg.http_port = 18920
        got = doctor.check_http(self.cfg)
        token_check = [c for c in got if "token" in c.detail][0]
        self.assertEqual(token_check.status, doctor.FAIL)

    def test_http_no_instance_ok(self):
        self.cfg.http_enabled = True
        self.cfg.http_token = "x" * 32
        self.cfg.http_port = 1          # 没人监听
        got = doctor.check_http(self.cfg)
        http_check = [c for c in got if c.name == "本地 HTTP"][-1]
        self.assertEqual(http_check.status, doctor.OK)

    # ---- 缓存 / 报告 ----
    def test_cache_empty(self):
        got = doctor.check_cache(self.cfg)[0]
        self.assertEqual(got.status, doctor.OK)
        self.assertIn("还没有缓存", got.detail)

    def test_report_summary_lines(self):
        checks = [doctor.Check("A", doctor.OK, "fine"),
                  doctor.Check("B", doctor.FAIL, "broken", "照这个修")]
        text = doctor.format_report(checks, "0.6.2")
        self.assertIn("DanmuDock 环境自检（v0.6.2）", text)
        self.assertIn("[FAIL] B", text)
        self.assertIn("→ 照这个修", text)
        self.assertIn("1 项失败", text)

    def test_main_writes_report_and_returns_code(self):
        checks = [doctor.Check("A", doctor.OK, "fine"),
                  doctor.Check("B", doctor.FAIL, "broken", "hint")]
        with mock.patch.object(doctor, "run", return_value=checks), \
             mock.patch.object(doctor, "_emit"):
            code = doctor.main(self.cfg)
        self.assertEqual(code, 1)
        report = Path(self.cfg.logs_dir) / "doctor-report.txt"
        self.assertTrue(report.exists())
        self.assertIn("[FAIL] B", report.read_text(encoding="utf-8"))

    def test_main_returns_zero_when_only_warn(self):
        checks = [doctor.Check("A", doctor.WARN, "meh")]
        with mock.patch.object(doctor, "run", return_value=checks), \
             mock.patch.object(doctor, "_emit"):
            self.assertEqual(doctor.main(self.cfg), 0)

    def test_parser_has_doctor(self):
        from helper.app import build_parser
        args = build_parser().parse_args(["--doctor"])
        self.assertTrue(args.doctor)


if __name__ == "__main__":
    unittest.main()
