#!/usr/bin/env python3
"""
Batch test 200 tickers using garen1209-30 profile (T+30 trading days horizon).

Features:
- Uses garen1209-30 profile with T+30 prompts (based on garen1207)
- Direction scoring 0-10
- Computes T+30 actual returns for win rate calculation
- skip_cache=True, skip_ingestion=True
- Outputs detailed CSV with all agent outputs
"""

import sys
import os
os.environ['PYTHONUNBUFFERED'] = '1'

import asyncio
import csv
import json
import time
import fcntl
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from analysis_engine import analyze_earnings_async
from storage import set_prompt, get_prompt_profile
from fmp_client import get_transcript_dates
from earnings_backtest import compute_t30_return, compute_t30_win_rate

# Configuration
CONCURRENCY = 10
PROFILE_NAME = "garen1209-30"
CSV_FILE = Path(__file__).parent / "top_200_2025.csv"

# Global: incremental output file (set in main)
INCREMENTAL_JSON_FILE: Path = None
# Note: INCREMENTAL_LOCK will be created inside main() to avoid event loop issues
INCREMENTAL_LOCK = None


def append_result_to_json(result: Dict, json_path: Path):
    """Append a single result to JSON file incrementally (thread-safe)."""
    with open(json_path, "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # Exclusive lock
        try:
            f.seek(0)
            data = json.load(f)
            data.append(result)
            f.seek(0)
            f.truncate()
            json.dump(data, f, indent=2, default=str, ensure_ascii=False)
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


async def append_result_async(result: Dict, json_path: Path):
    """Async wrapper for appending result to JSON."""
    global INCREMENTAL_LOCK
    # The lock should already be created in main(), but create if needed
    if INCREMENTAL_LOCK is None:
        INCREMENTAL_LOCK = asyncio.Lock()
    async with INCREMENTAL_LOCK:
        # Run file I/O in executor to not block event loop
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, append_result_to_json, result, json_path)


def apply_profile(profile_name: str) -> bool:
    """Apply a saved profile to current settings."""
    profile = get_prompt_profile(profile_name)
    if not profile:
        print(f"ERROR: Profile '{profile_name}' not found!", flush=True)
        return False
    prompts = profile.get("prompts", {})
    for key, content in prompts.items():
        set_prompt(key, content)
    print(f"Applied profile '{profile_name}' with {len(prompts)} prompts", flush=True)
    return True


