#!/usr/bin/env python3
"""
Retry the 10 failed tickers from garen1208-3 batch test.

Failed tickers:
- DG, NOW: Unknown/timeout
- EXPE, AXON, LVS, FISV, CI, TMUS: Azure OpenAI 500 errors
- TTWO: API parsing error
- EXPD: No FMP data (likely will fail again)
"""

import sys
import os
os.environ['PYTHONUNBUFFERED'] = '1'

import asyncio
import csv
import json
import time
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from analysis_engine import analyze_earnings_async
from storage import set_prompt, get_prompt_profile
from fmp_client import get_transcript_dates

CONCURRENCY = 3  # Lower concurrency for retry
PROFILE_NAME = "garen1208-3"

# Failed tickers with their original data
FAILED_TICKERS = [
    {"ticker": "DG", "date": "2025-06-03", "change": 15.85, "category": "GAINER"},
    {"ticker": "NOW", "date": "2025-04-23", "change": 15.49, "category": "GAINER"},
    {"ticker": "EXPE", "date": "2025-11-06", "change": 17.55, "category": "GAINER"},
    {"ticker": "AXON", "date": "2025-08-04", "change": 16.41, "category": "GAINER"},
    {"ticker": "TTWO", "date": "2025-02-06", "change": 14.03, "category": "GAINER"},
    {"ticker": "EXPD", "date": "2025-11-04", "change": 10.84, "category": "GAINER"},
    {"ticker": "LVS", "date": "2025-10-22", "change": 12.39, "category": "GAINER"},
    {"ticker": "FISV", "date": "2025-10-29", "change": -44.04, "category": "LOSER"},
    {"ticker": "CI", "date": "2025-10-30", "change": -17.39, "category": "LOSER"},
    {"ticker": "TMUS", "date": "2025-04-24", "change": -11.22, "category": "LOSER"},
]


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
                        print(f"  Fuzzy match: {target_date} -> {d_date} (diff={diff_days}d)", flush=True)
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
                        print(f"  Using latest available: {d_date} FY{y} Q{q}", flush=True)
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


def extract_short_term_tag(note_text: str) -> str:
    """Extract ShortTermTag from helper note."""
    if not note_text:
        return "N/A"
    import re
    match = re.search(r"ShortTermTag:\s*(Bullish|Bearish|Neutral|Unclear)", note_text, re.IGNORECASE)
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


async def analyze_single(item: Dict, idx: int, total: int, semaphore: asyncio.Semaphore) -> Dict:
    """Analyze a single ticker."""
    async with semaphore:
        analysis_start = time.time()
        ticker = item["ticker"]
        category = item["category"]
        expected_pred = "UP" if category == "GAINER" else "DOWN"
        target_date = item["date"]
        actual_from_pdf = item["change"]

        print(f"\n[{idx}/{total}] {ticker} ({category}) date={target_date}...", flush=True)

        result_row = {
            "ticker": ticker,
            "date": target_date,
            "year": None,
            "quarter": None,
            "category": category,
            "expected_pred": expected_pred,
            "predicted": "N/A",
            "confidence": None,
            "actual": actual_from_pdf,
            "result": "N/A",
            "status": "pending",
            "error": None,
            "elapsed": 0,
            "main_summary": None,
            "net_balance": None,
            "direction_score": None,
            "tag_financials": None,
            "tag_past": None,
            "tag_peers": None,
        }

        try:
            year, quarter, date_str = get_quarter_for_date(ticker, target_date)
            if not year or not quarter:
                result_row["status"] = "NO_QUARTERS"
                result_row["error"] = "Could not determine quarter"
                result_row["elapsed"] = time.time() - analysis_start
                print(f"  {ticker}: NO_QUARTERS", flush=True)
                return result_row

            result_row["year"] = year
            result_row["quarter"] = quarter
            result_row["date"] = date_str

            print(f"  {ticker}: {year}-Q{quarter}", flush=True)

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
                            result_row["tag_financials"] = extract_short_term_tag(notes.get("financials", ""))
                            result_row["tag_past"] = extract_short_term_tag(notes.get("past", ""))
                            result_row["tag_peers"] = extract_short_term_tag(notes.get("peers", ""))

                result_row["result"] = determine_result(result_row["predicted"], actual_from_pdf)
                result_row["status"] = "success"

                tags_str = f"[F:{result_row['tag_financials']} P:{result_row['tag_past']} C:{result_row['tag_peers']}]"
                net_str = f"NetBal:{result_row['net_balance']}" if result_row['net_balance'] != "N/A" else ""
                score_str = f"Score:{result_row['direction_score']}" if result_row['direction_score'] is not None else ""
                print(f"  {ticker}: {result_row['predicted']} (conf={result_row['confidence']}) {score_str} {tags_str} {net_str} actual={actual_from_pdf}% -> {result_row['result']} [{elapsed:.0f}s]", flush=True)
            else:
                error_msg = analysis_result.get("error", "Unknown") if analysis_result else "No result"
                result_row["status"] = "ERROR"
                result_row["error"] = error_msg[:200]
                print(f"  {ticker}: ERROR - {error_msg[:100]} [{elapsed:.0f}s]", flush=True)

        except Exception as e:
            elapsed = time.time() - analysis_start
            result_row["status"] = "EXCEPTION"
            result_row["error"] = str(e)[:200]
            result_row["elapsed"] = elapsed
            print(f"  {ticker}: EXCEPTION - {str(e)[:100]} [{elapsed:.0f}s]", flush=True)

        return result_row


