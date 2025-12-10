#!/usr/bin/env python3
"""
AWS DB vs FMP API 完整分析比較測試
隨機挑選3隻股票，執行完整的 Agent 分析，比較:
1. 使用 AWS FMP DB 的總時間
2. 不使用 AWS FMP DB (純 FMP API) 的總時間
3. Agent 輸出是否有差異
"""

import sys
import os
import random
import time
import json
import asyncio
from pathlib import Path
from datetime import datetime
from copy import deepcopy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# Test tickers from the 200 list - pick fewer since full analysis takes time
ALL_TICKERS = [
    {"ticker": "ORCL", "date": "2025-09-09"},
    {"ticker": "PLTR", "date": "2025-02-03"},
    {"ticker": "DAL", "date": "2025-04-09"},
    {"ticker": "META", "date": "2025-07-30"},
    {"ticker": "LULU", "date": "2025-06-05"},
    {"ticker": "NOW", "date": "2025-04-23"},
    {"ticker": "ADBE", "date": "2025-03-12"},
    {"ticker": "NRG", "date": "2025-05-12"},
]


def get_fiscal_quarter(date_str: str) -> tuple:
    """Parse earnings date to fiscal quarter estimate."""
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    quarter = (dt.month - 1) // 3
    year = dt.year
    if quarter == 0:
        quarter = 4
        year -= 1
    return year, quarter


def extract_key_outputs(result: dict) -> dict:
    """Extract key outputs from analysis result for comparison."""
    if not result or "error" in result:
        return {"error": result.get("error", "Unknown error")}

    agentic = result.get("agentic_result", {})
    if not isinstance(agentic, dict):
        return {"error": "Invalid agentic_result"}

    # Try multiple possible keys for reasoning/summary
    reasoning = (
        agentic.get("reasoning") or
        agentic.get("summary") or
        agentic.get("summary_en") or
        agentic.get("summary_zh") or
        agentic.get("english_summary") or
        agentic.get("chinese_summary") or
        ""
    )

    # Get bullish/bearish drivers
    bullish = agentic.get("bullish_drivers") or agentic.get("bullish") or []
    bearish = agentic.get("bearish_drivers") or agentic.get("bearish") or []

    return {
        "prediction": agentic.get("prediction"),
        "confidence": agentic.get("confidence"),
        "score": agentic.get("score"),
        "direction": agentic.get("direction"),
        "reasoning_summary": reasoning[:1000] if reasoning else None,
        "summary_en": agentic.get("summary_en", "")[:800] if agentic.get("summary_en") else None,
        "summary_zh": agentic.get("summary_zh", "")[:800] if agentic.get("summary_zh") else None,
        "bullish_count": len(bullish) if isinstance(bullish, list) else 0,
        "bearish_count": len(bearish) if isinstance(bearish, list) else 0,
        "bullish_drivers": bullish[:3] if isinstance(bullish, list) else [],
        "bearish_drivers": bearish[:3] if isinstance(bearish, list) else [],
    }


async def run_single_analysis(ticker: str, year: int, quarter: int, use_aws_db: bool) -> tuple:
    """Run a single analysis with or without AWS DB."""
    import fmp_client
    from analysis_engine import analyze_earnings_async

    # Set AWS DB flag
    original_flag = fmp_client.AWS_FMP_ENABLED
    fmp_client.AWS_FMP_ENABLED = use_aws_db

    start_time = time.time()
    try:
        result = await analyze_earnings_async(
            ticker, year, quarter,
            skip_cache=True,
            skip_ingestion=True
        )
        elapsed = time.time() - start_time
        return result, elapsed, None
    except Exception as e:
        elapsed = time.time() - start_time
        return None, elapsed, str(e)
    finally:
        fmp_client.AWS_FMP_ENABLED = original_flag


