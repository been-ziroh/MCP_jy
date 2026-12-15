# MCP 요청과 응답

[데모 클라이언트](../examples/client.py)가 수행하는 요청 순서다. 초기화 메시지와 알림은 Python SDK의 ClientSession이 처리한다.

```mermaid
sequenceDiagram
    participant C as MCP Client
    participant S as MCP Server
    C->>S: initialize
    S-->>C: capabilities, instructions
    C->>S: notifications/initialized
    C->>S: tools/list
    S-->>C: orders, inputSchema
    C->>S: resources/list
    S-->>C: catalog://domains
    C->>S: resources/read
    S-->>C: 분야 안내 JSON
    C->>S: tools/call orders
    S-->>C: content, structuredContent, isError
```

| 구성 요소 | 구현에서 확인할 점 |
|---|---|
| Tool | orders는 파라미터를 받아 조회를 실행한다. readOnlyHint는 클라이언트에 의도를 알리고, 실제 권한은 DB가 제한한다. |
| Resource | catalog://domains는 주문 도구가 다루는 범위를 설명한다. 조회 실행 없이 읽을 수 있다. |
| Instructions | [서버 안내문](../src/data_mcp/instructions.md)은 도구 선택과 미리보기 해석 기준을 제공한다. |
| Structured Content | columns와 rows로 결과를 읽는다. 월별 결과의 row_count는 월 개수이고 주문 수는 total 열에 있다. |
| Embedded Resource | HTTP 응답의 content에서 Excel MIME 유형을 찾아 Base64를 디코딩한다. 등록된 카탈로그와 달리 호출 결과에 포함된 파일이다. |

## 실패 처리

- 빈 인수로 호출하면 isError가 참이고 structuredContent.error.code가 VALIDATION이다. 날짜나 고객 등 범위를 추가해 다시 요청한다.
- PERIOD_TOO_LONG, RESULT_TOO_LARGE, DB_TIMEOUT이면 자동 분할하지 않고 조회 대상을 좁힌다.
- HTTP 호출 제한을 켜면 초과 시 429와 Retry-After가 반환된다. 이는 도구 실행 전 전송 계층의 응답이다.
