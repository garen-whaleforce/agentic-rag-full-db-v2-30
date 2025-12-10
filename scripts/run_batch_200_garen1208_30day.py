#!/usr/bin/env python3
"""
Batch test 200 tickers using garen1208-30day profile (T+30 trading days horizon).

Features:
- Uses garen1208-30day profile with T+30 trading days prompts
- Direction scoring 1-7 (not 0-10)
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

# Configuration
CONCURRENCY = 10
PROFILE_NAME = "garen1208-30day"
CSV_FILE = Path(__file__).parent / "batch_garen1208_3_merged_20251209_065919.csv"

# Global: incremental output file (set in main)
INCREMENTAL_JSON_FILE: Path = None
INCREMENTAL_LOCK = asyncio.Lock() if hasattr(asyncio, 'Lock') else None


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
    if INCREMENTAL_LOCK is None:
        INCREMENTAL_LOCK = asyncio.Lock()
    async with INCREMENTAL_LOCK:
        # Run file I/O in executor to not block event loop
        loop = asyncio.get_event_loop()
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
    Direction 1-7: 1-3 Bearish, 4 Neutral, 5-7 Bullish
    """
    if actual is None or predicted in ("N/A", "UNKNOWN", None, ""):
        return "N/A"

    pred_upper = str(predicted).upper()

    # Map direction to prediction if predicted is N/A
    if pred_upper == "N/A" and direction is not None:
        if direction <= 3:
            pred_upper = "DOWN"
        elif direction >= 5:
            pred_upper = "UP"
        else:
            pred_upper = "NEUTRAL"

    if pred_upper == "UP" or pred_upper == "BULLISH":
        return "CORRECT" if actual > 0 else "WRONG"
    elif pred_upper == "DOWN" or pred_upper == "BEARISH":
        return "CORRECT" if actual < 0 else "WRONG"
    elif pred_upper == "NEUTRAL":
        return "SKIP"

    return "N/A"


def extract_tag_from_notes(note_text: str, tag_pattern: str = "Tag_") -> str:
    """Extract tag from helper note."""
    if not note_text:
        return "N/A"
    import re
    # Look for Tag_Financials_T30, Tag_Past_T30, Tag_Peers_T30
    match = re.search(rf"{tag_pattern}\w+:\s*(Bullish|Bearish|Neutral)", note_text, re.IGNORECASE)
    if match:
        return match.group(1).capitalize()
    # Fallback to ShortTermTag
    match = re.search(r"ShortTermTag:\s*(Bullish|Bearish|Neutral)", note_text, re.IGNORECASE)
    if match:
        return match.group(1).capitalize()
    return "N/A"


