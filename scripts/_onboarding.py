"""读取仓库已登记的 Project 编号，激活本地模板，或向仓库注入记账规范。

用法（由 new-project.sh 调用）：
  python3 _onboarding.py lookup <owner/repo> <本地目录，可为空>
  python3 _onboarding.py activate <本地目录> <Project编号>
  python3 _onboarding.py inject <owner/repo> <Project编号> <Project URL> <Project 名> <skill 目录>
"""

import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

DOCS = ("CLAUDE.md", "AGENTS.md")
TEMPLATE = ".github/ISSUE_TEMPLATE/需求.md"
SECTION = re.compile(r"^## 项目管理(?:记账)?（devledger[^\n]*\n(.*?)(?=^## |\Z)", re.M | re.S)
PROJECT = re.compile(r"GitHub Project\s*`?#(\d+)")
SECTION_MARKER = "## 项目管理（devledger"
AGENTS_MARKER = "## 项目管理记账（devledger"


def gh_api(path, method="GET", fields=None):
    """调用 gh api。404/409/422 原样返回交调用方判断，其余失败按网络抖动重试。"""
    cmd = ["gh", "api", path]
    if method != "GET":
        cmd += ["-X", method]
    for key, value in (fields or {}).items():
        cmd += ["-f", f"{key}={value}"]
    for attempt in range(4):
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0 or any(f"HTTP {status}" in result.stderr for status in (404, 409, 422)):
            return result.returncode, result.stdout, result.stderr
        time.sleep(10 * (attempt + 1))  # 网络抖动重试
    return result.returncode, result.stdout, result.stderr


def remote_doc(repo, path):
    result = subprocess.run(
        ["gh", "api", f"repos/{repo}/contents/{path}", "--jq", ".content"],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        return base64.b64decode(result.stdout).decode("utf-8")
    if "HTTP 404" in result.stderr:
        return ""
    raise SystemExit(f"无法读取 {path}：{result.stderr.strip()}")


def recorded_project(repo, directory):
    numbers = set()
    for name in DOCS:
        if directory:
            path = Path(directory, name)
            content = path.read_text(encoding="utf-8") if path.is_file() else ""
        else:
            content = remote_doc(repo, name)
        for section in SECTION.findall(content):
            numbers.update(PROJECT.findall(section))
    if len(numbers) > 1:
        raise SystemExit("仓库规范登记了多个 Project 编号，请先核对")
    return next(iter(numbers), "")


def activate(directory, project):
    changed = []
    for name in (*DOCS, TEMPLATE):
        path = Path(directory, name)
        if not path.is_file():
            continue
        original = path.read_bytes()
        updated = original.replace(b"__PM_PROJECT__", project.encode("ascii"))
        if updated != original:
            path.write_bytes(updated)
            changed.append(name)
    if changed:
        git = ["git", "-C", directory]
        subprocess.run([*git, "add", "--", *changed], check=True)
        subprocess.run(
            [*git, "commit", "--only", "-m", f"chore: devledger 项目管理激活（Project #{project}）",
             "--", *changed], check=True,
        )
    return len(changed)


def read_file(repo, path_in_repo):
    code, out, err = gh_api(f"repos/{repo}/contents/{quote(path_in_repo)}")
    if code == 0:
        data = json.loads(out)
        return base64.b64decode(data["content"]).decode("utf-8"), data["sha"]
    if "HTTP 404" in err:
        return "", None
    raise SystemExit(f"读取失败 {path_in_repo}: {err.strip()}")


def put_file(repo, path_in_repo, content, message, old, sha):
    # 一致性判断必须整串相等：子串包含会把「新内容恰好是旧文件前缀」误判为已存在
    if sha and content.strip() == old.strip():
        print(f"  已存在且内容一致，跳过: {path_in_repo}")
        return
    fields = {"message": message, "content": base64.b64encode(content.encode()).decode()}
    if sha:
        fields["sha"] = sha
    code, _, err = gh_api(f"repos/{repo}/contents/{quote(path_in_repo)}", "PUT", fields)
    if code != 0:
        raise SystemExit(f"写入失败 {path_in_repo}: {err.strip()}")
    print(f"  已写入: {path_in_repo}")


def merge_section(old, sec, marker):
    """小节幂等合并：标记已注入→替换到下一顶级标题（保留其后内容）；未注入→追加；返回 None=无需写。"""
    idx = old.find(marker)
    tail = ""
    if idx >= 0:
        nxt = old.find("\n## ", idx + len(marker))
        if nxt >= 0:
            tail = old[nxt:].lstrip("\n")
            old = old[:nxt]
        if old[idx:].strip() == sec.strip():
            return None
    base = old[:idx].rstrip() if idx >= 0 else old.rstrip()
    return base + ("\n\n" if base else "") + sec + ("\n" + tail if tail else "\n")


def render(pmdir, num, title, url):
    """读取 assets/ 模板并替换占位符 → (CLAUDE.md 小节, AGENTS.md 小节, issue 模板)。"""
    assets = Path(pmdir) / "assets"

    def read(name):
        return (assets / name).read_text(encoding="utf-8")

    # 占位符双保险：新版 __PM_PROJECT__ 与旧版 {PJ_*} 都替换（坑7教训：注入后 grep 验证）
    section = (read("claude-section.template.md").replace("__PM_PROJECT__", num)
               .replace("{PJ_TITLE}", title).replace("{PJ_URL}", url).replace("{PJ_NUM}", num))
    agents = read("agents-section.template.md").replace("__PM_PROJECT__", num).replace("{PJ_NUM}", num)
    issue = read("issue-template.md").replace("__PM_PROJECT__", num).replace("{PJ_NUM}", num)
    left = [name for name, text in (("CLAUDE.md", section), ("AGENTS.md", agents), (TEMPLATE, issue))
            if "__PM_PROJECT__" in text]
    if left:
        raise SystemExit(f"占位符未替换干净：{'、'.join(left)}")
    return section, agents, issue


def inject(repo, num, url, title, pmdir):
    """把记账规范合并进 CLAUDE.md / AGENTS.md 并写入 issue 模板；内容一致时不产生提交。"""
    section, agents, issue = render(pmdir, num, title, url)
    for path, template, marker in (("CLAUDE.md", section, SECTION_MARKER), ("AGENTS.md", agents, AGENTS_MARKER)):
        # 用同一次读取的内容和 SHA 合并，避免覆盖并发编辑。
        old, sha = read_file(repo, path)
        base = "# AGENTS.md\n" if path == "AGENTS.md" and sha is None else old
        merged = merge_section(base, template, marker)
        if merged is None:
            print(f"  {path} 小节已是最新，跳过")
        else:
            put_file(repo, path, merged, f"chore: {path} 记账规范（Project #{num}）", old, sha)
    old, sha = read_file(repo, TEMPLATE)
    put_file(repo, TEMPLATE, issue, f"chore: 项目管理 issue 模板（Project #{num}）", old, sha)


if __name__ == "__main__":
    action, *rest = sys.argv[1:]
    if action == "lookup":
        print(recorded_project(*rest))
    elif action == "activate":
        if not activate(*rest):
            print("本地规范无需替换。")
    elif action == "inject":
        inject(*rest)
    else:
        raise SystemExit(__doc__)
