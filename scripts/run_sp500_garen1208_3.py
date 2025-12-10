#!/usr/bin/env python3
"""
S&P 500 Batch Analysis using garen1208-3 profile.
- Runs all S&P 500 stocks for 2024 Q4 + 2025 Q1-Q3
- Each ticker runs based on its actual earnings quarters
- No cache (skip_cache=True)
- Progress report every 10 minutes
- Detailed CSV output with all agent outputs
"""

import sys
import os
os.environ['PYTHONUNBUFFERED'] = '1'

import asyncio
import csv
import json
import time
import re
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

import httpx
from analysis_engine import analyze_earnings_async
from storage import set_prompt, get_prompt_profile

# Configuration
PROFILE_NAME = "garen1208-3"
CONCURRENCY = 10  # Conservative for large batch
REPORT_INTERVAL_SECONDS = 600  # 10 minutes
FMP_API_KEY = os.getenv("FMP_API_KEY")
FMP_BASE_URL = os.getenv("FMP_BASE_URL", "https://financialmodelingprep.com/stable").rstrip("/")

# Target quarters: 2024 Q4 + 2025 Q1-Q3
TARGET_QUARTERS = [
    (2024, 4),
    (2025, 1),
    (2025, 2),
    (2025, 3),
]


def get_sp500_constituents() -> List[Dict]:
    """Fetch S&P 500 constituents from FMP API."""
    print("Fetching S&P 500 constituents from FMP...", flush=True)

    url = f"{FMP_BASE_URL}/sp500-constituent?apikey={FMP_API_KEY}"

    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()

            if isinstance(data, list):
                print(f"Retrieved {len(data)} S&P 500 constituents", flush=True)
                return data
            else:
                print(f"Unexpected response format: {type(data)}", flush=True)
                return []
    except Exception as e:
        print(f"Error fetching S&P 500 constituents: {e}", flush=True)
        return []


def get_earnings_transcript_dates(symbol: str) -> List[Dict]:
    """Fetch earnings transcript dates for a symbol from FMP."""
    url = f"{FMP_BASE_URL}/earning-call-transcript-dates?symbol={symbol}&apikey={FMP_API_KEY}"

    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()

            if isinstance(data, list):
                return data
            return []
    except Exception as e:
        return []


def get_historical_price_change(symbol: str, date_str: str) -> Optional[float]:
    """Get T+1 price change for a symbol on a given date."""
    try:
        from fmp_client import _historical_prices
        from datetime import timedelta

        dt = datetime.strptime(date_str, "%Y-%m-%d")
        start = dt
        end = dt + timedelta(days=5)  # Get a few days of data

        prices = _historical_prices(symbol, start, end)

        if prices and len(prices) >= 2:
            # Find the date in prices (or first trading day after)
            t0_row = None
            for p in prices:
                if p.get("date") >= date_str:
                    t0_row = p
                    break

            if t0_row:
                t0_idx = prices.index(t0_row)
                if t0_idx + 1 < len(prices):
                    t1_row = prices[t0_idx + 1]
                    t0_close = float(t0_row.get("close", 0))
                    t1_close = float(t1_row.get("close", 0))
                    if t0_close > 0:
                        return round((t1_close - t0_close) / t0_close * 100, 2)
        return None
    except Exception as e:
        return None


def filter_quarters_for_target(transcript_dates: List[Dict], target_quarters: List[Tuple[int, int]]) -> List[Dict]:
    """Filter transcript dates to only include target quarters."""
    result = []

    for td in transcript_dates:
        # Extract year and quarter from transcript date
        year = td.get("year") or td.get("calendar_year")
        quarter = td.get("quarter") or td.get("calendar_quarter")

        if not year or not quarter:
            # Try to infer from date
            date_str = td.get("date", "")[:10]
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
                year = dt.year
                quarter = (dt.month - 1) // 3 + 1
            except:
                continue

        try:
            year = int(year)
            quarter = int(quarter)
        except:
            continue

        # Check if this quarter is in our target list
        if (year, quarter) in target_quarters:
            result.append({
                "year": year,
                "quarter": quarter,
                "date": td.get("date", "")[:10],
            })

    return result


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


def extract_short_term_tag(note_text: str) -> str:
    """Extract ShortTermTag from helper note."""
    if not note_text:
        return "N/A"
    match = re.search(r"ShortTermTag:\s*(Bullish|Bearish|Neutral|Unclear)", note_text, re.IGNORECASE)
    if match:
        return match.group(1).capitalize()
    return "N/A"


def extract_net_balance(summary_text: str) -> str:
    """Extract NetBalance from main agent output."""
    if not summary_text:
        return "N/A"
    match = re.search(r"NetBalance\s*\([^)]*\):\s*(Bullish|Bearish|Neutral)", summary_text, re.IGNORECASE)
    if match:
        return match.group(1).capitalize()
    return "N/A"


