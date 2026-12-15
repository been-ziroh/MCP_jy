# 주문 조회가 실행되는 경로

```mermaid
flowchart TD
    H[AI 호스트 또는 데모 스크립트] --> C[MCP ClientSession]
    C -->|Streamable HTTP 또는 stdio| S[MCP Server]
    S -->|resources/read| R[분야 안내]
    S -->|tools/call| V[도구 검색과 입력 검증]
    V --> F[허용된 집계 축과 기준 SQL 조합]
    F --> E[읽기 전용 실행기]
    E -->|바인딩된 쿼리| D[(PostgreSQL)]
    D --> E
    E --> O[결과 행과 조회 조건]
    O --> X[Excel 생성]
    X -->|HTTP 파일 리소스| C
    O -->|structuredContent| C
```

1. [서버](../src/data_mcp/server.py)가 등록된 도구의 설명과 입력 스키마를 제공한다. 데모 클라이언트는 요청을 직접 구성한다. 자연어 해석은 AI 호스트가 연결된 경우 호스트에서 수행한다.
2. [주문 명세](../src/data_mcp/tools/example/orders/spec.py)가 허용한 필터와 집계 축을 검증한다. [Fact](../src/data_mcp/facts.py)는 기준 쿼리의 각 행을 주문 한 건으로 보고 목록 또는 집계를 구성한다.
3. [실행기](../src/data_mcp/executor.py)가 값을 바인딩해 조회하고 트랜잭션을 롤백한다. 데모 DB에서 서버 계정은 주문 테이블에 SELECT 권한만 갖는다.
4. [Excel 정책](../src/data_mcp/output/sheet_policy.yaml)은 파일에서 내부 ID를 숨기고 상태 코드를 한글로 바꾼다. 이 정책은 MCP 응답의 원본 필드를 지우지 않는다.

HTTP의 /healthz는 프로세스 상태를, /readyz는 DB 연결까지 확인한다. stdio 실행 시 파일은 서버의 로컬 경로에 저장된다.
