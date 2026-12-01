"""用模拟 Project 验证中断续跑、关闭顺序和重复执行。"""
import contextlib
import io
import json
import pathlib
import runpy
import sys
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
NS = runpy.run_path(str(ROOT / "scripts" / "bookkeep.py"))
complete, read_state, gh = NS["complete"], NS["read_state"], NS["gh"]
ISSUE = ("a", "r", "1")
URL = "https://github.com/a/r/issues/1"
EXPECTED = {"hours": "0", "status": "已完成"}
ARGS = ["--project", "13", "--issue", URL, "--type", "需求", "--source", "内部",
        "--start", "2026-11-30", "--end", "2026-11-30"]


class TestComplete(unittest.TestCase):
    def setUp(self):
        self.write = Mock()
        self.read = Mock()
        mocks = patch.dict(complete.__globals__, {"gh": self.write, "read_state": self.read})
        mocks.start()
        self.addCleanup(mocks.stop)

    def test_resume_writes_only_missing_field_then_closes(self):
        fields = {"hours": 0.0, "status": "已完成"}
        self.read.side_effect = [
            ("OPEN", {"hours": 0.0}),
            ("OPEN", fields),
            ("CLOSED", fields),
        ]
        complete(13, ISSUE, URL, EXPECTED)
        commands = [call.args[0] for call in self.write.call_args_list]
        self.assertEqual(commands[0][-4:], ["--field", "Status", "--value", "已完成"])
        self.assertEqual(commands[1], ["issue", "close", URL])

    def test_missing_item_is_added_and_read_before_writing(self):
        self.read.side_effect = [("OPEN", None), ("OPEN", None)]
        with self.assertRaisesRegex(RuntimeError, "暂未读到"):
            complete(13, ISSUE, URL, EXPECTED)
        self.write.assert_called_once()
        self.assertEqual(self.write.call_args.args[0][:2], ["project", "item-add"])

    def test_unconfirmed_field_leaves_issue_open(self):
        self.read.side_effect = [("OPEN", {"status": "已完成"}), ("OPEN", {"status": "已完成"})]
        with self.assertRaisesRegex(RuntimeError, "工时"):
            complete(13, ISSUE, URL, EXPECTED)
        self.write.assert_called_once()
        self.assertEqual(self.write.call_args.args[0][:2], ["project", "item-edit"])

    def test_completed_issue_has_no_writes(self):
        self.read.return_value = ("CLOSED", {"hours": 0, "status": "已完成"})
        complete(13, ISSUE, URL, EXPECTED)
        self.write.assert_not_called()


class TestRetryPolicy(unittest.TestCase):
    """只读查询走限流退避重试；写操作保持单次，失败后读回再决定是否补写。"""

    OPEN_ISSUE = json.dumps({"data": {
        "viewer": {"projectV2": {"id": "PVT_board"}},
        "repository": {"issue": {"state": "OPEN", "projectItems": {
            "pageInfo": {"hasNextPage": False}, "nodes": []}}},
    }})

    def test_reads_retry_on_rate_limit_and_writes_do_not(self):
        run = Mock(return_value=(0, self.OPEN_ISSUE, ""))
        with patch.dict(read_state.__globals__, {"run": run}):
            self.assertEqual(read_state(13, ISSUE), ("OPEN", None))
            self.assertEqual(run.call_args.kwargs["retries"], 5)
            run.reset_mock()
            gh(["project", "item-edit", "13", "--owner", "@me", "--url", URL,
                "--field", "Status", "--value", "已完成"], pace=1)
            self.assertEqual(run.call_args.kwargs["retries"], 1)
            run.reset_mock()
            gh(["issue", "close", URL])
            self.assertEqual(run.call_args.kwargs["retries"], 1)


def written(mock):
    return [call.args[0] for call in mock.call_args_list]


