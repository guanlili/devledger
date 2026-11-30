"""实际执行本地接入，GitHub 请求使用可审查的替身。"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "new-project.sh"

HEALTHY_CASES = """  *'projectV2(number: 13) { id url }'*) echo '{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}' ;;
  *'fields(first: 50)'*) echo PVT_field ;;
  *'field(name: "Status")'*) echo true ;;
  'label create '*) ;;
  *) exit 1 ;;"""


def run_onboarding(base, repo, cases, resume=""):
    """用替身 gh 跑本地接入，返回 CompletedProcess；调用记录在 base/calls。"""
    fake = base / "gh"
    fake.write_text("#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$TEST_GH_LOG\"\ncase \"$*\" in\n"
                    + cases + "\nesac\n")
    fake.chmod(0o755)
    sleep = base / "sleep"
    sleep.write_text("#!/bin/sh\nexit 0\n")
    sleep.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), "a/r", "--local", str(repo)], capture_output=True, text=True,
        env={**os.environ, "PATH": f"{base}:{os.environ['PATH']}", "TEST_GH_LOG": str(base / "calls"),
             "PM_RESUME": resume},
    )


@unittest.skipUnless(shutil.which("jq"), "需要接入依赖 jq")
class TestOnboarding(unittest.TestCase):
    def test_resume_preserves_board_and_commits_only_changed_template(self):
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            repo = base / "repo"
            repo.mkdir()
            git = ["git", "-C", str(repo)]
            subprocess.run([*git, "init", "-q"], check=True)
            subprocess.run([*git, "config", "user.name", "Test"], check=True)
            subprocess.run([*git, "config", "user.email", "test@example.test"], check=True)
            (repo / "CLAUDE.md").write_text("## 项目管理（devledger）\nGitHub Project `#13`\n")
            (repo / "AGENTS.md").write_text("Project #__PM_PROJECT__\n")
            (repo / "staged.txt").write_text("unrelated\n")
            subprocess.run([*git, "add", "staged.txt"], check=True)
            result = run_onboarding(base, repo, HEALTHY_CASES)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((repo / "AGENTS.md").read_text(), "Project #13\n")
            calls = (base / "calls").read_text()
            self.assertNotIn("updateProjectV2", calls)
            self.assertNotIn("project create", calls)
            self.assertNotIn("projectsV2(first", calls)
            self.assertEqual(subprocess.check_output([*git, "diff", "--cached", "--name-only"], text=True), "staged.txt\n")

    def test_field_create_failure_reports_real_stderr_and_retries(self):
        """field-create 失败不得被 2>/dev/null 吞掉真实 stderr：每次失败带出原因，耗尽后非零退出"""
        cases = """  *'projectV2(number: 13) { id url }'*) echo '{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}' ;;
  *'fields(first: 50)'*) ;;
  'project field-create '*) echo 'create field (REST): HTTP 403: Resource not accessible by integration' >&2; exit 1 ;;
  *) exit 1 ;;"""
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            result = run_onboarding(base, base / "repo", cases, resume="13")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stderr.count("HTTP 403: Resource not accessible by integration"), 3)
            self.assertIn("字段「类型」", result.stderr)
            self.assertEqual((base / "calls").read_text().count("project field-create"), 3)

    def test_label_create_failure_warns_with_real_stderr(self):
        """label create 失败打印带真实 stderr 的 WARN，但不中断接入"""
        cases = """  *'projectV2(number: 13) { id url }'*) echo '{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}' ;;
  *'fields(first: 50)'*) echo PVT_field ;;
  *'field(name: "Status")'*) echo true ;;
  'label create '*) echo 'HTTP 403: Resource not accessible by integration (https://api.github.com/)' >&2; exit 1 ;;
  *) exit 1 ;;"""
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            result = run_onboarding(base, base / "repo", cases, resume="13")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr.count("WARN label「"), 5)
            self.assertIn("HTTP 403: Resource not accessible by integration", result.stderr)


if __name__ == "__main__":
    unittest.main()
