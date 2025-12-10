#!/usr/bin/env python3
"""
Merge retry results back into the original batch results.
"""

import json
from pathlib import Path
from datetime import datetime

# Files
ORIGINAL_FILE = Path(__file__).parent / "batch_garen1208_3_20251209_011049.json"
RETRY_FILE = Path(__file__).parent / "retry_failed_10_20251209_064154.json"
OUTPUT_FILE = Path(__file__).parent / f"batch_garen1208_3_merged_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"

def main():
    print("=" * 80)
    print("Merging retry results into original batch")
    print("=" * 80)

    # Load original results
    with open(ORIGINAL_FILE, "r") as f:
        original = json.load(f)
    print(f"Loaded {len(original)} results from original batch")

    # Load retry results
    with open(RETRY_FILE, "r") as f:
        retry = json.load(f)
    print(f"Loaded {len(retry)} results from retry batch")

    # Create lookup for retry results by ticker+date
    retry_lookup = {}
    for r in retry:
        key = f"{r['ticker']}_{r['date']}"
        retry_lookup[key] = r

    # Count updates
    updated = 0
    still_error = 0

    # Update original with retry results
    for i, orig in enumerate(original):
        key = f"{orig['ticker']}_{orig['date']}"
        if key in retry_lookup:
            retry_result = retry_lookup[key]
            # Only update if retry was successful
            if retry_result.get("status") == "success":
                # Copy relevant fields from retry
                original[i]["predicted"] = retry_result.get("predicted", "N/A")
                original[i]["confidence"] = retry_result.get("confidence")
                original[i]["direction_score"] = retry_result.get("direction_score")
                original[i]["result"] = retry_result.get("result", "N/A")
                original[i]["status"] = "success"
                original[i]["error"] = None
                original[i]["main_summary"] = retry_result.get("main_summary")
                original[i]["net_balance"] = retry_result.get("net_balance")
                original[i]["tag_financials"] = retry_result.get("tag_financials")
                original[i]["tag_past"] = retry_result.get("tag_past")
                original[i]["tag_peers"] = retry_result.get("tag_peers")
                updated += 1
                print(f"  Updated: {orig['ticker']} {orig['date']} -> {retry_result['predicted']} ({retry_result['result']})")
            else:
                still_error += 1
                print(f"  Still error: {orig['ticker']} {orig['date']} - {retry_result.get('error', 'Unknown')[:50]}")

    print(f"\nUpdated: {updated}, Still error: {still_error}")

    # Save merged results
    with open(OUTPUT_FILE, "w") as f:
        json.dump(original, f, indent=2, default=str, ensure_ascii=False)
    print(f"\nSaved merged results to: {OUTPUT_FILE}")

    # Calculate new statistics
    print("\n" + "=" * 80)
    print("MERGED RESULTS STATISTICS")
    print("=" * 80)

    total = len(original)
    success = [r for r in original if r.get("status") == "success"]
    errors = [r for r in original if r.get("status") != "success"]

    print(f"\nTotal: {total}")
    print(f"Success: {len(success)}")
    print(f"Errors: {len(errors)}")

    if success:
        up_pred = [r for r in success if r.get("predicted") == "UP"]
        down_pred = [r for r in success if r.get("predicted") == "DOWN"]
        neutral_pred = [r for r in success if r.get("predicted") == "NEUTRAL"]

        print(f"\nPrediction Distribution:")
        print(f"  UP: {len(up_pred)}")
        print(f"  DOWN: {len(down_pred)}")
        print(f"  NEUTRAL: {len(neutral_pred)}")

        correct = [r for r in success if r.get("result") == "CORRECT"]
        wrong = [r for r in success if r.get("result") == "WRONG"]
        skip = [r for r in success if r.get("result") == "SKIP"]

        print(f"\nResults:")
        print(f"  CORRECT: {len(correct)}")
        print(f"  WRONG: {len(wrong)}")
        print(f"  SKIP (NEUTRAL): {len(skip)}")

        trades = len(correct) + len(wrong)
        if trades > 0:
            acc = len(correct) / trades * 100
            print(f"\nTrading Accuracy (excl. NEUTRAL): {acc:.1f}% ({len(correct)}/{trades})")
            print(f"NEUTRAL Rate: {len(skip)/len(success)*100:.1f}% ({len(skip)}/{len(success)})")

        # Breakdown by category
        gainer_success = [r for r in success if r.get("category") == "GAINER"]
        loser_success = [r for r in success if r.get("category") == "LOSER"]

        gainer_correct = len([r for r in gainer_success if r.get("result") == "CORRECT"])
        gainer_wrong = len([r for r in gainer_success if r.get("result") == "WRONG"])
        loser_correct = len([r for r in loser_success if r.get("result") == "CORRECT"])
        loser_wrong = len([r for r in loser_success if r.get("result") == "WRONG"])

        print(f"\nBy Category:")
        if gainer_correct + gainer_wrong > 0:
            gainer_acc = gainer_correct / (gainer_correct + gainer_wrong) * 100
            print(f"  GAINER Accuracy: {gainer_acc:.1f}% ({gainer_correct}/{gainer_correct + gainer_wrong})")
        if loser_correct + loser_wrong > 0:
            loser_acc = loser_correct / (loser_correct + loser_wrong) * 100
            print(f"  LOSER Accuracy: {loser_acc:.1f}% ({loser_correct}/{loser_correct + loser_wrong})")

    if errors:
        print(f"\nRemaining Errors ({len(errors)}):")
        for e in errors:
            print(f"  {e['ticker']}: {e.get('error', 'Unknown')[:60]}")

    print("\n" + "=" * 80)
    print("COMPARISON: Before vs After Merge")
    print("=" * 80)
    print("\nOriginal (before merge):")
    print("  Success: 190, Errors: 10")
    print("  Trading Accuracy: 80.6% (100/124)")
    print("  NEUTRAL Rate: 33.0% (66/190)")

    print(f"\nMerged (after retry):")
    print(f"  Success: {len(success)}, Errors: {len(errors)}")
    if trades > 0:
        print(f"  Trading Accuracy: {acc:.1f}% ({len(correct)}/{trades})")
        print(f"  NEUTRAL Rate: {len(skip)/len(success)*100:.1f}% ({len(skip)}/{len(success)})")


if __name__ == "__main__":
    main()
