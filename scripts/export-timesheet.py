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
import csv
import io
import math
import sys
from datetime import date
from pathlib import Path


import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _common  # noqa: E402
from _common import (  # noqa: E402
    FIELD_END, FIELD_HOURS, FIELD_REQUESTER, FIELD_ROUND, FIELD_SOURCE, FIELD_START, FIELD_STATUS, FIELD_TYPE,
)

# 「需求名称」「状态」「链接」是导出专有列，其余列名即看板字段名
COLUMNS = ["需求名称", FIELD_TYPE, FIELD_SOURCE, FIELD_REQUESTER, "状态", FIELD_HOURS,
           FIELD_START, FIELD_END, FIELD_ROUND, "链接"]


def fetch_items(project_number):
    try:
        project = _common.read_project(project_number)
    except RuntimeError as exc:
        sys.exit(str(exc))
    items = []
    for item in project["items"]:
        row = {name: "" for name in COLUMNS}
        row["需求名称"] = item["title"]
        row["链接"] = item["url"]
        row["状态"] = "已完成" if item["state"] == "CLOSED" else "进行中"
        for field, value in item["fields"].items():
            if value is None:
                continue
            if field == FIELD_STATUS:
                row["状态"] = value
            elif field in row:
                row[field] = value
        items.append(row)
    return project["title"], items


def has_hours(row):
    value = row.get(FIELD_HOURS)
    return type(value) in (int, float) and math.isfinite(value)


def append_values(sheet, values):
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def build_sheet(rows, project_title, subtitle):
    columns = [c for c in COLUMNS if c != FIELD_ROUND or not rows or any(r.get(c) for r in rows)]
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
    rows = sorted(rows, key=lambda r: (str(r[FIELD_START]), str(r["需求名称"])))
    wrap_top = Alignment(vertical="top", wrap_text=True)
    for row in rows:
        append_values(ws, [row[c] for c in columns])
        ws.cell(row=ws.max_row, column=1).alignment = wrap_top
    total = sum(r[FIELD_HOURS] or 0 for r in rows if has_hours(r))
    hours_col = columns.index(FIELD_HOURS) + 1
    link_col = columns.index("链接") + 1
    total_label = "已填工时合计" if missing else "合计"
    ws.append([total_label if i == 1 else (total if i == hours_col else "") for i in range(1, len(columns) + 1)])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.cell(row=ws.max_row, column=hours_col).font = Font(bold=True)
    widths = {"需求名称": 38, FIELD_TYPE: 8, FIELD_SOURCE: 7, FIELD_REQUESTER: 10, "状态": 9, FIELD_HOURS: 9,
              FIELD_START: 12, FIELD_END: 12, FIELD_ROUND: 18, "链接": 44}
    for i, name in enumerate(columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(name, 12)
    for r in range(header_row + 1, ws.max_row):
        cell = ws.cell(row=r, column=link_col)
        if cell.value:
            cell.hyperlink = cell.value
    ws.freeze_panes = f"A{header_row + 1}"

    overview = wb.create_sheet("工时概览")
    overview.append(["维度", "取值", FIELD_HOURS, "条数"])
    for cell in overview[1]:
        cell.fill, cell.font = header_fill, header_font
    for dim in (FIELD_TYPE, FIELD_SOURCE, "状态", FIELD_REQUESTER, FIELD_ROUND):
        agg = {}
        for r in rows:
            key = str(r[dim] or "未填")
            hours, count = agg.get(key, (0, 0))
            agg[key] = (hours + (r[FIELD_HOURS] if has_hours(r) else 0), count + 1)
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


def visible_columns(rows):
    return [c for c in COLUMNS if c != FIELD_ROUND or not rows or any(r.get(c) for r in rows)]


def sorted_rows(rows):
    return sorted(rows, key=lambda r: (str(r[FIELD_START]), str(r["需求名称"])))


def build_csv(rows):
    columns = visible_columns(rows)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in sorted_rows(rows):
        writer.writerow([row[c] for c in columns])
    return buf.getvalue()


def build_markdown(rows, project_title, subtitle):
    columns = visible_columns(rows)
    ordered = sorted_rows(rows)
    missing = [row for row in ordered if not has_hours(row)]
    total = sum(r[FIELD_HOURS] or 0 for r in ordered if has_hours(r))
    lines = [
        f"# {project_title}",
        "",
        f"{subtitle} | 导出日期：{date.today():%Y-%m-%d}",
        "",
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in ordered:
        cells = [str(row[c]).replace("|", "\\|").replace("\n", " ") for c in columns]
        lines.append("| " + " | ".join(cells) + " |")
    total_label = "已填工时合计" if missing else "合计"
    lines += ["", f"**{total_label}**：{total}h（共 {len(ordered)} 条，缺失工时 {len(missing)} 条）"]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", type=int, required=True, help="GitHub Project 编号")
    parser.add_argument("--round", help="只导指定交付轮次")
    parser.add_argument("--customer", action="store_true", help='只导「来源=甲方」的条目')
    parser.add_argument("--format", choices=("xlsx", "csv", "md"), default="xlsx", help="导出格式（默认 xlsx；csv/md 无需 openpyxl）")
    parser.add_argument("-o", "--output", default=None, help="输出路径（默认 验收汇总-YYYYMMDD.<format>；csv/md 支持 - 输出到标准输出）")
    args = parser.parse_args()

    project_title, items = fetch_items(args.project)
    if args.round:
        items = [i for i in items if str(i[FIELD_ROUND]) == args.round]
    if args.customer:
        items = [i for i in items if i[FIELD_SOURCE] == "甲方"]

    subtitle_parts = []
    if args.round:
        subtitle_parts.append(f"交付轮次：{args.round}")
    subtitle_parts.append("来源：甲方" if args.customer else "来源：全部")
    subtitle = "　|　".join(subtitle_parts)
    output_path = args.output or f"验收汇总-{date.today():%Y%m%d}.{args.format}"

    if args.format in ("csv", "md"):
        content = build_csv(items) if args.format == "csv" else build_markdown(items, project_title, subtitle)
        if output_path == "-":
            sys.stdout.write(content)
            return
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    else:
        wb = build_sheet(items, project_title, subtitle)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        wb.save(output_path)

    hours = sum(i[FIELD_HOURS] for i in items if has_hours(i))
    missing = [i for i in items if not has_hours(i)]
    if missing:
        print(f"工时未填：{len(missing)} 条，合计仅包含已填工时。详见工作簿「缺失工时」。", file=sys.stderr)
    customer_count = sum(1 for i in items if i[FIELD_SOURCE] == "甲方")
    print(f"已导出 {output_path}：{len(items)} 条，合计 {hours}h，其中甲方来源 {customer_count} 条")


if __name__ == "__main__":
    main()
