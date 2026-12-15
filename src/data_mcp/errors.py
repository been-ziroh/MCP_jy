"""Error codes returned to MCP clients. Raw driver messages never leave the server log."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    VALIDATION = "VALIDATION"
    RESULT_TOO_LARGE = "RESULT_TOO_LARGE"
    PERIOD_TOO_LONG = "PERIOD_TOO_LONG"
    DB_TIMEOUT = "DB_TIMEOUT"
    DB_UNAVAILABLE = "DB_UNAVAILABLE"
    CANCELLED = "CANCELLED"
    INTERNAL = "INTERNAL"


SAFE_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.UNKNOWN_TOOL: "등록되지 않은 툴입니다.",
    ErrorCode.VALIDATION: "파라미터가 올바르지 않습니다.",
    ErrorCode.RESULT_TOO_LARGE: "결과가 행 상한을 넘었습니다. 조건(기간·대상)을 좁혀 주세요.",
    ErrorCode.PERIOD_TOO_LONG: "기간이 이 툴의 한 번 조회 상한을 넘었습니다.",
    ErrorCode.DB_TIMEOUT: "쿼리가 제한 시간을 넘었습니다. 조건을 좁혀 주세요.",
    ErrorCode.DB_UNAVAILABLE: "DB에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.",
    ErrorCode.CANCELLED: "요청이 취소되어 쿼리를 멈췄습니다.",
    ErrorCode.INTERNAL: "내부 오류가 발생했습니다.",
}


class DataMcpError(Exception):
    """An error whose `safe_message` may be shown to the LLM and the requester."""

    def __init__(self, code: ErrorCode, safe_message: str | None = None):
        self.code = code
        self.safe_message = safe_message or SAFE_MESSAGES[code]
        super().__init__(f"{code}: {self.safe_message}")
