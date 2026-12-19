"""
Rate limiting service for Copilot requests.

Process-local token buckets for trusted identities and aggregate request budgets.
There is no distributed guarantee: each worker/replica has its own quotas.
"""

import time
from dataclasses import dataclass, field
from threading import Lock
from typing import Optional

from app.config import get_settings


@dataclass
class TokenBucket:
    """Token bucket for rate limiting."""
    
    capacity: int  # Max tokens
    tokens: float = field(default=0)  # Current tokens
    refill_rate: float = field(default=0)  # Tokens per second
    last_refill_time: float = field(default_factory=lambda: time.monotonic())
    
    def try_acquire(self, count: int = 1) -> bool:
        """
        Try to acquire tokens from the bucket.
        
        Returns True if successful, False if insufficient tokens.
        """
        self._refill()
        if self.tokens >= count:
            self.tokens -= count
            return True
        return False
    
    def _refill(self, now: Optional[float] = None) -> None:
        """Refill tokens based on elapsed time."""
        if now is None:
            now = time.monotonic()
        elapsed = max(0.0, now - self.last_refill_time)
        self.tokens = min(
            self.capacity,
            self.tokens + (elapsed * self.refill_rate)
        )
        self.last_refill_time = now
    
    def get_tokens(self) -> int:
        """Get current token count."""
        self._refill()
        return int(self.tokens)


class RateLimiter:
    """
    Atomic identity + global minute/hour token buckets within this process only.

    Callers must supply a server-derived identity, never request-body session_id
    or an untrusted forwarded header. Missing identities share one default quota.
    Buckets permit bursts up to capacity, not exact sliding-window counts.
    """

    MAX_IDENTITIES = 10000
    
    def __init__(self) -> None:
        settings = get_settings()
        self.enabled = settings.copilot_rate_limit_enabled
        self.per_minute_limit = settings.copilot_rate_limit_requests_per_minute
        self.per_hour_limit = settings.copilot_rate_limit_requests_per_hour
        self.global_minute_bucket = TokenBucket(
            capacity=settings.copilot_global_requests_per_minute,
            tokens=float(settings.copilot_global_requests_per_minute),
            refill_rate=settings.copilot_global_requests_per_minute / 60.0,
        )
        self.global_hour_bucket = TokenBucket(
            capacity=settings.copilot_global_requests_per_hour,
            tokens=float(settings.copilot_global_requests_per_hour),
            refill_rate=settings.copilot_global_requests_per_hour / 3600.0,
        )
        self.minute_buckets: dict[str, TokenBucket] = {}
        self.hour_buckets: dict[str, TokenBucket] = {}
        self._lock = Lock()
        
        # Cleanup tracking (remove stale buckets periodically)
        self.last_cleanup = time.monotonic()
        self.cleanup_interval_seconds = 300  # 5 minutes
    
    def _create_minute_bucket(self) -> TokenBucket:
        """Create a token bucket for per-minute rate limiting."""
        return TokenBucket(
            capacity=self.per_minute_limit,
            tokens=float(self.per_minute_limit),
            refill_rate=self.per_minute_limit / 60.0,  # Refill over 1 minute
        )
    
    def _create_hour_bucket(self) -> TokenBucket:
        """Create a token bucket for per-hour rate limiting."""
        return TokenBucket(
            capacity=self.per_hour_limit,
            tokens=float(self.per_hour_limit),
            refill_rate=self.per_hour_limit / 3600.0,  # Refill over 1 hour
        )
    
    def is_allowed(self, identity: Optional[str] = None) -> tuple[bool, dict[str, str]]:
        """
        Check all four quotas atomically, charging none if any check is denied.

        The optional identity must be derived by the server, not from body metadata.
        Returns (allowed, metadata); metadata never includes the raw identity.
        """
        if not self.enabled:
            return (True, {"reason": "rate limiting disabled"})

        identity = identity or "default"
        with self._lock:
            now = time.monotonic()
            if now - self.last_cleanup >= self.cleanup_interval_seconds:
                self._cleanup_stale_buckets(now)
                self.last_cleanup = now

            is_new = identity not in self.minute_buckets
            if is_new and len(self.minute_buckets) >= self.MAX_IDENTITIES:
                return False, {"limit_exceeded": "identity_capacity"}

            minute = self._create_minute_bucket() if is_new else self.minute_buckets[identity]
            hour = self._create_hour_bucket() if is_new else self.hour_buckets[identity]
            buckets = {
                "minute": minute,
                "hour": hour,
                "global_minute": self.global_minute_bucket,
                "global_hour": self.global_hour_bucket,
            }
            for bucket in buckets.values():
                bucket._refill(now)
            allowed = all(bucket.tokens >= 1 for bucket in buckets.values())
            metadata = {
                f"{name}_allowed": "true" if bucket.tokens >= 1 else "false"
                for name, bucket in buckets.items()
            }
            if allowed:
                for bucket in buckets.values():
                    bucket.tokens -= 1
                self.minute_buckets[identity] = minute
                self.hour_buckets[identity] = hour
            else:
                exceeded = next(name for name, bucket in buckets.items() if bucket.tokens < 1)
                metadata["limit_exceeded"] = (
                    f"per_{exceeded}" if exceeded in {"minute", "hour"} else exceeded
                )
            metadata.update({
                f"{name}_remaining": str(int(bucket.tokens))
                for name, bucket in buckets.items()
            })
            return allowed, metadata

    def _cleanup_stale_buckets(self, now: float) -> None:
        """Caller holds the lock. Only evict identities idle beyond a full refill."""
        stale_ids = [
            identity for identity, bucket in self.hour_buckets.items()
            if now - bucket.last_refill_time >= 7200
        ]
        for identity in stale_ids:
            del self.minute_buckets[identity]
            del self.hour_buckets[identity]


# Global rate limiter instance
_rate_limiter: Optional[RateLimiter] = None
_rate_limiter_lock = Lock()


def get_rate_limiter() -> RateLimiter:
    """Get or create this process's rate limiter (not shared across workers)."""
    global _rate_limiter
    with _rate_limiter_lock:
        if _rate_limiter is None:
            _rate_limiter = RateLimiter()
        return _rate_limiter
