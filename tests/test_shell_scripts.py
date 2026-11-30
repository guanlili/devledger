"""Shell 脚本结构锁定：here-document 必须有结束标记。

未闭合的 here-document 会被 ShellCheck 判为 error（SC1044/SC1072），而 bash 3.2 的 -n 不报，
语法门因此一直是绿的。CI 的 ShellCheck 只在 Ubuntu 上运行，这里用不依赖 ShellCheck 的方式锁定。
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = sorted((ROOT / "scripts").glob("*.sh"))
HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")


class TestHeredocs(unittest.TestCase):
    def test_shell_scripts_are_present(self):
        self.assertTrue(SCRIPTS)

    def test_every_heredoc_is_terminated(self):
        for script in SCRIPTS:
            lines = script.read_text(encoding="utf-8").split("\n")
            for number, line in enumerate(lines, 1):
                for match in HEREDOC.finditer(line):
                    token = match.group(2)
                    self.assertTrue(any(later.strip() == token for later in lines[number:]),
                                    f"{script.name}:{number} 的 here-document 缺少结束标记 {token}")


if __name__ == "__main__":
    unittest.main()
