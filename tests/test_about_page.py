"""关于页并入设置的静态校验。

tkinter 在 CI/无显示环境里不可用，这里只解析 AST，不导入 ui。
"""

import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "helper", "ui.py")


def load_tree():
    with open(UI, encoding="utf-8") as f:
        return ast.parse(f.read())


def find_func(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


class AboutPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = load_tree()
        cls.source = open(UI, encoding="utf-8").read()

    def test_settings_accepts_initial_tab(self):
        func = find_func(self.tree, "open_settings")
        self.assertIsNotNone(func, "找不到 open_settings")
        args = [a.arg for a in func.args.args]
        self.assertIn("initial", args, "open_settings 需要收 initial 参数")

    def test_settings_has_about_category(self):
        func = find_func(self.tree, "open_settings")
        tuples = [n for n in ast.walk(func)
                  if isinstance(n, ast.Tuple) and len(n.elts) == 8
                  and all(isinstance(e, ast.Constant) for e in n.elts)
                  and "关于" in [e.value for e in n.elts]]
        self.assertTrue(tuples, "设置页导航里要有「关于」这第 8 类")

    def test_open_about_delegates_to_settings(self):
        func = find_func(self.tree, "open_about")
        self.assertIsNotNone(func, "找不到 open_about")
        calls = [n for n in ast.walk(func)
                 if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "open_settings"]
        self.assertEqual(len(calls), 1, "open_about 应直接把设置切到「关于」")
        kwargs = {k.arg: k.value for k in calls[0].keywords}
        self.assertIn("initial", kwargs)
        self.assertEqual(getattr(kwargs["initial"], "value", None), "关于")

    def test_open_about_no_longer_builds_window(self):
        func = find_func(self.tree, "open_about")
        names = [n.id for n in ast.walk(func) if isinstance(n, ast.Name)]
        self.assertNotIn("Toplevel", names, "关于页不该再开独立窗口")

    def test_about_page_builder_returns_handles(self):
        func = find_func(self.tree, "_build_about_page")
        self.assertIsNotNone(func, "找不到 _build_about_page")
        returns = [n for n in func.body if isinstance(n, ast.Return)]
        self.assertTrue(returns)
        node = returns[-1].value
        self.assertIsInstance(node, ast.Dict, "关于页应返回更新卡片句柄")
        keys = [getattr(k, "value", None) for k in node.keys]
        for key in ("apply_info", "apply_snapshot"):
            self.assertIn(key, keys)


if __name__ == "__main__":
    unittest.main()
