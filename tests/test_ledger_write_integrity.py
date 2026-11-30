"""写入前的定位、分页和仓库文件并发保护。"""
import contextlib
import hashlib
import importlib.util
import io
import pathlib
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402
from _gh_fixtures import FakeContents, node, page  # noqa: E402

RECONCILE = runpy.run_path(str(SCRIPTS / "reconcile.py"))
FILL = runpy.run_path(str(SCRIPTS / "fill-field.py"))
_spec = importlib.util.spec_from_file_location("onboarding", SCRIPTS / "_onboarding.py")
onboarding = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(onboarding)

PROJECT = dict(repo="a/r", num="13", url="https://github.com/users/a/projects/13", title="repo-name", pmdir=str(ROOT))


class TestReconcileTargets(unittest.TestCase):
    def test_explicit_number_disambiguates_titles(self):
        resolve = RECONCILE["resolve_targets"]
        issues = [{"title": "同名", "number": 1}, {"title": "同名", "number": 2}]
        entry = {"title": "同名", "fields": {"工时(h)": 0}}
        with self.assertRaisesRegex(SystemExit, "标题匹配到 2 条"):
            resolve([entry], "a/r", issues)
        self.assertEqual(list(resolve([dict(entry, number=2)], "a/r", issues)),
                         ["https://github.com/a/r/issues/2"])


class TestReconcileReadProject(unittest.TestCase):
    def test_returns_fields_by_url_across_pages(self):
        read = RECONCILE["read_project"]
        later = node(101, **{"工时(h)": {"number": 2}})
        reply = Mock(side_effect=[(0, page(True, "next", []), ""), (0, page(False, None, [later]), "")])
        with patch.object(_common, "run", reply):
            self.assertEqual(read(1), {"https://github.com/a/r/issues/101": {"工时(h)": 2}})
        self.assertEqual(reply.call_args_list[1].args[0][-1], "cursor=next")

    def test_missing_project_returns_none_with_hint(self):
        """projectV2 为 null（编号错误或无权限）时返回 None 并提示，而非 TypeError"""
        read = RECONCILE["read_project"]
        out = io.StringIO()
        with patch.object(_common, "run", Mock(return_value=(0, page(False, None, [], title=None), ""))), \
             contextlib.redirect_stdout(out):
            self.assertIsNone(read(99))
        self.assertIn("检查项目编号和访问权限", out.getvalue())


class TestFillPagination(unittest.TestCase):
    def test_reads_later_page_and_preserves_zero(self):
        read = FILL["read_items"]
        later = node(101, **{"工时(h)": {"number": 0}})
        reply = Mock(side_effect=[(0, page(True, "next", []), ""), (0, page(False, None, [later]), "")])
        with patch.object(_common, "run", reply):
            rows = read(1)
        self.assertEqual(rows, [{"title": "issue 101", "url": "https://github.com/a/r/issues/101", "vals": {"工时(h)": 0}}])
        self.assertEqual(reply.call_args_list[1].args[0][-1], "cursor=next")


class TestOnboardingWrites(unittest.TestCase):
    def test_failed_read_does_not_become_creation(self):
        api = Mock(return_value=(1, "", "HTTP 503"))
        with patch.object(onboarding, "gh_api", api):
            with self.assertRaisesRegex(SystemExit, "读取失败"):
                onboarding.read_file("a/r", "AGENTS.md")
        api.assert_called_once()

    def test_conflict_uses_original_sha_and_fails(self):
        api = Mock(return_value=(1, "", "HTTP 409"))
        with patch.object(onboarding, "gh_api", api):
            with self.assertRaisesRegex(SystemExit, "写入失败"):
                onboarding.put_file("a/r", "AGENTS.md", "new", "message", "old", "original-sha")
        api.assert_called_once()
        self.assertEqual(api.call_args.args[2]["sha"], "original-sha")