def determine_result(predicted: str, actual: Optional[float]) -> str:
    """Determine if prediction was correct."""
    if actual is None or predicted in ("N/A", "UNKNOWN", None, ""):
        return "N/A"
    pred_upper = str(predicted).upper()
    if pred_upper == "UP":
        return "CORRECT" if actual > 0 else "WRONG"
    elif pred_upper == "DOWN":
        return "CORRECT" if actual < 0 else "WRONG"
    elif pred_upper == "NEUTRAL":
        return "SKIP"
    return "N/A"


# Global tracking
progress_lock = asyncio.Lock()
results_list: List[Dict] = []
start_time: float = 0
last_report_time: float = 0
total_tasks: int = 0


def print_summary_report(results: List[Dict], elapsed_seconds: float, is_final: bool = False):
    """Print a summary report in table format."""
    report_type = "FINAL SUMMARY" if is_final else "10-MIN PROGRESS REPORT"
    print(f"\n{'='*160}", flush=True)
    print(f"{report_type} - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} - Profile: {PROFILE_NAME}", flush=True)
    print(f"Elapsed: {elapsed_seconds/60:.1f} minutes", flush=True)
    print(f"{'='*160}", flush=True)

    total = len(results)
    success = [r for r in results if r.get("status") == "success"]
    errors = [r for r in results if r.get("status") != "success"]

    print(f"\nTotal processed: {total}/{total_tasks}", flush=True)
    print(f"Success: {len(success)}", flush=True)
    print(f"Errors: {len(errors)}", flush=True)

    if success:
        up_pred = [r for r in success if r.get("predicted") == "UP"]
        down_pred = [r for r in success if r.get("predicted") == "DOWN"]
        neutral_pred = [r for r in success if r.get("predicted") == "NEUTRAL"]

        print(f"\nPrediction Distribution: UP={len(up_pred)}, DOWN={len(down_pred)}, NEUTRAL={len(neutral_pred)}", flush=True)

        correct = [r for r in success if r.get("result") == "CORRECT"]
        wrong = [r for r in success if r.get("result") == "WRONG"]
        skip = [r for r in success if r.get("result") == "SKIP"]
        na = [r for r in success if r.get("result") == "N/A"]

        print(f"Results: CORRECT={len(correct)}, WRONG={len(wrong)}, SKIP(NEUTRAL)={len(skip)}, N/A={len(na)}", flush=True)
        trades = len(correct) + len(wrong)
        if trades > 0:
            acc = len(correct) / trades * 100
            print(f"Trading Accuracy (excl. NEUTRAL/N/A): {acc:.1f}% ({len(correct)}/{trades})", flush=True)

        # By quarter
        print(f"\nBy Quarter:", flush=True)
        for year, q in TARGET_QUARTERS:
            q_results = [r for r in success if r.get("year") == year and r.get("quarter") == q]
            q_correct = len([r for r in q_results if r.get("result") == "CORRECT"])
            q_wrong = len([r for r in q_results if r.get("result") == "WRONG"])
            q_trades = q_correct + q_wrong
            if q_trades > 0:
                q_acc = q_correct / q_trades * 100
                print(f"  {year} Q{q}: {q_acc:.1f}% ({q_correct}/{q_trades}) - {len(q_results)} total", flush=True)
            else:
                print(f"  {year} Q{q}: {len(q_results)} total (no trades yet)", flush=True)

        # Print table header
        print(f"\n{'ticker':<8} {'year':<6} {'Q':<3} {'date':<12} {'sector':<20} {'predicted':<10} {'confidence':<11} {'direction':<10} {'actual':<10} {'result':<8}", flush=True)
        print("-" * 160, flush=True)

        # Show last 20 results
        for r in results[-20:]:
            if r.get("status") == "success":
                conf_str = f"{r.get('confidence', 0):.2f}" if r.get('confidence') is not None else "N/A"
                dir_str = str(r.get('direction_score', 'N/A'))
                actual_str = f"{r.get('actual_t1_change', 0):+.2f}%" if r.get('actual_t1_change') is not None else "N/A"
                sector = (r.get('sector', '') or '')[:18]
                print(f"{r.get('ticker', '-'):<8} {r.get('year', '-'):<6} {r.get('quarter', '-'):<3} {r.get('date', '-'):<12} {sector:<20} {r.get('predicted', '-'):<10} {conf_str:<11} {dir_str:<10} {actual_str:<10} {r.get('result', '-'):<8}", flush=True)

    print(f"{'='*160}\n", flush=True)


