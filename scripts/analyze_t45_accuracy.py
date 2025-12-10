#!/usr/bin/env python3
"""
Analyze T+N accuracy for garen1208-3 results.
Uses FMP historical prices (AWS DB first, then FMP API).
"""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

# Add parent to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fmp_client import _historical_prices

# Configuration
T_TRADING_DAYS = 30  # ~45 calendar days = ~30 trading days
JSON_FILE = Path(__file__).parent / "batch_garen1208_30day_20251209_204741.json"
OUTPUT_FILE = Path(__file__).parent / f"batch_garen1208_30day_t{T_TRADING_DAYS}_analysis.json"


def get_price_change_fmp(ticker: str, earnings_date: str, trading_days: int = 30) -> dict:
    """
    Get the price change from earnings date to T+N trading days using FMP.
    Uses _historical_prices with larger buffer for T+30 trading days.

    Returns:
        dict with keys: t0_price, tn_price, t0_date, tn_date, change_pct, error
    """
    result = {
        "t0_date": None,
        "t0_price": None,
        "tn_date": None,
        "tn_price": None,
        "change_pct": None,
        "error": None
    }

    try:
        call_dt = datetime.strptime(earnings_date, "%Y-%m-%d")

        # Check if date is in the future
        if call_dt > datetime.now():
            result["error"] = "Earnings date in future"
            return result

        # Fetch historical prices with larger buffer
        # 30 trading days ≈ 44-46 calendar days, use 60 to be safe
        start = call_dt
        end = call_dt + timedelta(days=trading_days + 30)  # Larger buffer

        prices = _historical_prices(ticker, start, end)

        if not prices:
            result["error"] = "No price data from FMP"
            return result

        # Find T+0 (first trading day on or after earnings date)
        start_row = next((p for p in prices if p.get("date") >= call_dt.strftime("%Y-%m-%d")), None)
        if not start_row:
            result["error"] = "No T+0 price found"
            return result

        start_idx = prices.index(start_row)
        end_idx = start_idx + trading_days

        if end_idx >= len(prices):
            result["error"] = f"Not enough data: need {end_idx}, have {len(prices)}"
            return result

        end_row = prices[end_idx]

        start_price = float(start_row.get("close"))
        end_price = float(end_row.get("close"))

        result["t0_date"] = start_row.get("date")
        result["t0_price"] = round(start_price, 2)
        result["tn_date"] = end_row.get("date")
        result["tn_price"] = round(end_price, 2)
        result["change_pct"] = round((end_price - start_price) / start_price * 100, 2)

    except Exception as e:
        result["error"] = str(e)[:100]

    return result


def determine_result(predicted: str, actual_change: float) -> str:
    """Determine if prediction was correct based on T+N change."""
    if actual_change is None or predicted in ("N/A", "UNKNOWN", None, "", "NEUTRAL", "Neutral"):
        if predicted in ("NEUTRAL", "Neutral"):
            return "SKIP"
        return "N/A"

    pred_upper = str(predicted).upper()
    # Handle both UP/DOWN and Bullish/Bearish formats
    if pred_upper in ("UP", "BULLISH"):
        return "CORRECT" if actual_change > 0 else "WRONG"
    elif pred_upper in ("DOWN", "BEARISH"):
        return "CORRECT" if actual_change < 0 else "WRONG"

    return "N/A"


