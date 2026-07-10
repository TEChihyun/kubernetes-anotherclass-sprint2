"""Report Generator — Console / JSON / Markdown / HTML(대시보드)."""

from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timezone

from sss.engine import ScanResult
from sss.models import SEVERITIES

# ── Console ──────────────────────────────────────────────────────────────

_ANSI = {
    "HIGH": "\x1b[31;1m",  # bold red
    "MEDIUM": "\x1b[33;1m",  # bold yellow
    "LOW": "\x1b[36m",  # cyan
    "INFO": "\x1b[2m",  # dim
    "reset": "\x1b[0m",
    "dim": "\x1b[2m",
    "bold": "\x1b[1m",
}


def render_console(result: ScanResult, color: bool | None = None) -> str:
    if color is None:
        color = sys.stdout.isatty()

    def paint(text: str, key: str) -> str:
        return f"{_ANSI[key]}{text}{_ANSI['reset']}" if color else text

    line = "-" * 60
    out: list[str] = []
    for f in result.findings:
        out.append(line)
        out.append(f"{paint(f.rule_id, 'bold')}  {paint(f.severity, f.severity)}  {f.rule_name}")
        out.append(f"File           {f.file}")
        out.append(f"Line           {f.line}")
        if f.code:
            out.append(f"Code           {f.code}")
        if f.cwe:
            out.append(f"CWE            {f.cwe}")
        out.append(f"Description    {f.description}")
        out.append(f"Recommendation {f.recommendation}")
    out.append(line)
    counts = result.severity_counts
    summary = "  ".join(
        paint(f"{sev} {counts[sev]}", sev) for sev in SEVERITIES if counts[sev]
    ) or "취약점 없음"
    out.append(
        f"총 파일 {result.total_files} | Rule {result.total_rules} | "
        f"취약점 {len(result.findings)}  [{summary}]"
    )
    for err in result.errors:
        out.append(paint(f"[rule error] {err}", "dim"))
    return "\n".join(out)


# ── JSON ─────────────────────────────────────────────────────────────────


