"""验证 GitHub 响应头优先、永久错误和不盲重试的写入调用。"""
import pathlib
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import _common


class TestGhRetries(unittest.TestCase):
    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_retry_after_header_is_honored(self, invoke, sleep):
        invoke.side_effect = [
            subprocess.CompletedProcess([], 1, "HTTP/2.0 403 Forbidden\nRetry-After: 17\n\n{}", "rate limit"),
            subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n{}", ""),
        ]
        self.assertEqual(_common.run(["gh", "api", "graphql"]), (0, "{}", ""))
        sleep.assert_called_once_with(17)

    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_permission_error_is_immediate(self, invoke, sleep):
        invoke.return_value = subprocess.CompletedProcess([], 1, "HTTP/2.0 403 Forbidden\n\n{}", "Forbidden")
        self.assertEqual(_common.run(["gh", "api", "graphql"])[0], 1)
        invoke.assert_called_once()
        sleep.assert_not_called()

    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_mutation_timeout_returns_without_retry(self, invoke, sleep):
        invoke.side_effect = subprocess.TimeoutExpired([], 180)
        self.assertEqual(_common.run(["gh", "project", "item-edit"], retries=1)[2], "timeout")
        invoke.assert_called_once()
        sleep.assert_not_called()


class TestGhIncludeParsing(unittest.TestCase):
    """gh api --include 真实输出为 CRLF 行尾；经代理时可能前置一段 Connection established 响应头。"""

    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_crlf_header_separator(self, invoke, sleep):
        invoke.return_value = subprocess.CompletedProcess(
            [], 0, 'HTTP/2.0 200 OK\r\nX-RateLimit-Remaining: 55\r\n\r\n{"data":{}}', "")
        self.assertEqual(_common.run(["gh", "api", "graphql"]), (0, '{"data":{}}', ""))
        sleep.assert_not_called()

    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_proxy_connect_block_precedes_real_response(self, invoke, sleep):
        invoke.side_effect = [
            subprocess.CompletedProcess(
                [], 1,
                "HTTP/1.1 200 Connection established\r\n\r\n"
                "HTTP/2.0 403 Forbidden\r\nRetry-After: 17\r\n\r\n{}",
                "Forbidden"),
            subprocess.CompletedProcess(
                [], 0,
                "HTTP/1.1 200 Connection established\r\n\r\n"
                'HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n{"data":{}}',
                ""),
        ]
        self.assertEqual(_common.run(["gh", "api", "graphql"]), (0, '{"data":{}}', ""))
        sleep.assert_called_once_with(17)

    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_proxy_connect_block_with_lf_line_endings(self, invoke, sleep):
        invoke.side_effect = [
            subprocess.CompletedProcess(
                [], 1,
                "HTTP/1.1 200 Connection established\n\n"
                "HTTP/2.0 403 Forbidden\nRetry-After: 17\n\n{}",
                "Forbidden"),
            subprocess.CompletedProcess(
                [], 0,
                "HTTP/1.1 200 Connection established\n\n"
                'HTTP/2.0 200 OK\nContent-Type: application/json\n\n{"data":{}}',
                ""),
        ]
        self.assertEqual(_common.run(["gh", "api", "graphql"]), (0, '{"data":{}}', ""))
        sleep.assert_called_once_with(17)

    @patch.object(_common.subprocess, "run")
    def test_body_blank_lines_are_preserved(self, invoke):
        invoke.return_value = subprocess.CompletedProcess(
            [], 0, "HTTP/2.0 200 OK\r\n\r\nline1\r\n\r\nline2", "")
        self.assertEqual(_common.run(["gh", "api", "repos/a/r/readme", "-H", "Accept: application/vnd.github.raw"]),
                         (0, "line1\n\nline2", ""))

    @patch.object(_common.time, "sleep")
    @patch.object(_common.subprocess, "run")
    def test_proxy_auth_required_is_not_retried(self, invoke, sleep):
        invoke.return_value = subprocess.CompletedProcess(
            [], 1, "HTTP/1.1 407 Proxy Authentication Required\r\n\r\n", "proxy auth")
        self.assertEqual(_common.run(["gh", "api", "graphql"])[0], 1)
        invoke.assert_called_once()
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
