# Secure Static Scanner (SSS)

OWASP Top 10 및 타입 캐스팅(Type Casting) 취약점을 탐지하는 **경량 정적 진단 도구**입니다.
Python 표준 라이브러리만 사용하므로 `pip install` 없이 Python 3.10+ 환경에서 바로 실행됩니다.

```bash
# 현재 디렉터리 진단
python3 -m sss .

# 리포트 생성 (Markdown + HTML + JSON)
python3 -m sss src/ -f console -f markdown -f html -f json -o sss-report
```

## 주요 기능

| 기능 | 설명 |
|---|---|
| OWASP Top 10 탐지 | A01~A10 카테고리별 22개 Rule |
| 타입 캐스팅 진단 | C/C++ 6종, Java 3종 (Overflow/Truncation/Sign/Type Confusion) |
| 지원 언어 | C, C++, Java (+ 의존성 매니페스트: pom.xml, build.gradle, package.json, requirements.txt) |
| 리포트 | Console / JSON / Markdown / HTML 대시보드(파이·바 차트, 라이트/다크) |
| CI/CD 연동 | `--fail-on` 임계값 + 종료코드 (0 통과 / 1 실패 / 2 오류) |
| Rule 확장 | `sss/rules/` 에 파일 하나 추가하면 자동 로드 |
| 오탐 억제 | 해당 라인에 `sss:ignore` 주석 |

## 디렉터리 구조

```
secure-static-scanner/
├── sss/
│   ├── cli.py          # CLI 진입점 (argparse)
│   ├── collector.py    # File Collector + Language Detector + 주석 제거
│   ├── engine.py       # Rule Loader + Static Analyzer
│   ├── models.py       # Rule 베이스 클래스, Finding, SourceFile
│   ├── report.py       # Console/JSON/Markdown/HTML Report Generator
│   └── rules/          # 탐지 Rule (파일 추가 = Rule 추가)
├── samples/            # 데모용 의도적 취약 코드
├── tests/              # 단위 테스트 (python3 -m unittest discover -s tests)
└── docs/
    ├── USAGE.md        # 사용 가이드 (Rule 추가 방법, CI/CD 연동 포함)
    └── CODE_REVIEW.md  # 코드 리뷰 (설계 결정, 한계, 개선 로드맵)
```

## 빠른 확인

```bash
python3 -m sss --list-rules        # 로드된 Rule 목록
python3 -m sss samples             # 데모 스캔 (38건 탐지 예상)
python3 -m unittest discover -s tests
```

자세한 내용은 [docs/USAGE.md](docs/USAGE.md), 설계 배경과 한계는 [docs/CODE_REVIEW.md](docs/CODE_REVIEW.md)를 참고하세요.
