"""Rule Loader + Static Analyzer.

sss/rules/ 패키지 아래의 모든 모듈을 자동으로 import 하여
Rule 서브클래스를 발견하고, 수집된 파일에 대해 순차 실행한다.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from pathlib import Path

import sss.rules
from sss.collector import collect
from sss.models import SEVERITY_ORDER, Finding, Rule


def load_rules() -> list[Rule]:
    """rules 패키지의 모든 Rule 서브클래스를 인스턴스화하여 반환한다."""
    rules: list[Rule] = []
    seen_ids: set[str] = set()
    for module_info in pkgutil.iter_modules(sss.rules.__path__):
        module = importlib.import_module(f"sss.rules.{module_info.name}")
        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if (
                isinstance(attr, type)
                and issubclass(attr, Rule)
                and attr is not Rule
                and not attr_name.startswith("_")
                # 다른 모듈에서 import 된 클래스는 중복 로드하지 않는다
                and attr.__module__ == module.__name__
            ):
                rule = attr()
                if rule.id in seen_ids:
                    raise ValueError(f"duplicate rule id: {rule.id}")
                seen_ids.add(rule.id)
                rules.append(rule)
    rules.sort(key=lambda r: r.id)
    return rules


@dataclass
class ScanResult:
    root: str
    total_files: int
    total_rules: int
    findings: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def severity_counts(self) -> dict[str, int]:
        counts = {sev: 0 for sev in SEVERITY_ORDER}
        for finding in self.findings:
            counts[finding.severity] += 1
        return counts

    @property
    def rule_counts(self) -> dict[str, int]:
        """rule_id 별 탐지 건수 (건수 내림차순)."""
        counts: dict[str, int] = {}
        for finding in self.findings:
            counts[finding.rule_id] = counts.get(finding.rule_id, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


class Scanner:
    def __init__(self, rules: list[Rule] | None = None) -> None:
        self.rules = rules if rules is not None else load_rules()

    def scan(self, root: Path, extra_excludes: set[str] | None = None) -> ScanResult:
        sources = collect(root, extra_excludes)
        result = ScanResult(
            root=str(root), total_files=len(sources), total_rules=len(self.rules)
        )
        for source in sources:
            for rule in self.rules:
                if not rule.applies_to(source):
                    continue
                try:
                    result.findings.extend(rule.detect(source))
                except Exception as exc:  # 개별 Rule 오류가 전체 스캔을 막지 않도록
                    result.errors.append(
                        f"{rule.id} failed on {source.display_path}: {exc}"
                    )
        result.findings.sort(
            key=lambda f: (-SEVERITY_ORDER[f.severity], f.file, f.line, f.rule_id)
        )
        return result
