"""stub HTTP 서버를 띄워 scancli 를 실제로 호출하는 테스트.

    python3 -m unittest discover -s tools/scan-cli/tests -t tools/scan-cli
"""

from __future__ import annotations

import io
import json
import os
import sys
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scancli  # noqa: E402


RECEIVED: list[dict] = []
# action -> 응답 객체, 또는 순서대로 소비할 응답 리스트
RESPONSES: dict[str, object] = {}


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        envelope = json.loads(self.rfile.read(length).decode("utf-8"))
        RECEIVED.append({"envelope": envelope, "headers": dict(self.headers)})

        payload = RESPONSES.get(envelope["action"], {})
        if isinstance(payload, list):
            payload = payload.pop(0) if len(payload) > 1 else payload[0]

        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 테스트 출력 억제
        pass


class ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/api"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        RECEIVED.clear()
        RESPONSES.clear()

    def run_cli(self, *argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = scancli.main(list(argv))
        return code, buffer.getvalue()


class TestEnvelope(ServerTestCase):
    def test_create_sends_group_action_data(self):
        RESPONSES["create"] = {"data": {"id": "scan-123", "status": "queued"}}
        code, out = self.run_cli(
            "scan", "create", "--url", self.url,
            "--set", "target=https://example.com",
            "--set", "options.depth=3",
        )
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertIn("scan-123", out)

        envelope = RECEIVED[0]["envelope"]
        self.assertEqual(envelope["group"], "scans")
        self.assertEqual(envelope["action"], "create")
        self.assertEqual(
            envelope["data"],
            {"target": "https://example.com", "options": {"depth": 3}},
        )

    def test_auth_header(self):
        RESPONSES["create"] = {"id": "s1"}
        self.run_cli("scan", "create", "--url", self.url, "--token", "abc", "--set", "target=x")
        self.assertEqual(RECEIVED[0]["headers"]["Authorization"], "Bearer abc")

    def test_extra_header(self):
        RESPONSES["create"] = {"id": "s1"}
        self.run_cli("scan", "create", "--url", self.url, "--header", "X-Team", "devops", "--set", "target=x")
        self.assertEqual(RECEIVED[0]["headers"]["X-Team"], "devops")

    def test_data_file_merged_with_set(self):
        RESPONSES["create"] = {"id": "s1"}
        self.run_cli(
            "scan", "create", "--url", self.url,
            "--data", '{"target": "a", "keep": true}',
            "--set", "target=b",
        )
        self.assertEqual(RECEIVED[0]["envelope"]["data"], {"target": "b", "keep": True})

    def test_dry_run_sends_nothing(self):
        code, _ = self.run_cli("scan", "create", "--url", self.url, "--dry-run", "--set", "target=x")
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertEqual(RECEIVED, [])

    def test_api_error_is_reported(self):
        RESPONSES["create"] = {"success": False, "error": {"message": "invalid target"}}
        code, _ = self.run_cli("scan", "create", "--url", self.url, "--set", "target=x")
        self.assertEqual(code, scancli.EXIT_ERROR)

    def test_missing_url_is_reported(self):
        env = os.environ.pop("SCAN_API_URL", None)
        try:
            code, _ = self.run_cli("scan", "create", "--set", "target=x")
        finally:
            if env is not None:
                os.environ["SCAN_API_URL"] = env
        self.assertEqual(code, scancli.EXIT_ERROR)


class TestReport(ServerTestCase):
    REPORT = {
        "data": {
            "id": "scan-1",
            "status": "completed",
            "findings": [
                {"severity": "high", "title": "RCE", "target": "/api/x"},
                {"severity": "LOW", "name": "Missing header", "path": "/"},
                {"level": 9.8, "rule": "SQLi", "resource": "/login"},
            ],
        }
    }

    def test_report_table_and_summary(self):
        RESPONSES["get"] = self.REPORT
        code, out = self.run_cli("scan", "report", "scan-1", "--url", self.url)
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertIn("CRITICAL", out)
        self.assertIn("SQLi", out)
        self.assertIn("findings: 3", out)
        # 심각도 내림차순 정렬
        self.assertLess(out.index("CRITICAL"), out.index("HIGH"))
        self.assertLess(out.index("HIGH"), out.index("LOW"))

    def test_report_id_is_sent_in_data(self):
        RESPONSES["get"] = self.REPORT
        self.run_cli("scan", "report", "scan-1", "--url", self.url, "--id-field", "scan_id")
        self.assertEqual(RECEIVED[0]["envelope"]["data"], {"scan_id": "scan-1"})

    def test_fail_on_threshold(self):
        RESPONSES["get"] = self.REPORT
        code, _ = self.run_cli("scan", "report", "scan-1", "--url", self.url, "--fail-on", "high")
        self.assertEqual(code, scancli.EXIT_THRESHOLD)

        code, _ = self.run_cli("scan", "report", "scan-1", "--url", self.url, "--fail-on", "critical")
        self.assertEqual(code, scancli.EXIT_THRESHOLD)

    def test_fail_on_not_triggered(self):
        RESPONSES["get"] = {"data": {"findings": [{"severity": "low", "title": "x"}]}}
        code, _ = self.run_cli("scan", "report", "scan-1", "--url", self.url, "--fail-on", "high")
        self.assertEqual(code, scancli.EXIT_OK)

    def test_csv_format(self):
        RESPONSES["get"] = self.REPORT
        _, out = self.run_cli("scan", "report", "scan-1", "--url", self.url, "--format", "csv")
        self.assertIn("severity,title,target,description", out)

    def test_status(self):
        RESPONSES["get"] = {"data": {"status": "RUNNING"}}
        _, out = self.run_cli("scan", "status", "scan-1", "--url", self.url)
        self.assertIn("running", out)

    def test_run_polls_until_complete(self):
        RESPONSES["create"] = {"data": {"id": "scan-1"}}
        RESPONSES["get"] = [{"data": {"status": "running"}}, self.REPORT]
        code, out = self.run_cli(
            "scan", "run", "--url", self.url, "--set", "target=x",
            "--interval", "0", "--timeout-wait", "10",
        )
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertIn("findings: 3", out)
        # create 1회 + get 2회
        self.assertEqual([r["envelope"]["action"] for r in RECEIVED], ["create", "get", "get"])

    def test_run_fails_on_terminal_failure(self):
        RESPONSES["create"] = {"data": {"id": "scan-1"}}
        RESPONSES["get"] = {"data": {"status": "failed"}}
        code, _ = self.run_cli("scan", "run", "--url", self.url, "--set", "target=x", "--interval", "0")
        self.assertEqual(code, scancli.EXIT_ERROR)


class TestPureFunctions(unittest.TestCase):
    def test_normalize_severity(self):
        self.assertEqual(scancli.normalize_severity("CRITICAL"), "critical")
        self.assertEqual(scancli.normalize_severity("moderate"), "medium")
        self.assertEqual(scancli.normalize_severity(9.8), "critical")
        self.assertEqual(scancli.normalize_severity(5), "medium")
        self.assertEqual(scancli.normalize_severity(None), "unknown")
        self.assertEqual(scancli.normalize_severity("이상한값"), "unknown")

    def test_coerce(self):
        self.assertIs(scancli._coerce("true"), True)
        self.assertEqual(scancli._coerce("3"), 3)
        self.assertEqual(scancli._coerce("1.5"), 1.5)
        self.assertEqual(scancli._coerce('["a"]'), ["a"])
        self.assertEqual(scancli._coerce("a,b"), ["a", "b"])
        self.assertEqual(scancli._coerce("https://example.com"), "https://example.com")

    def test_unwrap_only_when_unambiguous(self):
        self.assertEqual(scancli.unwrap({"data": {"id": 1}}), {"id": 1})
        # data 와 result 가 동시에 있으면 벗기지 않는다.
        both = {"data": {"id": 1}, "result": {"id": 2}}
        self.assertEqual(scancli.unwrap(both), both)

    def test_extract_findings_from_bare_list(self):
        findings = scancli.extract_findings([{"severity": "high", "title": "a"}])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].severity, "high")

    def test_assign_path_nested(self):
        data: dict = {}
        scancli._assign_path(data, "a.b.c", 1)
        self.assertEqual(data, {"a": {"b": {"c": 1}}})


if __name__ == "__main__":
    unittest.main()
