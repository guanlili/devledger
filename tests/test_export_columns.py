"""导出动态列行为锁定：轮次全空自动省列、合计行落位工时列。"""
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("et", ROOT / "scripts" / "export-timesheet.py")
et = importlib.util.module_from_spec(spec)
spec.loader.exec_module(et)
ORIGINAL_COLUMNS = list(et.COLUMNS)
sys.path.insert(0, str(ROOT / "scripts"))
import _common  # noqa: E402
from _gh_fixtures import node, page  # noqa: E402


_HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


def make_row(**kw):
    base = {c: "" for c in ORIGINAL_COLUMNS}
    base.update(kw)
    return base


@unittest.skipUnless(_HAS_OPENPYXL, "openpyxl not installed")
class TestDynamicColumns(unittest.TestCase):
    def test_rounds_dropped_when_all_empty(self):
        wb = et.build_sheet([make_row(需求名称="a", **{"工时(h)": 4})], "T", "s")
        headers = [c.value for c in wb["验收汇总"][5]]
        self.assertNotIn("交付轮次", headers)
        self.assertEqual(headers[0], "需求名称")

    def test_rounds_kept_when_present(self):
        wb = et.build_sheet([make_row(需求名称="a", **{"工时(h)": 4, "交付轮次": "R1"})], "T", "s")
        headers = [c.value for c in wb["验收汇总"][5]]
        self.assertIn("交付轮次", headers)

    def test_total_row_at_hours_column(self):
        rows = [make_row(需求名称="a", **{"工时(h)": 4}), make_row(需求名称="b", **{"工时(h)": 6})]
        wb = et.build_sheet(rows, "T", "s")
        ws = wb["验收汇总"]
        last = [c.value for c in ws[ws.max_row]]
        hours_idx = [c.value for c in ws[5]].index("工时(h)")
        self.assertEqual(last[0], "合计")
        self.assertEqual(last[hours_idx], 10)


@unittest.skipUnless(_HAS_OPENPYXL, "openpyxl not installed")
class TestExportValidation(unittest.TestCase):
    def test_blank_hours_are_reported_and_zero_is_valid(self):
        rows = [make_row(需求名称="空工时"), make_row(需求名称="零工时", **{"工时(h)": 0})]
        wb = et.build_sheet(rows, "T", "s")
        self.assertEqual(wb["缺失工时"]["A2"].value, "空工时")
        self.assertEqual(wb["缺失工时"].max_row, 2)
        ws = wb["验收汇总"]
        self.assertEqual(ws.cell(row=ws.max_row, column=1).value, "已填工时合计")

    def test_formula_like_text_stays_text(self):
        wb = et.build_sheet([make_row(需求名称="=1+1", 类型="=2+2")], "=3+3", "")
        self.assertEqual(wb["验收汇总"]["A6"].data_type, "s")
        self.assertEqual(wb["验收汇总"]["A6"].value, "=1+1")
        self.assertEqual(wb["验收汇总"]["A1"].data_type, "s")
        self.assertEqual(wb["工时概览"]["B2"].data_type, "s")


