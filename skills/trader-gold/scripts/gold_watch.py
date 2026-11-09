#!/usr/bin/env python3
"""Watch BiQuote XAU/USD 5-minute bars and notify once per breakout candidate.

Rule (from the trader-gold skill): a newly completed 5-minute close beyond the
high/low of the three completed bars before it by at least one current spread,
a 20-bar EMA slope in the same direction, and the live quote still beyond the
broken boundary (ask for longs, bid for shorts). One alert per breakout; the
side re-arms only after a completed close back inside its rolling range.

This is a signal candidate only. It never drafts or places an order.
Standard library only. Runs forever by default; --once checks one time.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

QUOTE_URL = "https://biquote.io/api/XAUUSD?allowStale=false"
BARS_URL = "https://biquote.io/api/XAUUSD/ohlc?interval=5m&limit=60"
BAR = timedelta(minutes=5)
MAX_QUOTE_AGE_S = 90
MAX_BAR_AGE = timedelta(minutes=10)
EMA_LEN = 20
RANGE_BARS = 3
STATE_DIR = Path(os.environ.get("TRADER_GOLD_HOME", Path.home() / ".trader-gold"))


def utc(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def fetch(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "trader-gold-watch/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return {"_http_error": exc.code, **json.loads(exc.read().decode("utf-8"))}
        except Exception:
            return {"_http_error": exc.code}


def ema(values: list) -> list:
    k = Decimal(2) / Decimal(EMA_LEN + 1)
    out = [sum(values[:EMA_LEN]) / EMA_LEN]
    for v in values[EMA_LEN:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def evaluate(quote: dict, bars_payload: dict, state: dict, now: datetime) -> dict:
    """Pure decision step. Returns {status, reason, alert?, state}."""
    state = dict(state or {})
    state.setdefault("armed", {"long": True, "short": True})

    # Quote freshness.
    if not quote or "_http_error" in quote:
        return {"status": "NO_SIGNAL", "reason": "quote unavailable (%s)" % (quote or {}).get("message", "no response"), "state": state}
    try:
        bid, ask = Decimal(str(quote["bid"])), Decimal(str(quote["ask"]))
        age = float(quote["quoteAgeSeconds"])
    except (KeyError, ValueError, TypeError):
        return {"status": "NO_SIGNAL", "reason": "quote missing bid/ask/age", "state": state}
    if quote.get("marketState") != "open" or quote.get("stale") is not False:
        return {"status": "NO_SIGNAL", "reason": "market %s / stale=%s" % (quote.get("marketState"), quote.get("stale")), "state": state}
    if age >= MAX_QUOTE_AGE_S:
        return {"status": "NO_SIGNAL", "reason": "quote %.0fs old" % age, "state": state}
    if not (0 < bid < ask):
        return {"status": "NO_SIGNAL", "reason": "invalid bid/ask", "state": state}
    spread = ask - bid

    # Completed bars only, oldest first.
    rows = [b for b in (bars_payload or {}).get("bars", []) if b.get("isOpen") is False]
    bars = sorted(
        ({"t": utc(b["openTime"]), "h": Decimal(str(b["high"])), "l": Decimal(str(b["low"])), "c": Decimal(str(b["close"]))} for b in rows),
        key=lambda b: b["t"],
    )
    if len(bars) < EMA_LEN + 1:
        return {"status": "NO_SIGNAL", "reason": "only %d completed bars" % len(bars), "state": state}
    last = bars[-1]
    if now - (last["t"] + BAR) > MAX_BAR_AGE:
        return {"status": "NO_SIGNAL", "reason": "latest completed bar closed %s, too old" % (last["t"] + BAR).strftime("%H:%M"), "state": state}
    window = bars[-(RANGE_BARS + 1):]
    if any(window[i]["t"] - window[i - 1]["t"] != BAR for i in range(1, len(window))):
        return {"status": "NO_SIGNAL", "reason": "gap in the last %d bars" % len(window), "state": state}

    bar_id = last["t"].isoformat()
    if state.get("last_bar") == bar_id:
        return {"status": "SAME_BAR", "reason": "bar %s already checked" % last["t"].strftime("%H:%M"), "state": state}
    state["last_bar"] = bar_id

    prior = window[:-1]
    hi, lo = max(b["h"] for b in prior), min(b["l"] for b in prior)
    curve = ema([b["c"] for b in bars])
    slope = curve[-1] - curve[-2]
    close = last["c"]

    side = None
    if close >= hi + spread:
        side = "long"
    elif close <= lo - spread:
        side = "short"
    if side is None:
        state["armed"] = {"long": True, "short": True}
        return {"status": "NO_SIGNAL", "reason": "close %s inside range %s-%s (+/- spread %s)" % (close, lo, hi, spread), "state": state}

    if not state["armed"].get(side, True):
        return {"status": "NO_SIGNAL", "reason": "%s breakout already alerted; waiting for a close back inside" % side, "state": state}
    if (side == "long" and slope <= 0) or (side == "short" and slope >= 0):
        return {"status": "NO_SIGNAL", "reason": "%s close break but EMA%d slope %s disagrees" % (side, EMA_LEN, slope.quantize(Decimal("0.001"))), "state": state}
    live = ask if side == "long" else bid
    if (side == "long" and live <= hi) or (side == "short" and live >= lo):
        return {"status": "NO_SIGNAL", "reason": "%s close break but live %s back inside" % (side, "ask" if side == "long" else "bid"), "state": state}

    state["armed"][side] = False
    alert = {
        "side": side,
        "candle_close_utc": (last["t"] + BAR).strftime("%Y-%m-%d %H:%M"),
        "range_high": str(hi),
        "range_low": str(lo),
        "trigger_close": str(close),
        "bid": str(bid),
        "ask": str(ask),
        "spread": str(spread),
        "ema20_direction": "up" if slope > 0 else "down",
        "quote_timestamp": quote.get("timestamp"),
        "source": quote.get("source"),
    }
    return {"status": "ALERT", "reason": "breakout candidate", "alert": alert, "state": state}


def notify(title: str, body: str) -> None:
    """Desktop notification: macOS Notification Center, Windows toast, else a terminal bell."""
    if sys.platform == "darwin":
        # Text goes in as argv, never spliced into the AppleScript source.
        script = 'on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"\nend run'
        try:
            subprocess.run(["osascript", "-e", script, title, body], timeout=30, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            print("\a", end="", flush=True)
        return
    if os.name != "nt":
        print("\a", end="", flush=True)
        return
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$t = $x.GetElementsByTagName('text');"
        "$t.Item(0).AppendChild($x.CreateTextNode($env:TG_TITLE)) > $null;"
        "$t.Item(1).AppendChild($x.CreateTextNode($env:TG_BODY)) > $null;"
        "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    env = dict(os.environ, TG_TITLE=title, TG_BODY=body)
    try:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], env=env, timeout=30, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        print("\a", end="", flush=True)


def describe(a: dict) -> tuple:
    title = "XAU/USD %s breakout candidate" % a["side"].upper()
    body = "Close %s at %s UTC beyond %s-%s. Bid/ask %s/%s (spread %s), EMA20 %s. Not an order." % (
        a["trigger_close"], a["candle_close_utc"][11:], a["range_low"], a["range_high"],
        a["bid"], a["ask"], a["spread"], a["ema20_direction"])
    return title, body


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


def check_once(state_path: Path, log_path: Path, quiet: bool) -> dict:
    now = datetime.now(timezone.utc)
    result = evaluate(fetch(QUOTE_URL), fetch(BARS_URL), load_state(state_path), now)
    save_state(state_path, result["state"])
    stamp = now.strftime("%Y-%m-%d %H:%M:%S UTC")
    if result["status"] == "ALERT":
        title, body = describe(result["alert"])
        print("%s  ALERT  %s. %s" % (stamp, title, body), flush=True)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": stamp, **result["alert"]}) + "\n")
        notify(title, body)
    elif not quiet:
        print("%s  %s  %s" % (stamp, result["status"], result["reason"]), flush=True)
    return result


def trading_week(now_local: datetime, sat_cutoff: int) -> bool:
    """Mon-Fri, plus Saturday before the cutoff hour (Friday's New York session
    ends in the early hours of Saturday in Asia). Saturday after that and Sunday
    are off. Local PC time."""
    wd = now_local.weekday()  # Monday = 0
    return wd <= 4 or (wd == 5 and now_local.hour < sat_cutoff)


def next_monday(now_local: datetime) -> datetime:
    days = (7 - now_local.weekday()) % 7 or 7
    return (now_local + timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)


def sleep_to_next_bar(delay_s: int) -> None:
    now = time.time()
    nxt = (now // 300 + 1) * 300 + delay_s
    time.sleep(max(1.0, nxt - now))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--once", action="store_true", help="check one time and exit (for Task Scheduler)")
    p.add_argument("--delay", type=int, default=15, help="seconds after each 5-minute boundary to check (default 15)")
    p.add_argument("--quiet", action="store_true", help="print only alerts")
    p.add_argument("--state", type=Path, default=STATE_DIR / "watch_state.json")
    p.add_argument("--log", type=Path, default=STATE_DIR / "alerts.jsonl")
    p.add_argument("--test-notify", action="store_true", help="show a sample notification and exit")
    p.add_argument("--sat-cutoff", type=int, default=8,
                   help="local hour on Saturday when the week ends (default 8; Mon-Fri always on, Sat later and Sun off)")
    p.add_argument("--any-day", action="store_true", help="ignore the Monday-Friday schedule")
    args = p.parse_args()

    if args.test_notify:
        notify("XAU/USD watcher", "Test notification. Alerts will look like this.")
        print("Sent a test notification.")
        return 0

    def off_today() -> bool:
        return not args.any_day and not trading_week(datetime.now(), args.sat_cutoff)

    if args.once:
        if off_today():
            if not args.quiet:
                print("Weekend: market closed, no check (runs Monday-Friday).")
            return 0
        check_once(args.state, args.log, args.quiet)
        return 0

    print("Watching XAU/USD (BiQuote 5m), Monday-Friday until Saturday %02d:00 local. Ctrl+C to stop. Alerts log: %s"
          % (args.sat_cutoff, args.log), flush=True)
    while True:
        try:
            if off_today():
                resume = next_monday(datetime.now())
                print("Weekend: market closed. Sleeping until %s." % resume.strftime("%a %Y-%m-%d %H:%M"), flush=True)
                while datetime.now() < resume:  # wake hourly so PC sleep or clock changes can't overshoot
                    time.sleep(min(3600, max(1, (resume - datetime.now()).total_seconds())))
                continue
            check_once(args.state, args.log, args.quiet)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:  # keep watching through network or feed hiccups
            print("%s  ERROR  %s" % (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"), exc), flush=True)
        try:
            sleep_to_next_bar(args.delay)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