async def report_progress_periodically():
    """Background task to report progress every 10 minutes."""
    global last_report_time, results_list, start_time
    while True:
        await asyncio.sleep(60)
        current_time = time.time()
        if current_time - last_report_time >= REPORT_INTERVAL_SECONDS:
            async with progress_lock:
                if results_list:
                    elapsed = current_time - start_time
                    print_summary_report(results_list.copy(), elapsed, is_final=False)
                    last_report_time = current_time


async def analyze_single(ticker: str, year: int, quarter: int, date_str: str,
                         sector: str, idx: int, semaphore: asyncio.Semaphore) -> Dict:
    """Analyze a single ticker/quarter combination."""
    global results_list

    async with semaphore:
        analysis_start = time.time()

        print(f"[{idx}/{total_tasks}] {ticker} {year}-Q{quarter} ({date_str})...", flush=True)

        result_row = {
            "ticker": ticker,
            "year": year,
            "quarter": quarter,
            "date": date_str,
            "sector": sector,
            "predicted": "N/A",
            "confidence": None,
            "direction_score": None,
            "actual_t1_change": None,
            "result": "N/A",
            "status": "pending",
            "error": None,
            "elapsed": 0,
            # Detailed agent outputs
            "main_summary": None,
            "net_balance": None,
            "notes_financials": None,
            "notes_past": None,
            "notes_peers": None,
            "tag_financials": None,
            "tag_past": None,
            "tag_peers": None,
            "bullish_drivers": None,
            "bearish_drivers": None,
        }

        try:
            # Get T+1 price change for actual comparison
            actual_t1 = get_historical_price_change(ticker, date_str)
            result_row["actual_t1_change"] = actual_t1

            # Run analysis
            analysis_result = await analyze_earnings_async(ticker, year, quarter, skip_cache=True, skip_ingestion=True)
            elapsed = time.time() - analysis_start
            result_row["elapsed"] = elapsed

            if analysis_result and "error" not in analysis_result:
                agentic_result = analysis_result.get("agentic_result", {})
                if isinstance(agentic_result, dict):
                    result_row["predicted"] = agentic_result.get("prediction", "N/A")
                    result_row["confidence"] = agentic_result.get("confidence")
                    result_row["direction_score"] = agentic_result.get("score")
                    result_row["main_summary"] = agentic_result.get("summary", "")
                    result_row["net_balance"] = extract_net_balance(agentic_result.get("summary", ""))

                    # Extract detailed notes from raw
                    raw = agentic_result.get("raw", {})
                    if isinstance(raw, dict):
                        notes = raw.get("notes", {})
                        if isinstance(notes, dict):
                            result_row["notes_financials"] = notes.get("financials", "")
                            result_row["notes_past"] = notes.get("past", "")
                            result_row["notes_peers"] = notes.get("peers", "")
                            result_row["tag_financials"] = extract_short_term_tag(notes.get("financials", ""))
                            result_row["tag_past"] = extract_short_term_tag(notes.get("past", ""))
                            result_row["tag_peers"] = extract_short_term_tag(notes.get("peers", ""))

                    # Extract bullish/bearish drivers
                    result_row["bullish_drivers"] = agentic_result.get("bullish_drivers", [])
                    result_row["bearish_drivers"] = agentic_result.get("bearish_drivers", [])

                result_row["result"] = determine_result(result_row["predicted"], actual_t1)
                result_row["status"] = "success"

                actual_str = f"{actual_t1:+.1f}%" if actual_t1 is not None else "N/A"
                print(f"  -> {result_row['predicted']} (conf={result_row['confidence']}) Dir={result_row['direction_score']} actual={actual_str} -> {result_row['result']} [{elapsed:.0f}s]", flush=True)
            else:
                error_msg = analysis_result.get("error", "Unknown") if analysis_result else "No result"
                result_row["status"] = "ERROR"
                result_row["error"] = error_msg[:200]
                print(f"  -> ERROR: {error_msg[:80]} [{elapsed:.0f}s]", flush=True)

        except Exception as e:
            elapsed = time.time() - analysis_start
            result_row["status"] = "EXCEPTION"
            result_row["error"] = str(e)[:200]
            result_row["elapsed"] = elapsed
            print(f"  -> EXCEPTION: {str(e)[:80]} [{elapsed:.0f}s]", flush=True)

        async with progress_lock:
            results_list.append(result_row)

        return result_row


