"""托盘菜单 spec 单测：层级、勾选态、分隔符位置、配置刷新。

WSL 没有 tkinter，helper/ui.py 不能 import；这里直接测 win_tray 的纯逻辑
（``tray_menu_spec`` / ``compile_menu``），再用 AST 检查 ui.py 的接线：
设置页保存后确实调了 ``_refresh_tray_menu``。
"""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from helper.win_tray import (MF_CHECKED, MF_POPUP, MF_SEPARATOR,  # noqa: E402
                             TPM_RETURNCMD, TPM_RIGHTBUTTON, TrayIcon,
                             compile_menu, menu_check, menu_item,
                             menu_separator, menu_submenu, tray_menu_spec)

ACTION_KEYS = (
    "open_panel", "settings", "toggle_cast_autostart", "toggle_cast_popup",
    "log_viewer", "open_log", "open_dir", "clean_cache", "reset_fab",
    "about", "restart", "uninstall", "quit",
)


class FakeConfig:
    def __init__(self, cast_autostart=False, cast_popup=False):
        self.cast_autostart = cast_autostart
        self.cast_popup = cast_popup


def fake_actions():
    calls = []

    def make(name):
        def callback():
            calls.append(name)
        return callback

    return {name: make(name) for name in ACTION_KEYS}, calls


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node.children)


def top_labels(nodes):
    return [node.label if node.kind != "separator" else "-" for node in nodes]


class HierarchyTest(unittest.TestCase):
    def test_top_level_structure(self):
        actions, _ = fake_actions()
        nodes = compile_menu(tray_menu_spec(FakeConfig(), actions))
        self.assertEqual(top_labels(nodes), [
            "打开面板", "设置…", "投屏行为", "工具", "关于", "重启",
            "-", "卸载 DanmuDock…", "退出",
        ])
        self.assertEqual([n.kind for n in nodes], [
            "item", "item", "submenu", "submenu", "item", "item",
            "separator", "item", "item",
        ])

    def test_submenu_children(self):
        actions, _ = fake_actions()
        nodes = compile_menu(tray_menu_spec(FakeConfig(), actions))
        behavior, tools = nodes[2], nodes[3]
        self.assertEqual([c.label for c in behavior.children],
                         ["投屏时自动启动", "投屏时弹出面板"])
        self.assertEqual([c.label for c in tools.children],
                         ["查看日志…", "打开日志文件", "打开数据目录",
                          "清理缓存…", "重置标签位置"])
        self.assertTrue(all(c.kind == "item" for c in behavior.children))
        self.assertTrue(all(c.kind == "item" for c in tools.children))

    def test_all_existing_actions_kept(self):
        actions, _ = fake_actions()
        nodes = compile_menu(tray_menu_spec(FakeConfig(), actions))
        item_callbacks = {n.callback for n in walk(nodes) if n.kind == "item"}
        self.assertEqual(item_callbacks, set(actions.values()))
        # 每个可点项都映射到唯一命令 ID，且 ID 从 1 连续
        ids = [n.command_id for n in walk(nodes)]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))


class CheckedStateTest(unittest.TestCase):
    def test_checkbox_mapping(self):
        actions, _ = fake_actions()
        nodes = compile_menu(tray_menu_spec(
            FakeConfig(cast_autostart=True, cast_popup=False), actions))
        switches = nodes[2].children
        self.assertEqual([n.checked for n in switches], [True, False])
        self.assertEqual([n.kind for n in switches], ["item", "item"])

        # 普通项不是复选项
        self.assertIsNone(nodes[0].checked)
        self.assertIsNone(nodes[4].checked)
        for node in walk(nodes[3].children):
            self.assertIsNone(node.checked)

    def test_checkbox_flips_with_config(self):
        actions, _ = fake_actions()
        flipped = compile_menu(tray_menu_spec(
            FakeConfig(cast_autostart=False, cast_popup=True), actions))
        self.assertEqual([n.checked for n in flipped[2].children], [False, True])


