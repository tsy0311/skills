#!/usr/bin/env python3
"""Calculate nominal XAU/USD stop risk and broker-lot size; no data or orders."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation, ROUND_FLOOR


def dec(value: str, label: str) -> Decimal:
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError("%s must be a decimal number" % label)
    if not number.is_finite():
        raise ValueError("%s must be finite" % label)
    return number


def show(number: Decimal) -> str:
    return format(number.normalize(), "f") if number else "0"


def calculate(args: argparse.Namespace) -> dict:
    entry = dec(args.entry, "entry")
    stop = dec(args.stop, "stop")
    max_loss = dec(args.max_loss_usd, "max-loss-usd")
    contract = dec(args.contract_oz_per_lot, "contract-oz-per-lot")
    step = dec(args.lot_step, "lot-step")
    minimum = dec(args.min_lot, "min-lot")

    if entry <= 0 or stop <= 0:
        raise ValueError("entry and stop must be greater than zero")
    if max_loss <= 0 or contract <= 0 or step <= 0 or minimum <= 0:
        raise ValueError("risk, contract size, lot step and minimum lot must be positive")
    if minimum % step != 0:
        raise ValueError("min-lot must be a whole multiple of lot-step")

    if args.side == "long":
        if stop >= entry:
            raise ValueError("a long stop must be below entry")
        risk_per_oz = entry - stop
    else:
        if stop <= entry:
            raise ValueError("a short stop must be above entry")
        risk_per_oz = stop - entry

    if args.target_r is not None:
        target_r = dec(args.target_r, "target-r")
        if target_r <= 0:
            raise ValueError("target-r must be greater than zero")
        target = entry + risk_per_oz * target_r if args.side == "long" else entry - risk_per_oz * target_r
    else:
        target = dec(args.target, "target")
        if args.side == "long" and target <= entry:
            raise ValueError("a long target must be above entry")
        if args.side == "short" and target >= entry:
            raise ValueError("a short target must be below entry")
        target_r = abs(target - entry) / risk_per_oz

    raw_lots = max_loss / (risk_per_oz * contract)
    lot_steps = (raw_lots / step).to_integral_value(rounding=ROUND_FLOOR)
    lots = lot_steps * step
    if lots < minimum:
        lots = Decimal("0")
    ounces = lots * contract
    nominal_risk = ounces * risk_per_oz

    return {
        "symbol": args.symbol.upper(),
        "side": args.side,
        "entry_usd_per_oz": show(entry),
        "stop_usd_per_oz": show(stop),
        "target_usd_per_oz": show(target),
        "stop_distance_usd_per_oz": show(risk_per_oz),
        "reward_risk": show(target_r),
        "max_stop_risk_usd": show(max_loss),
        "contract_oz_per_lot": show(contract),
        "lot_step": show(step),
        "min_lot": show(minimum),
        "max_lots_before_minimum_check": show(raw_lots),
        "lots": show(lots),
        "ounces": show(ounces),
        "nominal_stop_risk_usd": show(nominal_risk),
        "status": "PLAN" if lots > 0 else "BLOCKED_MINIMUM_LOT_EXCEEDS_RISK_CAP",
        "excludes_costs": True,
        "order_placed": False,
    }


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbol", default="XAUUSD", help="broker symbol label (default: XAUUSD)")
    p.add_argument("--side", required=True, choices=("long", "short"))
    p.add_argument("--entry", required=True, help="entry price in USD per troy ounce")
    p.add_argument("--stop", required=True, help="stop price in USD per troy ounce")
    targets = p.add_mutually_exclusive_group(required=True)
    targets.add_argument("--target", help="target price in USD per troy ounce")
    targets.add_argument("--target-r", help="target distance as a positive R multiple")
    p.add_argument("--max-loss-usd", required=True, help="user's maximum nominal stop risk in USD")
    p.add_argument("--contract-oz-per-lot", required=True, help="broker's troy ounces per lot")
    p.add_argument("--lot-step", required=True, help="broker's lot volume increment")
    p.add_argument("--min-lot", required=True, help="broker's minimum trade volume")
    p.add_argument("--json", action="store_true", help="print the plan as JSON")
    return p


def main() -> int:
    args = parser().parse_args()
    try:
        result = calculate(args)
    except ValueError as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("%s %s risk plan (USD per troy ounce)" % (result["symbol"], result["side"].upper()))
        print("  Entry / stop / target: %s / %s / %s" % (
            result["entry_usd_per_oz"], result["stop_usd_per_oz"], result["target_usd_per_oz"]))
        print("  Stop distance: $%s per oz; reward:risk %s" % (
            result["stop_distance_usd_per_oz"], result["reward_risk"]))
        print("  Max nominal stop risk: $%s" % result["max_stop_risk_usd"])
        if result["lots"] == "0":
            print("  BLOCKED: broker minimum lot would exceed this risk cap.")
        else:
            print("  Size: %s lot (%s oz); nominal stop risk $%s before costs" % (
                result["lots"], result["ounces"], result["nominal_stop_risk_usd"]))
        print("  No order placed. Spread, slippage, commission, swaps and conversion are excluded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
