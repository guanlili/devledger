#!/usr/bin/env python3
"""验收汇总导出：从 GitHub Project 拉取条目生成交付级 xlsx（通用，任意项目）。

用法：
  python3 ~/.agents/skills/devledger/scripts/export-timesheet.py                                # 全部条目（--project 必填）
  python3 ~/.agents/skills/devledger/scripts/export-timesheet.py --round <轮次名>     # 按交付轮次
  python3 ~/.agents/skills/devledger/scripts/export-timesheet.py --customer                     # 只导「来源=甲方」
  python3 ~/.agents/skills/devledger/scripts/export-timesheet.py -o 交付/验收汇总.xlsx

说明：数据经 gh api graphql 直查 ProjectV2（gh project item-list 会损坏
中文自定义字段名的编码，勿用）。依赖：gh 已登录、系统 python3 + openpyxl。
"""
import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

QUERY = """
query($cursor: String) {
  viewer {
    projectV2(number: %d) {
      title
      items(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          content {
            ... on Issue { number title url state }
          }
          fieldValues(first: 30) {
            nodes {
              ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldDateValue { date field { ... on ProjectV2FieldCommon { name } } }
              ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2FieldCommon { name } } }
            }
          }
        }
      }
    }
  }
}
""" 

COLUMNS = ["需求名称", "类型", "来源", "需求人", "状态", "工时(h)", "开始", "结束", "交付轮次", "链接"]


import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from _common import run  # noqa: E402

def gh_graphql(query, cursor=None, retries=3):
    """GraphQL 分页读 Project（限流退避见 _common）。"""
    q = query.strip()
    if cursor:
        # cursor 经 -f 传参
        rc, out, err = run(["gh", "api", "graphql", "-f", "query=" + q, "-f", f"cursor={cursor}"], retries=retries)
    else:
        rc, out, err = run(["gh", "api", "graphql", "-f", "query=" + q], retries=retries)
    if rc != 0:
        sys.exit(f"gh api graphql 失败：{err[:200]}")
    project = json.loads(out)["data"]["viewer"]["projectV2"]
    if not project:
        sys.exit("读取 Project 失败，请检查项目编号和访问权限")
    return project


def fetch_items(project_number):
    items, cursor = [], None
    while True:
        project = gh_graphql(QUERY % project_number, cursor)
        page = project["items"]
        for node in page["nodes"]:
            content = node.get("content") or {}
            if not content.get("url"):
                continue
            row = {name: "" for name in COLUMNS}
            row["需求名称"] = content.get("title", "")
            row["链接"] = content.get("url", "")
            row["状态"] = "已完成" if content.get("state") == "CLOSED" else "进行中"
            for value in (node.get("fieldValues") or {}).get("nodes", []):
                field = (value.get("field") or {}).get("name")
                if field == "Status":
                    row["状态"] = value.get("name", row["状态"])
                elif field in row:
                    row[field] = value.get("number", value.get("date", value.get("name", value.get("text", ""))))
            items.append(row)
        if not page["pageInfo"]["hasNextPage"]:
            return project["title"], items
        cursor = page["pageInfo"]["endCursor"]


def has_hours(row):
    value = row.get("工时(h)")
    return type(value) in (int, float) and math.isfinite(value)


