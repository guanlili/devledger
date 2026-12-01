#!/usr/bin/env python3
"""按已有 issue URL 补齐 Project 字段，读回确认后关闭 issue。"""

import argparse
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation

from _common import (
    FIELD_END, FIELD_HOURS, FIELD_REQUESTER, FIELD_SOURCE, FIELD_START, FIELD_STATUS, FIELD_TYPE, norm, run,
)

FIELDS = {
    "kind": (FIELD_TYPE, "SingleSelect", "name"),
    "source": (FIELD_SOURCE, "SingleSelect", "name"),
    "requester": (FIELD_REQUESTER, "Text", "text"),
    "hours": (FIELD_HOURS, "Number", "number"),
    "start": (FIELD_START, "Date", "date"),
    "end": (FIELD_END, "Date", "date"),
    "status": (FIELD_STATUS, "SingleSelect", "name"),
}

FIELD_SELECTION = "\n".join(
    f'{key}: fieldValueByName(name: {json.dumps(name, ensure_ascii=False)}) '
    f'{{ ... on ProjectV2ItemField{kind}Value {{ {value} }} }}'
    for key, (name, kind, value) in FIELDS.items()
)

QUERY = """
query($project: Int!, $owner: String!, $repo: String!, $number: Int!, $cursor: String) {
  viewer { projectV2(number: $project) { id } }
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      state
      projectItems(first: 30, after: $cursor, includeArchived: true) {
        pageInfo { hasNextPage endCursor }
        nodes {
          project { id }
          isArchived
          FIELD_SELECTION
        }
      }
    }
  }
}
""".replace("FIELD_SELECTION", FIELD_SELECTION)


def gh(args, *, pace=0, retries=1):
    """写操作默认不重试，失败后读回再决定是否补写；只读查询传 retries>1 走限流退避。"""
    rc, out, err = run(["gh", *args], retries=retries, pace=pace)
    if rc:
        raise RuntimeError(err or out or f"gh 退出码 {rc}")
    return out


def read_state(project, issue):
    owner, repo, number = issue
    args = ["api", "graphql", "-f", f"query={QUERY}", "-F", f"project={project}",
            "-f", f"owner={owner}", "-f", f"repo={repo}", "-F", f"number={number}"]
    cursor_args = []
    while True:
        response = json.loads(gh(args + cursor_args, retries=5))
        if response.get("errors"):
            raise RuntimeError(str(response["errors"]))
        data = response["data"]
        board = data["viewer"]["projectV2"]
        record = (data.get("repository") or {}).get("issue")
        if not board or not record:
            raise RuntimeError("无法读取目标 Project 或 issue，请检查编号和权限")
        page = record["projectItems"]
        for item in page["nodes"]:
            if item["project"]["id"] != board["id"]:
                continue
            if item["isArchived"]:
                raise RuntimeError("目标 Project 中的条目已归档，请先恢复条目")
            values = {
                key: (item.get(key) or {}).get(value)
                for key, (_, _, value) in FIELDS.items()
            }
            return record["state"], values
        if not page["pageInfo"]["hasNextPage"]:
            return record["state"], None
        cursor_args = ["-f", f'cursor={page["pageInfo"]["endCursor"]}']


def pending_fields(current, expected):
    current = current or {}
    return {
        key: value for key, value in expected.items()
        if (norm(current.get(key)) != norm(value) if key == "hours" else current.get(key) != value)
    }


def resolve_hours(current, add_hours):
    """阶段性记账：目标工时 = 看板现有工时 + 本次新增。返回 (目标工时, 写入前的续跑提示)。"""
    booked = Decimal(str((current or {}).get("hours") or 0)).normalize()
    target = (booked + add_hours).normalize()
    return target, (f"当前 {format(booked, 'f')}h + 新增 {format(add_hours.normalize(), 'f')}h = "
                    f"目标 {format(target, 'f')}h；若中途中断续跑，请改用 `--hours {format(target, 'f')}` 避免重复累加")


