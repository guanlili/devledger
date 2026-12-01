"""实际执行 install.sh 的权限自检：gh / git 用替身，HOME 指向临时目录。

install.sh 会对已安装的 skill 克隆执行 git pull，找不到克隆时还会 git clone——测试绝不能碰真实环境。
因此 PATH 前置替身 gh / git，HOME 指向临时目录，并预先放一个空的 .git 目录让脚本认为「已就位」。
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install.sh"

# 替身 gh：auth status 把 scopes 行打到 stderr（与真 gh 一致）；auth refresh 只记一笔
FAKE_GH = r"""#!/bin/bash
case "$*" in
  'auth status') printf '%b' "${TEST_GH_SCOPES}" >&2; exit 0 ;;
  'auth refresh '*) echo "auth-refresh $*" >> "${TEST_LOG}"; exit 0 ;;
  *) exit 0 ;;
esac
"""
# 替身 git：脚本只会执行 pull，返回失败让脚本按「离线或本地有改动」跳过更新
FAKE_GIT = "#!/bin/sh\nexit 1\n"


def run_install(scopes):
    """返回 (CompletedProcess, 是否触发过 gh auth refresh)。"""
    with tempfile.TemporaryDirectory() as path:
        base = pathlib.Path(path)
        home = base / "home"
        (home / ".agents" / "skills" / "devledger" / ".git").mkdir(parents=True)
        bin_dir = base / "bin"
        bin_dir.mkdir()
        for name, body in (("gh", FAKE_GH), ("git", FAKE_GIT)):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        log = base / "log"
        result = subprocess.run(
            ["bash", str(SCRIPT)], capture_output=True, text=True,
            env={**os.environ, "HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}",
                 "TEST_GH_SCOPES": scopes, "TEST_LOG": str(log)},
        )
        return result, log.exists()


class TestInstallScopeCheck(unittest.TestCase):
    def assert_decision(self, scopes, ready):
        result, refreshed = run_install(scopes)
        self.assertEqual(result.returncode, 0, result.stderr)
        if ready:
            self.assertIn("gh 权限就绪", result.stderr)
        else:
            self.assertIn("补 project 权限", result.stderr)
        self.assertEqual(refreshed, not ready, result.stderr)

    def test_read_only_project_scope_is_not_enough(self):
        """只有 read:project 时 *project* 通配会误判成就绪；必须按完整 scope 名精确匹配"""
        self.assert_decision("  - Token scopes: 'gist', 'read:project', 'repo'\n", ready=False)

    def test_read_project_alone_is_not_enough(self):
        self.assert_decision("  - Token scopes: 'read:project'\n", ready=False)

    def test_full_project_scope_is_ready(self):
        self.assert_decision("  - Token scopes: 'gist', 'project', 'read:org', 'repo', 'workflow'\n", ready=True)

    def test_project_first_in_the_list_is_ready(self):
        """project 排在第一个时，token 带着 `scopes:` 前缀，也要能认出来"""
        self.assert_decision("  - Token scopes: 'project', 'repo'\n", ready=True)

    def test_missing_scopes_line_is_not_ready(self):
        self.assert_decision("", ready=False)

    def test_scopes_on_a_later_account_line_are_seen(self):
        self.assert_decision("  - Token scopes: 'read:project'\n  - Token scopes: 'repo', 'project'\n", ready=True)


if __name__ == "__main__":
    unittest.main()
