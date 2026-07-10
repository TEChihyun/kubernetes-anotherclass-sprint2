# Secure Static Scanner — 코드 리뷰

구현 결과물에 대한 셀프 코드 리뷰입니다. 설계 결정의 근거, 기획서 대비 구현 현황,
알려진 한계와 개선 방향을 정리했습니다.

## 1. 전체 구조 평가

기획서 5장의 파이프라인이 모듈에 1:1 로 대응되도록 구성했습니다.

| 기획서 구성요소 | 구현 위치 | 비고 |
|---|---|---|
| File Collector | `collector.py` `collect()` | 제외 디렉터리, 2MB 초과·바이너리 스킵 |
| Language Detector | `collector.py` (확장자 매핑) | c/cpp/java + manifest |
| Static Analyzer | `engine.py` `Scanner.scan()` | Rule 별 예외 격리 |
| OWASP Rule Engine | `rules/owasp_a01~a10*.py` | 22개 Rule |
| Type Casting Rule | `rules/type_casting_*.py` | C/C++ 6개, Java 3개 |
| Result Collector | `engine.py` `ScanResult` | 심각도/Rule별 집계 프로퍼티 |
| Report Generator | `report.py` | Console/JSON/Markdown/HTML |

**잘된 점**

- **의존성 제로.** 기획서는 colorama/rich/jinja2/pandas 를 후보로 들었지만, 전부 표준
  라이브러리로 대체했습니다(ANSI 코드 직접 출력, f-string 기반 HTML). 폐쇄망·CI 컨테이너에서
  `pip install` 단계 없이 돌아가는 것이 사내 도구로서 더 큰 가치라고 판단했습니다.
- **Rule 격리.** 개별 Rule 의 예외가 전체 스캔을 중단시키지 않고 `errors` 로 수집됩니다
  (`engine.py`). Rule 을 외부 개발자가 추가하는 구조에서는 필수적인 방어입니다.
- **주석 제거 후 매칭.** `strip_comments()` 가 문자열 리터럴을 보존하면서 주석만 공백으로
  치환하므로, 주석에 적힌 `system(...)` 같은 코드가 오탐되지 않습니다. 라인 수·컬럼을
  보존해 라인 번호 보고가 정확합니다.
- **자동 Rule 로딩 + ID 중복 검출.** `pkgutil` 순회로 파일 추가만으로 Rule 이 등록되고,
  `attr.__module__` 검사로 재수출(import)된 클래스의 중복 로딩을 방지하며, ID 충돌은
  로딩 시점에 즉시 실패시킵니다.
- **CI 친화적 계약.** 종료코드 0/1/2 와 `--fail-on` 임계값, `--no-color`, 리포트 저장
  경로 안내를 stderr 로 분리(파이프 시 콘솔 리포트만 stdout).

## 2. 기획서 대비 구현 매트릭스

| 기획 항목 | 상태 | 비고 |
|---|---|---|
| OWASP A01~A10 | ✅ | 카테고리당 1~4개 Rule, CWE 매핑 포함 |
| 타입 캐스팅 (C/C++/Java) | ✅ | Narrowing/Sign/Pointer/reinterpret_cast/C-style/DownCast/Unboxing |
| 위험도(Level)·라인 번호 출력 | ✅ | severity 정렬 + `file:line` + 코드 조각 |
| Rule 쉽게 추가 | ✅ | 파일 1개 추가 → 자동 로드 (USAGE 6장) |
| CI/CD 실행 | ✅ | 종료코드 + `--fail-on` (USAGE 7장) |
| Markdown/HTML/JSON 리포트 | ✅ | HTML 은 파이·바 차트 대시보드, 다크모드 지원 |
| A06 취약 컴포넌트 | ⚠️ 부분 | 내장 DB 9건. 정밀 SCA 는 Dependency-Check/Trivy 병행 권장 |
| A04 Insecure Design | ⚠️ 부분 | "비즈니스 로직 우회" 는 정적 패턴으로 판별 불가 → 입력 미검증·위험 C 함수로 축소 |
| Python 3.12 | ⚠️ 변경 | 3.10+ 로 하향 호환 (3.11 환경에서 검증). 3.12 전용 문법 불사용 |
| SARIF / Git Hook / AI 분석 | ⏳ 향후 | 기획서 14장 로드맵 그대로 유지. pre-commit 예시는 USAGE 에 포함 |

## 3. 알려진 한계 (중요)

이 도구는 **라인 단위 정규식 매칭** 기반입니다. 구조상 다음 한계를 인지하고 사용해야 합니다.

1. **데이터 흐름(Taint) 분석 없음.** `Runtime.exec(상수)` 와 `Runtime.exec(사용자입력)` 을
   구분하지 못합니다. "외부 입력이 도달 가능한가"가 아니라 "위험 API 가 쓰였는가"를
   보고하므로, HIGH 라도 최종 판단은 사람이 해야 합니다.
2. **여러 줄에 걸친 구문 미탐.** 쿼리 문자열을 여러 줄로 나눠 조립하면 SQL Injection
   패턴을 놓칠 수 있습니다(False Negative). 빈 catch 등 일부만 전체 텍스트 매칭으로 보완했습니다.