def complete(project, issue, url, expected, *, add_hours=None, keep_open=False):
    board_args = [str(project), "--owner", "@me", "--url", url]
    state, current = read_state(project, issue)
    if add_hours is not None:
        # 累加不幂等：任何写入之前先给出目标工时，中断后可改用 --hours 续跑
        target, hint = resolve_hours(current, add_hours)
        print(hint, flush=True)
        expected["hours"] = format(target, "f")
    if current is None:
        gh(["project", "item-add", *board_args], pace=1)
        state, current = read_state(project, issue)
        if current is None:
            raise RuntimeError("暂未读到入板条目，请稍后续跑")
    if add_hours is not None and current.get("start"):
        # 跨会话复用同一 issue：开始日期取较早者
        expected["start"] = min(expected["start"], current["start"])

    changes = pending_fields(current, expected)
    for key, value in changes.items():
        name = FIELDS[key][0]
        gh(["project", "item-edit", *board_args, "--field", name, "--value", value], pace=1)

    if changes:
        state, current = read_state(project, issue)
        remaining = pending_fields(current, expected)
        if remaining:
            raise RuntimeError("读回仍有差异：" + "、".join(FIELDS[key][0] for key in remaining))

    if keep_open:
        return
    if state != "CLOSED":
        gh(["issue", "close", url])
        state, current = read_state(project, issue)
        if state != "CLOSED" or pending_fields(current, expected):
            raise RuntimeError("关闭后的读回结果尚未一致，请稍后续跑")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=int, required=True)
    parser.add_argument("--issue", required=True, help="已有 GitHub issue 的完整 URL")
    parser.add_argument("--type", dest="kind", required=True, choices=["需求", "缺陷", "优化", "交付线", "文档"])
    parser.add_argument("--source", required=True, choices=["甲方", "内部"])
    parser.add_argument("--requester", help="需求人，省略时保留现有值")
    hours = parser.add_mutually_exclusive_group(required=True)
    hours.add_argument("--hours", help="非负的人类等价工时，覆盖看板现有值")
    hours.add_argument("--add-hours", dest="add_hours", help="本次新增工时，累加到看板现有工时上（阶段性记账）")
    parser.add_argument("--start", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD")
    parser.add_argument("--keep-open", action="store_true", help="阶段性记账：Status 设为「开发中」且不关闭 issue")
    args = parser.parse_args()
    match = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+)/issues/([1-9]\d*)/?", args.issue)
    if not match or args.project < 1:
        parser.error("请提供有效的 GitHub issue URL 和正整数 Project 编号")
    try:
        hours = Decimal(args.hours) if args.hours is not None else None
        add_hours = Decimal(args.add_hours) if args.add_hours is not None else None
        if any(value is not None and (not value.is_finite() or value < 0) for value in (hours, add_hours)):
            raise ValueError
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
        if start.isoformat() != args.start or end.isoformat() != args.end or start > end:
            raise ValueError
    except (InvalidOperation, ValueError):
        parser.error("工时必须为非负有限数字，日期须为 YYYY-MM-DD，且开始不晚于结束")
    expected = {key: getattr(args, key) for key in FIELDS if key != "status" and getattr(args, key) is not None}
    expected["status"] = "开发中" if args.keep_open else "已完成"
    try:
        complete(args.project, match.groups(), args.issue.rstrip("/"), expected,
                 add_hours=add_hours, keep_open=args.keep_open)
    except (RuntimeError, ValueError) as exc:
        if add_hours is not None and expected.get("hours") is not None:
            # 目标工时已算出并在写入前打印（complete 把它写回 expected["hours"]）：
            # 其后任何失败都不能原样重跑，否则会重复累加；--hours <目标值> 是幂等的
            sys.exit(f"记账未确认完成：{exc}\n工时可能已累加，请改用 --hours {expected['hours']} 续跑（其余参数不变）：{args.issue}")
        sys.exit(f"记账未确认完成：{exc}\n请用同一 issue URL 和参数续跑：{args.issue}")
    print(("阶段性记账完成，issue 保持打开：" if args.keep_open else "记账完成，已读回确认：") + args.issue)


if __name__ == "__main__":
    main()
