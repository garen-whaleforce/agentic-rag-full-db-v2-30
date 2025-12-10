#!/usr/bin/env python3
"""
Test 10 tickers with concurrency to verify Direction parsing.
"""

import sys
import os
os.environ['PYTHONUNBUFFERED'] = '1'

import asyncio
import csv
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from analysis_engine import analyze_earnings_async
from storage import set_prompt, get_prompt_profile
from fmp_client import get_transcript_dates

# Configuration
PROFILE_NAME = "garen1208-30day"
CSV_FILE = Path(__file__).parent / "batch_garen1208_3_merged_20251209_065919.csv"
MAX_TICKERS = 10
CONCURRENCY = 10


def apply_profile(profile_name: str) -> bool:
    profile = get_prompt_profile(profile_name)
    if not profile:
        print(f"ERROR: Profile '{profile_name}' not found!", flush=True)
        return False
    prompts = profile.get("prompts", {})
    for key, content in prompts.items():
        set_prompt(key, content)
    print(f"Applied profile '{profile_name}' with {len(prompts)} prompts", flush=True)
    return True


def load_tickers_from_csv(csv_path: Path, max_count: int = 10):
    tickers = []
    with open(csv_path, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if len(tickers) >= max_count:
                break
            tickers.append({
                "ticker": row.get("ticker", row.get("Ticker", "")),
                "date": row.get("date", row.get("Date", "")),
                "change": float(row.get("change", row.get("Change", row.get("change_pct", 0))) or 0),
                "category": row.get("category", row.get("Category", "")),
            })
    return tickers


def date_to_fiscal_quarter(date_str: str):
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        quarter = (dt.month - 1) // 3 + 1
        return dt.year, quarter
    except:
        return None, None


def get_quarter_for_date(ticker: str, target_date: str):
    try:
        dates = get_transcript_dates(ticker)
        if not dates:
            y, q = date_to_fiscal_quarter(target_date)
            return y, q, target_date

        target_dt = datetime.strptime(target_date, "%Y-%m-%d")

        for d in dates:
            d_date = d.get("date", "")[:10]
            if d_date == target_date:
                y = d.get("year") or d.get("calendar_year")
                q = d.get("quarter") or d.get("calendar_quarter")
                if y and q:
                    return int(y), int(q), d_date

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

        y, q = date_to_fiscal_quarter(target_date)
        if y and q:
            return y, q, target_date
    except Exception as e:
        pass
    return None, None, target_date


async def analyze_single(item: dict, idx: int, total: int, semaphore: asyncio.Semaphore):
    async with semaphore:
        ticker = item["ticker"]
        category = item["category"]
        target_date = item["date"]
        actual = item["change"]

        print(f"[{idx}/{total}] {ticker} ({category}) date={target_date}...", end=" ", flush=True)

        year, quarter, date_str = get_quarter_for_date(ticker, target_date)
        if not year or not quarter:
            print(f"NO_QUARTERS", flush=True)
            return None

        start = time.time()
        result = await analyze_earnings_async(ticker, year, quarter, skip_cache=True, skip_ingestion=True)
        elapsed = time.time() - start

        if result and "error" not in result:
            agentic = result.get("agentic_result", {})
            if isinstance(agentic, dict):
                prediction = agentic.get("prediction", "N/A")
                score = agentic.get("score")
                confidence = agentic.get("confidence")

                # Determine result
                if prediction in ("UP", "BULLISH", "Bullish"):
                    result_str = "CORRECT" if actual > 0 else "WRONG"
                elif prediction in ("DOWN", "BEARISH", "Bearish"):
                    result_str = "CORRECT" if actual < 0 else "WRONG"
                elif prediction in ("NEUTRAL", "Neutral"):
                    result_str = "SKIP"
                else:
                    result_str = "UNKNOWN"

                print(f"{prediction} Dir:{score} Conf:{confidence} actual={actual}% -> {result_str} [{elapsed:.0f}s]", flush=True)

                return {
                    "ticker": ticker,
                    "prediction": prediction,
                    "direction": score,
                    "confidence": confidence,
                    "actual": actual,
                    "result": result_str,
                }
        else:
            error = result.get("error", "Unknown") if result else "No result"
            print(f"ERROR: {error[:50]} [{elapsed:.0f}s]", flush=True)
            return None


async def main():
    print("=" * 60, flush=True)
    print(f"TEST 10 TICKERS WITH CONCURRENCY - Verify Direction Parsing", flush=True)
    print(f"Profile: {PROFILE_NAME}", flush=True)
    print(f"Concurrency: {CONCURRENCY}", flush=True)
    print("=" * 60, flush=True)

    if not apply_profile(PROFILE_NAME):
        return

    tickers = load_tickers_from_csv(CSV_FILE, MAX_TICKERS)
    print(f"\nLoaded {len(tickers)} tickers for testing\n", flush=True)

    semaphore = asyncio.Semaphore(CONCURRENCY)
    start_time = time.time()

    tasks = [
        analyze_single(item, idx, len(tickers), semaphore)
        for idx, item in enumerate(tickers, 1)
    ]

    results = await asyncio.gather(*tasks)
    results = [r for r in results if r is not None]

    elapsed = time.time() - start_time

    print("\n" + "=" * 60, flush=True)
    print("SUMMARY", flush=True)
    print("=" * 60, flush=True)

    print(f"\nTotal processed: {len(results)}", flush=True)
    print(f"Total time: {elapsed:.0f}s ({elapsed/60:.1f} min)", flush=True)

    # Prediction distribution
    pred_counts = {}
    for r in results:
        pred = r.get("prediction", "UNKNOWN")
        pred_counts[pred] = pred_counts.get(pred, 0) + 1

    print(f"\nPrediction Distribution:", flush=True)
    for pred, count in sorted(pred_counts.items(), key=lambda x: -x[1]):
        print(f"  {pred}: {count}", flush=True)

    # Direction distribution
    print(f"\nDirection Scores:", flush=True)
    for r in results:
        print(f"  {r['ticker']}: Dir={r['direction']}, Pred={r['prediction']}, Conf={r['confidence']}", flush=True)

    # Result distribution
    result_counts = {}
    for r in results:
        res = r.get("result", "N/A")
        result_counts[res] = result_counts.get(res, 0) + 1

    print(f"\nResult Distribution:", flush=True)
    for res, count in sorted(result_counts.items(), key=lambda x: -x[1]):
        print(f"  {res}: {count}", flush=True)

    # Accuracy
    correct = len([r for r in results if r.get("result") == "CORRECT"])
    wrong = len([r for r in results if r.get("result") == "WRONG"])
    unknown = len([r for r in results if r.get("result") == "UNKNOWN"])
    trades = correct + wrong
    if trades > 0:
        acc = correct / trades * 100
        print(f"\nAccuracy: {acc:.1f}% ({correct}/{trades})", flush=True)

    # Check for UNKNOWN predictions (parsing issue)
    if unknown > 0:
        print(f"\n*** WARNING: {unknown} UNKNOWN predictions found! Direction parsing may still have issues. ***", flush=True)
    else:
        print(f"\n*** SUCCESS: No UNKNOWN predictions. Direction parsing is working correctly. ***", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