async def main():
    print("=" * 100, flush=True)
    print(f"RETRY FAILED 10 TICKERS using {PROFILE_NAME}", flush=True)
    print(f"Started: {datetime.now().isoformat()}", flush=True)
    print("=" * 100, flush=True)

    if not apply_profile(PROFILE_NAME):
        print(f"Failed to apply profile {PROFILE_NAME}, exiting.", flush=True)
        return []

    total = len(FAILED_TICKERS)
    print(f"\nRetrying {total} failed tickers...\n", flush=True)

    start_time = time.time()
    semaphore = asyncio.Semaphore(CONCURRENCY)

    tasks = [
        analyze_single(item, idx, total, semaphore)
        for idx, item in enumerate(FAILED_TICKERS, 1)
    ]

    results = await asyncio.gather(*tasks)

    elapsed = time.time() - start_time

    # Summary
    print("\n" + "=" * 100, flush=True)
    print("RETRY RESULTS SUMMARY", flush=True)
    print("=" * 100, flush=True)

    success = [r for r in results if r.get("status") == "success"]
    errors = [r for r in results if r.get("status") != "success"]

    print(f"\nTotal: {total}")
    print(f"Success: {len(success)}")
    print(f"Still failing: {len(errors)}")

    if success:
        print(f"\n--- Successful ---")
        for r in success:
            result_emoji = "✓" if r.get("result") == "CORRECT" else ("✗" if r.get("result") == "WRONG" else "○")
            print(f"  {r['ticker']}: {r['predicted']} (conf={r.get('confidence')}) score={r.get('direction_score')} actual={r.get('actual')}% -> {r.get('result')} {result_emoji}")

        correct = [r for r in success if r.get("result") == "CORRECT"]
        wrong = [r for r in success if r.get("result") == "WRONG"]
        skip = [r for r in success if r.get("result") == "SKIP"]
        print(f"\n  CORRECT: {len(correct)}, WRONG: {len(wrong)}, SKIP(NEUTRAL): {len(skip)}")

    if errors:
        print(f"\n--- Still Failing ---")
        for r in errors:
            print(f"  {r['ticker']}: {r.get('status')} - {r.get('error', 'Unknown')[:80]}")

    # Save results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_file = Path(__file__).parent / f"retry_failed_10_{timestamp}.json"
    with open(json_file, "w") as f:
        json.dump(results, f, indent=2, default=str, ensure_ascii=False)
    print(f"\nResults saved to: {json_file}")

    print(f"\nTotal time: {elapsed:.0f}s ({elapsed/60:.1f} min)", flush=True)

    return results


if __name__ == "__main__":
    asyncio.run(main())
