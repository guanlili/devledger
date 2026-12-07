# Changelog

All notable changes. Format: [Keep a Changelog](https://keepachangelog.com/); versioning: SemVer.

## [1.6.0] - 2026-12-07

### Added

- `bookkeep.py` 支持阶段性记账：`--keep-open` 把 Status 设为「开发中」且不关闭 issue；`--add-hours` 在看板现有工时上累加，开始日期取较早者，并在写入前打印目标工时与续跑提示（#38）。
- 新增只读检查脚本 `scripts/check-unbooked.py`：列出 commit 标题里没有 `(#编号)` 的非 merge 提交，默认仅提醒，`--strict` 时返回非 0；范围默认取尚未推送的提交，可用 `--base <ref>` 或 `--since <时间>` 指定。附 Claude Code Stop hook 与 git pre-push 的可选接入示例（#39）。

### Changed

- `_onboarding.py` 的 GitHub 调用统一经 `_common.run()`：读取复用限流退避重试，写入不自动重试，404 / 409 / 422 原样返回（#48）。
- Project 读取统一到 `_common.read_project`：验收导出、对账和批量填字段共用同一分页查询（`fieldValues(first: 30)`）与字段提取，判空和限流退避一致。看板字段名以 `_common` 的常量单点维护，记账、导出、对账不再各自手写字面量（#37）。
- `new-project.sh` 的仓库规范注入逻辑迁入 `scripts/_onboarding.py`（`inject` 子命令），Shell 脚本不再内嵌 Python（#37）。
- CI 的 ShellCheck 改为阻塞检查（#37）。

### Fixed

- `install.sh` 的权限自检按完整 scope 名匹配。此前用 `*project*` 通配，只有 `read:project` 的只读授权也会被判为「权限就绪」（#48）。
- `_onboarding.py` 不带参数运行时显示用法，不再抛出 Traceback（#48）。
- `bookkeep.py --add-hours` 写入途中失败时，续跑提示改为写入前算出的目标 `--hours` 值。此前仍提示「用同一参数续跑」，照做会把工时重复累加（#38）。
- `demo.sh` 与 `install.sh` 末尾的 here-document 补上结束标记。此前 ShellCheck 一直对其报 error，只是被非阻塞配置显示为通过；`bash -n` 不检查这种情况（#37）。
- GitHub 响应解析兼容 `\r\n` 行尾和代理前置的 `Connection established` 响应头，正文不再混入响应头，限流判断取真实响应的状态码（#35）。
- 记账的只读查询按限流退避重试，写操作保持单次。验收导出和对账读不到 Project 时给出明确提示；导出自动创建输出目录，不再改动调用方的条目顺序（#35）。
- `new-project.sh` 创建字段和标签失败时输出真实 stderr；小节后带有其他章节且内容未变时跳过写入（#35）。

### Documentation

- 中英文 README 补充只读防漏提醒脚本 `scripts/check-unbooked.py` 与 `references/hooks.md` 的说明；`CONTRIBUTING.md` 的社区贡献记账口径与 `来源` 枚举对齐（记为 `内部`，贡献者记在 `需求人`）（#48）。
- 注入用 issue 模板不再硬编码默认指派人；脚本示例与文档中的真实人名、内部项目名和私有仓库时期的提示已清理。`SKILL.md` 克隆命令统一为 HTTPS，`ROADMAP.md` 阶段标注与当前版本对齐（#36）。

## [1.5.0] - 2026-11-12

### Added

- 日常记账新增 `bookkeep.py`，用已有 issue URL 入板、补字段并读回，确认后关闭。中断可用同一 URL 续跑（#29）。

### Fixed

- 对账按 issue 编号定位，旧账本仅在标题唯一时匹配。批量填字段遍历全部分页，写入后读回核验（#27）。
- 接入优先复用仓库登记的 Project 编号，保留已有 Status 和视图。本地模板激活支持 Linux 和 macOS，文件注入使用读取时的 SHA 防止覆盖并发编辑（#27、#31）。
- 验收表单列未填工时，区分空值与 0h。GitHub 文本以纯文本写入 Excel（#31）。
- GitHub 读取按响应头退避。批量写入结果不确定时停止，重跑先读回再补差异（#31）。

### Documentation

- 同步中英文快速上手、接入、续跑和导出说明，更新新版 `gh` 的字段寻址及限流重试指引（#25、#26、#31）。

## [1.4.0] - 2026-11-10
### Fixed
- `new-project.sh`: 坑6 升级地雷——Status 选项已一致时跳过 `updateProjectV2Field` 重交（实测重交会清空全部条目已选值,升级有数据的仓库必踩；沙盒复现验证）
### Added
- `new-project.sh` 注入 AGENTS.md 小节（Codex 等读 AGENTS.md 的工具入口；与 CLAUDE.md 共用 `merge_section` 小节级幂等合并）；`install.sh` 建兼容软链 `~/devledger`；模板路径统一为标准安装路径 `~/.agents/skills/devledger`（他人机器引用不再断裂）
### Docs
- README 中英加 Mermaid 架构图与记账三步流程图；修快速上手路径残留与旧坑数
- SKILL.md/README 中英同步 6 字段/View 9 列/10 坑口径；补批量接入多仓库说明；example-ledger 补需求人；`.gitignore`；export 清理死代码
- 坑3 补次级限流实测细节（触发阈值/冷却期 GraphQL 读写全封/重试续窗口/REST 可用/批量写策略）——2026-11-09 回填实战沉淀
### Fixed
- `new-project.sh`: 重跑幂等三连修——mkfield 去重改走 `gql()` 带重试直查（次级限流时查询失败≠字段不存在，绝不落入创建分支 + id 形状校验）；CLAUDE.md 注入幂等标记改用小节标题（v1.2.1 模板正文无 URL，旧标记失效会重复追加小节）；`put_file` 一致性判断改整串相等（子串包含会把「去重后的新内容是旧文件前缀」误判为已存在）

## [1.3.0] - 2026-11-09
### Added
- `fill-field.py`: bulk field fill with built-in read-back verification (plan → fill only drift → re-sweep), idempotent re-runs; `--where FIELD=VALUE` filter, `--dry-run`
- `_common.py`: shared rate-limit-aware gh runner + GraphQL wrapper + value normalization (single point of policy; reconcile/export refactored onto it)
- Tests for fill-field planning logic (norm-aware idempotency)

## [1.2.1] - 2026-11-09
### Fixed
- `reconcile`: normalize numeric/string field values before comparison — data files may write `2` / `2.0` / `"2"` interchangeably without false-positive DRIFT (#6)

## [1.2.0] - 2026-11-09
### Added
- `demo.sh`: 2-minute end-to-end demo (sandbox repo → onboarding → 2 ledger entries → timesheet export)
- `install.sh`: install/update/doctor unified — one idempotent command, re-run anytime
- `new-project.sh`: same-name Project dedup (safe re-runs)
### Fixed
- API injection `PM_DIR` path bug; placeholder dual-replacement + assertion

## [1.1.0] - 2026-11-09
### Added
- Issue template: decision context (why now / rejected alternatives) and Verification section
### Fixed
- API injection placeholder mismatch (`__PM_PROJECT__` vs `{PJ_NUM}` eras)

## [1.0.0] - 2026-11-09
### Initial public release
- Agent-Skills-compliant skill (SKILL.md / AGENTS.md / scripts / references / assets)
- Bilingual README (English default + 简体中文), MIT license, sanitized git history
- Dogfooding ledger: devledger tracks its own development (public Project)
