"""Time-window guard ensuring DeepSeek official API calls run ONLY during off-peak discount hours.

Official DeepSeek API pricing schedule (Asia/Shanghai, Beijing Time):
- Peak hours (2x price, BLOCKED): Monday-Friday 09:00-12:00 and 14:00-18:00 CST.
- Off-peak hours (0.5x price, ALLOWED):
  * Monday-Friday 00:00-09:00, 12:00-14:00, 18:00-24:00 CST
  * Saturday & Sunday: All day (00:00-24:00 CST)

We apply a default 5-minute safety margin around peak boundaries so in-flight long
requests never spill into peak billing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import time
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_MARGIN_MINUTES = 5


def is_deepseek_offpeak(
    now: dt.datetime | None = None,
    *,
    margin_minutes: int = DEFAULT_MARGIN_MINUTES,
) -> tuple[bool, str, float]:
    """Return (allowed, reason, seconds_until_next_offpeak_window)."""
    current = (now or dt.datetime.now(SHANGHAI_TZ)).astimezone(SHANGHAI_TZ)
    weekday = current.weekday()  # 0=Mon .. 6=Sun
    if weekday >= 5:
        return True, f"Weekend off-peak ({current.strftime('%Y-%m-%d %H:%M:%S %Z')})", 0.0

    minutes = current.hour * 60 + current.minute + current.second / 60.0
    # Peak Window 1: [09:00 - margin, 12:00 + margin)
    p1_start = 9 * 60 - margin_minutes
    p1_end = 12 * 60 + margin_minutes
    # Peak Window 2: [14:00 - margin, 18:00 + margin)
    p2_start = 14 * 60 - margin_minutes
    p2_end = 18 * 60 + margin_minutes

    if p1_start <= minutes < p1_end:
        wait_sec = max(1.0, (p1_end - minutes) * 60.0)
        return False, f"Weekday morning peak window ({current.strftime('%H:%M:%S CST')})", wait_sec
    if p2_start <= minutes < p2_end:
        wait_sec = max(1.0, (p2_end - minutes) * 60.0)
        return False, f"Weekday afternoon peak window ({current.strftime('%H:%M:%S CST')})", wait_sec

    return True, f"Weekday off-peak ({current.strftime('%Y-%m-%d %H:%M:%S %Z')})", 0.0


def wait_for_deepseek_offpeak(*, margin_minutes: int = DEFAULT_MARGIN_MINUTES, poll_seconds: int = 30) -> None:
    """Block until the current Beijing time is safely inside DeepSeek's off-peak window."""
    while True:
        allowed, reason, wait_sec = is_deepseek_offpeak(margin_minutes=margin_minutes)
        if allowed:
            return
        sleep_for = min(wait_sec, float(poll_seconds))
        print(f"[deepseek-guard] {reason}; sleeping {sleep_for:.0f}s ({wait_sec / 60:.1f} min remaining)...", flush=True)
        time.sleep(sleep_for)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check or wait for DeepSeek API off-peak window.")
    parser.add_argument("--wait", action="store_true", help="Sleep until off-peak window begins")
    parser.add_argument("--margin-minutes", type=int, default=DEFAULT_MARGIN_MINUTES)
    args = parser.parse_args()

    if args.wait:
        wait_for_deepseek_offpeak(margin_minutes=args.margin_minutes)
    allowed, reason, wait_sec = is_deepseek_offpeak(margin_minutes=args.margin_minutes)
    status = "ALLOWED" if allowed else f"BLOCKED (opens in {wait_sec / 60:.1f} min)"
    print(f"[deepseek-guard] {status} — {reason}")
    return 0 if allowed else 2


if __name__ == "__main__":
    raise SystemExit(main())
