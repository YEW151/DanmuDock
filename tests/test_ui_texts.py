"""idle 文案回归：投屏退出后主窗口不能继续露出旧签名 URL / 原始状态码。"""

import unittest

from helper.state import MediaState
from helper.ui_texts import idle_texts


class IdleTextsTest(unittest.TestCase):
    def test_exited_cast_hides_url_and_raw_status(self):
        state = MediaState(url="http://po.example/14.m3u8?sign=secret&t=1",
                           status="exited")
        media, url, line, conn = idle_texts(state)
        self.assertEqual(url, "")
        self.assertEqual(conn, "未连接")
        self.assertIn("上次投屏", line)
        self.assertNotIn("sign=", media + url + line + conn)
        self.assertNotIn("exited", (media + url + line + conn).lower())
        self.assertNotIn("14.m3u8", media + url + line)

    def test_no_state(self):
        media, url, line, conn = idle_texts(None)
        self.assertEqual(media, "（等待投屏）")
        self.assertEqual(conn, "未连接")
        self.assertTrue(url)
        self.assertEqual(line, "")

    def test_playing_state_does_not_leak_as_last_cast(self):
        state = MediaState(url="http://po.example/1.m3u8?sign=secret",
                           status="playing")
        media, url, line, conn = idle_texts(state)
        self.assertNotIn("sign=", media + url + line)
        self.assertEqual(conn, "未连接")


if __name__ == "__main__":
    unittest.main()
