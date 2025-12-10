#!/usr/bin/env python3
"""
AWS DB vs FMP API Comparison Test
隨機挑選10隻股票，比較:
1. 使用 AWS FMP DB 的速度
2. 不使用 AWS FMP DB (純 FMP API) 的速度
3. Agent 輸出是否有差異
"""

import sys
import os
import random
import time
import json
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# Test tickers from the 200 list
ALL_TICKERS = [
    {"ticker": "ORCL", "date": "2025-09-09"},
    {"ticker": "IDXX", "date": "2025-08-04"},
    {"ticker": "NRG", "date": "2025-05-12"},
    {"ticker": "APP", "date": "2025-02-12"},
    {"ticker": "PLTR", "date": "2025-02-03"},
    {"ticker": "DAL", "date": "2025-04-09"},
    {"ticker": "DDOG", "date": "2025-11-06"},
    {"ticker": "WST", "date": "2025-07-24"},
    {"ticker": "JBHT", "date": "2025-10-15"},
    {"ticker": "PODD", "date": "2025-05-08"},
    {"ticker": "META", "date": "2025-07-30"},
    {"ticker": "FISV", "date": "2025-10-29"},
    {"ticker": "TTD", "date": "2025-08-07"},
    {"ticker": "ALGN", "date": "2025-07-30"},
    {"ticker": "LULU", "date": "2025-06-05"},
    {"ticker": "UNH", "date": "2025-04-17"},
    {"ticker": "CMG", "date": "2025-10-29"},
    {"ticker": "LLY", "date": "2025-08-07"},
    {"ticker": "ADBE", "date": "2025-03-12"},
    {"ticker": "NOW", "date": "2025-04-23"},
]

def get_fiscal_quarter(date_str: str) -> tuple:
    """Parse earnings date to fiscal quarter estimate."""
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    # Map calendar quarter to previous fiscal quarter (earnings usually report prior quarter)
    quarter = (dt.month - 1) // 3
    year = dt.year
    if quarter == 0:
        quarter = 4
        year -= 1
    return year, quarter