class TestMergeSection(unittest.TestCase):
    SECTION = "## 项目管理（devledger）\nGitHub Project `#13`\n"
    MARKER = "## 项目管理（devledger"

    def test_identical_section_with_trailing_content_is_skipped(self):
        """小节后还有其他 ## 章节且小节内容未变时返回 None，不产生多余写入"""
        old = "# 说明\n\n" + self.SECTION + "\n## 其他\n保留我\n"
        self.assertIsNone(onboarding.merge_section(old, self.SECTION, self.MARKER))

    def test_changed_section_keeps_trailing_content_and_becomes_stable(self):
        """重跑按小节标题定位并替换（正文不含 URL），不得追加第二份小节，也不吃掉其后内容"""
        old = "# 说明\n\n## 项目管理（devledger）\nGitHub Project `#12`\n\n## 其他\n保留我\n"
        merged = onboarding.merge_section(old, self.SECTION, self.MARKER)
        self.assertEqual(merged.count(self.MARKER), 1)
        self.assertIn("`#13`", merged)
        self.assertTrue(merged.endswith("## 其他\n保留我\n"))
        self.assertIsNone(onboarding.merge_section(merged, self.SECTION, self.MARKER))


class TestInject(unittest.TestCase):
    OLD_CLAUDE = "# 项目\n\n## 项目管理（devledger）\nGitHub Project `#12`\n\n## 其他规范\n保留我\n"

    def setUp(self):
        self.api = FakeContents({"CLAUDE.md": self.OLD_CLAUDE})
        mocks = patch.object(onboarding, "gh_api", self.api)
        mocks.start()
        self.addCleanup(mocks.stop)

    def writes_to(self, name):
        return [fields for path, fields in self.api.puts if path == name]

    def test_replaces_stale_section_and_keeps_trailing_content(self):
        onboarding.inject(**PROJECT)
        doc = self.api.files["CLAUDE.md"]
        self.assertNotIn("`#12`", doc)
        self.assertIn("`#13`", doc)
        self.assertTrue(doc.endswith("## 其他规范\n保留我\n"))
        (fields,) = self.writes_to("CLAUDE.md")
        # 用同一次读取的内容和 SHA 合并，避免覆盖并发编辑
        self.assertEqual(fields["sha"], hashlib.sha1(self.OLD_CLAUDE.encode()).hexdigest())
        self.assertIn("Project #13", fields["message"])

    def test_creates_agents_md_with_base_heading(self):
        onboarding.inject(**PROJECT)
        doc = self.api.files["AGENTS.md"]
        self.assertTrue(doc.startswith("# AGENTS.md\n"))
        self.assertIn("## 项目管理记账（devledger", doc)
        self.assertIn("#13", doc)
        (fields,) = self.writes_to("AGENTS.md")
        self.assertNotIn("sha", fields)

    def test_writes_issue_template_with_project_number(self):
        onboarding.inject(**PROJECT)
        expected = (ROOT / "assets" / "issue-template.md").read_text(encoding="utf-8").replace("__PM_PROJECT__", "13")
        self.assertEqual(self.api.files[".github/ISSUE_TEMPLATE/需求.md"], expected)
        (fields,) = self.writes_to(".github/ISSUE_TEMPLATE/需求.md")
        self.assertIn("Project #13", fields["message"])

    def test_second_run_writes_nothing(self):
        onboarding.inject(**PROJECT)
        self.api.puts.clear()
        onboarding.inject(**PROJECT)
        self.assertEqual(self.api.puts, [])

    def test_dedup_write_when_new_content_is_prefix_of_old(self):
        """一致性判断必须整串相等：子串包含会把「去重后的新内容恰好是旧文件前缀」误判为已存在"""
        content = "# 项目\n\n## 项目管理（devledger）\n正文\n"
        old = content + "\n## 项目管理（devledger）\n正文（重复小节）\n"
        onboarding.put_file("a/r", "CLAUDE.md", content, "m", old, "sha-1")
        self.assertEqual([path for path, _ in self.api.puts], ["CLAUDE.md"])
        onboarding.put_file("a/r", "CLAUDE.md", content.strip() + "\n\n", "m", content, "sha-2")
        self.assertEqual(len(self.api.puts), 1)


if __name__ == "__main__":
    unittest.main()
