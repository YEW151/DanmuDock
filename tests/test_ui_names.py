"""静态检查 helper/ui.py 里引用的模块级名字是否都存在。

WSL 没有 tkinter，UI 模块无法在 Linux 侧 import；改名/漏 import 造成的
NameError 只能等真机点开才暴露（2026-11-29 就漏了一次 ``stream_key``）。
这里用 symtable 做纯静态检查：函数里引用、但既不是局部也不是模块级
（导入/赋值）也不是内建的全局名，视为错误。
"""

import builtins
import symtable
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "helper" / "ui.py"


def module_names(table) -> set:
    return {s.get_name() for s in table.get_symbols()}


def unresolved(source: str) -> list:
    top = symtable.symtable(source, "ui.py", "exec")
    defined = module_names(top) | set(dir(builtins))
    out = []

    def walk(table, path: str) -> None:
        for child in table.get_children():
            child_path = "%s%s" % (path, child.get_name())
            if child.get_type() == "function":
                for sym in child.get_symbols():
                    name = sym.get_name()
                    if sym.is_global() and sym.is_referenced() \
                            and name not in defined:
                        out.append("%s: %s" % (child_path, name))
            walk(child, child_path + ".")

    walk(top, "")
    return out


class UiNamesTest(unittest.TestCase):
    def test_no_unresolved_globals(self):
        missing = unresolved(TARGET.read_text(encoding="utf-8"))
        self.assertEqual(missing, [], "helper/ui.py 引用了未定义的名字：%s" % missing)


if __name__ == "__main__":
    unittest.main()