def run_comparison():
    """Run comparison test for 10 random tickers."""
    # Import modules after path setup
    import fmp_client
    from fmp_client import get_company_profile, get_transcript, get_quarterly_financials, get_transcript_dates
    import aws_fmp_db

    # Random 10 tickers
    selected = random.sample(ALL_TICKERS, 10)

    print("=" * 80)
    print("AWS FMP DB vs FMP API 比較測試")
    print("=" * 80)
    print(f"\n隨機選取 10 隻股票: {[t['ticker'] for t in selected]}\n")

    results = []

    for item in selected:
        ticker = item["ticker"]
        date_str = item["date"]
        year, quarter = get_fiscal_quarter(date_str)

        print(f"\n{'='*60}")
        print(f"股票: {ticker} | 日期: {date_str} | FY{year} Q{quarter}")
        print("=" * 60)

        result = {
            "ticker": ticker,
            "date": date_str,
            "year": year,
            "quarter": quarter,
        }

        # ============ Test WITH AWS DB ============
        print("\n[1] 使用 AWS FMP DB...")
        fmp_client.AWS_FMP_ENABLED = True

        aws_start = time.time()
        aws_results = {}

        try:
            # Test get_company_profile
            t1 = time.time()
            profile_aws = get_company_profile(ticker)
            aws_results["profile_time"] = time.time() - t1
            aws_results["profile_data"] = profile_aws

            # Test get_transcript_dates
            t1 = time.time()
            dates_aws = get_transcript_dates(ticker)
            aws_results["transcript_dates_time"] = time.time() - t1
            aws_results["transcript_dates_count"] = len(dates_aws) if dates_aws else 0

            # Test get_transcript
            t1 = time.time()
            transcript_aws = get_transcript(ticker, year, quarter)
            aws_results["transcript_time"] = time.time() - t1
            aws_results["transcript_len"] = len(transcript_aws.get("content", "")) if transcript_aws else 0

            # Test get_quarterly_financials
            t1 = time.time()
            fin_aws = get_quarterly_financials(ticker, limit=4)
            aws_results["financials_time"] = time.time() - t1
            aws_results["financials_income_count"] = len(fin_aws.get("income", [])) if fin_aws else 0

        except Exception as e:
            aws_results["error"] = str(e)

        aws_total = time.time() - aws_start
        aws_results["total_time"] = aws_total
        result["aws_db"] = aws_results

        print(f"   AWS DB 總耗時: {aws_total:.2f}s")
        print(f"   - Profile: {aws_results.get('profile_time', 'N/A'):.3f}s")
        print(f"   - Transcript Dates: {aws_results.get('transcript_dates_time', 'N/A'):.3f}s ({aws_results.get('transcript_dates_count', 0)} records)")
        print(f"   - Transcript: {aws_results.get('transcript_time', 'N/A'):.3f}s ({aws_results.get('transcript_len', 0)} chars)")
        print(f"   - Financials: {aws_results.get('financials_time', 'N/A'):.3f}s ({aws_results.get('financials_income_count', 0)} income records)")

        # ============ Test WITHOUT AWS DB (FMP API only) ============
        print("\n[2] 使用 FMP API (不使用 AWS DB)...")
        fmp_client.AWS_FMP_ENABLED = False

        api_start = time.time()
        api_results = {}

        try:
            # Test get_company_profile
            t1 = time.time()
            profile_api = get_company_profile(ticker)
            api_results["profile_time"] = time.time() - t1
            api_results["profile_data"] = profile_api

            # Test get_transcript_dates
            t1 = time.time()
            dates_api = get_transcript_dates(ticker)
            api_results["transcript_dates_time"] = time.time() - t1
            api_results["transcript_dates_count"] = len(dates_api) if dates_api else 0

            # Test get_transcript
            t1 = time.time()
            transcript_api = get_transcript(ticker, year, quarter)
            api_results["transcript_time"] = time.time() - t1
            api_results["transcript_len"] = len(transcript_api.get("content", "")) if transcript_api else 0

            # Test get_quarterly_financials
            t1 = time.time()
            fin_api = get_quarterly_financials(ticker, limit=4)
            api_results["financials_time"] = time.time() - t1
            api_results["financials_income_count"] = len(fin_api.get("income", [])) if fin_api else 0

        except Exception as e:
            api_results["error"] = str(e)

        api_total = time.time() - api_start
        api_results["total_time"] = api_total
        result["fmp_api"] = api_results

        print(f"   FMP API 總耗時: {api_total:.2f}s")
        print(f"   - Profile: {api_results.get('profile_time', 'N/A'):.3f}s")
        print(f"   - Transcript Dates: {api_results.get('transcript_dates_time', 'N/A'):.3f}s ({api_results.get('transcript_dates_count', 0)} records)")
        print(f"   - Transcript: {api_results.get('transcript_time', 'N/A'):.3f}s ({api_results.get('transcript_len', 0)} chars)")
        print(f"   - Financials: {api_results.get('financials_time', 'N/A'):.3f}s ({api_results.get('financials_income_count', 0)} income records)")

        # ============ Compare ============
        speedup = api_total / aws_total if aws_total > 0 else 0
        result["speedup"] = speedup

        # Check data differences
        diff_notes = []
        if aws_results.get("profile_data") != api_results.get("profile_data"):
            diff_notes.append("Profile 資料有差異")
        if aws_results.get("transcript_len") != api_results.get("transcript_len"):
            diff_notes.append(f"Transcript 長度差異 (AWS: {aws_results.get('transcript_len')}, API: {api_results.get('transcript_len')})")
        if aws_results.get("financials_income_count") != api_results.get("financials_income_count"):
            diff_notes.append(f"Financials 數量差異 (AWS: {aws_results.get('financials_income_count')}, API: {api_results.get('financials_income_count')})")

        result["diff_notes"] = diff_notes

        print(f"\n   速度提升: {speedup:.2f}x")
        if diff_notes:
            print(f"   資料差異: {diff_notes}")
        else:
            print("   資料差異: 無")

        results.append(result)

        # Restore AWS DB for next iteration
        fmp_client.AWS_FMP_ENABLED = True

    # ============ Summary ============
    print("\n" + "=" * 80)
    print("總結報告")
    print("=" * 80)

    total_aws_time = sum(r["aws_db"]["total_time"] for r in results)
    total_api_time = sum(r["fmp_api"]["total_time"] for r in results)
    avg_speedup = sum(r["speedup"] for r in results) / len(results)

    print(f"\n10 隻股票測試結果:")
    print(f"  AWS FMP DB 總耗時: {total_aws_time:.2f}s")
    print(f"  FMP API 總耗時: {total_api_time:.2f}s")
    print(f"  總體速度提升: {total_api_time / total_aws_time:.2f}x")
    print(f"  平均速度提升: {avg_speedup:.2f}x")

    # Count differences
    tickers_with_diff = [r["ticker"] for r in results if r["diff_notes"]]
    print(f"\n資料差異:")
    if tickers_with_diff:
        print(f"  有差異的股票: {tickers_with_diff}")
        for r in results:
            if r["diff_notes"]:
                print(f"    - {r['ticker']}: {r['diff_notes']}")
    else:
        print("  所有股票資料完全一致!")

    # Per-ticker breakdown
    print("\n各股票詳細:")
    print(f"{'Ticker':<8} {'AWS DB':<10} {'FMP API':<10} {'Speedup':<10} {'差異'}")
    print("-" * 60)
    for r in results:
        diff_flag = "有" if r["diff_notes"] else "無"
        print(f"{r['ticker']:<8} {r['aws_db']['total_time']:.2f}s      {r['fmp_api']['total_time']:.2f}s       {r['speedup']:.2f}x       {diff_flag}")

    # Save results
    output_file = Path(__file__).parent / f"aws_db_comparison_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, "w") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"\n詳細結果已儲存: {output_file}")


if __name__ == "__main__":
    run_comparison()
