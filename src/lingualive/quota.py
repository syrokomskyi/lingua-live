"""Conservative local quota ledger."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

MAX_LOCAL_QUOTA_CHARS = 1_800_000
WARNING_RATIO = 0.8


class QuotaBlockedError(RuntimeError):
    def __init__(self, safe_code: str):
        super().__init__(safe_code)
        self.safe_code = safe_code


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_now() -> str:
    return utc_now().isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def estimate_billable_chars(text: str) -> int:
    """Conservative attempt cost: max Unicode code points and UTF-16 code units."""

    return max(len(text), len(text.encode("utf-16-le")) // 2)


@dataclass(frozen=True, slots=True)
class QuotaUsage:
    used_chars: int
    cap_chars: int
    warning: bool
    blocked: bool


class QuotaGuard:
    def __init__(self, storage: object, cap_chars: int = MAX_LOCAL_QUOTA_CHARS):
        if cap_chars <= 0 or cap_chars > MAX_LOCAL_QUOTA_CHARS:
            raise ValueError("local quota cap must be in the range 1..1,800,000")
        self.storage = storage
        self.cap_chars = cap_chars

    def usage(self, now: datetime | None = None) -> QuotaUsage:
        now = now or utc_now()
        since = (now - timedelta(days=31)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        used = int(self.storage.quota_usage_since(since))
        return QuotaUsage(
            used_chars=used,
            cap_chars=self.cap_chars,
            warning=used >= int(self.cap_chars * WARNING_RATIO),
            blocked=used >= self.cap_chars,
        )

    def reserve(
        self, *, attempt_id: str, segment_id: str | None, profile_id: str, text: str, consent: bool
    ) -> int:
        if not consent:
            raise QuotaBlockedError("cloud_consent_disabled")
        usage = self.usage()
        estimate = estimate_billable_chars(text)
        if usage.blocked or usage.used_chars + estimate > self.cap_chars:
            raise QuotaBlockedError("local_quota_cap_reached")
        if self.storage.provider_quota_exhausted():
            raise QuotaBlockedError("provider_quota_exhausted")
        return int(
            self.storage.reserve_quota_attempt(
                attempt_id=attempt_id,
                segment_id=segment_id,
                profile_id=profile_id,
                text=text,
                cap_chars=self.cap_chars,
                consent=consent,
            )
        )
