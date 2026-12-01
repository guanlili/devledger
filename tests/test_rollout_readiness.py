"""批量推广就绪锁定：标准安装路径引用、AGENTS.md 注入能力、文档与账本示例同步到 6 字段时代。"""
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKILL = (ROOT / "SKILL.md").read_text(encoding="utf-8")
AGENTS = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
CLAUDE = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
README_ZH = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
NP = (ROOT / "scripts" / "new-project.sh").read_text(encoding="utf-8")
INSTALL = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
TPL = (ROOT / "assets" / "claude-section.template.md").read_text(encoding="utf-8")
ISSUE_TPL = (ROOT / "assets" / "issue-template.md").read_text(encoding="utf-8")
EXPORT = (ROOT / "scripts" / "export-timesheet.py").read_text(encoding="utf-8")

# 仓库已开源：真实人名与内部项目名不得入库。片段拼接书写，避免锁定测试自身命中。
PRIVATE_NAMES = ("dat" + "ang", "jilin-" + "flex", "energy-" + "platform", "邢" + "静娴")


def repo_text_files():
    for path in sorted(ROOT.rglob("*")):
        if path.is_file() and not set(path.relative_to(ROOT).parts) & {".git", "__pycache__"}:
            yield path


class TestOpenSourceHygiene(unittest.TestCase):
    def test_issue_template_has_no_hardcoded_assignee(self):
        """注入模板不得硬编码作者账号：外部用户接入后 issue 默认指派给的是别人"""
        self.assertNotIn("assignees", ISSUE_TPL)
        self.assertNotIn("guanlili", ISSUE_TPL)

    def test_no_private_names_left_in_repo(self):
        """脚本示例、测试与文档中不残留真实人名和内部项目名"""
        hits = [str(p.relative_to(ROOT)) for p in repo_text_files()
                if any(name in p.read_text(encoding="utf-8", errors="ignore") for name in PRIVATE_NAMES)]
        self.assertEqual(hits, [])

    def test_clone_commands_use_https(self):
        """克隆命令统一为 HTTPS（与 README / install.sh 一致），SSH 地址他人无权访问"""
        self.assertIn("git clone https://github.com/guanlili/devledger.git", SKILL)
        self.assertNotIn("git@github.com:", SKILL)

    def test_no_private_repo_collaborator_hint(self):
        """仓库已公开：删除「克隆 403 找管理员加协作者」的私有仓库时期文案"""
        for doc in (SKILL, AGENTS):
            self.assertNotIn("协作者", doc)
            self.assertNotIn("403", doc)

    def test_own_docs_use_standard_install_path(self):
        """本仓库 CLAUDE.md 引用标准安装路径，不再依赖兼容软链 ~/devledger"""
        self.assertNotIn("~/devledger", CLAUDE)
        self.assertNotIn("~/devledger", EXPORT)

    def test_readme_explains_ledger_data_is_an_example(self):
        """路径表说明仓库内只有格式示例；账本真值在本地私有目录（与 SKILL.md 一致）"""
        row = next(line for line in README_ZH.splitlines() if line.startswith("| `references/data/*.json`"))
        self.assertIn("example-ledger.json", row)
        self.assertIn("私有", row)

    def test_roadmap_stage_matches_current_version(self):
        """ROADMAP 的 Now 阶段标注与 SKILL.md 版本一致"""
        version = next(line for line in SKILL.splitlines() if "version:" in line).split('"')[1]
        self.assertIn(f"Now (v{version.rsplit('.', 1)[0]}.x)", (ROOT / "ROADMAP.md").read_text(encoding="utf-8"))

    def test_contributing_source_matches_the_ledger_enum(self):
        """来源 只有 甲方 / 内部（见 bookkeep.py 的 choices）：贡献指南不得写一个记账时填不了的「社区」来源"""
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertNotIn("社区", contributing)
        self.assertIn("`内部`", contributing)
        self.assertIn("--requester", contributing)


class TestRolloutReadiness(unittest.TestCase):
    def test_skill_doc_six_field_era(self):
        """SKILL.md 应说明 6 字段、9 列并链接避坑指南"""
        self.assertNotIn("5 字段", SKILL)
        self.assertNotIn("View 8 列", SKILL)
        self.assertIn("](references/pitfalls.md)", SKILL)

    def test_templates_use_standard_install_path(self):
        """注入模板必须引用标准安装路径 ~/.agents/skills/devledger（他人机器无 ~/devledger）"""
        self.assertNotIn("~/devledger", TPL)
        agents_tpl = ROOT / "assets" / "agents-section.template.md"
        self.assertTrue(agents_tpl.exists(), "缺 AGENTS.md 注入模板")
        self.assertNotIn("~/devledger", agents_tpl.read_text(encoding="utf-8"))

    def test_new_project_injects_agents_md(self):
        """new-project.sh 必须注入 AGENTS.md（Codex 等读 AGENTS.md 的工具才不是盲区）"""
        onboarding = (ROOT / "scripts" / "_onboarding.py").read_text(encoding="utf-8")
        self.assertIn("agents-section.template.md", onboarding)
        self.assertIn('"${PM_DIR}/scripts/_onboarding.py" inject', NP)

    def test_install_creates_compat_symlink(self):
        """install.sh 建兼容软链 ~/devledger → 标准路径（历史文档与已注入正文仍引用它）"""
        self.assertIn("ln -s", INSTALL)

    def test_example_ledger_has_reqperson(self):
        """示例账本含需求人字段（reconcile 已支持，示例同步）"""
        data = json.loads((ROOT / "references" / "data" / "example-ledger.json").read_text())
        self.assertIn("需求人", data[0]["fields"])

    def test_export_no_dead_code(self):
        """export 中不留 no-op 替换死代码"""
        self.assertNotIn('"query($cursor: String)", "query($cursor: String)"', EXPORT)

    def test_status_options_skip_when_identical(self):
        """坑6:Status 选项重交会清空全部条目已选值——已一致必须跳过 mutation(读回比对)"""
        self.assertIn("已是中文", NP)
        self.assertRegex(NP, r"CURRENT_OPTS=\$\(")