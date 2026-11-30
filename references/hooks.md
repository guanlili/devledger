# 可选：防漏记账提醒（Hook 接入示例）

「会话结束必记账」目前靠 CLAUDE.md / AGENTS.md 的文字规范约束，上下文一长或终端被直接关掉就容易漏。`scripts/check-unbooked.py` 把它变成可选的硬提醒：只读本机 `git log`，列出 commit 标题里没有 `(#编号)` 的提交。

- 默认只提醒，退出码 0，不阻断任何流程
- 加 `--strict`：存在未关联提交时退出码 1（供 pre-push、CI 这类需要拦截的地方）
- 只读：不写仓库、不访问远端、无第三方依赖

**工具不进交付仓库**（红线 1）：下面的配置都放在用户目录或 `.git/hooks/` 这类不随仓库分发的位置，`new-project.sh` 的默认注入行为不变。

## 检查范围

| 场景 | 检查哪些提交 |
|---|---|
| 当前分支有上游 | 尚未推送的提交 `@{u}..HEAD`；没有则看最近一次提交 |
| 当前分支没有上游 | 最近一次提交 |
| 指定 `--base <ref>` | `<ref>..HEAD` |
| 指定 `--since <时间>` | 该时间之后的提交，如 `--since "2 days ago"`、`--since 2026-11-30`；按提交时间过滤 |

merge 提交一律跳过。`--base` 与 `--since` 互斥；显式指定范围时不做回退，范围内没有提交就是没有。「已全部推送时也看最近一次提交」是为了覆盖「刚提交并推送、会话就结束」的情况。

## Claude Code：Stop hook（会话结束时提醒）

写入用户级配置 `~/.claude/settings.json`；只想对某个项目生效时，写进该项目的 `.claude/settings.local.json`（不要提交）：

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$HOME/.agents/skills/devledger/scripts/check-unbooked.py\" --repo-dir \"$CLAUDE_PROJECT_DIR\""
          }
        ]
      }
    ]
  }
}
```

`$CLAUDE_PROJECT_DIR` 是 Claude Code 提供给 hook 的当前项目目录。默认模式只输出提醒文字；要让它以错误形式出现，加 `--strict`。其他 Agent 若有「会话结束」类事件，调用同一条命令即可。

## git：pre-push hook（推送前拦截）

写入交付仓库本地的 `.git/hooks/pre-push`（本地文件，不随仓库分发），然后 `chmod +x .git/hooks/pre-push`：

```bash
#!/bin/sh
# 未关联记账 issue 的提交不推送；确需临时放行：git push --no-verify
exec python3 "$HOME/.agents/skills/devledger/scripts/check-unbooked.py" \
  --repo-dir "$(git rev-parse --show-toplevel)" --strict
```

pre-push 运行时上游还停在旧位置，默认范围正好是这次要推送的提交。非零退出码会让 `git push` 中止。

## CI

已有 devledger 检出的 CI 可以加一步 `python3 <skill 目录>/scripts/check-unbooked.py --base <目标分支> --strict`，把 PR 相对目标分支的提交挡在合并之前。交付仓库里没有这个脚本（工具不进交付仓库），需要先检出 devledger 或使用缓存路径。