def append_values(sheet, values):
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def build_sheet(rows, project_title, subtitle):
    columns = [c for c in COLUMNS if c != "交付轮次" or not rows or any(r.get(c) for r in rows)]
    missing = [row for row in rows if not has_hours(row)]
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "验收汇总"
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF")
    # 交付级表头块：项目名 / 筛选说明 / 导出日期
    ws["A1"] = project_title
    ws["A1"].data_type = "s"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = subtitle
    ws["A2"].data_type = "s"
    ws["A3"] = f"导出日期：{date.today():%Y-%m-%d}　制表：GitHub Project 自动生成"
    ws["A3"].font = Font(color="808080")
    if missing:
        ws["A4"] = f"{len(missing)} 条未填工时，详见「缺失工时」。合计仅包含已填工时。"
    ws.cell(row=5, column=1)
    for index, column in enumerate(columns, 1):
        ws.cell(row=5, column=index, value=column)
    header_row = ws.max_row
    for cell in ws[header_row]:
        cell.fill, cell.font = header_fill, header_font
        cell.alignment = Alignment(horizontal="center")
    rows = sorted(rows, key=lambda r: (str(r["开始"]), str(r["需求名称"])))
    for row in rows:
        append_values(ws, [row[c] for c in columns])
    total = sum(r["工时(h)"] or 0 for r in rows if has_hours(r))
    hours_col = columns.index("工时(h)") + 1
    link_col = columns.index("链接") + 1
    total_label = "已填工时合计" if missing else "合计"
    ws.append([total_label if i == 1 else (total if i == hours_col else "") for i in range(1, len(columns) + 1)])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.cell(row=ws.max_row, column=hours_col).font = Font(bold=True)
    widths = {"需求名称": 38, "类型": 8, "来源": 7, "需求人": 10, "状态": 9, "工时(h)": 9,
              "开始": 12, "结束": 12, "交付轮次": 18, "链接": 44}
    for i, name in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(name, 12)
    for r in range(header_row + 1, ws.max_row):
        cell = ws.cell(row=r, column=link_col)
        if cell.value:
            cell.hyperlink = cell.value
    ws.freeze_panes = f"A{header_row + 1}"

    overview = wb.create_sheet("工时概览")
    overview.append(["维度", "取值", "工时(h)", "条数"])
    for cell in overview[1]:
        cell.fill, cell.font = header_fill, header_font
    for dim in ("类型", "来源", "交付轮次"):
        agg = {}
        for r in rows:
            key = str(r[dim] or "未填")
            hours, count = agg.get(key, (0, 0))
            agg[key] = (hours + (r["工时(h)"] if has_hours(r) else 0), count + 1)
        for key, (hours, count) in sorted(agg.items()):
            append_values(overview, [dim, key, hours, count])
    for i, w in enumerate([10, 24, 10, 8], 1):
        overview.column_dimensions[get_column_letter(i)].width = w
    if missing:
        details = wb.create_sheet("缺失工时")
        details.append(["需求名称", "链接"])
        for row in missing:
            append_values(details, [row["需求名称"], row["链接"]])
            if row["链接"]:
                details.cell(row=details.max_row, column=2).hyperlink = row["链接"]
        details.column_dimensions["A"].width = 38
        details.column_dimensions["B"].width = 52
    return wb


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", type=int, required=True, help="GitHub Project 编号")
    parser.add_argument("--round", help="只导指定交付轮次")
    parser.add_argument("--customer", action="store_true", help='只导「来源=甲方」的条目')
    parser.add_argument("-o", "--output", default=f"验收汇总-{date.today():%Y%m%d}.xlsx")
    args = parser.parse_args()

    project_title, items = fetch_items(args.project)
    if args.round:
        items = [i for i in items if str(i["交付轮次"]) == args.round]
    if args.customer:
        items = [i for i in items if i["来源"] == "甲方"]

    subtitle_parts = []
    if args.round:
        subtitle_parts.append(f"交付轮次：{args.round}")
    subtitle_parts.append("来源：甲方" if args.customer else "来源：全部")
    wb = build_sheet(items, project_title, "　|　".join(subtitle_parts))
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.output)
    hours = sum(i["工时(h)"] for i in items if has_hours(i))
    missing = [i for i in items if not has_hours(i)]
    if missing:
        print(f"工时未填：{len(missing)} 条，合计仅包含已填工时。详见工作簿「缺失工时」。", file=sys.stderr)
    customer_count = sum(1 for i in items if i["来源"] == "甲方")
    print(f"已导出 {args.output}：{len(items)} 条，合计 {hours}h，其中甲方来源 {customer_count} 条")


if __name__ == "__main__":
    main()
