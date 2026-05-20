import pytest

from mcp_gateway.errors import RateLimitedError
from mcp_gateway.rate_limit import RateLimiter


def test_allows_up_to_capacity():
    limiter = RateLimiter()
    for _ in range(5):
        limiter.check("key", per_minute=5)


def test_blocks_once_capacity_is_exhausted():
    limiter = RateLimiter()
    for _ in range(3):
        limiter.check("key", per_minute=3)
    with pytest.raises(RateLimitedError):
        limiter.check("key", per_minute=3)


def test_separate_keys_are_independent():
    limiter = RateLimiter()
    for _ in range(2):
        limiter.check("a", per_minute=2)
    # 'b' has its own bucket and is unaffected.
    limiter.check("b", per_minute=2)