class TestStagedBookkeeping(unittest.TestCase):
    """阶段性记账：--add-hours 累加工时，--keep-open 保持 issue 打开。"""
    SESSION = {"hours": None, "start": "2026-12-02", "end": "2026-12-02", "status": "已完成"}

    def setUp(self):
        self.write = Mock()
        self.read = Mock()
        mocks = patch.dict(complete.__globals__, {"gh": self.write, "read_state": self.read})
        mocks.start()
        self.addCleanup(mocks.stop)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def test_add_hours_accumulates_and_prints_target_before_any_write(self):
        self.read.side_effect = [("OPEN", {"hours": 4.0, "start": "2026-11-30"}),
                                 ("OPEN", {"hours": 7.5, "start": "2026-11-30", "end": "2026-12-02", "status": "开发中"})]
        self.write.side_effect = lambda *a, **k: self.assertIn("当前 4h + 新增 3.5h = 目标 7.5h", self.out.getvalue())
        complete(13, ISSUE, URL, dict(self.SESSION, status="开发中"), add_hours=Decimal("3.5"), keep_open=True)
        commands = written(self.write)
        # 开始日期取较早者：看板已是 11-30，只补差异，故不写开始；读回校验通过即证明期望值为 11-30
        self.assertEqual([c[-2:] for c in commands],
                         [["--value", "7.5"], ["--value", "2026-12-02"], ["--value", "开发中"]])
        self.assertNotIn("close", [c[1] for c in commands])
        self.assertIn("`--hours 7.5`", self.out.getvalue())

    def test_add_hours_treats_missing_hours_as_zero(self):
        """尚未入板的 issue：按 0 起算，提示在任何写入（含入板）之前打印"""
        booked = {"hours": 2, "start": "2026-12-02", "end": "2026-12-02", "status": "已完成"}
        self.read.side_effect = [("OPEN", None), ("OPEN", {}), ("OPEN", booked), ("CLOSED", booked)]
        self.write.side_effect = lambda *a, **k: self.assertIn("当前 0h + 新增 2h = 目标 2h", self.out.getvalue())
        complete(13, ISSUE, URL, dict(self.SESSION), add_hours=Decimal("2"))
        self.assertEqual(written(self.write)[0][:2], ["project", "item-add"])

    def test_add_hours_keeps_earlier_start_of_this_session(self):
        """看板上的开始日期晚于本次 --start 时，以较早的本次日期为准"""
        self.read.side_effect = [("OPEN", {"hours": 1, "start": "2026-12-05"}), ("OPEN", {})]
        with self.assertRaisesRegex(RuntimeError, "读回仍有差异"):
            complete(13, ISSUE, URL, dict(self.SESSION), add_hours=Decimal("1"))
        self.assertEqual(written(self.write)[1][-2:], ["--value", "2026-12-02"])

    def test_keep_open_sets_in_progress_and_never_closes(self):
        self.read.side_effect = [("OPEN", {"hours": 0}), ("OPEN", {"hours": 0, "status": "开发中"})]
        complete(13, ISSUE, URL, {"hours": "0", "status": "开发中"}, keep_open=True)
        self.assertEqual(written(self.write), [["project", "item-edit", "13", "--owner", "@me", "--url", URL,
                                                "--field", "Status", "--value", "开发中"]])

    def test_keep_open_still_verifies_fields_by_reading_back(self):
        self.read.side_effect = [("OPEN", {}), ("OPEN", {})]
        with self.assertRaisesRegex(RuntimeError, "读回仍有差异"):
            complete(13, ISSUE, URL, {"hours": "0", "status": "开发中"}, keep_open=True)
        self.assertNotIn("close", [c[1] for c in written(self.write)])


class TestResolveHours(unittest.TestCase):
    def test_none_integer_and_decimal(self):
        resolve = NS["resolve_hours"]
        for current, add, target in ((None, "3", "3"), (4, "3", "7"), (4.5, "3.5", "8"), ("2.5", "2.5", "5"), (0, "0", "0")):
            with self.subTest(current=current, add=add):
                value, hint = resolve({"hours": current}, Decimal(add))
                self.assertEqual(format(value, "f"), target)
                self.assertIn(f"`--hours {target}`", hint)


