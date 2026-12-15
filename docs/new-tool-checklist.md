# 새 조회 도구 추가

1. 한 행의 의미와 날짜 경계, 기본 필터, 합계 기준을 정의한다.
2. src/data_mcp/tools 아래에 [주문 예제](../src/data_mcp/tools/example/orders)를 참고해 spec.py와 base.sql을 만든다. 고정 조회는 query.sql을 사용한다.
3. Pydantic 모델에 조회 범위와 허용값을 선언한다. SQL에는 이름 바인딩을 사용하고 출력할 열만 열거한다.
4. [ALL_TOOLS](../src/data_mcp/tools/__init__.py)에 등록하고 필요한 열 이름과 Excel 표시 정책을 추가한다.
5. 가상 데이터로 경계 시각, 빈 결과, 중복 집계, 잘못된 입력을 확인한다. 도구 목록 테스트와 카탈로그를 갱신하고 uv run pytest -q를 실행한다.