def render_json(result: ScanResult) -> str:
    payload = {
        "tool": "Secure Static Scanner",
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "root": result.root,
        "summary": {
            "total_files": result.total_files,
            "total_rules": result.total_rules,
            "total_findings": len(result.findings),
            "severity_counts": result.severity_counts,
        },
        "findings": [f.to_dict() for f in result.findings],
        "errors": result.errors,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


# ── Markdown ─────────────────────────────────────────────────────────────


def render_markdown(result: ScanResult) -> str:
    counts = result.severity_counts
    out = [
        "# Static Scan Result",
        "",
        f"- 스캔 대상: `{result.root}`",
        f"- 총 파일: **{result.total_files}**",
        f"- 적용 Rule: **{result.total_rules}**",
        f"- 취약점: **{len(result.findings)}** "
        f"(High {counts['HIGH']} / Medium {counts['MEDIUM']} / "
        f"Low {counts['LOW']} / Info {counts['INFO']})",
        "",
    ]
    if not result.findings:
        out.append("취약점이 발견되지 않았습니다. ✅")
        return "\n".join(out)

    out += [
        "| Severity | Rule | CWE | File | Line | 설명 |",
        "|---|---|---|---|---:|---|",
    ]
    for f in result.findings:
        out.append(
            f"| {f.severity} | {f.rule_id} {f.rule_name} | {f.cwe} "
            f"| `{f.file}` | {f.line} | {f.description} |"
        )
    out.append("")
    out.append("## 상세")
    for f in result.findings:
        out += [
            "",
            "----------------------------",
            "",
            f"### {f.rule_name} ({f.rule_id})",
            "",
            f"- **Severity**: {f.severity}",
            f"- **CWE**: {f.cwe}",
            f"- **File**: `{f.file}`",
            f"- **Line**: {f.line}",
        ]
        if f.code:
            out += ["", "```", f.code, "```"]
        out += [
            "",
            f"**Description** — {f.description}",
            "",
            f"**Recommendation** — {f.recommendation}",
        ]
    if result.errors:
        out += ["", "## Rule 실행 오류", ""] + [f"- {e}" for e in result.errors]
    return "\n".join(out)


# ── HTML 대시보드 ─────────────────────────────────────────────────────────
# 색상: 검증된 기본 팔레트 (status: HIGH=critical, MEDIUM=serious, LOW=warning,
# INFO=muted / 바 차트 단일 hue=blue). 라이트/다크 모두 지정.

_SEV_COLOR = {
    "HIGH": "var(--sev-high)",
    "MEDIUM": "var(--sev-medium)",
    "LOW": "var(--sev-low)",
    "INFO": "var(--sev-info)",
}

_CSS = """
:root {
  --surface: #fcfcfb; --page: #f9f9f7;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --border: rgba(11,11,11,.10);
  --bar: #2a78d6;
  --sev-high: #d03b3b; --sev-medium: #ec835a; --sev-low: #fab219; --sev-info: #898781;
}
@media (prefers-color-scheme: dark) {
  :root {
    --surface: #1a1a19; --page: #0d0d0d;
    --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --border: rgba(255,255,255,.10);
    --bar: #3987e5;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
.wrap { max-width: 1100px; margin: 0 auto; padding: 24px 20px 60px; }
h1 { font-size: 22px; margin: 0 0 4px; }
.meta { color: var(--ink-2); font-size: 13px; margin-bottom: 20px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px,1fr));
  gap: 12px; margin-bottom: 20px; }
.tile { background: var(--surface); border: 1px solid var(--border);
  border-radius: 10px; padding: 14px 16px; }
.tile .k { font-size: 12px; color: var(--ink-2); }
.tile .v { font-size: 26px; font-weight: 650; margin-top: 2px; }
.tile .dot { display:inline-block; width:10px; height:10px; border-radius:50%;
  margin-right:6px; vertical-align: 1px; }
.charts { display: grid; grid-template-columns: 320px 1fr; gap: 12px;
  margin-bottom: 20px; }
@media (max-width: 760px) { .charts { grid-template-columns: 1fr; } }
.card { background: var(--surface); border: 1px solid var(--border);
  border-radius: 10px; padding: 16px; overflow-x: auto; }
.card h2 { font-size: 14px; margin: 0 0 12px; color: var(--ink-2); font-weight: 600; }
.donut-wrap { display: flex; align-items: center; gap: 18px; }
.legend { font-size: 13px; }
.legend div { margin: 4px 0; }
.legend .dot { display:inline-block; width:10px; height:10px; border-radius:50%;
  margin-right:7px; }
.legend .n { color: var(--ink-2); margin-left: 6px;
  font-variant-numeric: tabular-nums; }
.hbar { display: grid; grid-template-columns: 220px 1fr 44px; align-items: center;
  gap: 10px; padding: 5px 0; font-size: 13px; border-radius: 6px; }
.hbar:hover { background: var(--grid); }
.hbar .label { color: var(--ink-2); white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.hbar .track { height: 14px; }
.hbar .fill { height: 100%; background: var(--bar);
  border-radius: 0 4px 4px 0; min-width: 2px; }
.hbar .val { text-align: right; color: var(--ink);
  font-variant-numeric: tabular-nums; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; color: var(--muted); font-weight: 600; font-size: 12px;
  border-bottom: 1px solid var(--grid); padding: 8px 10px; }
td { border-bottom: 1px solid var(--grid); padding: 8px 10px; vertical-align: top; }
tr.row:hover td { background: var(--grid); }
.chip { display: inline-flex; align-items: center; gap: 6px; font-weight: 600;
  font-size: 12px; white-space: nowrap; }
.chip .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
details { margin-top: 6px; }
summary { cursor: pointer; color: var(--ink-2); font-size: 12px; }
pre { background: var(--page); border: 1px solid var(--grid); border-radius: 6px;
  padding: 8px 10px; margin: 6px 0 0; overflow-x: auto; font-size: 12px; }
.reco { color: var(--ink-2); font-size: 12px; margin-top: 6px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px; }
.empty { color: var(--ink-2); padding: 30px 0; text-align: center; }
"""


def _donut_svg(counts: dict[str, int]) -> str:
    """심각도 분포 도넛 (SVG stroke-dasharray, 세그먼트 사이 2px 갭)."""
    total = sum(counts.values())
    if total == 0:
        return '<div class="empty">데이터 없음</div>'
    radius, stroke = 60, 22
    circumference = 2 * 3.141592653589793 * radius
    gap = 2.0 if sum(1 for v in counts.values() if v) > 1 else 0.0
    segments = []
    offset = 0.0
    for sev in SEVERITIES:
        value = counts[sev]
        if not value:
            continue
        length = circumference * value / total
        dash = max(length - gap, 0.5)
        segments.append(
            f'<circle r="{radius}" cx="75" cy="75" fill="none" '
            f'stroke="{_SEV_COLOR[sev]}" stroke-width="{stroke}" '
            f'stroke-dasharray="{dash:.2f} {circumference - dash:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 75 75)"><title>{sev}: {value}</title></circle>'
        )
        offset += length
    return (
        '<svg width="150" height="150" viewBox="0 0 150 150" role="img" '
        f'aria-label="심각도 분포">{"".join(segments)}'
        f'<text x="75" y="71" text-anchor="middle" fill="var(--ink)" '
        f'font-size="26" font-weight="650">{total}</text>'
        f'<text x="75" y="90" text-anchor="middle" fill="var(--ink-2)" '
        f'font-size="11">findings</text></svg>'
    )


def render_html(result: ScanResult) -> str:
    counts = result.severity_counts
    total = len(result.findings)
    esc = html.escape

    # 룰별 바 차트 (건수 내림차순, 단일 hue)
    rule_names = {f.rule_id: f.rule_name for f in result.findings}
    max_count = max(result.rule_counts.values(), default=1)
    bars = "".join(
        f'<div class="hbar" title="{esc(rule_id)} {esc(rule_names[rule_id])}: {count}건">'
        f'<span class="label">{esc(rule_id)} · {esc(rule_names[rule_id])}</span>'
        f'<span class="track"><span class="fill" '
        f'style="width:{count / max_count * 100:.1f}%"></span></span>'
        f'<span class="val">{count}</span></div>'
        for rule_id, count in result.rule_counts.items()
    ) or '<div class="empty">데이터 없음</div>'

    legend = "".join(
        f'<div><span class="dot" style="background:{_SEV_COLOR[sev]}"></span>'
        f'{sev}<span class="n">{counts[sev]}</span></div>'
        for sev in SEVERITIES
    )

    rows = []
    for f in result.findings:
        detail = ""
        if f.code:
            detail = (
                f"<details><summary>코드 보기</summary>"
                f"<pre>{esc(f.code)}</pre>"
                f'<div class="reco">💡 {esc(f.recommendation)}</div></details>'
            )
        rows.append(
            f'<tr class="row">'
            f'<td><span class="chip"><span class="dot" '
            f'style="background:{_SEV_COLOR[f.severity]}"></span>{f.severity}</span></td>'
            f'<td><span class="mono">{esc(f.rule_id)}</span><br>{esc(f.rule_name)}</td>'
            f"<td>{esc(f.cwe)}</td>"
            f'<td class="mono">{esc(f.file)}:{f.line}</td>'
            f"<td>{esc(f.description)}{detail}</td></tr>"
        )
    table = (
        "<table><thead><tr><th>Severity</th><th>Rule</th><th>CWE</th>"
        "<th>위치</th><th>설명</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table>'
        if rows
        else '<div class="empty">취약점이 발견되지 않았습니다 ✅</div>'
    )

    scanned_at = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    tiles = (
        f'<div class="tile"><div class="k">총 파일</div><div class="v">{result.total_files}</div></div>'
        f'<div class="tile"><div class="k">적용 Rule</div><div class="v">{result.total_rules}</div></div>'
        f'<div class="tile"><div class="k">취약점</div><div class="v">{total}</div></div>'
        + "".join(
            f'<div class="tile"><div class="k"><span class="dot" '
            f'style="background:{_SEV_COLOR[sev]}"></span>{sev}</div>'
            f'<div class="v">{counts[sev]}</div></div>'
            for sev in ("HIGH", "MEDIUM", "LOW")
        )
    )

    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Secure Static Scanner Report</title>
<style>{_CSS}</style></head>
<body><div class="wrap">
<h1>Secure Static Scanner Report</h1>
<div class="meta">대상 <span class="mono">{esc(result.root)}</span> · {scanned_at}</div>
<div class="tiles">{tiles}</div>
<div class="charts">
  <div class="card"><h2>심각도 분포</h2>
    <div class="donut-wrap">{_donut_svg(counts)}<div class="legend">{legend}</div></div>
  </div>
  <div class="card"><h2>Rule 별 탐지 건수</h2>{bars}</div>
</div>
<div class="card"><h2>취약점 목록 ({total}건)</h2>{table}</div>
</div></body></html>
"""
