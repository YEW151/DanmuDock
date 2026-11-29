"""helper.state 单测：契约字段、标题降级、原子性读取。"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.state import MediaState, StateStore, clean_title  # noqa: E402


class MediaStateTest(unittest.TestCase):
    def test_from_dict_full(self):
        st = MediaState.from_dict({
            "url": "http://x/v.mkv", "title": "标题", "title_source": "dlna",
            "start": "30", "pid": "123", "ass": "C:\\a\\macast.ass",
            "status": "playing", "ts": "1790000000", "player": "potplayer",
        })
        self.assertEqual(st.url, "http://x/v.mkv")
        self.assertEqual(st.start, 30)
        self.assertEqual(st.pid, 123)
        self.assertEqual(st.ts, 1790000000)
        self.assertTrue(st.is_playing)
        self.assertEqual(st.usable_title(), "标题")

    def test_from_dict_missing(self):
        st = MediaState.from_dict({})
        self.assertIsNone(st.url)
        self.assertEqual(st.status, "unknown")
        self.assertFalse(st.is_playing)
        self.assertEqual(st.usable_title(), "")

    def test_bad_values_fall_back(self):
        st = MediaState.from_dict({"start": "x", "pid": "y", "ts": "z", "url": ""})
        self.assertEqual(st.start, 0)
        self.assertIsNone(st.pid)
        self.assertEqual(st.ts, 0)
        self.assertIsNone(st.url)

    def test_usable_title_only_dlna(self):
        self.assertEqual(MediaState(title="片名", title_source="dlna").usable_title(), "片名")
        self.assertEqual(MediaState(title="Macast(PC)", title_source="fallback").usable_title(), "")
        self.assertEqual(MediaState(title="片名", title_source="").usable_title(), "")

    def test_clean_title(self):
        self.assertEqual(clean_title("  片名.mp4 "), "片名")
        self.assertEqual(clean_title("A  B.mkv"), "A B")
        self.assertEqual(clean_title("Macast(PC)"), "Macast(PC)")

    def test_is_playing(self):
        self.assertTrue(MediaState(url="u", status="starting").is_playing)
        self.assertTrue(MediaState(url="u", status="playing").is_playing)
        self.assertFalse(MediaState(url=None, status="playing").is_playing)
        self.assertFalse(MediaState(url="u", status="stopped").is_playing)

    def test_summary(self):
        self.assertEqual(MediaState(status="playing").summary(), "播放中")
        self.assertIn("错误", MediaState(status="error", error="x").summary())


class StateStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "bili_state.json"
        self.store = StateStore(str(self.path))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_missing(self):
        self.assertFalse(self.store.exists())
        self.assertIsNone(self.store.read())
        self.assertIsNone(self.store.signature())

    def test_read(self):
        self.write({"url": "u", "status": "playing"})
        st = self.store.read()
        self.assertIsNotNone(st)
        self.assertEqual(st.url, "u")

    def test_corrupt_does_not_raise(self):
        self.path.write_text("{bad", encoding="utf-8")
        self.assertIsNone(self.store.read())
        self.assertTrue(self.store.last_error)

    def test_signature_changes(self):
        self.write({"url": "a"})
        sig1 = self.store.signature()
        time.sleep(0.01)
        self.write({"url": "bb"})
        sig2 = self.store.signature()
        self.assertNotEqual(sig1, sig2)

    def test_wait_for_change(self):
        self.write({"url": "a"})
        sig = self.store.signature()

        def later():
            time.sleep(0.05)
            self.write({"url": "b"})

        import threading
        t = threading.Thread(target=later)
        t.start()
        st, new_sig = self.store.wait_for_change(sig, timeout=1.0, interval=0.01)
        t.join()
        self.assertNotEqual(sig, new_sig)
        self.assertEqual(st.url, "b")

    def test_wait_timeout_returns_current(self):
        self.write({"url": "a"})
        sig = self.store.signature()
        started = time.time()
        st, new_sig = self.store.wait_for_change(sig, timeout=0.05, interval=0.01)
        self.assertLess(time.time() - started, 0.5)
        self.assertEqual(st.url, "a")
        self.assertEqual(sig, new_sig)


if __name__ == "__main__":
    unittest.main()
