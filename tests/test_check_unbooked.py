"""check-unbooked：在临时 Git 仓库里验证范围选择、merge 忽略、退出码与只读性。"""
import ast
import contextlib
import io
import pathlib
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-unbooked.py"
NS = runpy.run_path(str(SCRIPT))


def run(*argv):
    out = io.StringIO()
    with patch.object(sys, "argv", ["check-unbooked.py", *argv]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = NS["main"]()
    return code, out.getvalue()


class Repo:
    """临时 Git 仓库；commits 记录 (短哈希, 标题)。"""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = self.dir.name
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.test")
        self.commits = []

    def git(self, *args, check=True):
        return subprocess.run(["git", "-C", self.path, *args], capture_output=True, text=True, check=check)

    def commit(self, subject):
        (pathlib.Path(self.path) / "f.txt").write_text(subject + "\n")
        self.git("add", "f.txt")
        self.git("commit", "-q", "-m", subject)
        sha = self.git("rev-parse", "--short", "HEAD").stdout.strip()
        self.commits.append((sha, subject))
        return sha

    def merge(self, subject="Merge branch 'topic' into main"):
        self.git("checkout", "-q", "-b", "topic")
        self.commit("topic work (#77)")
        self.git("checkout", "-q", "-")
        self.git("merge", "--no-ff", "-q", "-m", subject, "topic")

    def pushed_up_to(self, sha):
        """把 origin/<分支> 指到给定提交并设为上游，模拟「已推送到此处」。"""
        self.git("remote", "add", "origin", self.path)
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        self.git("update-ref", f"refs/remotes/origin/{branch}", sha)
        self.git("branch", "--set-upstream-to", f"origin/{branch}")


class TestCheckUnbooked(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.dir.cleanup)
        self.check = lambda *more: run("--repo-dir", self.repo.path, *more)

    def test_without_upstream_only_the_last_commit_is_checked(self):
        """没有 @{u} 时优雅降级：不翻整条历史，只看最近一次提交"""
        self.repo.commit("feat: older commit without reference")
        self.repo.commit("feat: newest (#2)")
        code, out = self.check("--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("已检查 1 个提交，均已关联 issue", out)
        self.assertIn("当前分支没有上游", out)

    def test_unpushed_commits_are_checked_against_upstream(self):
        self.repo.commit("feat: pushed long ago without reference")
        self.repo.pushed_up_to("HEAD")
        self.repo.commit("feat: unpushed (#9)")
        self.repo.commit("fix: another unpushed (#10)")
        code, out = self.check("--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("已检查 2 个提交", out)
        self.assertIn("尚未推送（origin/main..HEAD）", out)
        self.assertNotIn("pushed long ago", out)

    def test_unlinked_commit_is_listed(self):
        self.repo.commit("feat: a (#1)")
        sha = self.repo.commit("fix: forgot the issue")
        code, out = self.check()
        self.assertEqual(code, 0, "默认只提醒，不阻断")
        self.assertIn(f"{sha}  fix: forgot the issue", out)
        self.assertIn("按 SKILL.md 场景 B 补记账", out)
        self.assertNotIn("feat: a", out)

    def test_strict_returns_non_zero_only_when_unlinked(self):
        self.repo.commit("feat: a (#1)")
        self.assertEqual(self.check("--strict")[0], 0)
        self.repo.commit("fix: forgot the issue")
        self.assertEqual(self.check("--strict")[0], 1)

    def test_merge_commits_are_ignored(self):
        self.repo.commit("feat: base (#1)")
        self.repo.merge()
        code, out = self.check("--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("均已关联", out)

    def test_base_limits_the_range(self):
        self.repo.commit("docs: old commit without reference")
        base = self.repo.git("rev-parse", "HEAD").stdout.strip()
        self.repo.commit("feat: new (#5)")
        code, out = self.check("--base", base, "--strict")
        self.assertEqual(code, 0, out)
        self.assertIn(f"{base}..HEAD", out)
        self.assertNotIn("old commit", out)

    def upstream_label(self):
        return f"尚未推送（origin/{self.repo.git('rev-parse', '--abbrev-ref', 'HEAD').stdout.strip()}..HEAD）"

    def test_unpushed_commits_are_checked_against_upstream(self):
        self.repo.commit("feat: pushed long ago without reference")
        self.repo.pushed_up_to("HEAD")
        self.repo.commit("feat: unpushed (#9)")
        self.repo.commit("fix: another unpushed (#10)")
        code, out = self.check("--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("已检查 2 个提交", out)
        self.assertIn(self.upstream_label(), out)
        self.assertNotIn("pushed long ago", out)

    def test_unpushed_without_reference_is_reported_with_upstream_label(self):
        self.repo.commit("feat: pushed (#1)")
        self.repo.pushed_up_to("HEAD")
        sha = self.repo.commit("fix: unpushed and unlinked")
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn(f"{sha}  fix: unpushed and unlinked", out)
        self.assertIn(self.upstream_label(), out)

    def test_everything_pushed_falls_back_to_last_commit(self):
        """刚提交并推送、会话就结束时，未推送范围为空：改看最近一次提交"""
        self.repo.commit("feat: linked (#3)")
        self.repo.commit("fix: pushed but forgot the issue")
        self.repo.pushed_up_to("HEAD")
        code, out = self.check("--strict")
        self.assertEqual(code, 1)
        self.assertIn("最近一次提交（没有尚未推送的提交）", out)
        self.assertIn("pushed but forgot", out)

    def test_only_issue_style_references_count(self):
        """关联必须形如「(#编号)」：裸 #12、(#0)、带空格的 ( #3 ) 都不算"""
        for subject in ("fix: mention #12 without parentheses", "feat: (#0) zero is not an issue", "chore: ( #3 ) spaced"):
            with self.subTest(subject=subject):
                self.repo.commit(subject)
                self.assertIn(subject, self.check()[1])
        self.repo.commit("feat: linked (#12)")
        self.assertIn("均已关联", self.check()[1])

    def test_repository_without_commits_is_not_an_error(self):
        code, out = self.check("--strict")
        self.assertEqual(code, 0)
        self.assertIn("还没有提交", out)

    def test_directory_outside_a_repository_reports_clearly(self):
        with tempfile.TemporaryDirectory() as empty:
            code, out = run("--repo-dir", empty)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")

    def test_invalid_base_reports_clearly(self):
        self.repo.commit("feat: a (#1)")
        self.assertEqual(self.check("--base", "no-such-ref")[0], 2)


class TestReadOnly(unittest.TestCase):
    def test_only_git_log_and_rev_parse_are_invoked(self):
        repo = Repo()
        self.addCleanup(repo.dir.cleanup)
        repo.commit("fix: unpushed without reference")
        before = repo.git("status", "--porcelain=v1").stdout + repo.git("rev-parse", "HEAD").stdout
        real = subprocess.run
        invoked = []

        def spy(command, *args, **kwargs):
            if command[:1] == ["git"]:
                invoked.append(command[3])
            return real(command, *args, **kwargs)

        with patch.object(NS["subprocess"], "run", spy):
            code, _ = run("--repo-dir", repo.path, "--strict")
        self.assertEqual(code, 1)
        self.assertEqual(set(invoked), {"log", "rev-parse"})
        after = repo.git("status", "--porcelain=v1").stdout + repo.git("rev-parse", "HEAD").stdout
        self.assertEqual(before, after)

    def test_write_subcommands_are_refused(self):
        with self.assertRaisesRegex(NS["GitError"], "只做只读检查"):
            NS["git"](".", "push")

    def test_uses_standard_library_only(self):
        imported = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
        self.assertEqual(imported, {"argparse", "re", "subprocess", "sys"})


class TestHookDocs(unittest.TestCase):
    def test_doc_offers_both_hooks(self):
        doc = (ROOT / "references" / "hooks.md").read_text(encoding="utf-8")
        self.assertIn('"Stop"', doc)
        self.assertIn("--strict", doc)
        self.assertIn(".git/hooks/pre-push", doc)
        self.assertIn("check-unbooked.py", doc)
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("](references/hooks.md)", skill)

    def test_hooks_stay_out_of_delivery_repos(self):
        """红线 1：工具不进交付仓库。接入是用户侧的可选配置，默认注入行为不变。"""
        onboarding = (ROOT / "scripts" / "new-project.sh").read_text(encoding="utf-8")
        templates = [path.read_text(encoding="utf-8") for path in sorted((ROOT / "assets").glob("*.md"))]
        for text in [onboarding, *templates]:
            self.assertNotIn("check-unbooked", text)
            self.assertNotIn("hooks", text)


if __name__ == "__main__":
    unittest.main()