def load_tickers_from_csv(csv_path: Path) -> List[Dict]:
    """Load tickers from CSV file."""
    tickers = []
    with open(csv_path, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            tickers.append({
                "ticker": row.get("ticker", row.get("Ticker", "")),
                "date": row.get("date", row.get("Date", "")),
                "change": float(row.get("change", row.get("Change", row.get("change_pct", 0))) or 0),
                "category": row.get("category", row.get("Category", "GAINER" if float(row.get("change", row.get("Change", row.get("change_pct", 0))) or 0) > 0 else "LOSER")),
            })
    return tickers


def date_to_fiscal_quarter(date_str: str):
    """Convert date to fiscal year and quarter."""
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        quarter = (dt.month - 1) // 3 + 1
        return dt.year, quarter
    except:
        return None, None


def get_quarter_for_date(ticker: str, target_date: str):
    """Get year/quarter for a specific earnings date with fuzzy matching."""
    try:
        dates = get_transcript_dates(ticker)
        if not dates:
            y, q = date_to_fiscal_quarter(target_date)
            return y, q, target_date

        target_dt = datetime.strptime(target_date, "%Y-%m-%d")

        # 1. Try exact match first
        for d in dates:
            d_date = d.get("date", "")[:10]
            if d_date == target_date:
                y = d.get("year") or d.get("calendar_year")
                q = d.get("quarter") or d.get("calendar_quarter")
                if y and q:
                    return int(y), int(q), d_date

        # 2. Try fuzzy match (±3 days)
        for d in dates:
            d_date = d.get("date", "")[:10]
            try:
                fmp_dt = datetime.strptime(d_date, "%Y-%m-%d")
                diff_days = abs((target_dt - fmp_dt).days)
                if diff_days <= 3:
                    y = d.get("year") or d.get("calendar_year")
                    q = d.get("quarter") or d.get("calendar_quarter")
                    if y and q:
                        return int(y), int(q), d_date
            except:
                continue

        # 3. Use the latest available transcript before target date
        for d in dates:
            d_date = d.get("date", "")[:10]
            try:
                fmp_dt = datetime.strptime(d_date, "%Y-%m-%d")
                if fmp_dt <= target_dt:
                    y = d.get("year") or d.get("calendar_year")
                    q = d.get("quarter") or d.get("calendar_quarter")
                    if y and q:
                        return int(y), int(q), d_date
            except:
                continue

        # 4. Final fallback: infer from date
        y, q = date_to_fiscal_quarter(target_date)
        if y and q:
            return y, q, target_date
    except Exception as e:
        print(f"  Warning: Could not get quarter for {ticker}: {e}", flush=True)
    return None, None, target_date


def determine_result_t30(predicted: str, direction: int, actual: Optional[float]) -> str:
    """
    Determine if prediction was correct for T+30 horizon.
    Direction 0-10: 0-4 Bearish, 5 Neutral, 6-10 Bullish
    """
    if actual is None or predicted in ("N/A", "UNKNOWN", None, ""):
        return "N/A"

    pred_upper = str(predicted).upper()

    # Map direction to prediction if predicted is N/A
    if pred_upper == "N/A" and direction is not None:
        try:
            d = int(direction)
            if d <= 4:
                pred_upper = "DOWN"
            elif d >= 6:
                pred_upper = "UP"
            else:
                pred_upper = "NEUTRAL"
        except (TypeError, ValueError):
            pass

    if pred_upper == "UP" or pred_upper == "BULLISH":
        return "CORRECT" if actual > 0 else "WRONG"
    elif pred_upper == "DOWN" or pred_upper == "BEARISH":
        return "CORRECT" if actual < 0 else "WRONG"
    elif pred_upper == "NEUTRAL":
        return "SKIP"

    return "N/A"


def extract_tag_from_notes(note_text: str, tag_pattern: str = "ShortTermTag") -> str:
    """Extract tag from helper note."""
    if not note_text:
        return "N/A"
    import re
    # Look for ShortTermTag: Bullish/Bearish/Neutral
    match = re.search(rf"{tag_pattern}:\s*(Bullish|Bearish|Neutral|Unclear)", note_text, re.IGNORECASE)
    if match:
        return match.group(1).capitalize()
    return "N/A"


async def analyze_single(item: Dict, idx: int, total: int, semaphore: asyncio.Semaphore, json_path: Path = None) -> Dict:
    """Analyze a single ticker and write result incrementally."""
    async with semaphore:
        analysis_start = time.time()
        ticker = item["ticker"]
        category = item["category"]
        target_date = item["date"]
        actual_t1 = item["change"]  # T+1 actual from PDF (for reference)

        print(f"[{idx}/{total}] {ticker} ({category}) date={target_date}...", end=" ", flush=True)

        result_row = {
            "ticker": ticker,
            "date": target_date,
            "year": None,
            "quarter": None,
            "category": category,
            "predicted": "N/A",
            "direction": None,
            "confidence": None,
            "actual_t1": actual_t1,  # T+1 actual from PDF
            "t30_from_date": None,
            "t30_to_date": None,
            "t30_from_close": None,
            "t30_to_close": None,
            "t30_change_pct": None,
            "t30_trading_days": None,
            "result_t30": "N/A",
            "status": "pending",
            "error": None,
            "elapsed": 0,
            "main_summary": None,
            "short_term_tag": None,
            "tag_financials": None,
            "tag_past": None,
            "tag_peers": None,
            "notes_financials": None,
            "notes_past": None,
            "notes_peers": None,
        }

        try:
            year, quarter, date_str = get_quarter_for_date(ticker, target_date)
            if not year or not quarter:
                result_row["status"] = "NO_QUARTERS"
                result_row["error"] = "Could not determine quarter"
                result_row["elapsed"] = time.time() - analysis_start
                print(f"NO_QUARTERS", flush=True)
                return result_row

            result_row["year"] = year
            result_row["quarter"] = quarter
            result_row["date"] = date_str

            analysis_result = await analyze_earnings_async(ticker, year, quarter, skip_cache=True, skip_ingestion=True)
            elapsed = time.time() - analysis_start
            result_row["elapsed"] = elapsed

            if analysis_result and "error" not in analysis_result:
                agentic_result = analysis_result.get("agentic_result", {})
                if isinstance(agentic_result, dict):
                    # Extract prediction and direction
                    result_row["predicted"] = agentic_result.get("prediction", "N/A")
                    result_row["direction"] = agentic_result.get("score")  # 0-10
                    result_row["confidence"] = agentic_result.get("confidence")
                    result_row["main_summary"] = agentic_result.get("summary", "")
                    result_row["short_term_tag"] = agentic_result.get("prediction", "N/A")

                    # Extract detailed notes from raw
                    raw = agentic_result.get("raw", {})
                    if isinstance(raw, dict):
                        notes = raw.get("notes", {})
                        if isinstance(notes, dict):
                            result_row["notes_financials"] = notes.get("financials", "")
                            result_row["notes_past"] = notes.get("past", "")
                            result_row["notes_peers"] = notes.get("peers", "")
                            result_row["tag_financials"] = extract_tag_from_notes(notes.get("financials", ""))
                            result_row["tag_past"] = extract_tag_from_notes(notes.get("past", ""))
                            result_row["tag_peers"] = extract_tag_from_notes(notes.get("peers", ""))

                # Compute T+30 actual return
                t30_result = compute_t30_return(ticker, date_str, "", holding_days=30)
                if t30_result:
                    result_row["t30_from_date"] = t30_result.get("from_date")
                    result_row["t30_to_date"] = t30_result.get("to_date")
                    result_row["t30_from_close"] = t30_result.get("from_close")
                    result_row["t30_to_close"] = t30_result.get("to_close")
                    result_row["t30_change_pct"] = t30_result.get("change_pct")
                    result_row["t30_trading_days"] = t30_result.get("trading_days")

                # Determine result based on T+30 actual change
                result_row["result_t30"] = determine_result_t30(
                    result_row["predicted"],
                    result_row["direction"],
                    result_row["t30_change_pct"]
                )
                result_row["status"] = "success"

                dir_str = f"Dir:{result_row['direction']}" if result_row['direction'] else ""
                t30_str = f"T+30:{result_row['t30_change_pct']}%" if result_row['t30_change_pct'] is not None else "T+30:N/A"
                print(f"{result_row['predicted']} {dir_str} {t30_str} -> {result_row['result_t30']} [{elapsed:.0f}s]", flush=True)
            else:
                error_msg = analysis_result.get("error", "Unknown") if analysis_result else "No result"
                result_row["status"] = "ERROR"
                result_row["error"] = error_msg[:200]
                print(f"ERROR - {error_msg[:50]} [{elapsed:.0f}s]", flush=True)

        except Exception as e:
            elapsed = time.time() - analysis_start
            result_row["status"] = "EXCEPTION"
            result_row["error"] = str(e)[:200]
            result_row["elapsed"] = elapsed
            print(f"EXCEPTION - {str(e)[:50]} [{elapsed:.0f}s]", flush=True)

        # Incremental write: save result immediately
        if json_path:
            await append_result_async(result_row, json_path)

        return result_row


async def main():
    global INCREMENTAL_LOCK
    # Initialize the lock inside the event loop to avoid event loop attachment issues
    INCREMENTAL_LOCK = asyncio.Lock()

    print("=" * 100, flush=True)
    print(f"BATCH TEST 200 TICKERS using {PROFILE_NAME} (T+30 trading days)", flush=True)
    print(f"Started: {datetime.now().isoformat()}", flush=True)
    print("=" * 100, flush=True)

    if not apply_profile(PROFILE_NAME):
        print(f"Failed to apply profile {PROFILE_NAME}, exiting.", flush=True)
        return []

    # Load tickers from CSV
    tickers = load_tickers_from_csv(CSV_FILE)
    total = len(tickers)
    print(f"\nLoaded {total} tickers from {CSV_FILE}\n", flush=True)

    # Create incremental JSON file at start (with empty array)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_file = Path(__file__).parent / f"batch_garen1209_30_{timestamp}.json"
    with open(json_file, "w") as f:
        json.dump([], f)
    print(f"Incremental output: {json_file}\n", flush=True)

    start_time = time.time()
    semaphore = asyncio.Semaphore(CONCURRENCY)

    # Track progress for 10-minute summaries
    results = []
    last_summary_time = time.time()
    summary_interval = 600  # 10 minutes

    async def run_with_progress():
        nonlocal last_summary_time
        tasks = [
            analyze_single(item, idx, total, semaphore, json_path=json_file)
            for idx, item in enumerate(tickers, 1)
        ]

        for coro in asyncio.as_completed(tasks):
            result = await coro
            results.append(result)

            # Check if 10 minutes have passed
            current_time = time.time()
            if current_time - last_summary_time >= summary_interval:
                print_interim_summary(results, start_time)
                last_summary_time = current_time

    await run_with_progress()

    elapsed = time.time() - start_time

    # Final Summary
    print("\n" + "=" * 100, flush=True)
    print("FINAL RESULTS SUMMARY (T+30 Horizon)", flush=True)
    print("=" * 100, flush=True)

    success = [r for r in results if r.get("status") == "success"]
    errors = [r for r in results if r.get("status") != "success"]

    print(f"\nTotal: {total}")
    print(f"Success: {len(success)}")
    print(f"Errors: {len(errors)}")

    if success:
        # By prediction
        bullish_pred = [r for r in success if str(r.get("predicted", "")).upper() in ("UP", "BULLISH")]
        bearish_pred = [r for r in success if str(r.get("predicted", "")).upper() in ("DOWN", "BEARISH")]
        neutral_pred = [r for r in success if str(r.get("predicted", "")).upper() in ("NEUTRAL",)]

        print(f"\nPrediction Distribution:")
        print(f"  Bullish: {len(bullish_pred)}")
        print(f"  Bearish: {len(bearish_pred)}")
        print(f"  Neutral: {len(neutral_pred)}")

        # Direction distribution (0-10)
        print(f"\nDirection Score Distribution (0-10):")
        for d in range(0, 11):
            count = len([r for r in success if r.get("direction") == d])
            if count > 0:
                label = {0: "Extreme Bear", 1: "V.Strong Bear", 2: "Strong Bear", 3: "Mod Bear",
                         4: "Mild Bear", 5: "Neutral", 6: "Mild Bull", 7: "Mod Bull",
                         8: "Strong Bull", 9: "V.Strong Bull", 10: "Extreme Bull"}.get(d, "")
                print(f"  {d} ({label}): {count}")

        # T+30 Results
        correct = [r for r in success if r.get("result_t30") == "CORRECT"]
        wrong = [r for r in success if r.get("result_t30") == "WRONG"]
        skip = [r for r in success if r.get("result_t30") == "SKIP"]
        na = [r for r in success if r.get("result_t30") == "N/A"]

        print(f"\nT+30 Results:")
        print(f"  CORRECT: {len(correct)}")
        print(f"  WRONG: {len(wrong)}")
        print(f"  SKIP (Neutral): {len(skip)}")
        print(f"  N/A (No T+30 data): {len(na)}")

        trades = len(correct) + len(wrong)
        if trades > 0:
            acc = len(correct) / trades * 100
            print(f"\n*** T+30 Win Rate: {acc:.1f}% ({len(correct)}/{trades}) ***")

        # By category
        print(f"\nBy Category:")
        for cat in ["GAINER", "LOSER"]:
            cat_success = [r for r in success if r.get("category") == cat]
            cat_correct = len([r for r in cat_success if r.get("result_t30") == "CORRECT"])
            cat_wrong = len([r for r in cat_success if r.get("result_t30") == "WRONG"])
            cat_trades = cat_correct + cat_wrong
            if cat_trades > 0:
                cat_acc = cat_correct / cat_trades * 100
                print(f"  {cat}: {cat_acc:.1f}% ({cat_correct}/{cat_trades})")

        # Average T+30 return by prediction
        print(f"\nAverage T+30 Return by Prediction:")
        for pred_type, pred_list in [("Bullish", bullish_pred), ("Bearish", bearish_pred), ("Neutral", neutral_pred)]:
            returns = [r.get("t30_change_pct") for r in pred_list if r.get("t30_change_pct") is not None]
            if returns:
                avg_ret = sum(returns) / len(returns)
                print(f"  {pred_type}: {avg_ret:.2f}% avg (n={len(returns)})")

    # JSON already saved incrementally
    print(f"\nJSON (incremental): {json_file}")

    # Save to CSV with all details (uses same timestamp from json_file)
    csv_output = json_file.with_suffix(".csv")
    fieldnames = [
        "ticker", "date", "year", "quarter", "category",
        "predicted", "direction", "confidence",
        "actual_t1", "t30_from_date", "t30_to_date", "t30_from_close", "t30_to_close",
        "t30_change_pct", "t30_trading_days", "result_t30",
        "status", "error", "elapsed",
        "short_term_tag", "tag_financials", "tag_past", "tag_peers",
        "main_summary", "notes_financials", "notes_past", "notes_peers"
    ]
    with open(csv_output, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            row = {k: r.get(k, "") for k in fieldnames}
            writer.writerow(row)
    print(f"CSV saved to: {csv_output}")

    print(f"\nTotal time: {elapsed:.0f}s ({elapsed/60:.1f} min)", flush=True)
    print(f"Avg per ticker: {elapsed/total:.1f}s", flush=True)

    return results


def print_interim_summary(results: List[Dict], start_time: float):
    """Print interim summary every 10 minutes."""
    elapsed = time.time() - start_time
    success = [r for r in results if r.get("status") == "success"]
    errors = [r for r in results if r.get("status") != "success"]

    print("\n" + "=" * 60, flush=True)
    print(f"INTERIM SUMMARY @ {elapsed/60:.1f} min ({len(results)} processed)", flush=True)
    print("=" * 60, flush=True)
    print(f"Success: {len(success)}, Errors: {len(errors)}", flush=True)

    if success:
        correct = len([r for r in success if r.get("result_t30") == "CORRECT"])
        wrong = len([r for r in success if r.get("result_t30") == "WRONG"])
        skip = len([r for r in success if r.get("result_t30") == "SKIP"])
        trades = correct + wrong
        if trades > 0:
            acc = correct / trades * 100
            print(f"T+30 Win Rate: {acc:.1f}% ({correct}/{trades}), SKIP: {skip}", flush=True)

        # Direction distribution
        dir_counts = {d: len([r for r in success if r.get("direction") == d]) for d in range(0, 11)}
        non_zero = {k: v for k, v in dir_counts.items() if v > 0}
        print(f"Direction: {non_zero}", flush=True)

    print("=" * 60 + "\n", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