def save_results_csv(results: List[Dict], output_file: Path):
    """Save results to CSV file with all agent outputs."""
    fieldnames = [
        "ticker", "year", "quarter", "date", "sector",
        "predicted", "confidence", "direction_score", "actual_t1_change", "result",
        "tag_financials", "tag_past", "tag_peers", "net_balance",
        "bullish_drivers", "bearish_drivers",
        "status", "error", "elapsed",
        "main_summary", "notes_financials", "notes_past", "notes_peers"
    ]
    with open(output_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in results:
            write_row = row.copy()
            # Truncate long text fields
            for field in ["main_summary", "notes_financials", "notes_past", "notes_peers"]:
                if write_row.get(field) and len(str(write_row[field])) > 5000:
                    write_row[field] = str(write_row[field])[:5000] + "...[truncated]"
            # Convert lists to JSON strings
            for field in ["bullish_drivers", "bearish_drivers"]:
                if write_row.get(field) and isinstance(write_row[field], list):
                    write_row[field] = json.dumps(write_row[field], ensure_ascii=False)
            writer.writerow(write_row)
    print(f"\nCSV saved to: {output_file}", flush=True)


async def main():
    global start_time, last_report_time, results_list, total_tasks

    print("=" * 160, flush=True)
    print(f"S&P 500 BATCH ANALYSIS using {PROFILE_NAME}", flush=True)
    print(f"Target Quarters: 2024 Q4 + 2025 Q1-Q3", flush=True)
    print(f"Concurrency: {CONCURRENCY}", flush=True)
    print(f"Report interval: {REPORT_INTERVAL_SECONDS // 60} minutes", flush=True)
    print(f"Cache: DISABLED (skip_cache=True)", flush=True)
    print(f"Started: {datetime.now().isoformat()}", flush=True)
    print("=" * 160, flush=True)

    # Apply profile
    if not apply_profile(PROFILE_NAME):
        print(f"Failed to apply profile {PROFILE_NAME}, exiting.", flush=True)
        return []

    # Get S&P 500 constituents
    constituents = get_sp500_constituents()
    if not constituents:
        print("No S&P 500 constituents found, exiting.", flush=True)
        return []

    # Build task list
    print(f"\nBuilding task list for {len(constituents)} tickers...", flush=True)
    task_list = []

    for i, const in enumerate(constituents):
        ticker = const.get("symbol", "")
        sector = const.get("sector", "")

        if not ticker:
            continue

        if (i + 1) % 50 == 0:
            print(f"  Processing {i + 1}/{len(constituents)} tickers...", flush=True)

        # Get transcript dates for this ticker
        transcript_dates = get_earnings_transcript_dates(ticker)

        if not transcript_dates:
            # No transcripts available, skip
            continue

        # Filter to target quarters
        filtered = filter_quarters_for_target(transcript_dates, TARGET_QUARTERS)

        for q_data in filtered:
            task_list.append({
                "ticker": ticker,
                "year": q_data["year"],
                "quarter": q_data["quarter"],
                "date": q_data["date"],
                "sector": sector,
            })

    total_tasks = len(task_list)
    print(f"\nTotal tasks: {total_tasks} (ticker-quarter combinations)", flush=True)

    if total_tasks == 0:
        print("No tasks to run, exiting.", flush=True)
        return []

    # Summary by quarter
    for year, q in TARGET_QUARTERS:
        count = len([t for t in task_list if t["year"] == year and t["quarter"] == q])
        print(f"  {year} Q{q}: {count} tickers", flush=True)

    start_time = time.time()
    last_report_time = start_time
    results_list = []

    semaphore = asyncio.Semaphore(CONCURRENCY)
    reporter_task = asyncio.create_task(report_progress_periodically())

    # Create async tasks
    tasks = [
        analyze_single(
            task["ticker"], task["year"], task["quarter"], task["date"],
            task["sector"], idx, semaphore
        )
        for idx, task in enumerate(task_list, 1)
    ]

    print(f"\nRunning {total_tasks} analyses with concurrency={CONCURRENCY}...\n", flush=True)

    try:
        await asyncio.gather(*tasks)
    finally:
        reporter_task.cancel()
        try:
            await reporter_task
        except asyncio.CancelledError:
            pass

    elapsed = time.time() - start_time
    print_summary_report(results_list, elapsed, is_final=True)

    # Save results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = Path(__file__).parent / f"sp500_garen1208_3_{timestamp}.csv"
    save_results_csv(results_list, csv_file)

    json_file = Path(__file__).parent / f"sp500_garen1208_3_{timestamp}.json"
    with open(json_file, "w") as f:
        json.dump(results_list, f, indent=2, default=str, ensure_ascii=False)
    print(f"JSON saved to: {json_file}", flush=True)

    print(f"\nTotal time: {elapsed:.0f}s ({elapsed/60:.1f} min)", flush=True)
    if total_tasks > 0:
        print(f"Average per task: {elapsed/total_tasks:.1f}s", flush=True)

    return results_list


if __name__ == "__main__":
    asyncio.run(main())
