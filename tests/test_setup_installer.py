"""packaging/setup_app.py 单测：参数解析、--silent 流程与进程存活判断。

安装器是独立脚本（不在 helper 包内），这里按路径导入；Tk 相关一律不碰。
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SETUP_PATH = ROOT / "packaging" / "setup_app.py"


def _load_setup():
    spec = importlib.util.spec_from_file_location("danmudock_setup_app",
                                                  SETUP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_app = _load_setup()


class ParserTest(unittest.TestCase):
    def test_defaults(self):
        args = setup_app.build_parser().parse_args([])
        self.assertFalse(args.dry_run)
        self.assertFalse(args.silent)
        self.assertFalse(args.relaunch)
        self.assertEqual(args.wait_pid, 0)
        self.assertEqual(args.log, "")

    def test_silent_flags(self):
        args = setup_app.build_parser().parse_args(
            ["--silent", "--wait-pid", "4321", "--relaunch",
             "--log", "C:/tmp/x.log"])
        self.assertTrue(args.silent)
        self.assertTrue(args.relaunch)
        self.assertEqual(args.wait_pid, 4321)
        self.assertEqual(args.log, "C:/tmp/x.log")


class MainTest(unittest.TestCase):
    def test_dry_run_extracts_payload_only(self):
        with mock.patch.object(setup_app, "extract_payload",
                               return_value="install.ps1") as ex, \
             mock.patch.object(setup_app, "install") as ins, \
             mock.patch.object(setup_app, "gui") as gui:
            self.assertEqual(setup_app.main(["--silent", "--dry-run"]), 0)
        self.assertTrue(ex.called)
        self.assertFalse(ins.called)
        self.assertFalse(gui.called)

    def test_plain_launch_goes_gui(self):
        with mock.patch.object(setup_app, "gui", return_value=0) as gui:
            self.assertEqual(setup_app.main([]), 0)
        self.assertTrue(gui.called)


class SilentInstallTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = os.path.join(self.dir.name, "install.log")

    def _args(self, **over):
        base = {"silent": True, "wait_pid": 0, "relaunch": False,
                "log": self.log, "dry_run": False}
        base.update(over)
        return type("Args", (), base)

    def _log_text(self):
        return Path(self.log).read_text(encoding="utf-8")

    def test_install_ok_and_relaunch(self):
        with mock.patch.object(setup_app, "install") as ins, \
             mock.patch.object(setup_app, "relaunch") as re:
            code = setup_app.silent_install(self._args(relaunch=True))
        self.assertEqual(code, 0)
        self.assertTrue(ins.called)
        self.assertTrue(re.called)
        self.assertIn("静默安装开始", self._log_text())
        self.assertIn("安装完成", self._log_text())

    def test_install_failure_returns_1(self):
        with mock.patch.object(setup_app, "install",
                               side_effect=RuntimeError("boom")), \
             mock.patch.object(setup_app, "relaunch") as re:
            code = setup_app.silent_install(self._args(relaunch=True))
        self.assertEqual(code, 1)
        self.assertFalse(re.called)          # 装失败就别重启
        self.assertIn("安装失败：boom", self._log_text())

    def test_wait_pid_timeout_aborts(self):
        with mock.patch.object(setup_app, "wait_pid",
                               return_value=False) as wp, \
             mock.patch.object(setup_app, "install") as ins:
            code = setup_app.silent_install(self._args(wait_pid=999))
        self.assertEqual(code, 1)
        self.assertEqual(wp.call_args.args[0], 999)
        self.assertFalse(ins.called)
        self.assertIn("超时", self._log_text())

    def test_no_relaunch_flag(self):
        with mock.patch.object(setup_app, "install"), \
             mock.patch.object(setup_app, "relaunch") as re:
            self.assertEqual(setup_app.silent_install(self._args()), 0)
        self.assertFalse(re.called)

    def test_default_log_path_when_missing(self):
        with mock.patch.object(setup_app, "install"), \
             mock.patch.object(setup_app, "relaunch"), \
             mock.patch.object(setup_app, "make_file_log") as mfl:
            setup_app.silent_install(self._args(log=""))
        self.assertTrue(mfl.call_args.args[0])


class PidAliveTest(unittest.TestCase):
    def test_current_process_is_alive(self):
        self.assertTrue(setup_app.pid_alive(os.getpid()))

    def test_bad_pid(self):
        for bad in (0, -1, "x", None):
            self.assertFalse(setup_app.pid_alive(bad), msg=bad)


if __name__ == "__main__":
    unittest.main()