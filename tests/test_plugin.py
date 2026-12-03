"""Macast 渲染器插件的离线单测。

用桩模块模拟 macast / cherrypy，不启动 PotPlayer、不联网。
"""

import importlib.util
import json
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "macast_plugin" / "renderer" / "bili_danmaku.py"


class FakeRenderer:
    def __init__(self):
        self.running = False
        self.transports = []
        self.positions = []

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def methods(self):
        return []

    def set_state_transport(self, data):
        self.transports.append(data)

    def set_state_position(self, data):
        self.positions.append(data)


class FakeProc:
    def __init__(self, args):
        self.args = args
        self.pid = 4242
        self.killed = False
        self.done = __import__("threading").Event()
        self.is_player = bool(args) and "PotPlayer" in str(args[0])

    def wait(self, timeout=None):
        if self.is_player:
            self.done.wait(10)      # 由 kill()/finish() 放行，用来制造线程先后顺序
        return 0

    def finish(self):
        """播放器真的退出了（进程被外部关掉等），让 wait() 返回。"""
        self.done.set()

    def kill(self):
        self.killed = True
        self.done.set()


class FakeSubprocess:
    CREATE_NO_WINDOW = 0

    def __init__(self):
        self.calls = []
        self.procs = []

    def Popen(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        proc = FakeProc(args)
        proc.pid = 4242 + len(self.procs)   # 每个进程不同 pid，方便断言
        self.procs.append(proc)
        return proc


def install_stubs(setting_dir, setting=None):
    macast = types.ModuleType("macast")
    macast.gui = lambda *a, **k: None

    class Setting:
        store = dict(setting or {})

        @staticmethod
        def get_friendly_name():
            return "Macast(TEST)"

        @staticmethod
        def get(prop, default=1):
            return Setting.store.get(prop.name, default)

        @staticmethod
        def set(prop, data):
            Setting.store[prop.name] = data

    macast.Setting = Setting
    utils = types.ModuleType("macast.utils")
    utils.SETTING_DIR = setting_dir
    renderer = types.ModuleType("macast.renderer")
    renderer.Renderer = FakeRenderer
    cherrypy = types.ModuleType("cherrypy")
    events = []

    class Engine:
        def publish(self, *args):
            events.append(args)

    cherrypy.engine = Engine()
    sys.modules.update({"macast": macast, "macast.utils": utils,
                        "macast.renderer": renderer, "cherrypy": cherrypy})
    return Setting, events


def load_plugin(tag):
    spec = importlib.util.spec_from_file_location("bili_plugin_" + tag, PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wait_for(pred, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.exe = self.dir / "PotPlayerMini64.exe"
        self.exe.write_bytes(b"")
        self.setting, self.events = install_stubs(
            str(self.dir), {"PotPlayerPath": str(self.exe)})
        self.mod = load_plugin(str(id(self)))
        self.mod.POSITION_SIM = False
        self.sub = FakeSubprocess()
        self.mod.subprocess = self.sub
        self.r = self.mod.PotplayerRenderer()

    def tearDown(self):
        self.r._position_stop = True
        for proc in getattr(self.sub, "procs", []):
            proc.finish()          # 放行后台线程，别让它在删临时目录时还在写文件
        time.sleep(0.1)
        for name in ("macast", "macast.utils", "macast.renderer", "cherrypy"):
            sys.modules.pop(name, None)
        self.tmp.cleanup()

    def state(self):
        return json.loads((self.dir / "bili_state.json").read_text(encoding="utf-8"))

    def wait_state(self, status, timeout=5.0):
        def matched():
            # 写盘与读取存在竞态：文件刚写一半时读取会抛 JSONDecodeError，
            # 这属于"还没好"，不是"坏了"，继续轮询即可。
            try:
                return (self.dir / "bili_state.json").exists() \
                    and self.state().get("status") == status
            except (OSError, ValueError):
                return False

        ok = wait_for(matched, timeout=timeout)
        if not ok:
            # 兜底：状态可能恰好在超时瞬间落盘（高负载机器上实测 2s 不够），
            # 再确认一次，避免把"慢"误判成"没到"。
            time.sleep(0.2)
            ok = matched()
        self.assertTrue(ok, "state never became %r: %r" % (
            status, self.state() if (self.dir / "bili_state.json").exists() else None))
        return self.state()

    # ---- 正常投屏 ----
    def test_url_attaches_empty_ass(self):
        self.r.set_media_title("视频标题")
        self.r.set_media_url("http://192.168.1.2/video.mkv", "0")
        st = self.wait_state("playing")
        self.assertEqual(st["url"], "http://192.168.1.2/video.mkv")
        self.assertEqual(st["title"], "视频标题")
        self.assertEqual(st["title_source"], "dlna")
        self.assertEqual(st["status"], "playing")
        self.assertEqual(st["pid"], 4242)
        self.assertIn("PLAYING", self.r.transports)
        self.assertTrue(any(e[0] == "renderer_av_uri" for e in self.events))

        ass = self.dir / "macast.ass"
        text = ass.read_text(encoding="utf-8")
        self.assertIn("[Events]", text)
        self.assertIn("placeholder", text)
        self.assertNotIn("Dialogue:", text)

        self.assertEqual(len(self.sub.calls), 1)
        args = self.sub.calls[0][0]
        self.assertEqual(args[0], str(self.exe))
        self.assertEqual(args[1], "http://192.168.1.2/video.mkv")
        self.assertIn("/sub=" + str(ass), args)
        self.assertIn("/autoplay", args)
        self.assertIn("/title=视频标题", args)

    def test_title_fallback_marked(self):
        self.r.set_media_title("Macast(TEST)")
        self.r.set_media_url("http://x/v.mkv")
        self.wait_state("playing")
        self.assertEqual(self.state()["title_source"], "fallback")
        # 窗口标题不能用设备名，退化成文件名
        args = self.sub.procs[0].args
        self.assertIn("/title=v.mkv", args)
        self.assertNotIn("/title=Macast(TEST)", args)

    def test_missing_title_uses_filename(self):
        self.r.set_media_url("http://host/a/13.m3u8?sign=abc&t=1")
        self.wait_state("playing")
        self.assertIn("/title=13.m3u8", self.sub.procs[0].args)
        self.assertEqual(self.mod.player_title("http://host/a/13.m3u8?x=1", ""),
                         "13.m3u8")
        self.assertEqual(self.mod.player_title("http://host/a/13.m3u8?x=1",
                                               "青之芦苇"), "青之芦苇")

    def test_previous_title_not_reused(self):
        """上一部留下的旧 title 不能顶到新窗口上（真发 dc:title 的端会露馅）。"""
        self.r.set_media_title("上一部片名")
        self.r._title_ts -= 10          # 模拟几秒前另一部投屏留下的 title
        self.r.set_media_url("http://host/a/13.m3u8?sign=abc")
        st = self.wait_state("playing")
        self.assertEqual(st["title"], "")
        self.assertIn("/title=13.m3u8", self.sub.procs[0].args)

    def test_title_arriving_after_url_used(self):
        """DLNA 先 url 后 title：title 晚到几毫秒也要用上，不能退化成文件名。"""
        # 默认 0.25s 是产品行为；CI 上线程调度慢，这里放宽窗口，只验逻辑。
        self.mod.TITLE_WAIT_S = 1.0

        def starting():
            path = self.dir / "bili_state.json"
            return path.exists() and self.state().get("status") == "starting"

        # 不能用 sleep 赌先后：title 抢在 set_media_url 登记之前到达，会走
        # 「上一部旧标题」那条路。这里让 url 在后台线程里登记，主线程看到
        # starting（url 已写入、播放器未起）再补 title，只测「晚到」这一条。
        threading.Thread(target=self.r.set_media_url,
                         args=("http://host/a/video.mkv",), daemon=True).start()
        self.assertTrue(wait_for(starting), "url 登记后没进 starting")
        self.r.set_media_title("真标题")
        st = self.wait_state("playing")
        self.assertIn("/title=真标题", self.sub.procs[0].args)
        self.assertEqual(st["title_source"], "dlna")

    def test_start_time_parsed(self):
        self.r.set_media_url("http://x/v.mkv", "00:10:30")
        self.wait_state("playing")
        self.assertEqual(self.state()["start"], 630)

    def test_empty_ass_reset(self):
        (self.dir / "macast.ass").write_text("OLD", encoding="utf-8")
        self.r.set_media_url("http://x/v.mkv")
        self.wait_state("playing")
        text = (self.dir / "macast.ass").read_text(encoding="utf-8")
        self.assertNotIn("OLD", text)
        self.assertIn("[Script Info]", text)

    def test_helper_launched(self):
        helper = self.dir / "DanmuDock.exe"
        helper.write_bytes(b"")
        self.setting.store["DanmuDockHelperPath"] = str(helper)
        self.r.set_media_url("http://x/v.mkv")
        self.wait_state("playing")
        self.assertEqual(len(self.sub.calls), 2)
        helper_args = [c[0] for c in self.sub.calls if c[0][0] == str(helper)]
        self.assertEqual(len(helper_args), 1)
        self.assertIn("--state", helper_args[0])
        self.assertIn("bili_state.json", helper_args[0][2])

    # ---- 停止 / 边界 ----
    def test_switch_cast_tracks_new_player(self):
        """旧播放器线程晚退出时，不能清掉新播放器的 pid/proc。

        清掉的话下一次换集就杀不到旧窗口 —— 用户会看到多个 PotPlayer 窗口。
        """
        self.r.set_media_url("http://x/1.mkv")
        self.assertTrue(wait_for(lambda: self.r.pid is not None))
        first = self.sub.procs[0]
        self.r.set_media_url("http://x/2.mkv")     # stop 旧的 + 启动新的
        self.assertTrue(wait_for(lambda: len(self.sub.procs) >= 2))
        second = self.sub.procs[1]
        self.assertTrue(wait_for(
            lambda: self.state().get("status") == "playing"
            and self.state().get("pid") == second.pid))
        self.assertTrue(first.killed)
        first.finish()                              # 旧线程的 finally 现在才跑
        self.assertTrue(wait_for(lambda: self.r.proc is second))
        self.assertEqual(self.r.pid, second.pid)
        self.assertEqual(self.state()["status"], "playing")
        self.assertEqual(self.state()["pid"], second.pid)
        self.r.set_media_url("http://x/3.mkv")     # 再换一次：要杀得掉第二个
        self.assertTrue(wait_for(lambda: second.killed))

    def test_stop_kills_only_own_process(self):
        self.r.set_media_url("http://x/v.mkv")
        self.wait_state("playing")
        self.r.set_media_stop()
        self.assertTrue(self.sub.procs[0].killed)
        self.assertEqual(self.state()["status"], "stopped")
        self.assertIsNone(self.r.url)
        self.assertIn("STOPPED", self.r.transports)

    def test_none_url_skips(self):
        self.r.set_media_url(None)
        self.assertEqual(self.sub.calls, [])
        self.assertEqual(self.state()["status"], "stopped")

    def test_deeplink_skips(self):
        self.r.set_media_url("bilibili://video/123")
        self.assertEqual(self.sub.calls, [])
        self.assertEqual(self.state()["status"], "deeplink")

    def test_missing_potplayer(self):
        self.setting.store["PotPlayerPath"] = ""
        # 装了 PotPlayer 的机器上，注册表 / 默认路径会真的找到它，这条用例就会
        # 误判。把查找结果钉成 None：这里验的是「找不到时」的行为，不是本机装没装。
        self.mod.get_potplayer_path = lambda: None
        self.r.set_media_url("http://x/v.mkv")
        self.wait_state("error")
        self.assertEqual(self.sub.calls, [])
        self.assertTrue(wait_for(
            lambda: any(e[0] == "app_notify" for e in self.events)))

    def test_sub_file_updates_state(self):
        self.r.set_media_url("http://x/v.mkv")
        self.wait_state("playing")
        self.r.set_media_sub_file({"url": str(self.dir / "x.ass")})
        self.assertTrue(wait_for(lambda: self.state()["ass"].endswith("x.ass")))

    def test_parse_start(self):
        self.assertEqual(self.mod.parse_start("00:10:30"), 630)
        self.assertEqual(self.mod.parse_start("+56"), 56)
        self.assertEqual(self.mod.parse_start("30"), 30)
        self.assertEqual(self.mod.parse_start("1:02:03"), 3723)
        self.assertEqual(self.mod.parse_start(None), 0)
        self.assertEqual(self.mod.parse_start("bogus"), 0)

    def test_lifecycle_does_not_shadow_start(self):
        self.r.start()
        self.assertTrue(self.r.running)
        self.r.stop()
        self.assertFalse(self.r.running)

    def test_stop_before_player_spawn(self):
        self.r.set_media_url("http://x/v.mkv")
        self.r.set_media_stop()
        time.sleep(0.05)
        self.assertEqual(self.state()["status"], "stopped")


if __name__ == "__main__":
    unittest.main()
