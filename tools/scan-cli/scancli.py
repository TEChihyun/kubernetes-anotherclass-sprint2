#!/usr/bin/env python3
"""scancli - {"group": "scans", "action": ..., "data": {...}} 형태의 단일 엔드포인트 API를
감싸서 스캔을 생성하고 결과를 분석하는 CLI.

표준 라이브러리만 사용하므로 python3 만 있으면 그대로 실행된다.

    ./scancli.py scan create --set target=https://example.com --wait
    ./scancli.py scan status <scan-id>
    ./scancli.py scan report <scan-id> --format table --fail-on high

엔드포인트/인증/액션 이름은 모두 설정으로 분리되어 있다(README 참고).
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

__version__ = "0.1.0"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_THRESHOLD = 3

GROUP = "scans"

# 심각도 정규화 표. 낮을수록 심각하지 않다.
SEVERITY_ORDER = {
    "info": 0,
    "informational": 0,
    "none": 0,
    "note": 0,
    "unknown": 1,
    "low": 2,
    "minor": 2,
    "medium": 3,
    "moderate": 3,
    "warning": 3,
    "high": 4,
    "major": 4,
    "error": 4,
    "critical": 5,
    "blocker": 5,
    "fatal": 5,
}
SEVERITY_LABELS = ["info", "unknown", "low", "medium", "high", "critical"]

# 응답 스키마를 아직 모르므로, 흔히 쓰이는 키 이름을 순서대로 찾아본다.
# 실제 스펙을 받으면 이 목록만 좁히면 된다.
ID_KEYS = ("id", "scan_id", "scanId", "scanID", "uuid", "_id", "key")
STATUS_KEYS = ("status", "state", "scan_status", "scanStatus", "phase")
FINDINGS_KEYS = (
    "findings",
    "results",
    "vulnerabilities",
    "vulns",
    "issues",
    "alerts",
    "detections",
    "items",
)
SEVERITY_KEYS = ("severity", "level", "risk", "risk_level", "riskLevel", "priority")
TITLE_KEYS = ("title", "name", "rule", "rule_name", "ruleName", "check", "message", "summary")
TARGET_KEYS = ("target", "resource", "location", "path", "file", "url", "host", "component")
DESCRIPTION_KEYS = ("description", "detail", "details", "remediation", "advice", "message")

# 응답 본문이 봉투(envelope)로 한 번 더 감싸여 오는 경우를 벗겨낸다.
UNWRAP_KEYS = ("data", "result", "results", "payload", "body", "response", "scan")

TERMINAL_OK = {"completed", "complete", "done", "finished", "success", "succeeded", "passed"}
TERMINAL_FAIL = {"failed", "failure", "error", "errored", "cancelled", "canceled", "aborted", "timeout"}


class CliError(Exception):
    """사용자에게 그대로 보여줄 오류."""


class ApiError(CliError):
    def __init__(self, message: str, status: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status = status
        self.body = body


# --------------------------------------------------------------------------- #
# 설정
# --------------------------------------------------------------------------- #


@dataclass
class Config:
    """CLI 플래그 > 환경변수 > 설정 파일 > 기본값 순으로 결정된다."""

    url: str = ""
    token: str = ""
    auth_header: str = "Authorization"
    auth_scheme: str = "Bearer"
    ca_bundle: str = ""
    timeout: float = 30.0
    retries: int = 3
    action_create: str = "create"
    action_get: str = "get"
    action_list: str = "list"
    extra_headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, args: argparse.Namespace) -> "Config":
        cfg = cls()
        for source in (_config_file_values(args.config), _env_values()):
            for key, value in source.items():
                if hasattr(cfg, key) and value not in (None, ""):
                    setattr(cfg, key, value)

        for key in ("url", "token", "timeout", "retries"):
            value = getattr(args, key, None)
            if value not in (None, ""):
                setattr(cfg, key, value)

        cfg.timeout = float(cfg.timeout)
        cfg.retries = int(cfg.retries)
        for name, value in getattr(args, "header", None) or []:
            cfg.extra_headers[name] = value
        return cfg

    def require_url(self) -> str:
        if not self.url:
            raise CliError(
                "API 엔드포인트가 없습니다. --url 또는 SCAN_API_URL 환경변수를 설정하세요."
            )
        return self.url


_ENV_MAP = {
    "SCAN_API_URL": "url",
    "SCAN_API_TOKEN": "token",
    "SCAN_API_AUTH_HEADER": "auth_header",
    "SCAN_API_AUTH_SCHEME": "auth_scheme",
    "SCAN_API_CA_BUNDLE": "ca_bundle",
    "SCAN_API_TIMEOUT": "timeout",
    "SCAN_API_RETRIES": "retries",
    "SCAN_ACTION_CREATE": "action_create",
    "SCAN_ACTION_GET": "action_get",
    "SCAN_ACTION_LIST": "action_list",
}


def _env_values() -> dict[str, Any]:
    return {field_name: os.environ[env] for env, field_name in _ENV_MAP.items() if os.environ.get(env)}


def _config_file_values(explicit: str | None) -> dict[str, Any]:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    else:
        candidates.append(os.path.join(os.getcwd(), "scancli.json"))
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        candidates.append(os.path.join(xdg, "scancli", "config.json"))

    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as handle:
                    loaded = json.load(handle)
            except (OSError, json.JSONDecodeError) as exc:
                raise CliError(f"설정 파일을 읽을 수 없습니다 ({path}): {exc}") from exc
            if not isinstance(loaded, dict):
                raise CliError(f"설정 파일은 JSON 객체여야 합니다: {path}")
            return loaded
        if explicit:
            raise CliError(f"설정 파일이 없습니다: {path}")
    return {}


# --------------------------------------------------------------------------- #
# API 클라이언트
# --------------------------------------------------------------------------- #


class ApiClient:
    def __init__(self, config: Config, *, verbose: bool = False, dry_run: bool = False):
        self.config = config
        self.verbose = verbose
        self.dry_run = dry_run

    def call(self, action: str, data: dict[str, Any] | None = None) -> Any:
        """{"group": "scans", "action": action, "data": data} 를 POST 한다."""
        envelope = {"group": GROUP, "action": action, "data": data or {}}
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")

        if self.dry_run:
            _eprint("[dry-run] POST " + (self.config.url or "<url 미설정>"))
            _eprint(json.dumps(envelope, ensure_ascii=False, indent=2))
            return {}

        url = self.config.require_url()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"scancli/{__version__}",
        }
        if self.config.token:
            value = self.config.token
            if self.config.auth_scheme:
                value = f"{self.config.auth_scheme} {value}"
            headers[self.config.auth_header] = value
        headers.update(self.config.extra_headers)

        if self.verbose:
            _eprint(f"POST {url}")
            _eprint(json.dumps(envelope, ensure_ascii=False, indent=2))

        raw = self._send(url, body, headers)
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(f"JSON 응답이 아닙니다: {exc}", body=raw[:2000]) from exc

        if self.verbose:
            _eprint(json.dumps(parsed, ensure_ascii=False, indent=2)[:4000])
        _raise_for_api_error(parsed)
        return parsed

    def _send(self, url: str, body: bytes, headers: dict[str, str]) -> str:
        context = None
        if self.config.ca_bundle:
            context = ssl.create_default_context(cafile=self.config.ca_bundle)

        last: Exception | None = None
        for attempt in range(self.config.retries + 1):
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.config.timeout, context=context) as response:
                    return response.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.config.retries:
                    last = exc
                    _sleep_backoff(attempt, exc.headers.get("Retry-After"))
                    continue
                raise ApiError(
                    f"API 오류 HTTP {exc.code}: {_shorten(detail, 500)}", status=exc.code, body=detail
                ) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < self.config.retries:
                    last = exc
                    _sleep_backoff(attempt, None)
                    continue
                raise ApiError(f"API 요청 실패: {exc}") from exc
        raise ApiError(f"API 요청 실패: {last}")


def _sleep_backoff(attempt: int, retry_after: str | None) -> None:
    delay = 2.0 * (2**attempt)
    if retry_after:
        try:
            delay = max(delay, float(retry_after))
        except ValueError:
            pass
    _eprint(f"재시도 대기 {delay:.0f}s ...")
    time.sleep(delay)


def _raise_for_api_error(payload: Any) -> None:
    """{"success": false} / {"error": ...} 형태의 애플리케이션 레벨 오류를 잡는다."""
    if not isinstance(payload, dict):
        return
    for key in ("success", "ok"):
        if payload.get(key) is False:
            raise ApiError(f"API가 실패를 반환했습니다: {_shorten(json.dumps(payload, ensure_ascii=False), 500)}")
    error = payload.get("error") or payload.get("errors")
    if error:
        if isinstance(error, dict):
            message = error.get("message") or json.dumps(error, ensure_ascii=False)
        elif isinstance(error, list):
            message = "; ".join(str(item) for item in error)
        else:
            message = str(error)
        raise ApiError(f"API 오류: {message}")


# --------------------------------------------------------------------------- #
# 응답 해석 (스펙 확정 전까지는 관대하게 탐색한다)
# --------------------------------------------------------------------------- #


def unwrap(payload: Any) -> Any:
    """{"data": {...}} 처럼 한 겹 더 감싼 응답을 벗겨낸다."""
    current = payload
    for _ in range(5):
        if not isinstance(current, dict):
            return current
        keys = [key for key in UNWRAP_KEYS if key in current]
        # 벗겨낼 키 하나만 의미 있는 값으로 들어있는 경우에만 진행한다.
        if len(keys) != 1:
            return current
        inner = current[keys[0]]
        if not isinstance(inner, (dict, list)):
            return current
        current = inner
    return current


def first_value(obj: Any, keys: Sequence[str]) -> Any:
    if not isinstance(obj, dict):
        return None
    for key in keys:
        if key in obj and obj[key] not in (None, ""):
            return obj[key]
    return None


def deep_first_value(obj: Any, keys: Sequence[str], depth: int = 4) -> Any:
    """중첩된 객체 안에서 keys 중 하나를 너비 우선으로 찾는다."""
    queue: list[tuple[Any, int]] = [(obj, 0)]
    while queue:
        current, level = queue.pop(0)
        found = first_value(current, keys)
        if found is not None:
            return found
        if level >= depth:
            continue
        if isinstance(current, dict):
            queue.extend((value, level + 1) for value in current.values())
        elif isinstance(current, list):
            queue.extend((value, level + 1) for value in current[:20])
    return None


def extract_scan_id(payload: Any) -> str | None:
    value = deep_first_value(unwrap(payload), ID_KEYS)
    return str(value) if value is not None else None


def extract_status(payload: Any) -> str | None:
    value = deep_first_value(unwrap(payload), STATUS_KEYS)
    return str(value).lower() if value is not None else None


def normalize_severity(value: Any) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, (int, float)):
        # CVSS 점수처럼 숫자로 오는 경우.
        score = float(value)
        if score >= 9:
            return "critical"
        if score >= 7:
            return "high"
        if score >= 4:
            return "medium"
        if score > 0:
            return "low"
        return "info"
    text = str(value).strip().lower()
    if text in SEVERITY_ORDER:
        return SEVERITY_LABELS[SEVERITY_ORDER[text]]
    return "unknown"


@dataclass
class Finding:
    severity: str
    title: str
    target: str
    description: str
    raw: dict[str, Any]

    @property
    def rank(self) -> int:
        return SEVERITY_ORDER.get(self.severity, 1)


def extract_findings(payload: Any) -> list[Finding]:
    """응답 어딘가에 있는 findings 배열을 찾아 정규화한다."""
    root = unwrap(payload)
    items = _locate_findings(root)
    findings: list[Finding] = []
    for item in items:
        if not isinstance(item, dict):
            findings.append(Finding("unknown", str(item), "", "", {"value": item}))
            continue
        findings.append(
            Finding(
                severity=normalize_severity(first_value(item, SEVERITY_KEYS)),
                title=str(first_value(item, TITLE_KEYS) or "(제목 없음)"),
                target=str(first_value(item, TARGET_KEYS) or ""),
                description=str(first_value(item, DESCRIPTION_KEYS) or ""),
                raw=item,
            )
        )
    findings.sort(key=lambda f: (-f.rank, f.title))
    return findings


def _locate_findings(root: Any) -> list[Any]:
    if isinstance(root, list):
        return root
    if not isinstance(root, dict):
        return []
    for key in FINDINGS_KEYS:
        value = root.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested = _locate_findings(value)
            if nested:
                return nested
    # 한 단계 더 들어가 본다.
    for value in root.values():
        if isinstance(value, dict):
            nested = _locate_findings(value)
            if nested:
                return nested
    return []


def summarize(findings: Iterable[Finding]) -> dict[str, int]:
    counts = {label: 0 for label in SEVERITY_LABELS}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return counts


# --------------------------------------------------------------------------- #
# 출력
# --------------------------------------------------------------------------- #


def render_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def render_summary(counts: dict[str, int], total: int) -> str:
    parts = [f"{label}={counts.get(label, 0)}" for label in reversed(SEVERITY_LABELS) if counts.get(label)]
    if not parts:
        return f"findings: {total} (심각도 없음)"
    return f"findings: {total}  " + "  ".join(parts)


def render_table(findings: Sequence[Finding], *, width: int = 60) -> str:
    if not findings:
        return "결과 없음."
    rows = [
        (f.severity.upper(), _shorten(f.title, width), _shorten(f.target, 40))
        for f in findings
    ]
    headers = ("SEVERITY", "TITLE", "TARGET")
    widths = [
        max(len(headers[i]), max(len(row[i]) for row in rows)) for i in range(3)
    ]
    lines = ["  ".join(headers[i].ljust(widths[i]) for i in range(3)).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(3)))
    for row in rows:
        lines.append("  ".join(row[i].ljust(widths[i]) for i in range(3)).rstrip())
    return "\n".join(lines)


def render_csv(findings: Sequence[Finding]) -> str:
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["severity", "title", "target", "description"])
    for finding in findings:
        writer.writerow([finding.severity, finding.title, finding.target, finding.description])
    return buffer.getvalue().rstrip("\n")


def render_findings(findings: Sequence[Finding], fmt: str, payload: Any) -> str:
    if fmt == "json":
        return render_json(payload)
    if fmt == "csv":
        return render_csv(findings)
    counts = summarize(findings)
    return render_table(findings) + "\n\n" + render_summary(counts, len(findings))


# --------------------------------------------------------------------------- #
# data payload 조립
# --------------------------------------------------------------------------- #


def build_data(args: argparse.Namespace) -> dict[str, Any]:
    """--data(파일/문자열/stdin) 위에 --set 값을 덮어써서 data 객체를 만든다."""
    data: dict[str, Any] = {}
    source = getattr(args, "data", None)
    if source:
        raw = _read_data_source(source)
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CliError(f"--data 값이 올바른 JSON이 아닙니다: {exc}") from exc
        if not isinstance(loaded, dict):
            raise CliError("--data 는 JSON 객체여야 합니다.")
        data.update(loaded)

    for assignment in getattr(args, "set", None) or []:
        key, _, value = assignment.partition("=")
        if not _:
            raise CliError(f"--set 은 key=value 형식이어야 합니다: {assignment}")
        _assign_path(data, key.strip(), _coerce(value))
    return data


def _read_data_source(source: str) -> str:
    if source == "@-" or source == "-":
        return sys.stdin.read()
    if source.startswith("@"):
        path = source[1:]
        try:
            with open(path, encoding="utf-8") as handle:
                return handle.read()
        except OSError as exc:
            raise CliError(f"--data 파일을 읽을 수 없습니다 ({path}): {exc}") from exc
    return source


def _assign_path(data: dict[str, Any], path: str, value: Any) -> None:
    """a.b.c=1 형태의 중첩 키를 지원한다."""
    keys = path.split(".")
    current = data
    for key in keys[:-1]:
        nested = current.get(key)
        if not isinstance(nested, dict):
            nested = {}
            current[key] = nested
        current = nested
    current[keys[-1]] = value


def _coerce(value: str) -> Any:
    """true/false/null/숫자/JSON 리터럴은 그대로, 나머지는 문자열."""
    lowered = value.strip().lower()
    if lowered in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[lowered]
    if value.strip().startswith(("[", "{")):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    for caster in (int, float):
        try:
            return caster(value)
        except ValueError:
            continue
    if "," in value:
        return [part.strip() for part in value.split(",") if part.strip()]
    return value


# --------------------------------------------------------------------------- #
# 명령 구현
# --------------------------------------------------------------------------- #


def cmd_create(args: argparse.Namespace, client: ApiClient) -> int:
    data = build_data(args)
    if not data and not client.dry_run:
        _eprint("경고: data 가 비어 있습니다. --data 또는 --set 으로 값을 넣으세요.")

    response = client.call(client.config.action_create, data)
    if client.dry_run:
        return EXIT_OK

    scan_id = extract_scan_id(response)
    if args.format == "json":
        print(render_json(response))
    else:
        print(f"스캔 생성됨: {scan_id or '(id를 찾지 못함)'}")

    if not args.wait:
        return EXIT_OK
    if not scan_id:
        raise CliError("--wait 를 쓰려면 응답에서 스캔 ID를 찾아야 합니다. --format json 으로 응답을 확인하세요.")
    return _wait_and_report(args, client, scan_id)


def cmd_status(args: argparse.Namespace, client: ApiClient) -> int:
    response = client.call(client.config.action_get, _id_payload(args, client))
    if client.dry_run:
        return EXIT_OK
    if args.format == "json":
        print(render_json(response))
    else:
        print(f"{args.scan_id}: {extract_status(response) or 'unknown'}")
    return EXIT_OK


def cmd_list(args: argparse.Namespace, client: ApiClient) -> int:
    data = build_data(args)
    if args.limit:
        data.setdefault("limit", args.limit)
    response = client.call(client.config.action_list, data)
    if client.dry_run:
        return EXIT_OK
    print(render_json(response))
    return EXIT_OK


def cmd_report(args: argparse.Namespace, client: ApiClient) -> int:
    response = client.call(client.config.action_get, _id_payload(args, client))
    if client.dry_run:
        return EXIT_OK
    return _print_report(args, response)


def cmd_run(args: argparse.Namespace, client: ApiClient) -> int:
    """create -> poll -> report 를 한 번에."""
    args.wait = True
    return cmd_create(args, client)


def _id_payload(args: argparse.Namespace, client: ApiClient) -> dict[str, Any]:
    data = build_data(args) if hasattr(args, "set") else {}
    data.setdefault(args.id_field, args.scan_id)
    return data


def _wait_and_report(args: argparse.Namespace, client: ApiClient, scan_id: str) -> int:
    deadline = time.monotonic() + args.timeout_wait
    response: Any = {}
    status = None
    while True:
        response = client.call(client.config.action_get, {args.id_field: scan_id})
        status = extract_status(response)
        if status in TERMINAL_OK:
            break
        if status in TERMINAL_FAIL:
            raise CliError(f"스캔이 실패 상태로 끝났습니다: {status}")
        if time.monotonic() >= deadline:
            raise CliError(f"대기 시간 {args.timeout_wait:.0f}s 초과 (마지막 상태: {status or 'unknown'})")
        _eprint(f"상태: {status or 'unknown'} ... {args.interval:.0f}s 후 재확인")
        time.sleep(args.interval)

    _eprint(f"상태: {status}")
    return _print_report(args, response)


def _print_report(args: argparse.Namespace, response: Any) -> int:
    findings = extract_findings(response)
    print(render_findings(findings, args.format, response))

    if args.fail_on:
        threshold = SEVERITY_ORDER.get(args.fail_on.lower())
        if threshold is None:
            raise CliError(f"--fail-on 값이 올바르지 않습니다: {args.fail_on}")
        hits = [f for f in findings if f.rank >= threshold]
        if hits:
            _eprint(f"{args.fail_on} 이상 {len(hits)}건 발견 — 실패 처리합니다.")
            return EXIT_THRESHOLD
    return EXIT_OK


# --------------------------------------------------------------------------- #
# 파서
# --------------------------------------------------------------------------- #


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--url", help="API 엔드포인트 (기본: SCAN_API_URL)")
    parser.add_argument("--token", help="API 토큰 (기본: SCAN_API_TOKEN)")
    parser.add_argument("--config", help="설정 파일 경로 (기본: ./scancli.json)")
    parser.add_argument("--header", nargs=2, action="append", metavar=("NAME", "VALUE"), help="추가 HTTP 헤더")
    parser.add_argument("--timeout", type=float, help="HTTP 타임아웃 초 (기본 30)")
    parser.add_argument("--retries", type=int, help="5xx/네트워크 오류 재시도 횟수 (기본 3)")
    parser.add_argument("--format", choices=("table", "json", "csv"), default="table", help="출력 형식")
    parser.add_argument("--dry-run", action="store_true", help="전송하지 않고 요청 본문만 출력")
    parser.add_argument("-v", "--verbose", action="store_true", help="요청/응답 원문 출력")


def _add_data_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data",
        help='data 객체. JSON 문자열, @파일경로, 또는 @- (stdin)',
    )
    parser.add_argument(
        "--set",
        action="append",
        metavar="KEY=VALUE",
        help="data 필드 지정. 중첩 키는 a.b=c, 반복 사용 가능",
    )


def _add_wait_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--wait", action="store_true", help="완료될 때까지 폴링 후 리포트 출력")
    parser.add_argument("--interval", type=float, default=5.0, help="폴링 간격 초 (기본 5)")
    parser.add_argument("--timeout-wait", type=float, default=600.0, dest="timeout_wait", help="최대 대기 초 (기본 600)")
    parser.add_argument("--fail-on", metavar="SEVERITY", help="해당 심각도 이상이면 exit 3 (low/medium/high/critical)")
    parser.add_argument("--id-field", default="id", help="조회 시 data 안에 넣을 ID 필드명 (기본 id)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scancli",
        description='{"group":"scans","action":...,"data":{...}} API용 스캔 분석 CLI',
    )
    parser.add_argument("--version", action="version", version=f"scancli {__version__}")
    top = parser.add_subparsers(dest="group_cmd", required=True)

    scan = top.add_parser("scan", help="스캔 생성/조회/리포트")
    sub = scan.add_subparsers(dest="action_cmd", required=True)

    create = sub.add_parser("create", help="스캔 생성 (action=create)")
    _add_common(create)
    _add_data_options(create)
    _add_wait_options(create)
    create.set_defaults(func=cmd_create)

    run = sub.add_parser("run", help="생성 + 완료 대기 + 리포트")
    _add_common(run)
    _add_data_options(run)
    _add_wait_options(run)
    run.set_defaults(func=cmd_run)

    status = sub.add_parser("status", help="스캔 상태 조회")
    status.add_argument("scan_id")
    _add_common(status)
    _add_data_options(status)
    status.add_argument("--id-field", default="id", help="data 안에 넣을 ID 필드명 (기본 id)")
    status.set_defaults(func=cmd_status)

    report = sub.add_parser("report", help="스캔 결과 분석/출력")
    report.add_argument("scan_id")
    _add_common(report)
    _add_data_options(report)
    report.add_argument("--id-field", default="id", help="data 안에 넣을 ID 필드명 (기본 id)")
    report.add_argument("--fail-on", metavar="SEVERITY", help="해당 심각도 이상이면 exit 3")
    report.set_defaults(func=cmd_report)

    listing = sub.add_parser("list", help="스캔 목록 조회")
    _add_common(listing)
    _add_data_options(listing)
    listing.add_argument("--limit", type=int, help="가져올 개수")
    listing.set_defaults(func=cmd_list)

    return parser


def _shorten(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _eprint(message: str) -> None:
    print(message, file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = Config.load(args)
        client = ApiClient(config, verbose=args.verbose, dry_run=args.dry_run)
        return args.func(args, client)
    except CliError as exc:
        _eprint(f"오류: {exc}")
        return EXIT_ERROR
    except KeyboardInterrupt:
        _eprint("중단됨.")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