class SeparatorTest(unittest.TestCase):
    def test_separator_only_before_uninstall(self):
        actions, _ = fake_actions()
        nodes = compile_menu(tray_menu_spec(FakeConfig(), actions))
        separators = [(i, n) for i, n in enumerate(nodes)
                      if n.kind == "separator"]
        self.assertEqual(len(separators), 1)
        index, node = separators[0]
        self.assertEqual(index, 6)
        self.assertEqual(node.command_id, 14)     # 分隔符也占位，ID 规则不变
        self.assertEqual(nodes[5].label, "重启")
        self.assertEqual(nodes[7].label, "卸载 DanmuDock…")

    def test_no_separator_inside_submenus(self):
        actions, _ = fake_actions()
        nodes = compile_menu(tray_menu_spec(FakeConfig(), actions))
        for submenu in (nodes[2], nodes[3]):
            self.assertFalse(any(c.kind == "separator"
                                 for c in submenu.children))


class RefreshTest(unittest.TestCase):
    """模拟 UI：设置页保存后整体替换 tray.menu。"""

    def test_reassign_updates_checked_state(self):
        cfg = FakeConfig(cast_autostart=False, cast_popup=False)
        actions, _ = fake_actions()
        tray = TrayIcon("tip", tray_menu_spec(cfg, actions))
        self.assertEqual([n.checked for n in compile_menu(tray.menu)[2].children],
                         [False, False])

        cfg.cast_autostart = True
        cfg.cast_popup = True
        tray.menu = tray_menu_spec(cfg, actions)     # _refresh_tray_menu 做的事

        refreshed = compile_menu(tray.menu)
        self.assertEqual([n.checked for n in refreshed[2].children],
                         [True, True])
        # 刷新只翻勾选，文案/层级/ID 保持不变
        self.assertEqual([n.label for n in refreshed[2].children],
                         ["投屏时自动启动", "投屏时弹出面板"])
        self.assertEqual([n.command_id for n in refreshed[2].children], [4, 5])

    def test_menu_is_snapshot_until_reassigned(self):
        cfg = FakeConfig(cast_autostart=False, cast_popup=False)
        actions, _ = fake_actions()
        tray = TrayIcon("tip", tray_menu_spec(cfg, actions))
        cfg.cast_autostart = True
        # 没刷新时仍是旧状态（这就是旧 bug 的形态）
        self.assertFalse(compile_menu(tray.menu)[2].children[0].checked)


class SpecFormTest(unittest.TestCase):
    def test_legacy_flat_ids_unchanged(self):
        nodes = compile_menu([("打开面板", 1), ("-", None), ("关于", 2)])
        self.assertEqual([(n.kind, n.command_id) for n in nodes],
                         [("item", 1), ("separator", 2), ("item", 3)])

    def test_helper_and_dict_forms(self):
        nodes = compile_menu([
            menu_item("a", 1),
            menu_separator(),
            menu_submenu("s", [menu_check("c", 2, True)]),
            {"label": "d", "callback": 3, "checked": False},
        ])
        self.assertEqual([n.kind for n in nodes],
                         ["item", "separator", "submenu", "item"])
        self.assertTrue(nodes[2].children[0].checked)
        self.assertIs(nodes[3].checked, False)

    def test_bad_spec_rejected(self):
        with self.assertRaises(ValueError):
            compile_menu("not-a-menu")
        with self.assertRaises(ValueError):
            compile_menu([("缺少回调的字符串",)])


class FakeUser32:
    """记录 Win32 菜单调用，用来在 Linux 上验证 AppendMenuW 的参数。"""

    def __init__(self):
        self._next = 100
        self.menus = {}          # handle -> [(flags, item, label), ...]
        self.calls = []          # ("append"/"remove"/"destroy", ...)
        self.command_to_return = 0
        self.track_calls = []

    def CreatePopupMenu(self):
        handle = self._next
        self._next += 1
        self.menus[handle] = []
        return handle

    def AppendMenuW(self, menu, flags, item, label):
        self.calls.append(("append", menu, flags, item, label))
        self.menus[menu].append((flags, item, label))
        return True

    def RemoveMenu(self, menu, position, flags):
        self.calls.append(("remove", menu, position, flags))
        del self.menus[menu][position]
        return True

    def DestroyMenu(self, menu):
        self.calls.append(("destroy", menu))
        self.menus.pop(menu, None)
        return True

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = 12, 34
        return True

    def SetForegroundWindow(self, hwnd):
        return True

    def PostMessageW(self, hwnd, msg, wparam, lparam):
        return True

    def TrackPopupMenu(self, menu, flags, x, y, reserved, hwnd, rect):
        self.track_calls.append((menu, flags, x, y))
        return self.command_to_return


