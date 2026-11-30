"""统一的 Project 读取：分页、类型化字段提取、判空、字段名常量，以及三个脚本不再各自维护查询。"""
import ast
import importlib.util
import pathlib
import re
import runpy
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import _common  # noqa: E402
from _gh_fixtures import node, page  # noqa: E402

READERS = ("export-timesheet.py", "reconcile.py", "fill-field.py")


class TestReadProject(unittest.TestCase):
    @patch.object(_common.subprocess, "run")
    def test_reads_all_pages_and_extracts_typed_values(self, invoke):
        invoke.side_effect = [
            subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n" + page(
                True, "c1", [node(1, Status={"name": "已完成"}, **{"工时(h)": {"number": 0}})]), ""),
            subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n" + page(
                False, "c2", [node(2, 需求人={"text": "张三"}, 开始={"date": "2026-11-30"},
                                    来源={"name": "内部"}, **{"交付轮次": {"name": "R1"}})]), ""),
        ]
        project = _common.read_project(7)
        self.assertEqual(project["title"], "看板")
        self.assertEqual([item["fields"] for item in project["items"]],
                         [{"Status": "已完成", "工时(h)": 0},
                          {"需求人": "张三", "开始": "2026-11-30", "来源": "内部", "交付轮次": "R1"}])
        self.assertEqual(invoke.call_args_list[1].args[0][-1], "cursor=c1")

    @patch.object(_common.subprocess, "run")
    def test_skips_items_without_url(self, invoke):
        nodes = [{"content": None, "fieldValues": {"nodes": []}}, {"content": {"title": "草稿"}, "fieldValues": {"nodes": []}},
                 node(3)]
        invoke.return_value = subprocess.CompletedProcess(
            [], 0, "HTTP/2.0 200 OK\n\n" + page(False, None, nodes), "")
        project = _common.read_project(7)
        self.assertEqual([item["number"] for item in project["items"]], [3])
        self.assertEqual(project["items"][0]["state"], "OPEN")

    @patch.object(_common.subprocess, "run")
    def test_missing_project_raises_with_hint(self, invoke):
        invoke.return_value = subprocess.CompletedProcess(
            [], 0, "HTTP/2.0 200 OK\n\n" + page(False, None, [], title=None), "")
        with self.assertRaisesRegex(RuntimeError, "检查项目编号和访问权限"):
            _common.read_project(99)

    @patch.object(_common.subprocess, "run")
    def test_gh_failure_raises_with_real_error(self, invoke):
        invoke.return_value = subprocess.CompletedProcess([], 1, "", "gh: HTTP 502: Bad Gateway")
        with self.assertRaisesRegex(RuntimeError, "HTTP 502"):
            _common.read_project(7)

    def test_reads_use_rate_limit_backoff(self):
        run = Mock(return_value=(0, page(False, None, []), ""))
        with patch.dict(_common.read_project.__globals__, {"run": run}):
            _common.read_project(7)
        self.assertEqual(run.call_args.kwargs["retries"], 5)


class TestReadersShareTheQuery(unittest.TestCase):
    def test_scripts_do_not_define_their_own_project_query(self):
        """export / reconcile / fill-field 复用 _common.read_project，不再各自维护分页查询"""
        for name in READERS:
            source = (SCRIPTS / name).read_text(encoding="utf-8")
            self.assertNotIn("fieldValues(first:", source, name)
            self.assertNotIn("projectV2(number:", source, name)
            self.assertIn("_common.read_project", source, name)

    def test_shared_query_reads_thirty_field_values(self):
        """一个条目带 6 个自定义字段加系统字段；first: 20 会静默截断，统一取 30"""
        self.assertIn("fieldValues(first: 30)", _common.PROJECT_ITEMS_QUERY)
        self.assertIn("... on Issue { number title url state }", _common.PROJECT_ITEMS_QUERY)


CUSTOM_FIELDS = ("FIELD_TYPE", "FIELD_HOURS", "FIELD_START", "FIELD_END", "FIELD_SOURCE", "FIELD_REQUESTER")


class TestFieldNames(unittest.TestCase):
    def test_constants_match_the_fields_onboarding_creates(self):
        """字段名单点维护：new-project.sh 建的 6 个自定义字段与 _common 常量一字不差"""
        script = (SCRIPTS / "new-project.sh").read_text(encoding="utf-8")
        created = re.findall(r'^FID_\w+=\$\(mkfield\s+"([^"]+)"', script, re.M)
        self.assertEqual(sorted(created), sorted(getattr(_common, name) for name in CUSTOM_FIELDS))
        self.assertEqual(_common.FIELD_STATUS, "Status")

    def test_scripts_do_not_hardcode_field_names(self):
        """字段名只来自 _common 常量：代码里的字符串字面量不得再出现看板字段名（模块文档字符串除外）"""
        names = {getattr(_common, name) for name in (*CUSTOM_FIELDS, "FIELD_STATUS", "FIELD_ROUND")}
        for name in ("bookkeep.py", "export-timesheet.py", "reconcile.py", "fill-field.py"):
            tree = ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))
            body = tree.body[1:] if isinstance(tree.body[0], ast.Expr) else tree.body
            literals = {node.value for statement in body for node in ast.walk(statement)
                        if isinstance(node, ast.Constant) and isinstance(node.value, str)}
            self.assertFalse(literals & names, f"{name} 仍手写字段名：{sorted(literals & names)}")

    def test_bookkeep_and_export_use_the_shared_names(self):
        bookkeep = runpy.run_path(str(SCRIPTS / "bookkeep.py"))
        self.assertEqual(sorted(spec[0] for spec in bookkeep["FIELDS"].values()),
                         sorted([getattr(_common, name) for name in CUSTOM_FIELDS] + [_common.FIELD_STATUS]))
        spec = importlib.util.spec_from_file_location("et_fields", SCRIPTS / "export-timesheet.py")
        export = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(export)
        for name in (*CUSTOM_FIELDS, "FIELD_ROUND"):
            self.assertIn(getattr(_common, name), export.COLUMNS)


if __name__ == "__main__":
    unittest.main()
