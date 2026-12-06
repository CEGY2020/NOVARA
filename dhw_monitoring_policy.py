"""Pure validation and monitoring policy; no hardware or network side effects.

Callers must authenticate, authorize the system and load approved limits from
trusted server-side configuration. This module is not an API or scheduler.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite

NORMAL_INTERVAL_MIN = 15
ENHANCED_INTERVAL_MIN = 1
DEFAULT_DURATION_MIN = 60
DEFAULT_WARNING_MIN = 10
MAX_DURATION_MIN = 1440

@dataclass(frozen=True)
class ApprovedLimits:
    low_min: float
    low_max: float
    high_min: float
    high_max: float
    max_delay: int

def validate_alarm(low, high, delay, limits):
    """Fail closed if inputs or approved limits are missing or invalid."""
    if not isinstance(limits, ApprovedLimits):
        return ["approved_limits_required"]
    numbers = (low, high, delay, limits.low_min, limits.low_max,
               limits.high_min, limits.high_max, limits.max_delay)
    if any(isinstance(n, bool) or not isinstance(n, (int, float))
           or not isfinite(n) for n in numbers):
        return ["invalid_number"]
    if not (limits.low_min <= limits.low_max < limits.high_min <= limits.high_max
            and limits.max_delay >= 0):
        return ["invalid_approved_limits"]
    errors = []
    if not limits.low_min <= low <= limits.low_max:
        errors.append("low_outside_approved_range")
    if not limits.high_min <= high <= limits.high_max:
        errors.append("high_outside_approved_range")
    if low >= high:
        errors.append("low_must_be_below_high")
    if int(delay) != delay or not 0 <= delay <= limits.max_delay:
        errors.append("delay_outside_approved_range")
    return errors

@dataclass(frozen=True)
class MonitoringLease:
    system_id: str
    expires_at: datetime
    warning_at: datetime

def make_lease(system_id, now, duration=DEFAULT_DURATION_MIN,
               warning=DEFAULT_WARNING_MIN):
    """Create or reset one system's desired monitoring lease."""
    if not isinstance(system_id, str) or not system_id.strip():
        raise ValueError("system_id required")
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    if type(duration) is not int or not 1 <= duration <= MAX_DURATION_MIN:
        raise ValueError("invalid duration")
    if type(warning) is not int or not 1 <= warning < duration:
        raise ValueError("warning must precede expiration")
    end = now.astimezone(timezone.utc) + timedelta(minutes=duration)
    return MonitoringLease(system_id.strip(), end, end - timedelta(minutes=warning))

def desired_monitoring(lease, now, *, resolved=False):
    """Desired cadence, not confirmed device cadence. Never clears alarms."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    if lease is None or resolved or now >= lease.expires_at:
        return NORMAL_INTERVAL_MIN, False
    return ENHANCED_INTERVAL_MIN, now >= lease.warning_at