class Win32GlueTest(unittest.TestCase):
    """验证 _build_nodes 生成 MF_POPUP/MF_CHECKED，并正确回收菜单句柄。"""

    def _tray_and_nodes(self, **cfg_kwargs):
        actions, calls = fake_actions()
        spec = tray_menu_spec(FakeConfig(**cfg_kwargs), actions)
        return TrayIcon("tip", spec), compile_menu(spec), calls

    def test_submenu_and_checked_flags(self):
        tray, nodes, _calls = self._tray_and_nodes(cast_autostart=True,
                                                   cast_popup=False)
        u32 = FakeUser32()
        root = u32.CreatePopupMenu()
        subs, callbacks = [], {}
        tray._build_nodes(u32, root, nodes, subs, callbacks)

        self.assertEqual([s[1] for s in subs], [2, 3])   # 子菜单在顶层的位置
        appended = u32.menus[root]
        # 打开面板/设置/投屏行为/工具/关于/重启/分隔符/卸载/退出 = 9 项
        self.assertEqual(len(appended), 9)
        self.assertEqual(appended[6][0] & MF_SEPARATOR, MF_SEPARATOR)
        submenu_entries = [e for e in appended if e[0] & MF_POPUP]
        self.assertEqual([e[2] for e in submenu_entries], ["投屏行为", "工具"])

        switch_flags = {}
        for menu, entries in u32.menus.items():
            for flags, _item, label in entries:
                switch_flags[label] = flags
        self.assertTrue(switch_flags["投屏时自动启动"] & MF_CHECKED)
        self.assertFalse(switch_flags["投屏时弹出面板"] & MF_CHECKED)

        # ID → 回调映射覆盖所有可点项；子菜单/分隔符不映射命令
        action_ids = {n.command_id for n in walk(nodes) if n.kind == "item"}
        self.assertEqual(set(callbacks), action_ids)

        tray._destroy_menu_tree(u32, root, subs)
        self.assertEqual(u32.menus, {})                  # 根菜单和子菜单都销毁了
        destroy_order = [c[1] for c in u32.calls if c[0] == "destroy"]
        self.assertEqual(destroy_order[-1], root)        # 子菜单先于根菜单

    def test_popup_dispatch_and_cleanup(self):
        tray, nodes, calls = self._tray_and_nodes()
        target = next(n for n in walk(nodes) if n.label == "重置标签位置")
        u32 = FakeUser32()
        u32.command_to_return = target.command_id
        tray._u32 = u32
        tray._popup(0)

        _menu, flags, x, y = u32.track_calls[0]
        self.assertEqual(flags, TPM_RETURNCMD | TPM_RIGHTBUTTON)
        self.assertEqual((x, y), (12, 34))
        self.assertEqual(calls, ["reset_fab"])           # 回调被派发且只派发一次
        self.assertEqual(u32.menus, {})                  # 菜单已全部销毁


class UISettingsWiringTest(unittest.TestCase):
    """无 tkinter 的静态接线检查：保存设置后必须刷新托盘。"""

    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(
            (ROOT / "helper" / "ui.py").read_text(encoding="utf-8"))

    @staticmethod
    def _funcs(tree, name):
        return [node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == name]

    @staticmethod
    def _called(fn, name):
        """按函数名收集调用（兼容 ``obj.name(...)`` 和裸名 ``name(...)``）。"""
        hits = []
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == name:
                hits.append(node)
            elif isinstance(func, ast.Name) and func.id == name:
                hits.append(node)
        return hits

    def test_settings_save_refreshes_tray(self):
        saves = [fn for fn in self._funcs(self.tree, "save")
                 if self._called(fn, "update_settings")]
        self.assertEqual(len(saves), 1)
        save = saves[0]
        update = self._called(save, "update_settings")[0]
        refresh = self._called(save, "_refresh_tray_menu")
        self.assertEqual(len(refresh), 1)
        self.assertGreater(refresh[0].lineno, update.lineno)

    def test_entries_pass_all_action_keys(self):
        entries = [fn for fn in self._funcs(self.tree, "_tray_menu_entries")
                   if self._called(fn, "tray_menu_spec")]
        self.assertEqual(len(entries), 1)
        strings = {node.value for node in ast.walk(entries[0])
                   if isinstance(node, ast.Constant)
                   and isinstance(node.value, str)}
        self.assertTrue(set(ACTION_KEYS) <= strings)


if __name__ == "__main__":
    unittest.main()
