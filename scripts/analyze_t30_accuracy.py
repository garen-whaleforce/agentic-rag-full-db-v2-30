#!/usr/bin/env python3
"""
Analyze T+30 trading days accuracy for garen1208-30day results.
Only compares T+30 performance (no T+1 comparison).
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
T_TRADING_DAYS = 30  # ~42-45 calendar days = ~30 trading days


def get_latest_json_file() -> Path:
    """Find the latest batch_garen1208_30day JSON file."""
    scripts_dir = Path(__file__).parent
    json_files = list(scripts_dir.glob("batch_garen1208_30day_2*.json"))
    if not json_files:
        raise FileNotFoundError("No batch_garen1208_30day JSON files found")
    # Sort by modification time, get latest
    return max(json_files, key=lambda p: p.stat().st_mtime)


def get_price_change_fmp(ticker: str, earnings_date: str, trading_days: int = 30) -> dict:
    """
    Get the price change from earnings date to T+N trading days using FMP.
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
        start = call_dt
        end = call_dt + timedelta(days=trading_days + 30)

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
    """Determine if prediction was correct based on T+30 change."""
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
    # Find latest JSON file
    json_file = get_latest_json_file()
    output_file = json_file.parent / f"{json_file.stem}_t30_analysis.json"

    print("=" * 80)
    print(f"T+30 Trading Days Accuracy Analysis")
    print(f"(30 trading days ≈ 42-45 calendar days ≈ 6 weeks)")
    print("=" * 80)
    print(f"Input: {json_file.name}")

    # Load results
    with open(json_file) as f:
        data = json.load(f)

    print(f"Loaded {len(data)} results")

    # Filter successful predictions only
    success = [r for r in data if r.get('status') == 'success']
    print(f"Processing {len(success)} successful predictions...")

    # Count prediction distribution
    pred_counts = {}
    for r in success:
        pred = r.get('predicted', 'UNKNOWN')
        pred_counts[pred] = pred_counts.get(pred, 0) + 1

    print(f"\n預測分佈:")
    for pred, count in sorted(pred_counts.items(), key=lambda x: -x[1]):
        print(f"  {pred}: {count} ({count/len(success)*100:.1f}%)")

    # Get unique ticker+date combinations
    processed = set()
    results_with_t30 = []

    print(f"\n取得 T+30 價格資料...")
    for i, r in enumerate(success):
        ticker = r.get("ticker")
        date = r.get("date")
        key = f"{ticker}_{date}"

        if key in processed:
            continue
        processed.add(key)

        print(f"[{len(processed)}/{len(success)}] {ticker} {date}...", end=" ", flush=True)

        # Get T+30 price change using FMP
        price_data = get_price_change_fmp(ticker, date, T_TRADING_DAYS)

        # Create result entry
        result = r.copy()
        result["t30_t0_date"] = price_data["t0_date"]
        result["t30_t0_price"] = price_data["t0_price"]
        result["t30_tn_date"] = price_data["tn_date"]
        result["t30_tn_price"] = price_data["tn_price"]
        result["t30_change"] = price_data["change_pct"]
        result["t30_error"] = price_data["error"]

        # Determine T+30 result
        result["t30_result"] = determine_result(
            r.get("predicted"),
            price_data["change_pct"]
        )

        results_with_t30.append(result)

        if price_data["change_pct"] is not None:
            print(f"{price_data['change_pct']:+.1f}% -> {result['t30_result']}")
        else:
            print(f"ERROR: {price_data['error'][:40] if price_data['error'] else 'Unknown'}")

    # Save results
    with open(output_file, "w") as f:
        json.dump(results_with_t30, f, indent=2, default=str, ensure_ascii=False)
    print(f"\nSaved to: {output_file}")

    # Calculate statistics
    print("\n" + "=" * 80)
    print(f"T+30 TRADING DAYS ACCURACY STATISTICS")
    print("=" * 80)

    # Filter valid T+30 results
    valid = [r for r in results_with_t30 if r.get("t30_change") is not None]

    print(f"\nTotal processed: {len(results_with_t30)}")
    print(f"Valid T+30 data: {len(valid)}")

    # T+30 accuracy
    t30_correct = len([r for r in valid if r.get("t30_result") == "CORRECT"])
    t30_wrong = len([r for r in valid if r.get("t30_result") == "WRONG"])
    t30_skip = len([r for r in valid if r.get("t30_result") == "SKIP"])
    t30_na = len([r for r in valid if r.get("t30_result") == "N/A"])

    print(f"\nT+30 Results:")
    print(f"  CORRECT: {t30_correct}")
    print(f"  WRONG: {t30_wrong}")
    print(f"  SKIP (NEUTRAL): {t30_skip}")
    print(f"  N/A (UNKNOWN): {t30_na}")

    t30_trades = t30_correct + t30_wrong
    if t30_trades > 0:
        t30_acc = t30_correct / t30_trades * 100
        print(f"\n*** T+30 Trading Accuracy: {t30_acc:.1f}% ({t30_correct}/{t30_trades}) ***")

    # By category
    print(f"\nBy Category:")
    for cat in ["GAINER", "LOSER"]:
        cat_valid = [r for r in valid if r.get("category") == cat]
        cat_correct = len([r for r in cat_valid if r.get("t30_result") == "CORRECT"])
        cat_wrong = len([r for r in cat_valid if r.get("t30_result") == "WRONG"])
        cat_trades = cat_correct + cat_wrong

        if cat_trades > 0:
            cat_acc = cat_correct / cat_trades * 100
            print(f"  {cat}: {cat_acc:.1f}% ({cat_correct}/{cat_trades})")

    # By prediction direction
    print(f"\nBy Prediction Direction:")
    for pred_dir in ["UP", "DOWN"]:
        pred_valid = [r for r in valid if r.get("predicted") == pred_dir]
        pred_correct = len([r for r in pred_valid if r.get("t30_result") == "CORRECT"])
        pred_wrong = len([r for r in pred_valid if r.get("t30_result") == "WRONG"])
        pred_trades = pred_correct + pred_wrong

        if pred_trades > 0:
            pred_acc = pred_correct / pred_trades * 100
            print(f"  Predicted {pred_dir}: {pred_acc:.1f}% ({pred_correct}/{pred_trades})")

    # Confusion matrix
    print(f"\nConfusion Matrix (T+30):")
    print(f"                   Actual UP    Actual DOWN")
    up_actual_up = len([r for r in valid if r.get("predicted") == "UP" and r.get("t30_change", 0) > 0])
    up_actual_down = len([r for r in valid if r.get("predicted") == "UP" and r.get("t30_change", 0) < 0])
    down_actual_up = len([r for r in valid if r.get("predicted") == "DOWN" and r.get("t30_change", 0) > 0])
    down_actual_down = len([r for r in valid if r.get("predicted") == "DOWN" and r.get("t30_change", 0) < 0])

    print(f"  Predicted UP     {up_actual_up:<12} {up_actual_down:<12}")
    print(f"  Predicted DOWN   {down_actual_up:<12} {down_actual_down:<12}")

    # By confidence level
    print(f"\nBy Confidence Level:")
    for conf_threshold, label in [(0.8, "High (>=0.8)"), (0.7, "Medium (0.7-0.8)"), (0.0, "Low (<0.7)")]:
        if conf_threshold == 0.8:
            conf_valid = [r for r in valid if r.get("confidence") and r.get("confidence") >= 0.8]
        elif conf_threshold == 0.7:
            conf_valid = [r for r in valid if r.get("confidence") and 0.7 <= r.get("confidence") < 0.8]
        else:
            conf_valid = [r for r in valid if r.get("confidence") and r.get("confidence") < 0.7]

        conf_correct = len([r for r in conf_valid if r.get("t30_result") == "CORRECT"])
        conf_wrong = len([r for r in conf_valid if r.get("t30_result") == "WRONG"])
        conf_trades = conf_correct + conf_wrong

        if conf_trades > 0:
            conf_acc = conf_correct / conf_trades * 100
            print(f"  {label}: {conf_acc:.1f}% ({conf_correct}/{conf_trades})")

    # Top performers
    print(f"\nTop 5 Correct Predictions (by magnitude):")
    correct_t30 = [r for r in valid if r.get("t30_result") == "CORRECT"]
    correct_t30.sort(key=lambda x: abs(x.get("t30_change", 0)), reverse=True)
    for r in correct_t30[:5]:
        print(f"  {r.get('ticker')} {r.get('date')}: Predicted {r.get('predicted')}, T+30: {r.get('t30_change'):+.1f}%")

    print(f"\nTop 5 Wrong Predictions (by magnitude):")
    wrong_t30 = [r for r in valid if r.get("t30_result") == "WRONG"]
    wrong_t30.sort(key=lambda x: abs(x.get("t30_change", 0)), reverse=True)
    for r in wrong_t30[:5]:
        print(f"  {r.get('ticker')} {r.get('date')}: Predicted {r.get('predicted')}, T+30: {r.get('t30_change'):+.1f}%")

    # Export CSV summary
    csv_file = output_file.with_suffix(".csv")
    with open(csv_file, "w") as f:
        f.write("ticker,date,category,predicted,confidence,t30_change,t30_result,t30_t0_date,t30_tn_date\n")
        for r in results_with_t30:
            f.write(f"{r.get('ticker')},{r.get('date')},{r.get('category')},{r.get('predicted')},{r.get('confidence')},{r.get('t30_change')},{r.get('t30_result')},{r.get('t30_t0_date')},{r.get('t30_tn_date')}\n")
    print(f"\nCSV exported to: {csv_file}")


if __name__ == "__main__":
    main()
