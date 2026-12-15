import pytest
from starlette.testclient import TestClient

from data_mcp import ratelimit
from data_mcp.http_app import create_app


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_burst_then_one_per_interval():
    clock = Clock()
    limiter = ratelimit.RateLimiter(ratelimit.Policy(10, 3), clock)
    assert [limiter.hit("a") for _ in range(3)] == [0, 0, 0]
    assert limiter.hit("a") == pytest.approx(10)
    assert limiter.hit("b") == 0          # clients are counted apart
    clock.now = 10
    assert limiter.hit("a") == 0
    assert limiter.hit("a") > 0


@pytest.mark.parametrize(("value", "policy"), [
    ("", None), ("0", None), ("10", ratelimit.Policy(10, 1)), ("10:3", ratelimit.Policy(10, 3))])
def test_parse(value, policy):
    assert ratelimit.parse(value) == policy


@pytest.mark.parametrize("value", ["x", "10:0", "-1", "10:3:1"])
def test_parse_refuses(value):
    with pytest.raises(ValueError):
        ratelimit.parse(value)


def test_http_refuses_tool_calls_over_the_limit_only():
    app = create_app(limit=ratelimit.Policy(60, 1))
    call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}
    listing = {"jsonrpc": "2.0", "id": 8, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "Host": "127.0.0.1"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/mcp/", json=call, headers=headers).status_code == 200
        refused = client.post("/mcp/", json=call, headers=headers)
        assert refused.status_code == 429 and refused.headers["Retry-After"] == "60"
        assert refused.json()["id"] == 7 and refused.json()["error"]["code"] == -32029
        assert client.post("/mcp/", json=listing, headers=headers).status_code == 200