3. **타입 정보 부재.** `SSC-TC-101(축소 대입)`, `SSC-TC-203(언박싱)` 등은 선언 타입을
   모르는 상태의 휴리스틱이라 오탐률이 높은 편입니다. 그래서 심각도를 LOW/MEDIUM 으로
   보수적으로 책정했고, `--rule -ID` 제외와 `sss:ignore` 억제 수단을 함께 제공합니다.
4. **A01(접근통제) 은 본질적으로 전역 설정 문제.** SecurityConfig 로 보호되는 프로젝트에서는
   SSC-A01-002 가 오탐이므로 LOW 로 두었습니다. 프로젝트 성격에 따라 제외를 권장합니다.
5. **A06 버전 비교의 단순화.** 숫자 토큰 튜플 비교라서 `2.9.10.RELEASE` 같은 변형은
   부정확할 수 있고, 버전을 못 읽으면 오탐 방지를 위해 통과시킵니다(미탐 가능).
6. **성능.** 파일×Rule×패턴의 순차 실행입니다. 수천 파일 규모까지는 문제없으나
   대규모 모노레포는 `--exclude` 활용 또는 향후 멀티프로세싱 도입이 필요합니다.

## 4. 세부 설계 결정 기록

- **Rule 을 클래스 속성 선언형으로 설계** (`models.py`): 기획서 7장의 Rule 스키마
  (ID/Name/Severity/CWE/Description/Detect/Recommendation)를 클래스 속성으로 그대로 노출해,
  Rule 작성자가 파이썬을 깊이 몰라도 `patterns` 리스트만 채우면 되도록 했습니다.
  문맥 분석이 필요한 경우에만 `detect()` 오버라이드(예: `DownCastingRule` 의 instanceof
  윈도우 검사, `EmptyCatchRule` 의 멀티라인 매칭).
- **한 라인에 Rule 당 1건만 보고** (`seen_lines`): 같은 라인이 한 Rule 의 여러 패턴에
  걸릴 때 중복 보고를 막습니다. 서로 다른 Rule 간 중복(예: 같은 라인의 SQLi + 입력 미검증)은
  관점이 다르므로 허용했습니다.
- **malloc 캐스트 예외** (`PointerCastRule`): `(int *)malloc(...)` 은 C 관용구이므로
  할당 함수가 있는 라인은 제외해 오탐을 줄였습니다.
- **HTML 차트를 SVG + CSS 로 직접 구현**: 외부 차트 라이브러리(CDN) 의존을 없애
  오프라인·보안망에서도 열립니다. 심각도 색상은 상태(status) 팔레트로 고정하고
  (HIGH=적색, MEDIUM=주황, LOW=황색 — 항상 텍스트 라벨 병기, 색상 단독 의미 전달 없음),
  Rule 별 건수 바차트는 단일 hue 로 통일했습니다. 라이트/다크 각각 별도 색상값을 지정했습니다.
- **suppression 을 원본 라인에서 검사**: `sss:ignore` 는 주석 안에 쓰이므로
  주석 제거 전 원본(`lines`)에서 확인합니다. 매칭은 주석 제거본(`scan_lines`)에서 수행 —
  두 뷰의 역할 분리가 이 도구의 핵심 트릭입니다.

## 5. 개선 로드맵 제안 (우선순위순)

1. **SARIF 출력** — `Finding` → SARIF 변환기만 추가하면 GitHub Code Scanning 에
   바로 연동됩니다. 현재 구조에서 가장 투자 대비 효과가 큽니다.
2. **설정 파일 지원** (`sss.toml`) — 제외 경로·Rule on/off·심각도 재정의를 저장소에
   커밋할 수 있게. CLI 옵션 반복 지정의 대안.
3. **베이스라인 모드** — 기존 탐지 결과를 스냅샷으로 저장하고 "신규 발생분만 실패"
   처리. 레거시 코드에 점진 도입할 때 사실상 필수입니다.
4. **Java/Python AST 분석** — Python 지원 추가 시 표준 `ast` 모듈로 타입·문맥 정확도를
   올릴 수 있고, Java 는 javalang 등 파서 도입을 검토.
5. **멀티프로세싱** — 파일 단위 `ProcessPoolExecutor` 적용은 현재 구조에서 국소 변경으로 가능.
6. **LLM 기반 오탐 필터** — 기획서 14장. JSON 리포트를 입력으로 후단에서 처리하는
   별도 단계로 붙이는 것을 권장 (스캐너 본체는 결정적으로 유지).

## 6. 총평

기획서의 기능 목표(OWASP Top10, 타입 캐스팅, Rule 확장성, CI/CD, 다중 리포트)는 모두
동작하는 형태로 구현되었고, 테스트 7건과 데모 샘플(38건 탐지)로 검증했습니다.
다만 정규식 기반 도구의 태생적 한계(taint 분석 부재, 멀티라인 미탐)는 명확하므로,
**"상용 SAST 대체"가 아니라 "개발 초기·커밋 단계의 1차 필터"** 라는 기획서의 포지셔닝을
운영에서도 유지하는 것이 중요합니다.
