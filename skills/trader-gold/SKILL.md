---
name: trader-gold
description: >-
  Plan and review intraday XAU/USD spot or broker-CFD setups using the user's
  broker candles, chosen session, and contract specifications. Use for gold
  versus USD; this is not a live signal feed and it never places orders.
---

# Gold intraday workflow

Use this skill for XAU/USD spot or a broker's gold CFD. First distinguish it
from COMEX gold futures (GC / GC=F): futures data and contract economics are
not the same as the user's spot/CFD feed. Keep all prices and timestamps tied
to the selected broker or clearly label them as a hypothetical example.

## Data and session

- For a live candle trigger, use fresh OHLC bars and bid/ask from the same
  broker feed the user trades. A web quote alone cannot confirm a candle
  close. If suitable bars are unavailable, explain that the result is a
  scenario, not a current signal; ask for a chart export or the relevant bars.
- Record the broker symbol, feed, timeframe, timestamp, timezone and chosen
  session window. XAU/USD is commonly traded across the business week, but
  daily maintenance, holidays, spreads and session hours vary by provider.
- Use the user's named session and timezone for its range. Do not apply the
  U.S. equity 9:30 ET opening range, NYSE close, or 15:55 ET flat-by rule.
  If unspecified, ask which session and range duration they want rather than
  silently choosing one.
- Check the timing of scheduled central-bank decisions and major U.S.
  releases when the user asks for current context. Use a current, attributable
  calendar/source and state its timezone; event risk is context, not a
  directional signal.
- Yahoo gold futures may be useful context, but do not substitute a futures
  contract for the broker's XAU/USD candles or use the stock scanner,
  stock-only Time Machine, whole-share budget, or Alpaca stock order flow.

### Online reference feed

When the user asks for online extraction and has not named a provider, use
BiQuote's public XAU/USD endpoints:

- Quote: https://biquote.io/api/XAUUSD?allowStale=false
- Five-minute bars: https://biquote.io/api/XAUUSD/ohlc?interval=5m&limit=60
- Feed fields and freshness semantics: https://biquote.io/docs/

Treat this as a third-party MT5 reference feed, not the user's broker quote.
For the quote require marketState open, stale false, quoteAgeSeconds under 90
seconds, and valid bid/ask. For bars discard every row with isOpen true, sort
by openTime, and require the latest completed bar to have closed within the
last 10 minutes. If any freshness check fails or an endpoint is unavailable,
report that no valid signal can be assessed.

When the user wants alerts at any time and leaves the session to your
judgment, use this explicit candidate rule: compare each newly completed
five-minute close to the high and low of the three completed bars immediately
before it. Require a close beyond that 15-minute rolling range by at least
one current spread, a 20-bar EMA slope in the same direction, and the live
quote to remain beyond the broken boundary. Longs use ask; shorts use bid.
This is a breakout candidate, not a recommendation or an order. Alert once
per breakout; do not repeat it unless price returns inside the range and a
new completed candle breaks out again.

## Setup and plan

1. Define the range from complete candles in the selected session, stating
   its start and end in the broker's timezone. For a broker CSV export, use
   this skill's scripts/gold_setup.py to find the first complete-candle breakout. The CSV
   needs timestamp, open, high, low and close columns; timestamps must already
   be in one broker-local timezone. Pass that timezone as a label and pass
   --as-of so the script ignores unfinished bars. It rejects incomplete
   ranges and gaps rather than guessing.
2. A long breakout requires a completed candle to close above the range high;
   a short breakout requires a completed candle to close below the range low.
   A wick or an unfinished candle is not a trigger. Use ask-side prices for a
   long entry and bid-side prices for a short entry when available, and show
   the quote timestamp and spread. Check that entry, stop and target conform
   to the broker's price increment.
3. Set the stop from the user's chosen invalidation level or explicit rule.
   Do not assume the opening-range midpoint is appropriate for gold. Check
   that the stop is on the loss side of entry. Set the target from a price or
   R multiple the user chooses; an R target is a plan, not a forecast.
4. Size by maximum stop-loss risk, not by leverage or available margin. Get
   the broker's contract ounces per lot, minimum lot and volume step, plus the
   user's maximum risk in USD. If any are missing, show per-ounce risk only
   and ask for the missing details before quoting a lot size. For a non-USD
   account, use an explicit current conversion rate from the broker/user.
5. Run the calculator below. Its nominal stop risk excludes spread, slippage,
   commissions, swaps and currency conversion. Stops can fill beyond their
   trigger price; say this when presenting the result.
6. For historical evaluation, require broker-specific XAU/USD bars, the same
   session definition, and realistic spread/cost assumptions. Do not present
   the stock Time Machine's NYSE-session simulation as gold backtest results.
7. This skill prepares analysis only. The installed broker workflow is for
   stocks and does not place XAU/USD orders. Never send a gold plan through it.

## Included tools

### Session breakout from CSV

~~~bash
# macOS / Linux. On Windows use: python "$env:USERPROFILE\.claude\skills\trader-gold\scripts\<script>.py"
python3 ~/.claude/skills/trader-gold/scripts/gold_setup.py ./gold-bars.csv --date 2026-11-06 --timezone "Broker time UTC" --range-start 09:00 --range-minutes 15 --bar-minutes 5 --as-of 10:15
~~~

The script reports the range and the first close beyond either edge, or
WAITING. A trigger close is only a reference; verify the current bid/ask before
planning an entry. The timestamps in the CSV must already match the timezone
label; the script does not convert timezones or fetch data.

### Breakout watcher (runs without Claude)

scripts/gold_watch.py applies the "Online reference feed" candidate rule above
to BiQuote every five minutes and shows a desktop notification once per
breakout (Notification Center on macOS, a toast on Windows). It never drafts
or places an order. Standard library only.
It runs Monday to Friday in the computer's local time, plus Saturday before 08:00
(--sat-cutoff) so Friday's New York session is covered from Asia; the rest of
Saturday and all of Sunday it sleeps without polling (--any-day overrides).

~~~bash
python3 ~/.claude/skills/trader-gold/scripts/gold_watch.py               # watch until Ctrl+C
python3 ~/.claude/skills/trader-gold/scripts/gold_watch.py --once        # one check (launchd, cron or Task Scheduler)
python3 ~/.claude/skills/trader-gold/scripts/gold_watch.py --test-notify # sample notification
~~~

Alerts are appended to ~/.trader-gold/alerts.jsonl; de-duplication state is in
~/.trader-gold/watch_state.json. When the user asks about a recent alert, read
that log, then re-check the live quote and plan with the tools here. An alert
is a candidate from a third-party reference feed, not the user's broker quote.

### Contract-aware risk calculator

scripts/gold_risk.py calculates a long or short plan from explicit prices and
broker contract rules. It does not fetch data, write files, or place orders.
Example with hypothetical values:

~~~bash
python3 ~/.claude/skills/trader-gold/scripts/gold_risk.py --side long --entry 4020 --stop 4011 --target-r 1 --max-loss-usd 20 --contract-oz-per-lot 100 --lot-step 0.01 --min-lot 0.01
~~~

This gives $9/oz stop risk. With the example contract of 100 oz/lot and a
0.01-lot increment, it rounds a $20 risk cap down to 0.02 lot (2 oz), for $18
nominal stop risk before costs. Replace every contract value with the user's
broker specification. A zero-size result means the broker's minimum lot
would exceed the supplied risk cap.
