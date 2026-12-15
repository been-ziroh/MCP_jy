# MCP Data Query Server

AI 에이전트가 주문 데이터를 조회하고 Excel로 받을 수 있도록 Python MCP SDK와 PostgreSQL로 구현한 읽기 전용 서버입니다. 실무에서 반복적으로 접한 데이터 요청을 가상의 쇼핑몰 주문 11건으로 재구성했습니다.

**설계의 핵심은 목록과 집계에 같은 조회 기준을 적용하는 것입니다.** AI 호스트는 도구와 필터를 선택합니다. 서버는 입력을 검증하고 등록된 SQL에 허용된 집계 축만 조합합니다.

[실제 Excel 결과](examples/sample_output.xlsx) · [MCP 호출 흐름](docs/mcp-concepts.md) · [설계 결정](docs/design-decisions.md) · [코드 구조](docs/architecture.md)

## 데모

> 2026년 1분기에 접수된 주문을 취소 건까지 포함해 월별 건수와 금액으로 보여줘.

[예제 클라이언트](examples/client.py)는 아래 요청을 직접 보내므로 LLM API 키 없이 실행할 수 있습니다.

```json
{
  "name": "orders",
  "arguments": {
    "created_from": "2026-01-01",
    "created_to": "2026-03-31",
    "group_by": ["created_month"]
  }
}
```

| 생성 월 | 주문 건수 | 주문 금액 |
|---|---:|---:|
| 2026-01 | 3 | 60,000원 |
| 2026-02 | 3 | 90,000원 |
| 2026-03 | 3 | 120,000원 |
| **합계** | **9** | **270,000원** |

결과의 `row_count`는 월별 집계 행 수인 3입니다. 주문 수는 `total` 열을 합산해 구합니다. [가상 데이터](examples/seed.sql) 중 한국 시간으로 12월 31일 23시 59분 59초와 4월 1일 0시 주문은 제외됩니다.

## 로컬 실행

Docker Compose와 uv가 필요합니다. 저장소 루트에서 실행합니다.

```bash
docker compose up --build --wait
uv run --locked python examples/client.py --output demo.xlsx
docker compose down
```

클라이언트가 도구와 리소스를 탐색한 뒤 집계 결과를 출력하고, 조회 조건 시트가 포함된 파일을 저장합니다. DB는 메모리에 생성되며 종료 시 초기화됩니다. 고정 토큰과 비밀번호는 로컬 데모 전용입니다. HTTP 포트는 127.0.0.1에만 열립니다.

## 구현

```mermaid
flowchart LR
    C[MCP 클라이언트] -->|tools/call| S[Python MCP 서버]
    S --> V[입력 검증] --> Q[SQL 조합] --> D[(PostgreSQL)]
    D --> R[집계 결과와 Excel]
    R --> C
    C -->|resources/read| S
```

| 구현 | 코드에서 확인할 내용 |
|---|---|
| [MCP 서버](src/data_mcp/server.py) | Tools, Resources, 입력 스키마, 구조화된 응답과 파일 전달 |
| [주문 명세](src/data_mcp/tools/example/orders/spec.py) · [Fact](src/data_mcp/facts.py) | 같은 기준 SQL에서 주문 목록, 월별·상태별 집계, 전체 합계 생성 |
| [실행기](src/data_mcp/executor.py) · [SQL 검사](tests/test_sql_guard.py) | 값 바인딩, 읽기 전용 세션, 시간·행 수 제한, SQL 구문 트리 검사 |
| [HTTP](src/data_mcp/http_app.py) | Bearer 인증, 선택적 호출 제한, 서버와 DB 상태 확인 |

목록은 20행, 집계는 500행을 넘으면 JSON에 앞 20행만 표시합니다. HTTP 클라이언트는 전체 결과 파일을 별도로 읽을 수 있습니다. Excel의 내부 ID 숨김은 파일 표시에만 적용됩니다.

## 테스트와 확장

```bash
uv run --locked --extra test pytest -q
```

[HTTP 통합 테스트](tests/test_mcp_integration.py)는 DB 실행 결과를 대체해 도구 탐색부터 Excel 내용까지 검증합니다. 실제 PostgreSQL 조회는 위 Docker 데모에서 확인할 수 있습니다.

별도 DB를 연결하려면 [.env.example](.env.example)을 참고해 .env를 구성하고 HTTP는 `uv run data-mcp`, stdio는 `uv run data-mcp-stdio`로 실행합니다. [도구 추가 체크리스트](docs/new-tool-checklist.md)
