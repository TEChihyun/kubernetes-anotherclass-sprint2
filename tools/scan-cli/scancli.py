#!/usr/bin/env python3
"""scancli - scans 그룹 API를 감싸는 스캔 실행/분석 CLI.

대상 API는 엔드포인트가 하나이고, 요청 본문의 action 만 바뀐다:

    {
      "group": "scans",
      "action": "create",
      "data": {
        "username": "fossid",
        "key": "<api key>",
        "scan_code": "<scan code>"
      }
    }

즉 username/key 는 헤더가 아니라 data 안에 들어가는 인증 정보다.
이 CLI 는 자격증명 병합과 봉투(group/action) 조립을 대신 처리하고,
사용자는 scan_code 와 액션별 추가 필드만 넘기면 된다.

    ./scancli.py scan run --scan-code my-scan-001
    echo my-scan-001 | ./scancli.py scan report --scan-code -
    ./scancli.py scan call get_identified_licenses --scan-code my-scan-001

표준 라이브러리만 사용하므로 python3 만 있으면 실행된다.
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
from typing import Any, Sequence

__version__ = "0.2.0"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_THRESHOLD = 3

GROUP = "scans"

# data 안에 들어가는 자격증명 필드명. API 마다 다르면 설정으로 바꾼다.
CRED_USERNAME_FIELD = "username"
CRED_KEY_FIELD = "key"

# 출력에서 가려야 하는 필드명(부분 일치).
SECRET_FIELDS = ("key", "token", "password", "secret", "apikey", "api_key")

# --------------------------------------------------------------------------- #
# 응답 해석용 키 후보.
# 응답 스키마가 확정되면 이 목록만 실제 필드명으로 좁히면 된다.
# --------------------------------------------------------------------------- #

# {"data": {...}} 처럼 한 겹 감싼 응답을 벗겨낼 키.
UNWRAP_KEYS = ("data", "result", "results", "payload", "body", "response", "scan")

STATUS_KEYS = ("status", "state", "scan_status", "scanStatus", "phase")
FINISHED_KEYS = ("is_finished", "isFinished", "finished")
PROGRESS_KEYS = ("percentage_done", "percentageDone", "progress", "percent")

FINDINGS_KEYS = (
    "findings", "results", "matches", "components", "licenses",
    "vulnerabilities", "vulns", "issues", "files", "items",
)

SEVERITY_KEYS = ("severity", "risk", "risk_level", "riskLevel", "priority", "cvss", "cvss_score")

# 자동 표 출력에서 우선적으로 보여줄 컬럼 순서.
PREFERRED_COLUMNS = (
    "severity", "risk", "match_type", "type", "status",
    "component", "artifact", "name", "title", "rule",
    "version", "release",
    "license_identifier", "license", "spdx_id",
    "path", "file", "filename", "local_path", "target", "url",
    "id", "scan_code",
)

# 폴링 종료 상태값.
TERMINAL_OK = {
    "finished", "completed", "complete", "done", "success", "succeeded", "passed", "ok",
}
TERMINAL_FAIL = {
    "failed", "failure", "error", "errored", "cancelled", "canceled", "aborted", "timeout",
}

# 심각도 정규화 표(값이 없는 API 도 많으므로, 있을 때만 쓴다).
SEVERITY_ORDER = {
    "info": 0, "informational": 0, "none": 0, "note": 0,
    "unknown": 1,
    "low": 2, "minor": 2,
    "medium": 3, "moderate": 3, "warning": 3,
    "high": 4, "major": 4,
    "critical": 5, "blocker": 5, "fatal": 5,
}
SEVERITY_LABELS = ["info", "unknown", "low", "medium", "high", "critical"]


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
    username: str = ""
    key: str = ""
    ca_bundle: str = ""
    timeout: float = 60.0
    retries: int = 3

    # 액션 이름. API 문서에 맞춰 바꿀 수 있게 전부 설정으로 뺐다.
    action_create: str = "create"
    action_start: str = "run"
    action_status: str = "check_status"
    action_results: str = "get_results"

    extra_headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, args: argparse.Namespace) -> "Config":
        cfg = cls()
        for source in (_config_file_values(getattr(args, "config", None)), _env_values()):
            for key, value in source.items():
                if hasattr(cfg, key) and value not in (None, ""):
                    setattr(cfg, key, value)

        for name in ("url", "username", "key", "timeout", "retries"):
            value = getattr(args, name, None)
            if value not in (None, ""):
                setattr(cfg, name, value)

        key_file = getattr(args, "key_file", None)
        if key_file:
            cfg.key = _read_file(key_file, "--key-file").strip()

        cfg.timeout = float(cfg.timeout)
        cfg.retries = int(cfg.retries)
        for name, value in getattr(args, "header", None) or []:
            cfg.extra_headers[name] = value
        return cfg

    def credentials(self) -> dict[str, str]:
        missing = [
            name
            for name, value in (("--username / SCAN_API_USERNAME", self.username),
                                ("--key / SCAN_API_KEY", self.key))
            if not value
        ]
        if missing:
            raise CliError("자격증명이 없습니다: " + ", ".join(missing))
        return {CRED_USERNAME_FIELD: self.username, CRED_KEY_FIELD: self.key}

    def require_url(self) -> str:
        if not self.url:
            raise CliError("API 엔드포인트가 없습니다. --url 또는 SCAN_API_URL 을 설정하세요.")
        return self.url


_ENV_MAP = {
    "SCAN_API_URL": "url",
    "SCAN_API_USERNAME": "username",
    "SCAN_API_KEY": "key",
    "SCAN_API_CA_BUNDLE": "ca_bundle",
    "SCAN_API_TIMEOUT": "timeout",
    "SCAN_API_RETRIES": "retries",
    "SCAN_ACTION_CREATE": "action_create",
    "SCAN_ACTION_START": "action_start",
    "SCAN_ACTION_STATUS": "action_status",
    "SCAN_ACTION_RESULTS": "action_results",
}


def _env_values() -> dict[str, Any]:
    return {name: os.environ[env] for env, name in _ENV_MAP.items() if os.environ.get(env)}


def _config_file_values(explicit: str | None) -> dict[str, Any]:
    if explicit:
        candidates = [explicit]
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        candidates = [
            os.path.join(os.getcwd(), "scancli.json"),
            os.path.join(xdg, "scancli", "config.json"),
        ]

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
        raise CliError(f"설정 파일이 없습니다: {explicit}")
    return {}


def _read_file(path: str, label: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        raise CliError(f"{label} 파일을 읽을 수 없습니다 ({path}): {exc}") from exc


# --------------------------------------------------------------------------- #
# API 클라이언트
# --------------------------------------------------------------------------- #


def mask_secrets(value: Any) -> Any:
    """출력용으로 key/token 류 필드를 가린다."""
    if isinstance(value, dict):
        masked = {}
        for name, inner in value.items():
            if any(part in name.lower() for part in SECRET_FIELDS):
                masked[name] = "***"
            else:
                masked[name] = mask_secrets(inner)
        return masked
    if isinstance(value, list):
        return [mask_secrets(item) for item in value]
    return value


class ApiClient:
    """봉투 조립 + 자격증명 병합 + 전송만 담당한다."""

    def __init__(self, config: Config, *, verbose: bool = False, dry_run: bool = False):
        self.config = config
        self.verbose = verbose
        self.dry_run = dry_run

    def call(self, action: str, data: dict[str, Any] | None = None) -> Any:
        payload = dict(self.config.credentials())
        payload.update(data or {})
        envelope = {"group": GROUP, "action": action, "data": payload}
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")

        if self.dry_run:
            _eprint("[dry-run] POST " + (self.config.url or "<url 미설정>"))
            _eprint(json.dumps(mask_secrets(envelope), ensure_ascii=False, indent=2))
            return {}

        url = self.config.require_url()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"scancli/{__version__}",
        }
        headers.update(self.config.extra_headers)

        if self.verbose:
            _eprint(f"POST {url}")
            _eprint(json.dumps(mask_secrets(envelope), ensure_ascii=False, indent=2))

        raw = self._send(url, body, headers)
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(f"JSON 응답이 아닙니다: {exc}", body=raw[:2000]) from exc

        if self.verbose:
            _eprint(_shorten_block(json.dumps(mask_secrets(parsed), ensure_ascii=False, indent=2)))
        raise_for_api_error(parsed)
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


def raise_for_api_error(payload: Any) -> None:
    """HTTP 200 이면서 본문으로 실패를 알리는 형태를 잡아낸다.

    이 API 계열은 최상위 status 를 성공 플래그로 쓴다: {"status": "0", "error": "..."}.
    """
    if not isinstance(payload, dict):
        return

    if "status" in payload and not isinstance(payload["status"], (dict, list)):
        flag = str(payload["status"]).strip().lower()
        if flag in ("0", "false", "error", "failed"):
            raise ApiError(f"API 가 실패를 반환했습니다: {_error_message(payload)}")

    for name in ("success", "ok"):
        if payload.get(name) is False:
            raise ApiError(f"API 가 실패를 반환했습니다: {_error_message(payload)}")

    if payload.get("error") or payload.get("errors"):
        raise ApiError(f"API 오류: {_error_message(payload)}")


def _error_message(payload: dict[str, Any]) -> str:
    for name in ("error", "errors", "message", "msg", "data"):
        value = payload.get(name)
        if not value:
            continue
        if isinstance(value, dict):
            return str(value.get("message") or json.dumps(value, ensure_ascii=False))
        if isinstance(value, list):
            return "; ".join(str(item) for item in value)
        return str(value)
    return _shorten(json.dumps(payload, ensure_ascii=False), 400)


# --------------------------------------------------------------------------- #
# 응답 해석
# --------------------------------------------------------------------------- #


def unwrap(payload: Any) -> Any:
    """{"data": {...}} 처럼 한 겹 더 감싼 응답을 벗겨낸다."""
    current = payload
    for _ in range(5):
        if not isinstance(current, dict):
            return current
        keys = [key for key in UNWRAP_KEYS if key in current]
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


def extract_status(payload: Any) -> str | None:
    """스캔 상태를 꺼낸다. 최상위 status 는 성공 플래그이므로 data 안쪽을 본다."""
    inner = unwrap(payload)
    value = first_value(inner, STATUS_KEYS)
    if value is None:
        value = deep_first_value(inner, STATUS_KEYS)
    return str(value).strip().lower() if value is not None else None


def is_finished(payload: Any) -> bool | None:
    """is_finished 플래그가 있으면 그것을 우선 신뢰한다."""
    value = deep_first_value(unwrap(payload), FINISHED_KEYS)
    if value is None:
        return None
    return str(value).strip().lower() in ("1", "true", "yes")


def extract_progress(payload: Any) -> str | None:
    value = deep_first_value(unwrap(payload), PROGRESS_KEYS)
    return str(value) if value is not None else None


def extract_rows(payload: Any) -> list[dict[str, Any]]:
    """결과 목록을 dict 리스트로 정규화한다.

    이 계열 API 는 결과를 배열이 아니라 {"1": {...}, "2": {...}} 형태의
    id -> 객체 맵으로 주는 경우가 흔하므로 둘 다 지원한다.
    """
    found = _locate_rows(unwrap(payload))
    rows: list[dict[str, Any]] = []
    for key, item in found:
        if isinstance(item, dict):
            row = dict(item)
            if key is not None and "id" not in row:
                row["id"] = key
            rows.append(row)
        else:
            rows.append({"value": item})
    return rows


def _locate_rows(node: Any, depth: int = 0) -> list[tuple[str | None, Any]]:
    if depth > 4:
        return []
    if isinstance(node, list):
        return [(None, item) for item in node]
    if not isinstance(node, dict):
        return []

    # 이름이 알려진 컬렉션 필드를 먼저 본다.
    for key in FINDINGS_KEYS:
        if key in node:
            nested = _locate_rows(node[key], depth + 1)
            if nested:
                return nested

    # id -> 객체 맵인지 판단: 값이 전부 dict 이면 컬렉션으로 본다.
    values = list(node.values())
    if values and all(isinstance(value, dict) for value in values):
        return [(str(key), value) for key, value in node.items()]

    for value in values:
        if isinstance(value, (dict, list)):
            nested = _locate_rows(value, depth + 1)
            if nested:
                return nested
    return []


def normalize_severity(value: Any) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "unknown"
    if isinstance(value, (int, float)):
        score = float(value)  # CVSS 점수로 간주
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
    try:
        return normalize_severity(float(text))
    except ValueError:
        return "unknown"


def severity_of(row: dict[str, Any]) -> str | None:
    """행에 심각도 필드가 있을 때만 값을 돌려준다."""
    value = first_value(row, SEVERITY_KEYS)
    return normalize_severity(value) if value is not None else None


def severity_rank(label: str) -> int:
    return SEVERITY_ORDER.get(label, 1)


def auto_columns(rows: Sequence[dict[str, Any]], limit: int = 5) -> list[str]:
    """표에 보여줄 컬럼을 자동으로 고른다. 스칼라 값만 대상."""
    scalar_keys: dict[str, int] = {}
    for row in rows[:200]:
        for name, value in row.items():
            if isinstance(value, (dict, list)) or value in (None, ""):
                continue
            scalar_keys[name] = scalar_keys.get(name, 0) + 1
    if not scalar_keys:
        return []

    chosen = [name for name in PREFERRED_COLUMNS if name in scalar_keys]
    remaining = sorted(
        (name for name in scalar_keys if name not in chosen),
        key=lambda name: (-scalar_keys[name], name),
    )
    return (chosen + remaining)[:limit]


# --------------------------------------------------------------------------- #
# 출력
# --------------------------------------------------------------------------- #


def render_json(payload: Any) -> str:
    return json.dumps(mask_secrets(payload), ensure_ascii=False, indent=2)


def render_table(rows: Sequence[dict[str, Any]], columns: Sequence[str], width: int = 48) -> str:
    if not rows:
        return "결과 없음."
    if not columns:
        return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)

    header = [name.upper() for name in columns]
    body = [[_shorten(row.get(name, ""), width) for name in columns] for row in rows]
    widths = [
        max(len(header[i]), max((len(line[i]) for line in body), default=0))
        for i in range(len(columns))
    ]
    lines = ["  ".join(header[i].ljust(widths[i]) for i in range(len(columns))).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(columns))))
    for line in body:
        lines.append("  ".join(line[i].ljust(widths[i]) for i in range(len(columns))).rstrip())
    return "\n".join(lines)


def render_csv(rows: Sequence[dict[str, Any]], columns: Sequence[str]) -> str:
    import csv
    import io

    if not rows:
        return ""
    names = list(columns) or sorted({name for row in rows for name in row})
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=names, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({name: _flatten(row.get(name, "")) for name in names})
    return buffer.getvalue().rstrip("\n")


def render_group_counts(rows: Sequence[dict[str, Any]], field_name: str) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        value = row.get(field_name)
        label = "(없음)" if value in (None, "") else _flatten(value)
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return f"'{field_name}' 필드를 가진 결과가 없습니다."

    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    width = max(len(field_name), max(len(label) for label, _ in ordered))
    lines = [f"{field_name.upper().ljust(width)}  COUNT", f"{'-' * width}  -----"]
    lines.extend(f"{label.ljust(width)}  {count}" for label, count in ordered)
    lines.append(f"{'-' * width}  -----")
    lines.append(f"{'TOTAL'.ljust(width)}  {sum(counts.values())}")
    return "\n".join(lines)


def render_severity_summary(rows: Sequence[dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        label = severity_of(row)
        if label:
            counts[label] = counts.get(label, 0) + 1
    parts = [f"{label}={counts[label]}" for label in reversed(SEVERITY_LABELS) if counts.get(label)]
    total = f"총 {len(rows)}건"
    return total + ("  " + "  ".join(parts) if parts else "")


# --------------------------------------------------------------------------- #
# data payload 조립
# --------------------------------------------------------------------------- #


def resolve_scan_code(value: str | None) -> str:
    """scan_code 는 다른 시스템에서 넘어오므로 여러 경로로 받는다.

    --scan-code VALUE / --scan-code @파일 / --scan-code - (stdin) / SCAN_CODE 환경변수
    """
    if value in (None, ""):
        value = os.environ.get("SCAN_CODE", "")
    if not value:
        raise CliError(
            "scan_code 가 없습니다. --scan-code 값 | @파일 | - (stdin) 또는 SCAN_CODE 환경변수를 쓰세요."
        )
    if value == "-":
        value = sys.stdin.read()
    elif value.startswith("@"):
        value = _read_file(value[1:], "--scan-code")
    value = value.strip()
    if not value:
        raise CliError("scan_code 가 비어 있습니다.")
    return value


def build_data(args: argparse.Namespace) -> dict[str, Any]:
    """--data(파일/문자열/stdin) 위에 --set 값을 덮어써서 data 를 만든다.

    자격증명은 여기서 넣지 않는다. ApiClient 가 전송 직전에 병합한다.
    """
    data: dict[str, Any] = {}
    source = getattr(args, "data", None)
    if source:
        raw = _read_data_source(source)
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CliError(f"--data 값이 올바른 JSON 이 아닙니다: {exc}") from exc
        if not isinstance(loaded, dict):
            raise CliError("--data 는 JSON 객체여야 합니다.")
        data.update(loaded)

    for assignment in getattr(args, "set", None) or []:
        name, separator, value = assignment.partition("=")
        if not separator:
            raise CliError(f"--set 은 key=value 형식이어야 합니다: {assignment}")
        _assign_path(data, name.strip(), _coerce(value))
    return data


def _read_data_source(source: str) -> str:
    if source in ("-", "@-"):
        return sys.stdin.read()
    if source.startswith("@"):
        return _read_file(source[1:], "--data")
    return source


def _assign_path(data: dict[str, Any], path: str, value: Any) -> None:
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
    return value


# --------------------------------------------------------------------------- #
# 명령 구현
# --------------------------------------------------------------------------- #


def _scan_data(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    scan_code = resolve_scan_code(getattr(args, "scan_code", None))
    data = build_data(args)
    data.setdefault(args.scan_code_field, scan_code)
    return scan_code, data


def cmd_create(args: argparse.Namespace, client: ApiClient) -> int:
    _, data = _scan_data(args)
    client.call(args.action or client.config.action_create, data)
    if not client.dry_run:
        print(f"스캔 생성됨: {data[args.scan_code_field]}")
    return EXIT_OK


def cmd_start(args: argparse.Namespace, client: ApiClient) -> int:
    _, data = _scan_data(args)
    client.call(args.action or client.config.action_start, data)
    if not client.dry_run:
        print(f"스캔 시작됨: {data[args.scan_code_field]}")
    return EXIT_OK


def cmd_status(args: argparse.Namespace, client: ApiClient) -> int:
    scan_code, data = _scan_data(args)
    response = client.call(args.action or client.config.action_status, data)
    if client.dry_run:
        return EXIT_OK
    if args.format == "json":
        print(render_json(response))
        return EXIT_OK
    print(f"{scan_code}: {_describe_status(response)}")
    return EXIT_OK


def cmd_report(args: argparse.Namespace, client: ApiClient) -> int:
    _, data = _scan_data(args)
    response = client.call(args.action or client.config.action_results, data)
    if client.dry_run:
        return EXIT_OK
    return _print_report(args, response)


def cmd_call(args: argparse.Namespace, client: ApiClient) -> int:
    """문서에 있는 임의의 scans 액션을 그대로 호출한다."""
    data = build_data(args)
    if getattr(args, "scan_code", None) or os.environ.get("SCAN_CODE"):
        data.setdefault(args.scan_code_field, resolve_scan_code(args.scan_code))
    response = client.call(args.action_name, data)
    if client.dry_run:
        return EXIT_OK
    if args.format == "json":
        print(render_json(response))
        return EXIT_OK
    return _print_report(args, response)


def cmd_run(args: argparse.Namespace, client: ApiClient) -> int:
    """create -> run -> 상태 폴링 -> 결과 분석."""
    scan_code, data = _scan_data(args)

    if not args.skip_create:
        client.call(client.config.action_create, data)
        _eprint(f"스캔 생성됨: {scan_code}")

    client.call(client.config.action_start, {args.scan_code_field: scan_code})
    _eprint(f"스캔 시작됨: {scan_code}")
    if client.dry_run:
        return EXIT_OK

    status_data = {args.scan_code_field: scan_code}
    if args.status_type:
        status_data["type"] = args.status_type

    deadline = time.monotonic() + args.timeout_wait
    while True:
        response = client.call(client.config.action_status, status_data)
        status = extract_status(response)
        finished = is_finished(response)

        if finished is True or (finished is None and status in TERMINAL_OK):
            _eprint(f"상태: {status or 'finished'}")
            break
        if status in TERMINAL_FAIL:
            raise CliError(f"스캔이 실패 상태로 끝났습니다: {status}")
        if time.monotonic() >= deadline:
            raise CliError(f"대기 시간 {args.timeout_wait:.0f}s 초과 (마지막 상태: {status or 'unknown'})")

        progress = extract_progress(response)
        suffix = f" ({progress}%)" if progress else ""
        _eprint(f"상태: {status or 'unknown'}{suffix} ... {args.interval:.0f}s 후 재확인")
        time.sleep(args.interval)

    results = client.call(client.config.action_results, {args.scan_code_field: scan_code})
    return _print_report(args, results)


def _describe_status(response: Any) -> str:
    status = extract_status(response) or "unknown"
    progress = extract_progress(response)
    finished = is_finished(response)
    parts = [status]
    if progress:
        parts.append(f"{progress}%")
    if finished is not None:
        parts.append("finished" if finished else "in-progress")
    return "  ".join(parts)


def _print_report(args: argparse.Namespace, response: Any) -> int:
    rows = extract_rows(response)

    if args.format == "json":
        print(render_json(response))
    else:
        columns = [name.strip() for name in args.columns.split(",")] if args.columns else auto_columns(rows)
        if getattr(args, "group_by", None):
            print(render_group_counts(rows, args.group_by))
        elif args.format == "csv":
            print(render_csv(rows, columns))
        else:
            print(render_table(rows, columns))
            print()
            print(render_severity_summary(rows))

    return _threshold_exit(args, rows)


def _threshold_exit(args: argparse.Namespace, rows: Sequence[dict[str, Any]]) -> int:
    fail_on = getattr(args, "fail_on", None)
    if fail_on:
        threshold = SEVERITY_ORDER.get(fail_on.strip().lower())
        if threshold is None:
            raise CliError(f"--fail-on 값이 올바르지 않습니다: {fail_on}")
        hits = [row for row in rows if (label := severity_of(row)) and severity_rank(label) >= threshold]
        if hits:
            _eprint(f"{fail_on} 이상 {len(hits)}건 발견 — 실패 처리합니다.")
            return EXIT_THRESHOLD

    limit = getattr(args, "fail_if_over", None)
    if limit is not None and len(rows) > limit:
        _eprint(f"결과 {len(rows)}건 > 허용치 {limit}건 — 실패 처리합니다.")
        return EXIT_THRESHOLD
    return EXIT_OK


# --------------------------------------------------------------------------- #
# 파서
# --------------------------------------------------------------------------- #


def _add_connection(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("연결/인증")
    group.add_argument("--url", help="API 엔드포인트 (기본: SCAN_API_URL)")
    group.add_argument("--username", help="data.username (기본: SCAN_API_USERNAME)")
    group.add_argument("--key", help="data.key. argv 노출을 피하려면 --key-file 이나 SCAN_API_KEY 사용")
    group.add_argument("--key-file", dest="key_file", help="API key 가 담긴 파일 경로")
    group.add_argument("--config", help="설정 파일 경로 (기본: ./scancli.json)")
    group.add_argument("--header", nargs=2, action="append", metavar=("NAME", "VALUE"), help="추가 HTTP 헤더")
    group.add_argument("--timeout", type=float, help="HTTP 타임아웃 초 (기본 60)")
    group.add_argument("--retries", type=int, help="429/5xx/네트워크 오류 재시도 횟수 (기본 3)")


def _add_output(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("출력")
    group.add_argument("--format", choices=("table", "json", "csv"), default="table", help="출력 형식")
    group.add_argument("--columns", help="표에 보여줄 필드 (쉼표 구분). 기본은 자동 선택")
    group.add_argument("--dry-run", action="store_true", help="전송하지 않고 요청 본문만 출력 (key 는 마스킹)")
    group.add_argument("-v", "--verbose", action="store_true", help="요청/응답 원문 출력 (key 는 마스킹)")


def _add_data_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("data 필드")
    group.add_argument("--data", help="data 객체. JSON 문자열, @파일, 또는 - (stdin)")
    group.add_argument("--set", action="append", metavar="KEY=VALUE", help="data 필드 지정 (반복 가능, a.b=c 지원)")


def _add_scan_code(parser: argparse.ArgumentParser, required: bool = True) -> None:
    parser.add_argument(
        "--scan-code",
        dest="scan_code",
        help="scan_code 값 | @파일 | - (stdin). 미지정 시 SCAN_CODE 환경변수"
        + ("" if required else " (선택)"),
    )
    parser.add_argument(
        "--scan-code-field",
        dest="scan_code_field",
        default="scan_code",
        help="data 안에 scan_code 를 담을 필드명 (기본 scan_code)",
    )


def _add_thresholds(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("CI 게이트")
    group.add_argument("--fail-on", metavar="SEVERITY", help="해당 심각도 이상이면 exit 3 (low/medium/high/critical)")
    group.add_argument("--fail-if-over", type=int, metavar="N", help="결과가 N건을 넘으면 exit 3")
    group.add_argument("--group-by", metavar="FIELD", help="해당 필드 기준으로 건수 집계 출력")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scancli",
        description='{"group":"scans","action":...,"data":{...}} API 용 스캔 실행/분석 CLI',
    )
    parser.add_argument("--version", action="version", version=f"scancli {__version__}")
    top = parser.add_subparsers(dest="group_cmd", required=True)

    scan = top.add_parser("scan", help="scans 그룹 명령")
    sub = scan.add_subparsers(dest="action_cmd", required=True)

    def new(name: str, help_text: str) -> argparse.ArgumentParser:
        child = sub.add_parser(name, help=help_text)
        _add_connection(child)
        _add_output(child)
        _add_data_options(child)
        return child

    create = new("create", "스캔 생성 (action=create)")
    _add_scan_code(create)
    create.add_argument("--action", help="action 이름 덮어쓰기 (기본 create)")
    create.set_defaults(func=cmd_create, group_by=None, fail_on=None, fail_if_over=None)

    start = new("start", "스캔 실행 (action=run)")
    _add_scan_code(start)
    start.add_argument("--action", help="action 이름 덮어쓰기 (기본 run)")
    start.set_defaults(func=cmd_start, group_by=None, fail_on=None, fail_if_over=None)

    status = new("status", "스캔 상태 조회 (action=check_status)")
    _add_scan_code(status)
    status.add_argument("--action", help="action 이름 덮어쓰기 (기본 check_status)")
    status.set_defaults(func=cmd_status, group_by=None, fail_on=None, fail_if_over=None)

    report = new("report", "스캔 결과 분석 (action=get_results)")
    _add_scan_code(report)
    report.add_argument("--action", help="action 이름 덮어쓰기 (기본 get_results)")
    _add_thresholds(report)
    report.set_defaults(func=cmd_report)

    run = new("run", "생성 → 실행 → 완료 대기 → 결과 분석")
    _add_scan_code(run)
    run.add_argument("--skip-create", action="store_true", help="이미 만들어진 스캔이면 생성을 건너뛴다")
    run.add_argument("--status-type", help="상태 조회 시 함께 보낼 type 값 (예: SCAN)")
    run.add_argument("--interval", type=float, default=10.0, help="폴링 간격 초 (기본 10)")
    run.add_argument("--timeout-wait", type=float, default=1800.0, dest="timeout_wait", help="최대 대기 초 (기본 1800)")
    _add_thresholds(run)
    run.set_defaults(func=cmd_run, action=None)

    call = new("call", "문서에 있는 임의의 scans 액션 호출")
    call.add_argument("action_name", metavar="ACTION", help="예: get_identified_licenses")
    _add_scan_code(call, required=False)
    _add_thresholds(call)
    call.set_defaults(func=cmd_call)

    return parser


# --------------------------------------------------------------------------- #
# 유틸
# --------------------------------------------------------------------------- #


def _flatten(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _shorten(value: Any, limit: int) -> str:
    text = " ".join(_flatten(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _shorten_block(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[:limit] + "\n... (생략)"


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
