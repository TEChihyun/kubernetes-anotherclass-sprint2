"""CLI 진입점. CI/CD 연동을 위해 --fail-on 임계값과 종료코드를 제공한다.

종료코드: 0 = 통과, 1 = 임계값 이상 취약점 존재, 2 = 실행 오류
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sss import __version__
from sss.engine import Scanner, load_rules
from sss.models import SEVERITY_ORDER
from sss.report import render_console, render_html, render_json, render_markdown

_FORMATS = ("console", "json", "markdown", "html")
_FORMAT_EXT = {"json": "report.json", "markdown": "report.md", "html": "report.html"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sss",
        description="Secure Static Scanner — OWASP Top10 / Type Casting 정적 진단",
    )
    parser.add_argument("path", nargs="?", default=".", help="진단 대상 디렉터리 또는 파일")
    parser.add_argument(
        "-f", "--format", action="append", choices=_FORMATS, dest="formats",
        help="출력 형식 (여러 번 지정 가능, 기본: console)",
    )
    parser.add_argument(
        "-o", "--output-dir", default="sss-report",
        help="json/markdown/html 리포트 저장 디렉터리 (기본: sss-report)",
    )
    parser.add_argument(
        "--fail-on", default="high",
        choices=["high", "medium", "low", "any", "never"],
        help="이 심각도 이상 발견 시 종료코드 1 (기본: high)",
    )
    parser.add_argument(
        "--exclude", action="append", default=[],
        help="제외할 디렉터리 이름 (여러 번 지정 가능)",
    )
    parser.add_argument(
        "--rule", action="append", default=[], dest="rule_filters",
        help="지정한 Rule ID 만 실행 (예: --rule SSC-A03-001). "
        "'-' 접두어로 제외 (예: --rule -SSC-A01-002)",
    )
    parser.add_argument("--no-color", action="store_true", help="콘솔 색상 비활성화")
    parser.add_argument("--list-rules", action="store_true", help="로드된 Rule 목록 출력")
    parser.add_argument("--version", action="version", version=f"sss {__version__}")
    return parser


def _filter_rules(rules, filters: list[str]):
    includes = {f.upper() for f in filters if not f.startswith("-")}
    excludes = {f[1:].upper() for f in filters if f.startswith("-")}
    selected = []
    for rule in rules:
        if includes and rule.id.upper() not in includes:
            continue
        if rule.id.upper() in excludes:
            continue
        selected.append(rule)
    return selected


def _should_fail(result, threshold: str) -> bool:
    if threshold == "never":
        return False
    minimum = {"any": 0, "low": 1, "medium": 2, "high": 3}[threshold]
    return any(SEVERITY_ORDER[f.severity] >= minimum for f in result.findings)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        rules = _filter_rules(load_rules(), args.rule_filters)
    except Exception as exc:
        print(f"Rule 로딩 실패: {exc}", file=sys.stderr)
        return 2

    if args.list_rules:
        for rule in rules:
            langs = ",".join(sorted(rule.languages)) if rule.languages else "all"
            print(f"{rule.id:14} {rule.severity:6} [{langs}] {rule.name} ({rule.cwe})")
        print(f"\n총 {len(rules)}개 Rule")
        return 0

    root = Path(args.path)
    if not root.exists():
        print(f"경로를 찾을 수 없습니다: {root}", file=sys.stderr)
        return 2

    result = Scanner(rules).scan(root, set(args.exclude))

    formats = args.formats or ["console"]
    if "console" in formats:
        color = False if args.no_color else None
        print(render_console(result, color))

    file_renderers = {"json": render_json, "markdown": render_markdown, "html": render_html}
    output_dir = Path(args.output_dir)
    for fmt in formats:
        if fmt == "console":
            continue
        output_dir.mkdir(parents=True, exist_ok=True)
        target = output_dir / _FORMAT_EXT[fmt]
        target.write_text(file_renderers[fmt](result), encoding="utf-8")
        print(f"[리포트 저장] {target}", file=sys.stderr)

    return 1 if _should_fail(result, args.fail_on) else 0


if __name__ == "__main__":
    raise SystemExit(main())
