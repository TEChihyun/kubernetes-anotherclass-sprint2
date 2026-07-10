"""File Collector + Language Detector.

대상 디렉터리를 순회하며 지원 언어 소스 파일과 의존성 매니페스트를 수집하고,
C/C++/Java 파일은 주석을 공백으로 치환한 scan_lines 를 함께 만든다.
"""

from __future__ import annotations

from pathlib import Path

from sss.models import SourceFile

# 확장자 → 언어 매핑 (Language Detector)
LANGUAGE_EXTENSIONS = {
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".java": "java",
}

# A06(취약 컴포넌트) 진단 대상 의존성 매니페스트
MANIFEST_FILES = {
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "package.json",
    "requirements.txt",
}

DEFAULT_EXCLUDES = {
    ".git",
    ".svn",
    ".idea",
    ".vscode",
    "node_modules",
    "build",
    "dist",
    "out",
    "target",
    "bin",
    "obj",
    "venv",
    ".venv",
    "__pycache__",
}

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB 초과 파일은 건너뜀


def strip_comments(text: str, language: str) -> str:
    """C/C++/Java 공통의 //, /* */ 주석을 공백으로 치환한다.

    문자열/문자 리터럴 내부의 주석 기호는 주석으로 취급하지 않으며,
    라인 수와 각 문자의 컬럼 위치는 보존된다(라인 번호 보고용).
    """
    if language not in ("c", "cpp", "java"):
        return text

    result = list(text)
    i = 0
    n = len(text)
    state = "code"  # code | line_comment | block_comment | string | char
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if ch == "/" and nxt == "/":
                state = "line_comment"
                result[i] = result[i + 1] = " "
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "block_comment"
                result[i] = result[i + 1] = " "
                i += 2
                continue
            if ch == '"':
                state = "string"
            elif ch == "'":
                state = "char"
        elif state == "line_comment":
            if ch == "\n":
                state = "code"
            else:
                result[i] = " "
        elif state == "block_comment":
            if ch == "*" and nxt == "/":
                result[i] = result[i + 1] = " "
                state = "code"
                i += 2
                continue
            if ch != "\n":
                result[i] = " "
        elif state in ("string", "char"):
            if ch == "\\":
                i += 2
                continue
            if (state == "string" and ch == '"') or (state == "char" and ch == "'"):
                state = "code"
        i += 1
    return "".join(result)


def _load(path: Path, language: str) -> SourceFile | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
        if b"\x00" in raw[:8192]:  # 바이너리로 판단
            return None
        text = raw.decode("utf-8", errors="replace")
    except OSError:
        return None
    lines = text.splitlines()
    scan_lines = strip_comments(text, language).splitlines()
    return SourceFile(path=path, language=language, lines=lines, scan_lines=scan_lines)


def collect(root: Path, extra_excludes: set[str] | None = None) -> list[SourceFile]:
    """root 이하의 진단 대상 파일을 수집한다. root 가 단일 파일이어도 동작한다."""
    excludes = DEFAULT_EXCLUDES | (extra_excludes or set())
    sources: list[SourceFile] = []

    def language_of(path: Path) -> str | None:
        if path.name in MANIFEST_FILES:
            return "manifest"
        return LANGUAGE_EXTENSIONS.get(path.suffix.lower())

    if root.is_file():
        language = language_of(root)
        if language:
            loaded = _load(root, language)
            if loaded:
                sources.append(loaded)
        return sources

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in excludes for part in path.relative_to(root).parts):
            continue
        language = language_of(path)
        if not language:
            continue
        loaded = _load(path, language)
        if loaded:
            sources.append(loaded)
    return sources
