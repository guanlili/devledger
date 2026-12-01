"""实际执行接入（本地激活与 API 注入），GitHub 请求使用可审查的替身。"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "new-project.sh"
ONBOARDING = ROOT / "scripts" / "_onboarding.py"

HEALTHY_CASES = """  *'projectV2(number: 13) { id url }'*) echo '{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}' ;;
  *'fields(first: 50)'*) echo PVT_field ;;
  *'field(name: "Status")'*) echo true ;;
  'label create '*) ;;
  *) exit 1 ;;"""

# 内存版 gh：graphql 与 label 走固定应答；Contents API 读写 TEST_GH_STORE，PUT 记入 TEST_GH_PUTS
FAKE_GH_PY = r'''#!/usr/bin/env python3
import base64, hashlib, json, os, sys, urllib.parse
args = sys.argv[1:]
with open(os.environ["TEST_GH_LOG"], "a") as log:
    log.write(json.dumps(args, ensure_ascii=False) + "\n")
# _common.run 会给 gh api 加 --include：像真 gh 一样在正文前打印状态行
include = args[:2] == ["api", "--include"]
args = [a for a in args if a != "--include"]
status = "HTTP/2.0 201 Created\n\n" if include else ""
if args[:2] == ["api", "graphql"]:
    query = args[args.index("-f") + 1]
    if "projectV2(number: 13) { id url }" in query:
        print('{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}')  # 已按脚本的 --jq 求值
    elif "fields(first: 50)" in query:
        print("PVT_field")
    elif 'field(name: "Status")' in query:
        print("true")
    else:
        sys.exit("unexpected graphql query: " + query)
elif args[0] == "label":
    pass
elif args[:1] == ["api"] and args[1].startswith("repos/a/r/contents/"):
    store_file = os.environ["TEST_GH_STORE"]
    store = json.load(open(store_file)) if os.path.exists(store_file) else {}
    name = urllib.parse.unquote(args[1][len("repos/a/r/contents/"):])
    fields = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in args if a[:1] not in "-X" and "=" in a and a != "-f"}
    if "-X" in args:
        store[name] = base64.b64decode(fields["content"]).decode()
        json.dump(store, open(store_file, "w"), ensure_ascii=False)
        with open(os.environ["TEST_GH_PUTS"], "a") as puts:
            puts.write(json.dumps([name, fields], ensure_ascii=False) + "\n")
        print(status + "{}")
    elif name in store:
        body = store[name].encode()
        content = base64.b64encode(body).decode()
        print(status + (content if "--jq" in args else json.dumps({"content": content, "sha": hashlib.sha1(body).hexdigest()})))
    else:
        sys.exit("gh: Not Found (HTTP 404)")
else:
    sys.exit("unexpected gh call: " + repr(args))
'''


def stubs(base, fake_gh):
    fake = base / "gh"
    fake.write_text(fake_gh)
    fake.chmod(0o755)
    sleep = base / "sleep"
    sleep.write_text("#!/bin/sh\nexit 0\n")
    sleep.chmod(0o755)


def run_onboarding(base, repo, cases=HEALTHY_CASES, resume="", fake_gh=None, extra_env=None):
    """用替身 gh 跑接入，返回 CompletedProcess；gh 调用记录在 base/calls。"""
    stubs(base, fake_gh or ("#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$TEST_GH_LOG\"\ncase \"$*\" in\n"
                            + cases + "\nesac\n"))
    return subprocess.run(
        ["bash", str(SCRIPT), "a/r", *(["--local", str(repo)] if repo else [])], capture_output=True, text=True,
        env={**os.environ, "PATH": f"{base}:{os.environ['PATH']}", "TEST_GH_LOG": str(base / "calls"),
             "PM_RESUME": resume, **(extra_env or {})},
    )


@unittest.skipUnless(shutil.which("jq"), "需要接入依赖 jq")
class TestOnboarding(unittest.TestCase):
    def test_resume_preserves_board_and_commits_only_changed_template(self):
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            repo = base / "repo"
            repo.mkdir()
            git = ["git", "-C", str(repo)]
            subprocess.run([*git, "init", "-q"], check=True)
            subprocess.run([*git, "config", "user.name", "Test"], check=True)
            subprocess.run([*git, "config", "user.email", "test@example.test"], check=True)
            (repo / "CLAUDE.md").write_text("## 项目管理（devledger）\nGitHub Project `#13`\n")
            (repo / "AGENTS.md").write_text("Project #__PM_PROJECT__\n")
            (repo / "staged.txt").write_text("unrelated\n")
            subprocess.run([*git, "add", "staged.txt"], check=True)
            result = run_onboarding(base, repo)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((repo / "AGENTS.md").read_text(), "Project #13\n")
            calls = (base / "calls").read_text()
            self.assertNotIn("updateProjectV2", calls)
            self.assertNotIn("project create", calls)
            self.assertNotIn("projectsV2(first", calls)
            self.assertEqual(subprocess.check_output([*git, "diff", "--cached", "--name-only"], text=True), "staged.txt\n")

    def test_field_create_failure_reports_real_stderr_and_retries(self):
        """field-create 失败不得被 2>/dev/null 吞掉真实 stderr：每次失败带出原因，耗尽后非零退出"""
        cases = """  *'projectV2(number: 13) { id url }'*) echo '{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}' ;;
  *'fields(first: 50)'*) ;;
  'project field-create '*) echo 'create field (REST): HTTP 403: Resource not accessible by integration' >&2; exit 1 ;;
  *) exit 1 ;;"""
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            result = run_onboarding(base, base / "repo", cases, resume="13")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stderr.count("HTTP 403: Resource not accessible by integration"), 3)
            self.assertIn("字段「类型」", result.stderr)
            self.assertEqual((base / "calls").read_text().count("project field-create"), 3)

    def test_label_create_failure_warns_with_real_stderr(self):
        """label create 失败打印带真实 stderr 的 WARN，但不中断接入"""
        cases = """  *'projectV2(number: 13) { id url }'*) echo '{"id":"PVT_existing","url":"https://github.com/users/a/projects/13"}' ;;
  *'fields(first: 50)'*) echo PVT_field ;;
  *'field(name: "Status")'*) echo true ;;
  'label create '*) echo 'HTTP 403: Resource not accessible by integration (https://api.github.com/)' >&2; exit 1 ;;
  *) exit 1 ;;"""
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            result = run_onboarding(base, base / "repo", cases, resume="13")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr.count("WARN label「"), 5)
            self.assertIn("HTTP 403: Resource not accessible by integration", result.stderr)

    def test_api_injection_writes_docs_via_onboarding_module(self):
        """非本地模式：经 _onboarding.py inject 把规范写进仓库，替换旧编号小节并保留其后内容"""
        with tempfile.TemporaryDirectory() as path:
            base = pathlib.Path(path)
            store = base / "store.json"
            store.write_text(json.dumps({"CLAUDE.md": "# 项目说明\n\n## 项目管理（devledger）\n旧规范\n\n## 其他规范\n"},
                                        ensure_ascii=False))
            result = run_onboarding(base, None, resume="13", fake_gh=FAKE_GH_PY,
                                    extra_env={"TEST_GH_STORE": str(store), "TEST_GH_PUTS": str(base / "puts")})
            self.assertEqual(result.returncode, 0, result.stderr)
            files = json.loads(store.read_text(encoding="utf-8"))
            self.assertIn("`#13`", files["CLAUDE.md"])
            self.assertNotIn("`#12`", files["CLAUDE.md"])
            self.assertTrue(files["CLAUDE.md"].endswith("## 其他规范\n"))
            self.assertTrue(files["AGENTS.md"].startswith("# AGENTS.md\n"))
            self.assertNotIn("__PM_PROJECT__", "".join(files.values()))
            puts = [json.loads(line) for line in (base / "puts").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([name for name, _ in puts], ["CLAUDE.md", "AGENTS.md", ".github/ISSUE_TEMPLATE/需求.md"])
            self.assertTrue(all("Project #13" in fields["message"] for _, fields in puts))


class TestOnboardingCli(unittest.TestCase):
    def test_no_arguments_prints_usage_instead_of_a_traceback(self):
        result = subprocess.run([sys.executable, str(ONBOARDING)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("用法", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