def main():
    print("=" * 80)
    print(f"T+{T_TRADING_DAYS} Trading Days Accuracy Analysis for garen1208-30day")
    print(f"(~45 calendar days)")
    print("Using FMP historical prices (AWS DB -> FMP API)")
    print("=" * 80)

    # Load results
    with open(JSON_FILE) as f:
        data = json.load(f)

    print(f"Loaded {len(data)} results")

    # Filter successful predictions only
    success = [r for r in data if r.get('status') == 'success']
    print(f"Processing {len(success)} successful predictions...")

    # Get unique ticker+date combinations
    processed = set()
    results_with_tn = []

    for i, r in enumerate(success):
        ticker = r.get("ticker")
        date = r.get("date")
        key = f"{ticker}_{date}"

        if key in processed:
            continue
        processed.add(key)

        print(f"[{len(processed)}/{len(success)}] {ticker} {date}...", end=" ", flush=True)

        # Get T+N price change using FMP
        price_data = get_price_change_fmp(ticker, date, T_TRADING_DAYS)

        # Create result entry
        result = r.copy()
        result[f"t{T_TRADING_DAYS}_t0_date"] = price_data["t0_date"]
        result[f"t{T_TRADING_DAYS}_t0_price"] = price_data["t0_price"]
        result[f"t{T_TRADING_DAYS}_tn_date"] = price_data["tn_date"]
        result[f"t{T_TRADING_DAYS}_tn_price"] = price_data["tn_price"]
        result[f"t{T_TRADING_DAYS}_change"] = price_data["change_pct"]
        result[f"t{T_TRADING_DAYS}_error"] = price_data["error"]

        # Determine T+N result
        result[f"t{T_TRADING_DAYS}_result"] = determine_result(
            r.get("predicted"),
            price_data["change_pct"]
        )

        results_with_tn.append(result)

        if price_data["change_pct"] is not None:
            print(f"{price_data['change_pct']:+.1f}% -> {result[f't{T_TRADING_DAYS}_result']}")
        else:
            print(f"ERROR: {price_data['error'][:40] if price_data['error'] else 'Unknown'}")

    # Save results
    with open(OUTPUT_FILE, "w") as f:
        json.dump(results_with_tn, f, indent=2, default=str, ensure_ascii=False)
    print(f"\nSaved to: {OUTPUT_FILE}")

    # Calculate statistics
    print("\n" + "=" * 80)
    print(f"T+{T_TRADING_DAYS} TRADING DAYS ACCURACY STATISTICS (~45 calendar days)")
    print("=" * 80)

    # Filter valid T+N results
    valid = [r for r in results_with_tn if r.get(f"t{T_TRADING_DAYS}_change") is not None]

    print(f"\nTotal processed: {len(results_with_tn)}")
    print(f"Valid T+{T_TRADING_DAYS} data: {len(valid)}")

    # T+1 vs T+N comparison
    t1_correct = len([r for r in valid if r.get("result") == "CORRECT"])
    t1_wrong = len([r for r in valid if r.get("result") == "WRONG"])
    t1_skip = len([r for r in valid if r.get("result") == "SKIP"])

    tn_correct = len([r for r in valid if r.get(f"t{T_TRADING_DAYS}_result") == "CORRECT"])
    tn_wrong = len([r for r in valid if r.get(f"t{T_TRADING_DAYS}_result") == "WRONG"])
    tn_skip = len([r for r in valid if r.get(f"t{T_TRADING_DAYS}_result") == "SKIP"])

    print(f"\n{'Metric':<20} {'T+1':<15} {'T+' + str(T_TRADING_DAYS) + ' trading':<15}")
    print("-" * 50)
    print(f"{'CORRECT':<20} {t1_correct:<15} {tn_correct:<15}")
    print(f"{'WRONG':<20} {t1_wrong:<15} {tn_wrong:<15}")
    print(f"{'SKIP (NEUTRAL)':<20} {t1_skip:<15} {tn_skip:<15}")

    t1_trades = t1_correct + t1_wrong
    tn_trades = tn_correct + tn_wrong

    if t1_trades > 0:
        t1_acc = t1_correct / t1_trades * 100
        print(f"\n{'Trading Accuracy':<20} {t1_acc:.1f}% ({t1_correct}/{t1_trades})", end="")

    if tn_trades > 0:
        tn_acc = tn_correct / tn_trades * 100
        print(f"  {tn_acc:.1f}% ({tn_correct}/{tn_trades})")

    # By category
    print(f"\n{'By Category:':<20}")
    for cat in ["GAINER", "LOSER"]:
        cat_valid = [r for r in valid if r.get("category") == cat]
        cat_t1_correct = len([r for r in cat_valid if r.get("result") == "CORRECT"])
        cat_t1_wrong = len([r for r in cat_valid if r.get("result") == "WRONG"])
        cat_tn_correct = len([r for r in cat_valid if r.get(f"t{T_TRADING_DAYS}_result") == "CORRECT"])
        cat_tn_wrong = len([r for r in cat_valid if r.get(f"t{T_TRADING_DAYS}_result") == "WRONG"])

        cat_t1_trades = cat_t1_correct + cat_t1_wrong
        cat_tn_trades = cat_tn_correct + cat_tn_wrong

        if cat_t1_trades > 0 and cat_tn_trades > 0:
            cat_t1_acc = cat_t1_correct / cat_t1_trades * 100
            cat_tn_acc = cat_tn_correct / cat_tn_trades * 100
            print(f"  {cat:<12} T+1: {cat_t1_acc:.1f}% ({cat_t1_correct}/{cat_t1_trades})  T+{T_TRADING_DAYS}: {cat_tn_acc:.1f}% ({cat_tn_correct}/{cat_tn_trades})")

    # By confidence level
    print(f"\n{'By Confidence:':<20}")
    for conf_threshold in [0.7, 0.3]:
        if conf_threshold == 0.7:
            conf_valid = [r for r in valid if r.get("confidence") and r.get("confidence") >= 0.7]
            label = "High (>=0.7)"
        else:
            conf_valid = [r for r in valid if r.get("confidence") and r.get("confidence") < 0.7]
            label = "Low (<0.7)"

        conf_t1_correct = len([r for r in conf_valid if r.get("result") == "CORRECT"])
        conf_t1_wrong = len([r for r in conf_valid if r.get("result") == "WRONG"])
        conf_tn_correct = len([r for r in conf_valid if r.get(f"t{T_TRADING_DAYS}_result") == "CORRECT"])
        conf_tn_wrong = len([r for r in conf_valid if r.get(f"t{T_TRADING_DAYS}_result") == "WRONG"])

        conf_t1_trades = conf_t1_correct + conf_t1_wrong
        conf_tn_trades = conf_tn_correct + conf_tn_wrong

        if conf_t1_trades > 0 and conf_tn_trades > 0:
            conf_t1_acc = conf_t1_correct / conf_t1_trades * 100
            conf_tn_acc = conf_tn_correct / conf_tn_trades * 100
            print(f"  {label:<12} T+1: {conf_t1_acc:.1f}%  T+{T_TRADING_DAYS}: {conf_tn_acc:.1f}%")


if __name__ == "__main__":
    main()