def extract_net_balance(summary_text: str) -> str:
    """Extract NetBalance from main agent output."""
    if not summary_text:
        return "N/A"
    import re
    match = re.search(r"NetBalance\s*\([^)]*\):\s*(Bullish|Bearish|Neutral)", summary_text, re.IGNORECASE)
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
        actual_from_pdf = item["change"]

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
            "actual": actual_from_pdf,
            "result": "N/A",
            "status": "pending",
            "error": None,
            "elapsed": 0,
            "main_summary": None,
            "net_balance": None,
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
                    result_row["direction"] = agentic_result.get("score")  # Now 1-7
                    result_row["confidence"] = agentic_result.get("confidence")
                    result_row["main_summary"] = agentic_result.get("summary", "")
                    result_row["net_balance"] = extract_net_balance(agentic_result.get("summary", ""))
                    result_row["short_term_tag"] = agentic_result.get("prediction", "N/A")

                    # Extract detailed notes from raw
                    raw = agentic_result.get("raw", {})
                    if isinstance(raw, dict):
                        notes = raw.get("notes", {})
                        if isinstance(notes, dict):
                            result_row["notes_financials"] = notes.get("financials", "")
                            result_row["notes_past"] = notes.get("past", "")
                            result_row["notes_peers"] = notes.get("peers", "")
                            result_row["tag_financials"] = extract_tag_from_notes(notes.get("financials", ""), "Tag_Financials")
                            result_row["tag_past"] = extract_tag_from_notes(notes.get("past", ""), "Tag_Past")
                            result_row["tag_peers"] = extract_tag_from_notes(notes.get("peers", ""), "Tag_Peers")

                # Determine result based on T+30 actual change (we use T+1 actual for now)
                result_row["result"] = determine_result_t30(
                    result_row["predicted"],
                    result_row["direction"],
                    actual_from_pdf
                )
                result_row["status"] = "success"

                dir_str = f"Dir:{result_row['direction']}" if result_row['direction'] else ""
                print(f"{result_row['predicted']} {dir_str} actual={actual_from_pdf}% -> {result_row['result']} [{elapsed:.0f}s]", flush=True)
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
    json_file = Path(__file__).parent / f"batch_garen1208_30day_{timestamp}.json"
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
    print("FINAL RESULTS SUMMARY", flush=True)
    print("=" * 100, flush=True)

    success = [r for r in results if r.get("status") == "success"]
    errors = [r for r in results if r.get("status") != "success"]

    print(f"\nTotal: {total}")
    print(f"Success: {len(success)}")
    print(f"Errors: {len(errors)}")

    if success:
        # By prediction
        bullish_pred = [r for r in success if r.get("predicted") in ("UP", "Bullish", "BULLISH")]
        bearish_pred = [r for r in success if r.get("predicted") in ("DOWN", "Bearish", "BEARISH")]
        neutral_pred = [r for r in success if r.get("predicted") in ("NEUTRAL", "Neutral")]

        print(f"\nPrediction Distribution:")
        print(f"  Bullish: {len(bullish_pred)}")
        print(f"  Bearish: {len(bearish_pred)}")
        print(f"  Neutral: {len(neutral_pred)}")

        # Direction distribution (1-7)
        print(f"\nDirection Score Distribution (1-7):")
        for d in range(1, 8):
            count = len([r for r in success if r.get("direction") == d])
            label = {1: "Strong Bear", 2: "Mod Bear", 3: "Mild Bear", 4: "Sideways", 5: "Mild Bull", 6: "Mod Bull", 7: "Strong Bull"}.get(d, "")
            print(f"  {d} ({label}): {count}")

        correct = [r for r in success if r.get("result") == "CORRECT"]
        wrong = [r for r in success if r.get("result") == "WRONG"]
        skip = [r for r in success if r.get("result") == "SKIP"]

        print(f"\nResults (vs T+1 actual):")
        print(f"  CORRECT: {len(correct)}")
        print(f"  WRONG: {len(wrong)}")
        print(f"  SKIP: {len(skip)}")

        trades = len(correct) + len(wrong)
        if trades > 0:
            acc = len(correct) / trades * 100
            print(f"\nTrading Accuracy: {acc:.1f}% ({len(correct)}/{trades})")

        # By category
        for cat in ["GAINER", "LOSER"]:
            cat_success = [r for r in success if r.get("category") == cat]
            cat_correct = len([r for r in cat_success if r.get("result") == "CORRECT"])
            cat_wrong = len([r for r in cat_success if r.get("result") == "WRONG"])
            cat_trades = cat_correct + cat_wrong
            if cat_trades > 0:
                cat_acc = cat_correct / cat_trades * 100
                print(f"  {cat}: {cat_acc:.1f}% ({cat_correct}/{cat_trades})")

    # JSON already saved incrementally
    print(f"\nJSON (incremental): {json_file}")

    # Save to CSV with all details (uses same timestamp from json_file)
    csv_output = json_file.with_suffix(".csv")
    fieldnames = [
        "ticker", "date", "year", "quarter", "category",
        "predicted", "direction", "confidence", "actual", "result",
        "status", "error", "elapsed",
        "net_balance", "short_term_tag",
        "tag_financials", "tag_past", "tag_peers",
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
        correct = len([r for r in success if r.get("result") == "CORRECT"])
        wrong = len([r for r in success if r.get("result") == "WRONG"])
        skip = len([r for r in success if r.get("result") == "SKIP"])
        trades = correct + wrong
        if trades > 0:
            acc = correct / trades * 100
            print(f"Accuracy: {acc:.1f}% ({correct}/{trades}), SKIP: {skip}", flush=True)

        # Direction distribution
        dir_counts = {d: len([r for r in success if r.get("direction") == d]) for d in range(1, 8)}
        print(f"Direction: {dir_counts}", flush=True)

    print("=" * 60 + "\n", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
