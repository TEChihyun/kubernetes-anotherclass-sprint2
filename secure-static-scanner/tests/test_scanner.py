"""스캐너 스모크 테스트: python3 -m unittest discover -s tests -v"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sss.collector import collect, strip_comments  # noqa: E402
from sss.engine import Scanner, load_rules  # noqa: E402
from sss.report import render_html, render_json, render_markdown  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


class RuleLoadingTest(unittest.TestCase):
    def test_rules_load_without_duplicates(self):
        rules = load_rules()
        self.assertGreaterEqual(len(rules), 30)
        ids = [r.id for r in rules]
        self.assertEqual(len(ids), len(set(ids)))


class CommentStrippingTest(unittest.TestCase):
    def test_comment_removed_but_string_kept(self):
        code = 'x = call("http://a"); // system("rm")\n/* gets(buf) */\n'
        stripped = strip_comments(code, "c")
        self.assertNotIn("system", stripped)
        self.assertNotIn("gets", stripped)
        self.assertIn('"http://a"', stripped)  # 문자열 내 // 는 주석 아님
        self.assertEqual(code.count("\n"), stripped.count("\n"))  # 라인 수 보존


class DetectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = Scanner().scan(SAMPLES)

    def _rule_hits(self, rule_id: str) -> int:
        return sum(1 for f in self.result.findings if f.rule_id == rule_id)

    def test_sample_scan_finds_expected_rules(self):
        for rule_id in [
            "SSC-A02-001",  # MD5
            "SSC-A03-001",  # SQL Injection
            "SSC-A03-002",  # Command Injection
            "SSC-A06-001",  # log4j-core 2.14.1
            "SSC-A08-001",  # 역직렬화
            "SSC-A09-001",  # 빈 catch
            "SSC-TC-101",   # 축소 변환
            "SSC-TC-103",   # unsigned 음수
            "SSC-TC-105",   # reinterpret_cast
            "SSC-TC-201",   # 다운캐스팅
        ]:
            self.assertGreater(self._rule_hits(rule_id), 0, rule_id)

    def test_safe_dependency_not_flagged(self):
        # pom.xml 의 log4j-api 2.20.0 은 미탐지여야 한다
        hits = [
            f for f in self.result.findings
            if f.rule_id == "SSC-A06-001" and "log4j-api" in f.description
        ]
        self.assertEqual(hits, [])

    def test_reports_render(self):
        self.assertIn('"total_findings"', render_json(self.result))
        self.assertIn("# Static Scan Result", render_markdown(self.result))
        self.assertIn("<title>Secure Static Scanner Report</title>", render_html(self.result))


class SuppressionTest(unittest.TestCase):
    def test_ignore_marker_suppresses_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.c"
            path.write_text(
                "void f(){\n"
                "  system(cmd); /* sss:ignore */\n"
                "  system(cmd);\n"
                "}\n"
            )
            result = Scanner().scan(Path(tmp))
            cmd_hits = [f for f in result.findings if f.rule_id == "SSC-A03-002"]
            self.assertEqual(len(cmd_hits), 1)
            self.assertEqual(cmd_hits[0].line, 3)


class CollectorTest(unittest.TestCase):
    def test_excluded_directories_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "node_modules").mkdir()
            (Path(tmp) / "node_modules" / "x.c").write_text("int main(){}")
            (Path(tmp) / "y.c").write_text("int main(){}")
            sources = collect(Path(tmp))
            self.assertEqual([s.path.name for s in sources], ["y.c"])


if __name__ == "__main__":
    unittest.main()
