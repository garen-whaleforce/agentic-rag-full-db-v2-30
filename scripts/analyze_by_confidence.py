#!/usr/bin/env python3
"""
Analyze accuracy by confidence level for garen1208-3 results.
"""

import json
from collections import defaultdict
from pathlib import Path

# Load merged results
json_file = Path(__file__).parent / "batch_garen1208_3_merged_20251209_065919.json"
with open(json_file) as f:
    data = json.load(f)

# Filter successful results only
success = [r for r in data if r.get('status') == 'success']

print('=' * 80)
print('garen1208-3 勝率分析 (按 Confidence 分組)')
print('=' * 80)

# Group by confidence
by_confidence = defaultdict(list)
for r in success:
    conf = r.get('confidence')
    if conf is not None:
        # Round to 1 decimal place for grouping
        conf_key = round(conf, 1)
        by_confidence[conf_key].append(r)

# Calculate stats for each confidence level
header = f"{'Confidence':<12} {'Total':<8} {'Trading':<10} {'CORRECT':<10} {'WRONG':<8} {'NEUTRAL':<10} {'Accuracy':<15}"
print(f"\n{header}")
print('-' * 80)

overall_correct = 0
overall_wrong = 0
overall_neutral = 0

for conf in sorted(by_confidence.keys(), reverse=True):
    results = by_confidence[conf]
    total = len(results)
    correct = len([r for r in results if r.get('result') == 'CORRECT'])
    wrong = len([r for r in results if r.get('result') == 'WRONG'])
    neutral = len([r for r in results if r.get('result') == 'SKIP'])

    overall_correct += correct
    overall_wrong += wrong
    overall_neutral += neutral

    trades = correct + wrong
    if trades > 0:
        acc = correct / trades * 100
        acc_str = f"{acc:.1f}% ({correct}/{trades})"
    else:
        acc_str = "N/A (all NEUTRAL)"

    print(f"{conf:<12} {total:<8} {trades:<10} {correct:<10} {wrong:<8} {neutral:<10} {acc_str:<15}")

print('-' * 80)

# Overall stats
total_all = overall_correct + overall_wrong + overall_neutral
trades_all = overall_correct + overall_wrong
if trades_all > 0:
    overall_acc = overall_correct / trades_all * 100
    print(f"{'TOTAL':<12} {total_all:<8} {trades_all:<10} {overall_correct:<10} {overall_wrong:<8} {overall_neutral:<10} {overall_acc:.1f}% ({overall_correct}/{trades_all})")

print()
print('=' * 80)
print('詳細分析')
print('=' * 80)

# High confidence (0.7+) vs Low confidence (<0.7)
high_conf = [r for r in success if r.get('confidence') and r.get('confidence') >= 0.7]
low_conf = [r for r in success if r.get('confidence') and r.get('confidence') < 0.7]

print(f"\n高信心度 (>=0.7):")
high_correct = len([r for r in high_conf if r.get('result') == 'CORRECT'])
high_wrong = len([r for r in high_conf if r.get('result') == 'WRONG'])
high_neutral = len([r for r in high_conf if r.get('result') == 'SKIP'])
high_trades = high_correct + high_wrong
if high_trades > 0:
    print(f"  Total: {len(high_conf)}, Trading: {high_trades}, Accuracy: {high_correct/high_trades*100:.1f}% ({high_correct}/{high_trades})")
    print(f"  CORRECT: {high_correct}, WRONG: {high_wrong}, NEUTRAL: {high_neutral}")

print(f"\n低信心度 (<0.7):")
low_correct = len([r for r in low_conf if r.get('result') == 'CORRECT'])
low_wrong = len([r for r in low_conf if r.get('result') == 'WRONG'])
low_neutral = len([r for r in low_conf if r.get('result') == 'SKIP'])
low_trades = low_correct + low_wrong
if low_trades > 0:
    print(f"  Total: {len(low_conf)}, Trading: {low_trades}, Accuracy: {low_correct/low_trades*100:.1f}% ({low_correct}/{low_trades})")
    print(f"  CORRECT: {low_correct}, WRONG: {low_wrong}, NEUTRAL: {low_neutral}")

# By prediction direction
print(f"\n按預測方向:")
up_pred = [r for r in success if r.get('predicted') == 'UP']
down_pred = [r for r in success if r.get('predicted') == 'DOWN']

up_correct = len([r for r in up_pred if r.get('result') == 'CORRECT'])
up_wrong = len([r for r in up_pred if r.get('result') == 'WRONG'])
down_correct = len([r for r in down_pred if r.get('result') == 'CORRECT'])
down_wrong = len([r for r in down_pred if r.get('result') == 'WRONG'])

if up_correct + up_wrong > 0:
    print(f"  UP 預測: {up_correct/(up_correct+up_wrong)*100:.1f}% ({up_correct}/{up_correct+up_wrong})")
if down_correct + down_wrong > 0:
    print(f"  DOWN 預測: {down_correct/(down_correct+down_wrong)*100:.1f}% ({down_correct}/{down_correct+down_wrong})")

# Confusion Matrix style
print(f"\n混淆矩陣:")
print(f"                    實際漲(GAINER)    實際跌(LOSER)")
up_gainer = len([r for r in up_pred if r.get("category")=="GAINER"])
up_loser = len([r for r in up_pred if r.get("category")=="LOSER"])
down_gainer = len([r for r in down_pred if r.get("category")=="GAINER"])
down_loser = len([r for r in down_pred if r.get("category")=="LOSER"])
neutral_gainer = len([r for r in success if r.get("predicted")=="NEUTRAL" and r.get("category")=="GAINER"])
neutral_loser = len([r for r in success if r.get("predicted")=="NEUTRAL" and r.get("category")=="LOSER"])

print(f"  預測 UP           {up_gainer:<18} {up_loser:<18}")
print(f"  預測 DOWN         {down_gainer:<18} {down_loser:<18}")
print(f"  預測 NEUTRAL      {neutral_gainer:<18} {neutral_loser:<18}")

# Summary table for confidence
print("\n" + "=" * 80)
print("Confidence 與勝率關係總結")
print("=" * 80)
print("""
| Confidence | 樣本數 | 有交易 | 勝率 |
|------------|--------|--------|------|""")

for conf in sorted(by_confidence.keys(), reverse=True):
    results = by_confidence[conf]
    total = len(results)
    correct = len([r for r in results if r.get('result') == 'CORRECT'])
    wrong = len([r for r in results if r.get('result') == 'WRONG'])
    trades = correct + wrong
    if trades > 0:
        acc = correct / trades * 100
        print(f"| {conf:<10} | {total:<6} | {trades:<6} | {acc:.1f}% |")
    else:
        print(f"| {conf:<10} | {total:<6} | {trades:<6} | N/A |")

print(f"| {'TOTAL':<10} | {total_all:<6} | {trades_all:<6} | {overall_acc:.1f}% |")
