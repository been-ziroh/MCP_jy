-- example · 주문 사실 base — 1행 = 주문 1건
--
-- 실제 SQL은 공개하지 않고 주석으로 대체합니다. 실제 툴에서는 이 자리에
-- 운영 화면 목록과 같은 FROM / JOIN / WHERE 를 그대로 옮겨 둡니다.
--
--   SELECT  주문 ID, 주문 번호, 고객사 ID, 센터 ID, 상태, 금액, 생성 일시
--   FROM    주문 테이블 (+ 필요한 마스터 테이블 LEFT JOIN)
--   WHERE   화면의 기본 조건 (삭제 제외 등)
--     AND   (%(customer_ids)s 가 NULL 이거나 고객사 ID = ANY(%(customer_ids)s))
--     AND   (%(center_ids)s   가 NULL 이거나 센터 ID   = ANY(%(center_ids)s))
--     AND   (%(statuses)s     가 NULL 이거나 상태      = ANY(%(statuses)s))
--     AND   생성 일시가 [created_from 00:00 KST, created_to + 1일 00:00 KST) 안
--
-- 값은 모두 %(name)s 바인딩으로만 들어가고, 집계(건수·합계)와 GROUP BY 는
-- data_mcp.facts 가 이 base 바깥에 조립합니다.
--
-- 아래는 서버가 뜨고 툴 설명·조립을 확인할 수 있도록 둔 자리표시자입니다(항상 0행).
SELECT
    NULL::bigint      AS order_id,
    NULL::text        AS order_no,
    NULL::int         AS customer_id,
    NULL::int         AS center_id,
    NULL::text        AS status,
    NULL::numeric     AS amount,
    NULL::timestamptz AS created_at
WHERE %(customer_ids)s::int[] IS NULL OR %(center_ids)s::int[] IS NULL
   OR %(statuses)s::text[] IS NULL OR %(created_from)s::date IS NULL OR %(created_to)s::date IS NULL
   OR false
