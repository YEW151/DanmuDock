"""helper.app 自动更新状态机单测（0.7.1）。

不建窗口、不联网：HelperApp 用 __new__ 造裸对象，只喂更新相关属性；
下载与启动安装器一律 mock，别真去起进程。
"""

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.app import HelperApp, HelperError  # noqa: E402
from helper.update import UpdateError, UpdateInfo  # noqa: E402


def _info(newer=True, version="0.7.1", assets=None):
    return UpdateInfo(version=version, newer=newer, assets=assets or [])


def _bare_app():
    """造一个只带更新字段的 HelperApp，_spawn 改成同步执行便于断言。"""
    app = HelperApp.__new__(HelperApp)
    app.events = []
    app.spawned = []
    app._update_lock = threading.RLock()
    app.update_state = HelperApp.UPDATE_IDLE
    app.update_progress = 0
    app.update_error = ""
    app.update_info = None
    app.update_path = None
    app._update_cancel = False
    app._notify = lambda name, payload: app.events.append((name, payload))
    app._spawn = lambda fn, *a, **k: (app.spawned.append(fn), fn(*a, **k))[1]
    return app


class UpdateFlowTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.app = _bare_app()

    def _states(self):
        return [payload["state"] for _name, payload in self.app.events]

    def test_no_update_returns_to_idle(self):
        with mock.patch("helper.app.check_latest",
                        return_value=_info(newer=False)):
            self.app.check_update(auto_download=True)
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_IDLE)
        self.assertEqual(self._states(),
                         [HelperApp.UPDATE_CHECKING, HelperApp.UPDATE_IDLE])
        self.assertEqual(self.app.update_progress, 0)

    def test_check_failure_sets_error(self):
        with mock.patch("helper.app.check_latest",
                        side_effect=UpdateError("网络不可用")):
            self.app.check_update()
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_ERROR)
        self.assertIn("检查更新失败", self.app.update_error)
        self.assertIn("网络不可用", self.app.update_error)
        self.assertIsNone(self.app.update_info)

    def test_auto_download_false_only_checks(self):
        with mock.patch("helper.app.check_latest", return_value=_info()), \
             mock.patch.object(HelperApp, "_prepare_installer") as prep:
            self.app.check_update(auto_download=False)
        self.assertFalse(prep.called)
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_IDLE)
        self.assertTrue(self.app.update_info.newer)

    def test_source_run_never_downloads(self):
        self.assertFalse(self.app.can_install())      # 测试环境没有 sys.frozen
        with mock.patch("helper.app.check_latest", return_value=_info()), \
             mock.patch.object(HelperApp, "_prepare_installer") as prep:
            self.app.check_update(auto_download=True)
        self.assertFalse(prep.called)
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_IDLE)

    def test_download_ok_goes_ready(self):
        target = os.path.join(self.dir.name, "setup.exe")
        with mock.patch("helper.app.check_latest", return_value=_info()), \
             mock.patch.object(HelperApp, "can_install", return_value=True), \
             mock.patch.object(HelperApp, "_prepare_installer",
                               return_value=target) as prep:
            self.app.check_update()
        self.assertTrue(prep.called)
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_READY)
        self.assertEqual(self.app.update_progress, 100)
        self.assertEqual(self.app.update_path, target)
        self.assertIn(HelperApp.UPDATE_READY, self._states())
        self.assertEqual(self.app.update_snapshot()["path"], target)

    def test_download_failure_sets_error(self):
        with mock.patch("helper.app.check_latest", return_value=_info()), \
             mock.patch.object(HelperApp, "can_install", return_value=True), \
             mock.patch.object(
                 HelperApp, "_prepare_installer",
                 side_effect=UpdateError("校验失败：安装包已损坏，已删除，请重试")):
            self.app.check_update()
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_ERROR)
        self.assertIn("校验失败", self.app.update_error)
        self.assertIsNone(self.app.update_path)

    def test_unexpected_error_is_reported(self):
        with mock.patch("helper.app.check_latest", return_value=_info()), \
             mock.patch.object(HelperApp, "can_install", return_value=True), \
             mock.patch.object(HelperApp, "_prepare_installer",
                               side_effect=ValueError("boom")):
            self.app.check_update()
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_ERROR)
        self.assertIn("boom", self.app.update_error)

    def test_busy_state_ignored(self):
        for state in (HelperApp.UPDATE_CHECKING, HelperApp.UPDATE_DOWNLOADING,
                      HelperApp.UPDATE_INSTALLING):
            app = _bare_app()
            app.update_state = state
            with mock.patch("helper.app.check_latest") as cl:
                app.check_update()
            self.assertFalse(cl.called, msg=state)
            self.assertEqual(app.spawned, [], msg=state)

    def test_ready_with_cached_package_just_reports(self):
        self.app.update_state = HelperApp.UPDATE_READY
        self.app.update_path = os.path.join(self.dir.name, "setup.exe")
        Path(self.app.update_path).write_bytes(b"x")
        with mock.patch("helper.app.check_latest") as cl:
            self.app.check_update()
        self.assertFalse(cl.called)
        self.assertEqual(self.app.spawned, [])
        self.assertEqual(len(self.app.events), 1)
        self.assertEqual(self.app.events[0][1]["state"], HelperApp.UPDATE_READY)

    def test_progress_only_notifies_on_increase(self):
        self.app.update_state = HelperApp.UPDATE_DOWNLOADING
        for percent in (10, 10, 5, 5, 50, 100):
            self.app._on_download_progress(percent)
        self.assertEqual([p["progress"] for _n, p in self.app.events],
                         [10, 50, 100])

    def test_progress_ignored_outside_downloading(self):
        self.app.update_state = HelperApp.UPDATE_CHECKING
        self.app._on_download_progress(40)
        self.assertEqual(self.app.events, [])
        self.assertEqual(self.app.update_progress, 0)

    def test_snapshot_shape(self):
        snap = self.app.update_snapshot()
        self.assertEqual(set(snap), {"state", "progress", "error", "version",
                                     "newer", "path", "can_install"})
        self.assertEqual(snap["state"], HelperApp.UPDATE_IDLE)
        self.assertEqual(snap["version"], "")
        self.assertFalse(snap["newer"])


    def test_prepare_installer_uses_asset_url_and_name(self):
        # 回归：pick_setup_asset 返回 (url, name)，调用方不能反着解包
        name = "DanmuDock-0.7.1-setup.exe"
        asset_url = ("https://github.com/YEW151/DanmuDock/releases/download/"
                     "v0.7.1/" + name)
        sums_url = ("https://github.com/YEW151/DanmuDock/releases/download/"
                    "v0.7.1/SHA256SUMS.txt")
        info = _info(version="0.7.1", assets=[
            {"name": name, "browser_download_url": asset_url},
            {"name": "SHA256SUMS.txt", "browser_download_url": sums_url},
        ])
        seen = {}

        def fake_download(url, dest, progress=None, cancel=None):
            seen["url"], seen["dest"] = url, dest
            Path(dest).write_bytes(b"x")
            return dest

        with mock.patch.object(HelperApp, "update_folder",
                               return_value=self.dir.name), \
             mock.patch("helper.app.fetch_sums",
                        return_value={name: "a" * 64}), \
             mock.patch("helper.app.download", side_effect=fake_download), \
             mock.patch("helper.app.verify_sha256", return_value=True):
            path = self.app._prepare_installer(info)
        self.assertEqual(seen["url"], asset_url)
        self.assertEqual(os.path.basename(seen["dest"]), name)
        self.assertEqual(path, os.path.join(self.dir.name, name))


class InstallUpdateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.pkg = os.path.join(self.dir.name, "setup.exe")
        Path(self.pkg).write_bytes(b"x")
        self.app = _bare_app()

    def test_rejects_without_package(self):
        with self.assertRaises(HelperError) as ctx:
            self.app.install_update()
        self.assertIn("还没下好", str(ctx.exception))

    def test_rejects_source_run(self):
        self.app.update_path = self.pkg
        with mock.patch.object(HelperApp, "can_install", return_value=False):
            with self.assertRaises(HelperError) as ctx:
                self.app.install_update()
        self.assertIn("手动下载", str(ctx.exception))
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_IDLE)

    def test_spawns_setup_with_silent_flags(self):
        self.app.update_path = self.pkg
        self.app.instance = mock.Mock()
        self.app.shutdown = mock.Mock()
        with mock.patch.object(HelperApp, "can_install", return_value=True), \
             mock.patch.object(HelperApp, "update_folder",
                               return_value=self.dir.name), \
             mock.patch("helper.app.subprocess.Popen") as popen, \
             mock.patch("helper.app.os._exit") as exit_mock:
            self.app.install_update()
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], self.pkg)
        self.assertIn("--silent", cmd)
        self.assertIn("--relaunch", cmd)
        self.assertEqual(cmd[cmd.index("--wait-pid") + 1], str(os.getpid()))
        self.assertTrue(cmd[cmd.index("--log") + 1].endswith("install.log"))
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_INSTALLING)
        self.assertTrue(self.app.shutdown.called)
        self.assertTrue(self.app.instance.release.called)
        self.assertTrue(exit_mock.called)

    def test_popen_failure_sets_error_and_raises(self):
        self.app.update_path = self.pkg
        with mock.patch.object(HelperApp, "can_install", return_value=True), \
             mock.patch.object(HelperApp, "update_folder",
                               return_value=self.dir.name), \
             mock.patch("helper.app.subprocess.Popen",
                        side_effect=OSError("拒绝访问")):
            with self.assertRaises(HelperError) as ctx:
                self.app.install_update()
        self.assertIn("启动安装器失败", str(ctx.exception))
        self.assertEqual(self.app.update_state, HelperApp.UPDATE_ERROR)
        self.assertIn("拒绝访问", self.app.update_error)


if __name__ == "__main__":
    unittest.main()