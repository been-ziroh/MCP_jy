# MCP_jy — 운영 데이터 요청 MCP 서버

운영 데이터를 **미리 검증한 고정 SQL만으로** 조회하고, 결과를 **엑셀 파일**로 돌려주는 읽기 전용 MCP 서버입니다.
실제 업무에서 만든 서버의 범용 뼈대만 정리했습니다. 업무별 툴과 실제 SQL은 빠져 있고, 형태를 보여 주는 예시 툴(`orders`) 하나만 있습니다. 예시의 SQL은 주석으로 대체했습니다.

## 목표

- 데이터 요청을 **정확하고 빠르게** 처리한다.
- 숫자는 운영 화면의 조회 결과와 같아야 한다.

## 핵심 원칙

| 원칙 | 내용 |
|---|---|
| LLM은 SQL을 쓰지 않는다 | 어떤 툴을 어떤 파라미터로 부를지만 정한다. DB로 나가는 SQL은 저장소에 등록된 `.sql` 파일뿐이고, 값은 `%(name)s` 바인딩으로만 들어간다 |
| 화면과 같은 숫자 | 툴 하나가 운영 화면 하나에 대응하고, 화면과 같은 탭·필터 조건으로 조회한다 |
| 데이터가 LLM을 거치지 않음 | 결과 행은 엑셀 파일로 전달한다. LLM은 요약과 앞 20행만 본다 |
| 역할 분리 | 에이전트(클라이언트)는 요청 해석·판단, MCP 서버는 검증·실행·엑셀 생성만 한다 |
| 안전한 운영 | 읽기 전용 세션, 쿼리 시간·행 수·기간 상한, 상한을 넘으면 나눠 조회하지 않고 좁혀 달라고 한다 |
| 실행 전에 막기 | 등록된 모든 SQL을 테스트가 정적으로 검사한다(SELECT 하나, `SELECT *`·금지 컬럼·이름 없는 바인딩 금지) |

## 구조

```
MCP 클라이언트 (Claude Code · Claude Desktop · 자체 에이전트)
   │ 툴 호출
   ▼
MCP 서버
   ├─ 파라미터 검증 (Pydantic, 모르는 필드 거절, 조회 범위 필수)
   ├─ executor: 등록된 SQL만 실행 (읽기 전용, statement timeout, 행 수 상한)
   └─ export: 결과 → 엑셀 (한글 머리글, 내부 ID 숨김, 코드값 한글화, 조회 조건 시트)
   │ 결과 JSON + xlsx
   ▼
클라이언트
```

| 파일 | 하는 일 |
|---|---|
| `registry.py` | 툴 정의(`ToolSpec`), 파라미터 기본 모델, SQL 파일 등록 |
| `facts.py` | fact 툴: 기준 행 집합(`base.sql`)에 축·측정값을 선언하면 고른 축에 따라 목록 또는 집계 SQL을 조립 |
| `executor.py` | DB에 SQL을 보내는 유일한 곳. 항상 롤백, 취소 지원 |
| `server.py` | MCP 툴·리소스, 기간 상한, 오류 메시지, 미리보기 |
| `export.py` · `output/` | 엑셀 생성과 시트 정책(`sheet_policy.yaml`) |
| `http_app.py` | HTTP 전송(`/mcp` · `/healthz` · `/readyz`), 루프백 밖에서는 Bearer 토큰 필수 |
| `ratelimit.py` | 클라이언트별 툴 호출 제한(GCRA) |
| `tools/<영역>/<툴>/` | `spec.py` + `query.sql`(fact 툴은 `base.sql`) |

## fact 툴

목록과 건수를 툴 두 개로 나누지 않고, 툴 하나에서 `group_by` 축으로 고릅니다.

| 호출 | 결과 |
|---|---|
| `group_by=["order"]` | 주문 목록(1행 = 주문 1건) → 엑셀 |
| `group_by=["created_month", "status"]` | 월 × 상태별 주문 건수·금액 |
| `group_by` 없음 | 전체 1행 |

조립되는 SQL은 바깥 층뿐입니다. 축 이름은 검증된 목록에서만 고르고, 사용자가 보낸 값은 SQL 텍스트가 되지 않습니다.

```
WITH base AS (<base.sql>)
, g AS (SELECT <축 키>, <측정값> FROM base GROUP BY <축 키>)
SELECT ... FROM g ORDER BY <축 키> LIMIT %(_row_limit)s
```

## 진행 경과

| 단계 | 내용 |
|---|---|
| 1. 시작 | 채팅 데이터 요청 봇 + 검증된 화면 쿼리 |
| 2. 화면 일치 | 툴을 운영 화면 기준으로 재정리(행 단위·숫자·이름·라벨), 겹치는 툴 병합 |
| 3. 공통 축 | fact 추상화로 축·측정값 선언, 모든 영역에 공통 축 추가 |
| 4. MCP가 제품 | 호출마다 엑셀을 직접 반환(상태 없음), 기간 자동 분할 제거, Docker 온프렘, 응답 시간 로그 |
| 5. 정리 | 보조 툴 축소, 툴 설명 간소화, 근거 없는 프롬프트·가드 제거 |

## 운영 설정

| 환경변수 | 하는 일 |
|---|---|
| `DATA_MCP_DB_HOST` · `_PORT` · `_USER` · `_PASSWORD` · `_NAME` | 읽기 전용 DB 접속 정보 |
| `DATA_MCP_TOKEN` | 루프백이 아닌 주소로 열 때 필수인 Bearer 토큰 |
| `DATA_MCP_RATE_LIMIT` | 클라이언트(주소)별 툴 호출 제한. `10:3`이면 평균 10초에 1회, 연속 최대 3회. 넘으면 HTTP 429와 `Retry-After`를 돌려준다. 툴 목록 조회 같은 호출은 세지 않는다 |
| `DATA_MCP_DISABLED_TOOLS` | 재배포 없이 끌 툴 이름(쉼표 구분). 꺼진 툴은 목록에서 빠진다. 없는 이름이면 서버가 시작하지 않는다(오타로 툴이 켜진 채 남지 않게) |

호출 제한이 필요한 이유: DB별 동시 실행 상한은 호출을 줄 세울 뿐 모두 실행하기 때문에, 반복 호출하는 클라이언트 하나가 DB를 계속 붙잡을 수 있습니다.

## 실행

```bash
uv sync --extra test
cp .env.example .env          # DB 접속 정보 입력
uv run pytest -q              # DB 없이 도는 테스트
uv run data-mcp               # HTTP 서버 (/mcp)
uv run data-mcp-stdio         # stdio (로컬 클라이언트)
```

Claude Code에 붙이기:

```bash
claude mcp add --transport http data-mcp http://<서버>:8010/mcp/ --header "Authorization: Bearer <토큰>"
```

## 툴 추가

조사부터 확인까지 순서는 [`docs/new-tool-checklist.md`](docs/new-tool-checklist.md)에 있습니다.

1. `src/data_mcp/tools/<영역>/<툴>/`에 `spec.py`와 `query.sql`(fact 툴은 `base.sql`)을 만든다.
2. 쿼리는 운영 화면의 조건을 그대로 옮기고, 값은 `%(name)s`로만 받는다.
3. `tools/__init__.py`의 `ALL_TOOLS`에 추가한다.
4. `uv run pytest -q`로 SQL 가드를 통과시키고, `uv run data-mcp-explain <툴> --params '{...}'`로 실행 계획을 확인한다(EXPLAIN만 실행).
