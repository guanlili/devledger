#!/usr/bin/env python3
"""检查提交是否关联了记账 issue：列出 commit 标题里没有 (#编号) 的非 merge 提交。

只读：仅在本机执行 git log / rev-parse，不写仓库、不访问远端、无第三方依赖。

用法：
  python3 check-unbooked.py                                          # 当前目录：尚未推送的提交；没有则看最近一次提交
  python3 check-unbooked.py --repo-dir <仓库路径> --base origin/main  # 只检查 <base>..HEAD
  python3 check-unbooked.py --since "2 days ago"                      # 只检查该时间之后的提交（git 认的日期写法均可）
  python3 check-unbooked.py --strict                                 # 存在未关联提交时返回退出码 1（pre-push / CI 用）

退出码：0 = 全部已关联，或仅提醒模式；1 = --strict 且存在未关联提交；2 = 不是 git 仓库或范围无效。
可选的 Hook 接入示例见 references/hooks.md。
"""
import argparse
import re
import subprocess
import sys

ISSUE_REF = re.compile(r"\(#[1-9]\d*\)")
READ_ONLY = ("log", "rev-parse")
FORMAT = ["-z", "--format=%h%x1f%s%x1e"]


class GitError(Exception):
    pass


def git(repo_dir, *args):
    """只放行 git log / rev-parse 两个只读子命令。"""
    if args[0] not in READ_ONLY:
        raise GitError(f"check-unbooked 只做只读检查，拒绝执行 git {args[0]}")
    return subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, text=True)


def upstream(repo_dir):
    """当前分支的上游名；没有上游时返回 None。"""
    result = git(repo_dir, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    return result.stdout.strip() if result.returncode == 0 else None


def log(repo_dir, *scope):
    result = git(repo_dir, "log", *scope, "--no-merges", *FORMAT)
    if result.returncode != 0:
        raise GitError(result.stderr.strip())
    # -z 在输出末尾追加一个 NUL 终止符，先清掉再按记录分隔符切分
    records = result.stdout.replace("\x00", "").split("\x1e")
    return [(record.split("\x1f") + [""])[:2] for record in records if record]


def collect(repo_dir, base=None, since=None):
    """返回 (范围说明, [(短哈希, 标题)])：范围内的非 merge 提交。

    --base / --since 显式指定范围时不做回退，范围内没有提交就是没有。
    默认（两者都不给）：没有上游时不翻整条历史，只看最近一次提交；有上游但已全部推送时同样只看最近一次提交，
    刚提交并推送、会话就结束的那种情况也不会漏。
    """
    if base:
        return f"{base}..HEAD", log(repo_dir, f"{base}..HEAD")
    if since:
        # 单个参数传入，git 把它整体当作 --since 的值，不会被当成别的选项
        return f"自 {since} 以来", log(repo_dir, f"--since={since}")
    name = upstream(repo_dir)
    if not name:
        return "最近一次提交（当前分支没有上游）", log(repo_dir, "-n", "1")
    commits = log(repo_dir, f"{name}..HEAD")
    if commits:
        return f"尚未推送（{name}..HEAD）", commits
    return "最近一次提交（没有尚未推送的提交）", log(repo_dir, "-n", "1")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-dir", default=".", help="要检查的仓库路径（默认当前目录）")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--base", help="只检查 <base>..HEAD 范围内的提交，如 origin/main")
    scope.add_argument("--since", help="只检查该时间之后的提交，如 '2 days ago' 或 2026-11-30")
    parser.add_argument("--strict", action="store_true", help="存在未关联提交时返回退出码 1")
    args = parser.parse_args()
    try:
        label, commits = collect(args.repo_dir, args.base, args.since)
    except GitError as exc:
        if "does not have any commits yet" in str(exc):
            print(f"仓库还没有提交，无需检查：{args.repo_dir}")
            return 0
        print(f"检查未执行：{exc}", file=sys.stderr)
        return 2
    if not commits:
        print(f"范围内没有可检查的提交（{label}）")
        return 0
    missing = [(sha, subject) for sha, subject in commits if not ISSUE_REF.search(subject)]
    if not missing:
        print(f"已检查 {len(commits)} 个提交，均已关联 issue（{label}）")
        return 0
    print(f"{len(missing)} 个提交未关联记账 issue（{label}）：")
    for sha, subject in missing:
        print(f"  {sha}  {subject}")
    print("按 SKILL.md 场景 B 补记账：在 issue 记录这批提交并用 bookkeep.py 入板；此后的 commit 标题末尾带 (#编号)。")
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