class TestArguments(unittest.TestCase):
    def run_main(self, *extra):
        # run_path 返回的是全局命名空间的副本，必须 patch main 真正使用的 __globals__
        done = Mock()
        err = io.StringIO()
        with patch.dict(NS["main"].__globals__, {"complete": done}), \
             patch.object(sys, "argv", ["bookkeep.py", *ARGS, *extra]), contextlib.redirect_stderr(err):
            code = 0
            try:
                NS["main"]()
            except SystemExit as stop:
                code = stop.code
        return done, code, err.getvalue()

    def test_hours_and_add_hours_are_mutually_exclusive(self):
        _, code, err = self.run_main("--hours", "1", "--add-hours", "1")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", err)

    def test_one_of_hours_or_add_hours_is_required(self):
        _, code, err = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("--add-hours is required", err)

    def test_add_hours_must_be_non_negative_finite(self):
        for bad in ("-1", "abc", "NaN", "Infinity"):
            with self.subTest(bad=bad):
                _, code, err = self.run_main("--add-hours", bad)
                self.assertEqual(code, 2)
                self.assertIn("工时必须为非负有限数字", err)

    def test_keep_open_marks_in_progress_and_passes_flag(self):
        done, code, _ = self.run_main("--hours", "3", "--keep-open")
        self.assertEqual(code, 0)
        self.assertEqual(done.call_args.kwargs, {"add_hours": None, "keep_open": True})
        self.assertEqual(done.call_args.args[3]["status"], "开发中")

    def test_add_hours_closes_unless_keep_open(self):
        done, code, _ = self.run_main("--add-hours", "2.5")
        self.assertEqual(code, 0)
        self.assertEqual(done.call_args.kwargs, {"add_hours": Decimal("2.5"), "keep_open": False})
        self.assertEqual(done.call_args.args[3]["status"], "已完成")

    def test_plain_hours_behaviour_is_unchanged(self):
        done, code, _ = self.run_main("--hours", "8")
        self.assertEqual(code, 0)
        self.assertEqual(done.call_args.kwargs, {"add_hours": None, "keep_open": False})
        self.assertEqual(done.call_args.args[3]["status"], "已完成")
        self.assertEqual(done.call_args.args[3]["hours"], "8")


class TestFailureGuidance(unittest.TestCase):
    """写入中途失败时的续跑提示：目标工时一旦算出，就不能再让人原样重跑（会重复累加）。"""

    def run_failing(self, *extra, read, write):
        with patch.dict(NS["main"].__globals__, {"read_state": read, "gh": write}), \
             patch.object(sys, "argv", ["bookkeep.py", *ARGS, *extra]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as stop:
                NS["main"]()
        return str(stop.exception.code)

    def test_add_hours_failure_after_the_hint_names_the_target_hours(self):
        read = Mock(side_effect=[("OPEN", {"hours": 4})])
        write = Mock(side_effect=RuntimeError("gh 退出码 1"))
        message = self.run_failing("--add-hours", "2", read=read, write=write)
        self.assertIn("--hours 6", message)
        self.assertIn("工时可能已累加", message)
        self.assertNotIn("请用同一 issue URL 和参数续跑", message)

    def test_add_hours_failure_before_the_hint_allows_identical_rerun(self):
        """还没读回看板就失败：什么都没写，原参数重跑是安全的"""
        read = Mock(side_effect=RuntimeError("gh 退出码 1"))
        write = Mock()
        message = self.run_failing("--add-hours", "2", read=read, write=write)
        self.assertIn("请用同一 issue URL 和参数续跑", message)
        self.assertNotIn("--hours", message)
        write.assert_not_called()

    def test_plain_hours_failure_keeps_identical_rerun(self):
        read = Mock(side_effect=[("OPEN", {"hours": 4})])
        write = Mock(side_effect=RuntimeError("gh 退出码 1"))
        message = self.run_failing("--hours", "9", read=read, write=write)
        self.assertIn("请用同一 issue URL 和参数续跑", message)
        self.assertNotIn("工时可能已累加", message)


if __name__ == "__main__":
    unittest.main()