class TestExportRobustness(unittest.TestCase):
    def test_missing_project_exits_with_hint(self):
        """projectV2 为 null（编号错误或无权限）时给出明确提示，而非 TypeError"""
        reply = Mock(return_value=(0, page(False, None, [], title=None), ""))
        with patch.object(_common, "run", reply):
            with self.assertRaisesRegex(SystemExit, "检查项目编号和访问权限"):
                et.fetch_items(99)

    def test_rows_come_from_shared_project_read(self):
        """条目行由 _common.read_project 的类型化字段拼出；Status 取看板值，无 URL 的条目跳过"""
        item = node(7, Status={"name": "开发中"}, 类型={"name": "需求"},
                    **{"工时(h)": {"number": 2.5}, "开始": {"date": "2026-11-30"}})
        draft = {"content": None, "fieldValues": {"nodes": []}}
        reply = Mock(return_value=(0, page(False, None, [item, draft]), ""))
        with patch.object(_common, "run", reply):
            title, rows = et.fetch_items(13)
        self.assertEqual(title, "看板")
        self.assertEqual(len(rows), 1)
        self.assertEqual([rows[0][c] for c in ("需求名称", "状态", "类型", "工时(h)", "开始")],
                         ["issue 7", "开发中", "需求", 2.5, "2026-11-30"])
        self.assertEqual(reply.call_args.kwargs["retries"], 5)

    @unittest.skipUnless(_HAS_OPENPYXL, "openpyxl not installed")
    def test_output_parent_directory_is_created(self):
        """-o 指向不存在的父目录时自动创建并成功导出"""
        with tempfile.TemporaryDirectory() as path:
            target = pathlib.Path(path) / "新建" / "目录" / "out.xlsx"
            fetch = Mock(return_value=("T", [make_row(需求名称="a", **{"工时(h)": 4})]))
            with patch.dict(et.main.__globals__, {"fetch_items": fetch}), \
                 patch.object(sys, "argv", ["export-timesheet.py", "--project", "1", "-o", str(target)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                et.main()
            self.assertTrue(target.is_file())

    @unittest.skipUnless(_HAS_OPENPYXL, "openpyxl not installed")
    def test_build_sheet_does_not_reorder_caller_rows(self):
        """表内按开始日期排序，但不得原地改动调用方传入的列表"""
        rows = [make_row(需求名称="b", 开始="2026-11-02", **{"工时(h)": 4}),
                make_row(需求名称="a", 开始="2026-11-01", **{"工时(h)": 6})]
        ws = et.build_sheet(rows, "T", "s")["验收汇总"]
        self.assertEqual([r["需求名称"] for r in rows], ["b", "a"])
        self.assertEqual([ws.cell(row=r, column=1).value for r in (6, 7)], ["a", "b"])


class TestTextExports(unittest.TestCase):
    def test_csv_export_drops_empty_round_and_preserves_caller_order(self):
        rows = [make_row(需求名称="b", 开始="2026-11-02", **{"工时(h)": 4}),
                make_row(需求名称="a", 开始="2026-11-01", **{"工时(h)": 6})]
        out = et.build_csv(rows)
        lines = out.strip().splitlines()
        self.assertNotIn("交付轮次", lines[0])
        self.assertTrue(lines[1].startswith("a,"))
        self.assertEqual([r["需求名称"] for r in rows], ["b", "a"])

    def test_markdown_export_renders_table_and_escapes_pipes(self):
        rows = [make_row(需求名称="a | b", **{"工时(h)": 3}), make_row(需求名称="缺失")]
        out = et.build_markdown(rows, "看板", "来源：全部")
        self.assertIn("# 看板", out)
        self.assertIn("a \\| b", out)
        self.assertIn("**已填工时合计**：3h（共 2 条，缺失工时 1 条）", out)

    def test_cli_csv_and_md_stdout_without_openpyxl(self):
        fetch = Mock(return_value=("看板", [make_row(需求名称="a", **{"工时(h)": 4})]))
        with tempfile.TemporaryDirectory() as path:
            csv_path = pathlib.Path(path) / "sub" / "out.csv"
            with patch.dict(et.main.__globals__, {"fetch_items": fetch}), \
                 patch.object(sys, "argv", ["export-timesheet.py", "--project", "1", "--format", "csv", "-o", str(csv_path)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                et.main()
            self.assertTrue(csv_path.is_file())
            self.assertIn("需求名称", csv_path.read_text(encoding="utf-8"))
        buf = io.StringIO()
        with patch.dict(et.main.__globals__, {"fetch_items": fetch}), \
             patch.object(sys, "argv", ["export-timesheet.py", "--project", "1", "--format", "md", "-o", "-"]), \
             contextlib.redirect_stdout(buf):
            et.main()
        self.assertIn("| 需求名称 |", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
