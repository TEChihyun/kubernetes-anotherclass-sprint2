"""stub HTTP 서버를 띄워 scancli 를 실제로 호출하는 테스트.

    python3 tools/scan-cli/tests/test_scancli.py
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
    AUTH = ["--username", "fossid", "--key", "example"]

    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/api.php"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        RECEIVED.clear()
        RESPONSES.clear()
        for name in ("SCAN_CODE", "SCAN_API_URL", "SCAN_API_USERNAME", "SCAN_API_KEY"):
            os.environ.pop(name, None)

    def run_cli(self, *argv, auth=True):
        args = list(argv)
        if auth:
            args = args + ["--url", self.url] + self.AUTH
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = scancli.main(args)
        return code, buffer.getvalue()

    def sent(self, index=0):
        return RECEIVED[index]["envelope"]


class TestEnvelope(ServerTestCase):
    def test_credentials_are_merged_into_data(self):
        RESPONSES["create"] = {"status": "1", "data": {"scan_code": "sc-1"}}
        code, _ = self.run_cli("scan", "create", "--scan-code", "sc-1")
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertEqual(
            self.sent(),
            {
                "group": "scans",
                "action": "create",
                "data": {"username": "fossid", "key": "example", "scan_code": "sc-1"},
            },
        )

    def test_extra_data_fields_ride_along(self):
        RESPONSES["create"] = {"status": "1"}
        self.run_cli(
            "scan", "create", "--scan-code", "sc-1",
            "--set", "scan_name=my scan",
            "--set", "git_repo_url=https://github.com/example/repo",
            "--set", "limit=100",
        )
        data = self.sent()["data"]
        self.assertEqual(data["scan_name"], "my scan")
        self.assertEqual(data["limit"], 100)
        self.assertEqual(data["username"], "fossid")

    def test_user_data_cannot_be_clobbered_by_credentials(self):
        # 자격증명이 먼저 깔리고 사용자 data 가 위에 덮인다.
        RESPONSES["create"] = {"status": "1"}
        self.run_cli("scan", "create", "--scan-code", "sc-1", "--set", "username=override")
        self.assertEqual(self.sent()["data"]["username"], "override")

    def test_key_file(self):
        path = os.path.join(os.path.dirname(__file__), "_key.tmp")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("secret-from-file\n")
        try:
            RESPONSES["create"] = {"status": "1"}
            self.run_cli(
                "scan", "create", "--scan-code", "sc-1",
                "--url", self.url, "--username", "fossid", "--key-file", path,
                auth=False,
            )
        finally:
            os.remove(path)
        self.assertEqual(self.sent()["data"]["key"], "secret-from-file")

    def test_missing_credentials_is_reported(self):
        code, _ = self.run_cli("scan", "create", "--scan-code", "sc-1", "--url", self.url, auth=False)
        self.assertEqual(code, scancli.EXIT_ERROR)
        self.assertEqual(RECEIVED, [])

    def test_env_credentials(self):
        os.environ["SCAN_API_URL"] = self.url
        os.environ["SCAN_API_USERNAME"] = "fossid"
        os.environ["SCAN_API_KEY"] = "env-key"
        RESPONSES["create"] = {"status": "1"}
        self.run_cli("scan", "create", "--scan-code", "sc-1", auth=False)
        self.assertEqual(self.sent()["data"]["key"], "env-key")

    def test_call_passes_arbitrary_action(self):
        RESPONSES["get_identified_licenses"] = {"status": "1", "data": {}}
        self.run_cli("scan", "call", "get_identified_licenses", "--scan-code", "sc-1")
        self.assertEqual(self.sent()["action"], "get_identified_licenses")
        self.assertEqual(self.sent()["data"]["scan_code"], "sc-1")

    def test_scan_code_field_can_be_renamed(self):
        RESPONSES["create"] = {"status": "1"}
        self.run_cli("scan", "create", "--scan-code", "sc-1", "--scan-code-field", "code")
        self.assertEqual(self.sent()["data"]["code"], "sc-1")


class TestScanCodeSources(ServerTestCase):
    def test_from_env(self):
        os.environ["SCAN_CODE"] = "sc-env"
        RESPONSES["create"] = {"status": "1"}
        self.run_cli("scan", "create")
        self.assertEqual(self.sent()["data"]["scan_code"], "sc-env")

    def test_from_file(self):
        path = os.path.join(os.path.dirname(__file__), "_code.tmp")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("  sc-file  \n")
        try:
            RESPONSES["create"] = {"status": "1"}
            self.run_cli("scan", "create", "--scan-code", "@" + path)
        finally:
            os.remove(path)
        self.assertEqual(self.sent()["data"]["scan_code"], "sc-file")

    def test_from_stdin(self):
        original = sys.stdin
        sys.stdin = io.StringIO("sc-stdin\n")
        try:
            RESPONSES["create"] = {"status": "1"}
            self.run_cli("scan", "create", "--scan-code", "-")
        finally:
            sys.stdin = original
        self.assertEqual(self.sent()["data"]["scan_code"], "sc-stdin")

    def test_flag_beats_env(self):
        os.environ["SCAN_CODE"] = "sc-env"
        RESPONSES["create"] = {"status": "1"}
        self.run_cli("scan", "create", "--scan-code", "sc-flag")
        self.assertEqual(self.sent()["data"]["scan_code"], "sc-flag")

    def test_missing_scan_code_is_reported(self):
        code, _ = self.run_cli("scan", "create")
        self.assertEqual(code, scancli.EXIT_ERROR)
        self.assertEqual(RECEIVED, [])


class TestSecretMasking(ServerTestCase):
    def test_dry_run_masks_key_and_sends_nothing(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = scancli.main(
                ["scan", "create", "--scan-code", "sc-1", "--dry-run", "--url", self.url] + self.AUTH
            )
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertEqual(RECEIVED, [])

    def test_mask_secrets_helper(self):
        masked = scancli.mask_secrets(
            {"username": "fossid", "key": "example", "nested": {"api_key": "x", "path": "/a"}}
        )
        self.assertEqual(masked["username"], "fossid")
        self.assertEqual(masked["key"], "***")
        self.assertEqual(masked["nested"]["api_key"], "***")
        self.assertEqual(masked["nested"]["path"], "/a")


class TestErrors(ServerTestCase):
    def test_top_level_status_zero_is_an_error(self):
        RESPONSES["create"] = {"status": "0", "error": "Scan code already exists"}
        code, _ = self.run_cli("scan", "create", "--scan-code", "sc-1")
        self.assertEqual(code, scancli.EXIT_ERROR)

    def test_status_one_is_success(self):
        RESPONSES["create"] = {"status": "1", "data": {}}
        code, _ = self.run_cli("scan", "create", "--scan-code", "sc-1")
        self.assertEqual(code, scancli.EXIT_OK)

    def test_message_only_error(self):
        RESPONSES["create"] = {"status": 0, "message": "invalid key"}
        code, _ = self.run_cli("scan", "create", "--scan-code", "sc-1")
        self.assertEqual(code, scancli.EXIT_ERROR)


class TestStatusAndRun(ServerTestCase):
    RESULTS = {
        "status": "1",
        "data": {
            "1": {"path": "/src/a.c", "component": "zlib", "version": "1.2.11",
                  "license_identifier": "Zlib", "match_type": "file"},
            "2": {"path": "/src/b.c", "component": "openssl", "version": "1.1.1",
                  "license_identifier": "Apache-2.0", "match_type": "partial"},
            "3": {"path": "/src/c.c", "component": "readline", "version": "8.1",
                  "license_identifier": "GPL-3.0-or-later", "match_type": "file"},
        },
    }

    def test_status_reads_inner_status_not_success_flag(self):
        RESPONSES["check_status"] = {
            "status": "1",
            "data": {"status": "RUNNING", "percentage_done": "42", "is_finished": "0"},
        }
        _, out = self.run_cli("scan", "status", "--scan-code", "sc-1")
        self.assertIn("running", out)
        self.assertIn("42", out)
        self.assertIn("in-progress", out)

    def test_run_full_lifecycle(self):
        RESPONSES["create"] = {"status": "1"}
        RESPONSES["run"] = {"status": "1"}
        RESPONSES["check_status"] = [
            {"status": "1", "data": {"status": "RUNNING", "is_finished": "0"}},
            {"status": "1", "data": {"status": "FINISHED", "is_finished": "1"}},
        ]
        RESPONSES["get_results"] = self.RESULTS

        code, out = self.run_cli("scan", "run", "--scan-code", "sc-1", "--interval", "0")
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertEqual(
            [r["envelope"]["action"] for r in RECEIVED],
            ["create", "run", "check_status", "check_status", "get_results"],
        )
        self.assertIn("zlib", out)
        self.assertIn("총 3건", out)

    def test_run_skip_create(self):
        RESPONSES["run"] = {"status": "1"}
        RESPONSES["check_status"] = {"status": "1", "data": {"is_finished": "1", "status": "FINISHED"}}
        RESPONSES["get_results"] = self.RESULTS
        self.run_cli("scan", "run", "--scan-code", "sc-1", "--interval", "0", "--skip-create")
        self.assertEqual([r["envelope"]["action"] for r in RECEIVED][0], "run")

    def test_run_status_type_is_sent(self):
        RESPONSES["run"] = {"status": "1"}
        RESPONSES["check_status"] = {"status": "1", "data": {"is_finished": "1"}}
        RESPONSES["get_results"] = self.RESULTS
        self.run_cli(
            "scan", "run", "--scan-code", "sc-1", "--interval", "0",
            "--skip-create", "--status-type", "SCAN",
        )
        status_call = next(r["envelope"] for r in RECEIVED if r["envelope"]["action"] == "check_status")
        self.assertEqual(status_call["data"]["type"], "SCAN")

    def test_run_fails_on_terminal_failure(self):
        RESPONSES["create"] = {"status": "1"}
        RESPONSES["run"] = {"status": "1"}
        RESPONSES["check_status"] = {"status": "1", "data": {"status": "FAILED"}}
        code, _ = self.run_cli("scan", "run", "--scan-code", "sc-1", "--interval", "0")
        self.assertEqual(code, scancli.EXIT_ERROR)


class TestReport(ServerTestCase):
    RESULTS = TestStatusAndRun.RESULTS

    def test_id_keyed_map_becomes_rows(self):
        RESPONSES["get_results"] = self.RESULTS
        code, out = self.run_cli("scan", "report", "--scan-code", "sc-1")
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertIn("COMPONENT", out)
        self.assertIn("GPL-3.0-or-later", out)
        self.assertIn("총 3건", out)

    def test_group_by(self):
        RESPONSES["get_results"] = self.RESULTS
        _, out = self.run_cli("scan", "report", "--scan-code", "sc-1", "--group-by", "match_type")
        self.assertIn("MATCH_TYPE", out)
        self.assertIn("file", out)
        self.assertIn("TOTAL", out)
        # file 2건이 partial 1건보다 먼저 나온다.
        self.assertLess(out.index("file"), out.index("partial"))

    def test_explicit_columns(self):
        RESPONSES["get_results"] = self.RESULTS
        _, out = self.run_cli(
            "scan", "report", "--scan-code", "sc-1", "--columns", "component,license_identifier"
        )
        self.assertIn("COMPONENT", out)
        self.assertNotIn("PATH", out)

    def test_csv(self):
        RESPONSES["get_results"] = self.RESULTS
        _, out = self.run_cli("scan", "report", "--scan-code", "sc-1", "--format", "csv")
        self.assertIn("component", out.splitlines()[0])

    def test_fail_if_over(self):
        RESPONSES["get_results"] = self.RESULTS
        code, _ = self.run_cli("scan", "report", "--scan-code", "sc-1", "--fail-if-over", "2")
        self.assertEqual(code, scancli.EXIT_THRESHOLD)

        code, _ = self.run_cli("scan", "report", "--scan-code", "sc-1", "--fail-if-over", "5")
        self.assertEqual(code, scancli.EXIT_OK)

    def test_fail_on_severity_when_present(self):
        RESPONSES["get_results"] = {
            "status": "1",
            "data": {
                "1": {"title": "CVE-2021-1", "severity": "high", "component": "zlib"},
                "2": {"title": "CVE-2021-2", "severity": "low", "component": "zlib"},
            },
        }
        code, out = self.run_cli("scan", "report", "--scan-code", "sc-1", "--fail-on", "high")
        self.assertEqual(code, scancli.EXIT_THRESHOLD)
        self.assertIn("high=1", out)

    def test_fail_on_ignored_when_no_severity_field(self):
        RESPONSES["get_results"] = self.RESULTS
        code, _ = self.run_cli("scan", "report", "--scan-code", "sc-1", "--fail-on", "high")
        self.assertEqual(code, scancli.EXIT_OK)

    def test_empty_results(self):
        RESPONSES["get_results"] = {"status": "1", "data": []}
        code, out = self.run_cli("scan", "report", "--scan-code", "sc-1")
        self.assertEqual(code, scancli.EXIT_OK)
        self.assertIn("결과 없음", out)


class TestPureFunctions(unittest.TestCase):
    def test_extract_rows_from_id_map(self):
        rows = scancli.extract_rows({"data": {"7": {"path": "/a"}, "8": {"path": "/b"}}})
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["id"] for row in rows}, {"7", "8"})

    def test_extract_rows_from_list(self):
        rows = scancli.extract_rows({"data": [{"path": "/a"}]})
        self.assertEqual(rows, [{"path": "/a"}])

    def test_extract_rows_from_named_collection(self):
        rows = scancli.extract_rows({"data": {"licenses": [{"spdx_id": "MIT"}]}})
        self.assertEqual(rows, [{"spdx_id": "MIT"}])

    def test_extract_status_ignores_top_level_success_flag(self):
        payload = {"status": "1", "data": {"status": "RUNNING"}}
        self.assertEqual(scancli.extract_status(payload), "running")

    def test_is_finished(self):
        self.assertIs(scancli.is_finished({"data": {"is_finished": "1"}}), True)
        self.assertIs(scancli.is_finished({"data": {"is_finished": "0"}}), False)
        self.assertIsNone(scancli.is_finished({"data": {}}))

    def test_normalize_severity(self):
        self.assertEqual(scancli.normalize_severity("CRITICAL"), "critical")
        self.assertEqual(scancli.normalize_severity("moderate"), "medium")
        self.assertEqual(scancli.normalize_severity(9.8), "critical")
        self.assertEqual(scancli.normalize_severity("7.5"), "high")
        self.assertEqual(scancli.normalize_severity(None), "unknown")

    def test_severity_of_returns_none_without_field(self):
        self.assertIsNone(scancli.severity_of({"path": "/a"}))
        self.assertEqual(scancli.severity_of({"severity": "high"}), "high")

    def test_auto_columns_prefers_known_names(self):
        rows = [{"zzz": 1, "component": "a", "path": "/x", "version": "1"}]
        columns = scancli.auto_columns(rows)
        self.assertEqual(columns[:3], ["component", "version", "path"])

    def test_auto_columns_skips_nested_values(self):
        rows = [{"component": "a", "nested": {"x": 1}}]
        self.assertNotIn("nested", scancli.auto_columns(rows))

    def test_resolve_scan_code_rejects_blank(self):
        with self.assertRaises(scancli.CliError):
            scancli.resolve_scan_code("   ")

    def test_coerce(self):
        self.assertIs(scancli._coerce("true"), True)
        self.assertEqual(scancli._coerce("3"), 3)
        self.assertEqual(scancli._coerce('["a"]'), ["a"])
        self.assertEqual(scancli._coerce("scan_code_001"), "scan_code_001")
        # 쉼표가 든 값은 문자열로 유지된다(경로/라이선스 표현식 보호).
        self.assertEqual(scancli._coerce("MIT, Apache-2.0"), "MIT, Apache-2.0")


if __name__ == "__main__":
    unittest.main()
