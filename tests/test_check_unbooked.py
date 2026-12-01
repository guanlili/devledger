"""check-unbooked：在临时 Git 仓库里验证范围选择、merge 忽略、退出码与只读性。"""
import ast
import contextlib
import io
import os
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


def parse_error(*argv):
    """只走参数解析：返回 argparse 的退出码与报错文本。"""
    err = io.StringIO()
    with patch.object(sys, "argv", ["check-unbooked.py", *argv]), contextlib.redirect_stderr(err):
        try:
            NS["main"]()
        except SystemExit as stop:
            return stop.code, err.getvalue()
    return 0, err.getvalue()


class Repo:
    """临时 Git 仓库；commits 记录 (短哈希, 标题)。"""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = self.dir.name
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.test")
        self.commits = []

    def git(self, *args, check=True, date=None):
        env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None
        return subprocess.run(["git", "-C", self.path, *args], capture_output=True, text=True, check=check, env=env)

    def commit(self, subject, date=None):
        (pathlib.Path(self.path) / "f.txt").write_text(subject + "\n")
        self.git("add", "f.txt")
        self.git("commit", "-q", "-m", subject, date=date)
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

    def test_since_limits_by_commit_time(self):
        """--since 只看该时间之后的提交（按提交时间过滤），之前的未关联提交不翻旧账"""
        self.repo.commit("fix: old commit without reference", date="2020-01-01T00:00:00")
        self.repo.commit("feat: recent (#4)", date="2024-01-01T00:00:00")
        code, out = self.check("--since", "2021-01-01", "--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("已检查 1 个提交", out)
        self.assertIn("自 2021-01-01 以来", out)
        code, out = self.check("--since", "2019-01-01", "--strict")
        self.assertEqual(code, 1)
        self.assertIn("old commit without reference", out)

    def test_since_accepts_relative_expressions(self):
        self.repo.commit("feat: recent (#2)")
        code, out = self.check("--since", "2 days ago", "--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("已检查 1 个提交", out)

    def test_since_without_matching_commits_is_not_an_error(self):
        self.repo.commit("feat: a (#1)", date="2020-01-01T00:00:00")
        code, out = self.check("--since", "tomorrow", "--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("范围内没有可检查的提交", out)

    def test_since_and_base_are_mutually_exclusive(self):
        code, err = parse_error("--repo-dir", self.repo.path, "--base", "HEAD", "--since", "2021-01-01")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", err)

    def test_unrecognised_since_expression_is_treated_as_now_by_git(self):
        """git 的日期解析很宽容：无法识别的词被忽略，等价于「此刻」——范围里没有提交，退出码 0，不崩溃"""
        self.repo.commit("feat: a (#1)", date="2020-01-01T00:00:00")
        code, out = self.check("--since", "not a date", "--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("范围内没有可检查的提交（自 not a date 以来）", out)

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
            for extra in (["--since", "2001-01-01"], ["--base", "HEAD~1"], ["--repo-dir", repo.path]):
                run("--repo-dir", repo.path, *extra)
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
        self.assertIn("--since", doc, "范围说明应列出 --since")
        self.assertIn("--since", SCRIPT.read_text(encoding="utf-8"), "用法说明应列出 --since")

    def test_readmes_list_the_script_and_the_hook_guide(self):
        """中英文 README 都要能让用户发现这个脚本和可选的 Hook 接法"""
        for name in ("README.md", "README.zh-CN.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("scripts/check-unbooked.py", text, name)
            self.assertIn("references/hooks.md", text, name)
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
