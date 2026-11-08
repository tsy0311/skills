#!/usr/bin/env python3
"""Find a completed-candle breakout from a user-selected XAU/USD session range."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation


def parse_time(value: str, label: str) -> time:
    try:
        return time.fromisoformat(value)
    except ValueError:
        raise ValueError("%s must be HH:MM (in the CSV's stated timezone)" % label)


def parse_number(value: str, label: str) -> Decimal:
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError("%s must be numeric" % label)
    if not number.is_finite():
        raise ValueError("%s must be finite" % label)
    return number


def parse_stamp(row: dict, line: int) -> datetime:
    raw_stamp = (row.get("timestamp") or row.get("datetime") or "").strip()
    if raw_stamp:
        try:
            stamp = datetime.fromisoformat(raw_stamp.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("CSV line %d has an invalid timestamp" % line)
        if stamp.tzinfo is not None:
            raise ValueError(
                "CSV timestamps must be broker-local wall time without an offset; "
                "export/convert them to the timezone named with --timezone"
            )
        return stamp

    raw_date = (row.get("date") or "").strip()
    raw_time = (row.get("time") or "").strip()
    if raw_date and raw_time:
        try:
            return datetime.combine(date.fromisoformat(raw_date), time.fromisoformat(raw_time))
        except ValueError:
            raise ValueError("CSV line %d has an invalid date/time" % line)
    raise ValueError("CSV needs timestamp/datetime, or separate date and time columns")


def load_bars(path: str, day: date) -> list:
    bars = []
    try:
        handle = open(path, "r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise ValueError("cannot open CSV: %s" % exc)
    with handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV is empty or has no header")
        reader.fieldnames = [name.strip().lower() for name in reader.fieldnames]
        fields = set(reader.fieldnames)
        if not {"open", "high", "low", "close"}.issubset(fields):
            raise ValueError("CSV must have open, high, low and close columns")
        if not ({"timestamp", "datetime"}.intersection(fields) or {"date", "time"}.issubset(fields)):
            raise ValueError("CSV needs timestamp/datetime, or separate date and time columns")

        for line, row in enumerate(reader, start=2):
            row = {(key or "").strip().lower(): (value or "").strip() for key, value in row.items()}
            stamp = parse_stamp(row, line)
            if stamp.date() != day:
                continue
            values = {key: parse_number(row[key], "CSV line %d %s" % (line, key)) for key in ("open", "high", "low", "close")}
            if min(values.values()) <= 0:
                raise ValueError("CSV line %d has a non-positive OHLC price" % line)
            if values["high"] < max(values["open"], values["close"]) or values["low"] > min(values["open"], values["close"]) or values["high"] < values["low"]:
                raise ValueError("CSV line %d has inconsistent OHLC values" % line)
            bars.append({"start": stamp, **values})

    bars.sort(key=lambda bar: bar["start"])
    if not bars:
        raise ValueError("CSV has no bars for %s" % day.isoformat())
    if any(bars[index]["start"] == bars[index - 1]["start"] for index in range(1, len(bars))):
        raise ValueError("CSV contains duplicate bar timestamps for this date")
    return bars


def analyze(args: argparse.Namespace) -> dict:
    try:
        day = date.fromisoformat(args.date)
    except ValueError:
        raise ValueError("--date must be YYYY-MM-DD")
    if day.isoformat() != args.date:
        raise ValueError("--date must be YYYY-MM-DD")
    if args.bar_minutes <= 0 or args.range_minutes <= 0 or args.range_minutes % args.bar_minutes:
        raise ValueError("range-minutes must be a positive multiple of bar-minutes")

    session_start = datetime.combine(day, parse_time(args.range_start, "range-start"))
    range_end = session_start + timedelta(minutes=args.range_minutes)
    as_of = datetime.combine(day, parse_time(args.as_of, "as-of"))
    if as_of < range_end:
        raise ValueError("--as-of must be at or after the selected range end")

    bars = load_bars(args.file, day)
    interval = timedelta(minutes=args.bar_minutes)
    complete = [bar for bar in bars if bar["start"] + interval <= as_of]

    expected_range_times = [session_start + i * interval for i in range(args.range_minutes // args.bar_minutes)]
    by_start = {bar["start"]: bar for bar in complete}
    missing_range = [stamp.strftime("%H:%M") for stamp in expected_range_times if stamp not in by_start]
    if missing_range:
        raise ValueError("session range is incomplete; missing bars at " + ", ".join(missing_range))

    range_bars = [by_start[stamp] for stamp in expected_range_times]
    range_high = max(bar["high"] for bar in range_bars)
    range_low = min(bar["low"] for bar in range_bars)

    expected_scan_times = []
    cursor = range_end
    while cursor + interval <= as_of:
        expected_scan_times.append(cursor)
        cursor += interval
    missing_scan = [stamp.strftime("%H:%M") for stamp in expected_scan_times if stamp not in by_start]
    if missing_scan:
        raise ValueError("post-range bars are incomplete; missing bars at " + ", ".join(missing_scan))
    scan_bars = [by_start[stamp] for stamp in expected_scan_times]
    last_complete = max((bar["start"] for bar in complete), default=None)

    trigger = None
    for bar in scan_bars:
        if bar["close"] > range_high:
            trigger = (bar, "long")
            break
        if bar["close"] < range_low:
            trigger = (bar, "short")
            break

    result = {
        "symbol": args.symbol.upper(),
        "date": day.isoformat(),
        "timezone_label": args.timezone,
        "bar_minutes": args.bar_minutes,
        "range_start": session_start.strftime("%H:%M"),
        "range_end": range_end.strftime("%H:%M"),
        "range_bars": len(range_bars),
        "range_high": format(range_high, "f"),
        "range_low": format(range_low, "f"),
        "as_of": as_of.strftime("%H:%M"),
        "last_complete_bar_start": last_complete.strftime("%H:%M") if last_complete else None,
        "status": "TRIGGERED" if trigger else "WAITING",
        "side": trigger[1] if trigger else None,
        "trigger_bar_start": trigger[0]["start"].strftime("%H:%M") if trigger else None,
        "trigger_close_time": (trigger[0]["start"] + interval).strftime("%H:%M") if trigger else None,
        "trigger_close": format(trigger[0]["close"], "f") if trigger else None,
        "entry_is_close_reference_only": True,
        "data_source": args.file,
    }
    return result


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", help="broker-exported CSV with completed OHLC bars")
    p.add_argument("--symbol", default="XAUUSD")
    p.add_argument("--date", required=True, help="date represented by the session, YYYY-MM-DD")
    p.add_argument("--timezone", required=True, help="label for the broker-local timestamps in the CSV")
    p.add_argument("--range-start", required=True, help="session range start, HH:MM in CSV time")
    p.add_argument("--range-minutes", type=int, default=15)
    p.add_argument("--bar-minutes", type=int, default=5)
    p.add_argument("--as-of", required=True, help="local time HH:MM; only bars fully closed by then count")
    p.add_argument("--json", action="store_true")
    return p


def main() -> int:
    args = parser().parse_args()
    try:
        result = analyze(args)
    except ValueError as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("%s %s %s, %d-minute range (%d-minute bars, %s-%s)" % (
            result["symbol"], result["date"], result["timezone_label"],
            args.range_minutes, args.bar_minutes, result["range_start"], result["range_end"]))
        print("  Range high / low: %s / %s" % (result["range_high"], result["range_low"]))
        if result["status"] == "TRIGGERED":
            print("  %s close breakout: bar %s, closed %s at %s." % (
                result["side"].upper(), result["trigger_bar_start"],
                result["trigger_close_time"], result["trigger_close"]))
            print("  This is a candle-close reference, not a fill. Check the current broker bid/ask.")
        else:
            print("  WAITING through %s; no completed post-range close broke the range." % result["as_of"])
        print("  No order placed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