async def run_comparison():
    """Run comparison test for 3 random tickers."""
    # Random 3 tickers (full analysis takes ~25-30s each)
    selected = random.sample(ALL_TICKERS, 3)

    print("=" * 80)
    print("AWS FMP DB vs FMP API 完整分析比較測試")
    print("=" * 80)
    print(f"\n隨機選取 3 隻股票: {[t['ticker'] for t in selected]}")
    print("每隻股票執行兩次完整分析 (AWS DB / FMP API)")
    print("預計總時間: ~3-4 分鐘\n")

    results = []

    for idx, item in enumerate(selected, 1):
        ticker = item["ticker"]
        date_str = item["date"]
        year, quarter = get_fiscal_quarter(date_str)

        print(f"\n{'='*70}")
        print(f"[{idx}/3] 股票: {ticker} | 日期: {date_str} | FY{year} Q{quarter}")
        print("=" * 70)

        result = {
            "ticker": ticker,
            "date": date_str,
            "year": year,
            "quarter": quarter,
        }

        # ============ Test WITH AWS DB ============
        print("\n[1] 使用 AWS FMP DB 執行完整分析...")
        aws_result, aws_time, aws_error = await run_single_analysis(ticker, year, quarter, use_aws_db=True)

        result["aws_db"] = {
            "time": aws_time,
            "error": aws_error,
            "outputs": extract_key_outputs(aws_result) if not aws_error else {"error": aws_error}
        }

        if aws_error:
            print(f"   ❌ 錯誤: {aws_error}")
        else:
            outputs = result["aws_db"]["outputs"]
            print(f"   ✓ 完成 ({aws_time:.1f}s)")
            print(f"     預測: {outputs.get('prediction')} | 信心: {outputs.get('confidence')} | 分數: {outputs.get('score')}")
            print(f"     看多因素: {outputs.get('bullish_count')} | 看空因素: {outputs.get('bearish_count')}")

        # ============ Test WITHOUT AWS DB (FMP API only) ============
        print("\n[2] 使用 FMP API (不使用 AWS DB) 執行完整分析...")
        api_result, api_time, api_error = await run_single_analysis(ticker, year, quarter, use_aws_db=False)

        result["fmp_api"] = {
            "time": api_time,
            "error": api_error,
            "outputs": extract_key_outputs(api_result) if not api_error else {"error": api_error}
        }

        if api_error:
            print(f"   ❌ 錯誤: {api_error}")
        else:
            outputs = result["fmp_api"]["outputs"]
            print(f"   ✓ 完成 ({api_time:.1f}s)")
            print(f"     預測: {outputs.get('prediction')} | 信心: {outputs.get('confidence')} | 分數: {outputs.get('score')}")
            print(f"     看多因素: {outputs.get('bullish_count')} | 看空因素: {outputs.get('bearish_count')}")

        # ============ Compare ============
        if not aws_error and not api_error:
            speedup = api_time / aws_time if aws_time > 0 else 0
            result["speedup"] = speedup

            # Compare outputs
            aws_out = result["aws_db"]["outputs"]
            api_out = result["fmp_api"]["outputs"]

            diff_notes = []
            if aws_out.get("prediction") != api_out.get("prediction"):
                diff_notes.append(f"預測不同 (AWS: {aws_out.get('prediction')}, API: {api_out.get('prediction')})")
            if aws_out.get("confidence") != api_out.get("confidence"):
                diff_notes.append(f"信心不同 (AWS: {aws_out.get('confidence')}, API: {api_out.get('confidence')})")
            if aws_out.get("score") != api_out.get("score"):
                diff_notes.append(f"分數不同 (AWS: {aws_out.get('score')}, API: {api_out.get('score')})")

            result["diff_notes"] = diff_notes

            print(f"\n   📊 比較結果:")
            print(f"      時間差異: AWS {aws_time:.1f}s vs API {api_time:.1f}s (加速 {speedup:.2f}x)")
            if diff_notes:
                print(f"      ⚠️ 輸出差異: {diff_notes}")
            else:
                print(f"      ✓ 輸出完全一致!")
        else:
            result["speedup"] = None
            result["diff_notes"] = ["有錯誤無法比較"]

        results.append(result)

    # ============ Summary ============
    print("\n" + "=" * 80)
    print("總結報告")
    print("=" * 80)

    valid_results = [r for r in results if r.get("speedup") is not None]

    if valid_results:
        total_aws_time = sum(r["aws_db"]["time"] for r in valid_results)
        total_api_time = sum(r["fmp_api"]["time"] for r in valid_results)
        avg_speedup = sum(r["speedup"] for r in valid_results) / len(valid_results)

        print(f"\n{len(valid_results)} 隻股票完整分析結果:")
        print(f"  AWS FMP DB 總耗時: {total_aws_time:.1f}s (平均 {total_aws_time/len(valid_results):.1f}s/股)")
        print(f"  FMP API 總耗時: {total_api_time:.1f}s (平均 {total_api_time/len(valid_results):.1f}s/股)")
        print(f"  總體加速: {total_api_time / total_aws_time:.2f}x")
        print(f"  平均加速: {avg_speedup:.2f}x")

        # Output differences
        tickers_with_diff = [r["ticker"] for r in valid_results if r.get("diff_notes")]
        print(f"\n輸出差異分析:")
        if tickers_with_diff:
            print(f"  有差異的股票: {tickers_with_diff}")
            for r in valid_results:
                if r.get("diff_notes"):
                    print(f"    - {r['ticker']}: {r['diff_notes']}")
        else:
            print("  ✓ 所有股票 Agent 輸出完全一致!")

        # Per-ticker breakdown
        print(f"\n各股票詳細:")
        print(f"{'Ticker':<8} {'AWS DB':<12} {'FMP API':<12} {'加速':<10} {'預測一致':<10}")
        print("-" * 60)
        for r in valid_results:
            same = "✓ 一致" if not r.get("diff_notes") else "⚠️ 不同"
            print(f"{r['ticker']:<8} {r['aws_db']['time']:.1f}s        {r['fmp_api']['time']:.1f}s        {r['speedup']:.2f}x       {same}")

    # Save results
    output_file = Path(__file__).parent / f"aws_db_full_comparison_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, "w") as f:
        json.dump(results, f, indent=2, default=str, ensure_ascii=False)
    print(f"\n詳細結果已儲存: {output_file}")


if __name__ == "__main__":
    asyncio.run(run_comparison())
