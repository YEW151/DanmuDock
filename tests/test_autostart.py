"""开机自启：非 Windows/开发运行必须是无害 no-op，命令带 --minimized。"""

import unittest

from helper.app import build_parser
from helper.autostart import (command, ensure_autostart, is_enabled,
                              set_enabled, supported)


class AutostartTest(unittest.TestCase):
    def test_command_has_minimized_and_quotes(self):
        self.assertIn("--minimized", command())
        self.assertTrue(command().startswith('"'))

    def test_non_windows_is_noop(self):
        if supported():
            self.skipTest("Windows 打包版才写注册表")
        self.assertFalse(is_enabled())
        self.assertFalse(set_enabled(True))
        self.assertTrue(ensure_autostart(False))
        self.assertFalse(ensure_autostart(True))

    def test_parser_accepts_minimized(self):
        args = build_parser().parse_args(["--minimized"])
        self.assertTrue(args.minimized)
        self.assertFalse(args.show)


if __name__ == "__main__":
    unittest.main()
