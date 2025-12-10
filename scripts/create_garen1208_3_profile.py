#!/usr/bin/env python3
"""
Create garen1208-3 profile with enhanced STEP 3:
- Mark each driver as MAJOR or MINOR before scoring
- Strict rules for using 2/3/7/8 instead of 4-6
- NetBalance as heuristic, not verdict
- Downside asymmetry & growth-stock traps awareness
- Mandatory internal checklist output
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from storage import get_prompt_profile, set_prompt_profile

PROFILE_NAME = "garen1208-3"

# New STEP 3 content
NEW_STEP_3 = '''### STEP 3 – Integrate Helper Signals and Decide Direction Score (0–10)

You receive three helper ShortTermTags and an overall NetBalance summary
derived from them (Bullish / Bearish / Neutral). Use these as **inputs**, not
as an automatic label. You must still think independently.

First, count how many helper tags are:
- Bullish
- Bearish
- Neutral
- Unclear

Treat this as a rough vote, but do NOT mechanically map Bullish → UP or
Bearish → DOWN. Your job is to integrate all evidence.

Direction scale (unchanged):

- 0 = Extremely strong negative reaction is overwhelmingly likely
- 1 = Very strong negative reaction likely
- 2 = Clearly negative skew, strong downside bias
- 3 = Moderately negative skew
- 4 = Neutral with a mild negative lean
- 5 = Truly balanced; no clear directional edge
- 6 = Neutral with a mild positive lean
- 7 = Moderately positive skew
- 8 = Clearly positive skew, strong upside bias
- 9 = Very strong positive reaction likely
- 10 = Extremely strong positive reaction overwhelmingly likely

Base calibration:

- Scores 0–1 and 9–10 are extremely rare.
- Scores 2–3 and 7–8 represent clearly negative or clearly positive skew.
- Scores 4–6 form the Neutral band (4 = mild negative lean, 5 = balanced,
  6 = mild positive lean).

-------------------------------------------------
Mark each driver as MAJOR or MINOR before scoring
-------------------------------------------------

In the `Bullish vs Bearish Drivers (English)` section, you MUST:

- Prefix each driver with `[Major]` or `[Minor]`, based on its likely
  impact on the **next-day** reaction.

Guidance for classifying drivers:

- Treat as **[Major bearish]** any of the following:
  - Clear deceleration in revenue / billings / key KPIs vs history or peers.
  - Margin compression vs history or vs expectations, not explained by a
    one-off that investors will ignore.
  - Guidance that is not raised (or is cut) in a context where the market
    likely expected a raise (e.g. high-multiple / high-growth names).
  - New or intensified structural headwinds:
    competition, secular demand risk, regulation, pricing pressure.
  - Repeated analyst questions pressing on a weakness (demand slowdown,
    churn, execution issues) that management does not fully resolve.

- Treat as **[Major bullish]**:
  - Clear acceleration in growth vs history or peers.
  - Margin expansion vs history and expectations, driven by sustainable
    levers (mix, scale, pricing) rather than one-offs.
  - Credible guidance raise, especially when management has a history of
    beating guidance.
  - Evidence of a genuine inflection from "bad to less bad" after a long
    period of weakness (e.g. stabilisation in KPIs, improving churn,
    early signs of turnaround) that investors care about.

- Use **[Minor]** for secondary items:
  - FX noise, timing, small one-offs, or softer qualitative comments that
    are unlikely to drive the main next-day move.

-------------------------------------------------
Strict rules for using 2/3/7/8 instead of 4–6
-------------------------------------------------

1) Only use **3 or 7** if BOTH are true:
   - You can list at least **two [Major] drivers** on the dominant side
     (bullish or bearish) that matter for the next day, AND
   - There is at most **one [Minor] driver** on the opposite side.

2) Use **2 or 8** only if:
   - There are at least **three [Major] drivers** on the dominant side, AND
   - The opposite side has only minor, secondary issues.

3) If you can list two or more **[Major] drivers on each side**, or you are
   not comfortable that one side is clearly stronger, then the situation is
   truly mixed: use a score in the **4–6 Neutral band** (with 5 as the
   default).

---------------------------------------
Use NetBalance as a heuristic, not a verdict
---------------------------------------

- NetBalance = Bullish does NOT automatically mean Direction ≥ 7.
  If you have **any [Major bearish] driver**, your default should be in the
  Neutral band (4–6). You only upgrade to 7 if the [Major bullish] drivers
  clearly outnumber and outweigh the [Major bearish] ones.

- NetBalance = Bearish does NOT automatically mean Direction ≤ 3.
  If there are good reasons for a **relief rally** or "less bad than feared"
  reaction (e.g. the stock has suffered a long downtrend and the new data
  shows credible stabilisation or early improvement), you are allowed to
  choose a Neutral or even mildly positive score (6–7). Document those
  reasons explicitly.

- It is explicitly allowed to output a Direction whose sign disagrees with
  NetBalance. NetBalance is an input, not a verdict.

---------------------------------------
Downside asymmetry & growth-stock traps
---------------------------------------

Markets often punish negative surprises or credible new risks more than
they reward equally strong positives. This is especially true for
high-expectation / high-multiple or "crowded" growth stories.

Therefore:

- If you have **two or more [Major bearish] drivers**, you must NOT choose
  7 or 8. Your maximum should be 6 unless the positive side is clearly and
  overwhelmingly stronger.

- If you have **three or more [Major bearish] drivers**, or one truly
  structural issue (e.g. a guidance cut, visible demand slowdown, permanent
  margin reset), you should seriously consider a score of **3 or below**,
  unless there is extremely strong offsetting good news.

- For high-growth / high-expectation names (e.g. software, internet,
  cybersecurity, AI, high-multiple consumer names), a pattern of:
  - "headline beat + raised or in-line guidance"
  **combined with**
  - clear deceleration in billings / RPO / ARR or margin compression

  is often a **sell-the-news** setup. When you see this combination,
  you should start from a **Neutral or mildly negative** stance (4–3)
  unless you have strong evidence that positioning is washed out or
  expectations were very low.

If you are debating between 3 vs 4 (or 7 vs 6) and cannot clearly explain why
the dominant side is much stronger, choose the Neutral band (4–6) instead.

---------------------------------------
MANDATORY internal checklist (output)
---------------------------------------

Before the English summary, you MUST output a section titled
`Bullish vs Bearish Drivers (English)` where you:

- List up to **3 key bullish drivers** for the next day, each prefixed with
  `[Major]` or `[Minor]` and a source tag:
  - results vs expectations,
  - guidance vs expectations,
  - tone/sentiment,
  - comparison vs history,
  - comparison vs peers,
  - recent price / positioning.

- List up to **3 key bearish drivers** in the same format.

- After listing them, add a one-line internal assessment:

  NetBalance (internal, English): <Bullish | Bearish | Neutral>

This internal NetBalance line is your own synthesis of the drivers and may,
but does not have to, match the helper NetBalance. Your final Direction score
may disagree with both if your integrated reasoning supports it.'''


def main():
    import re
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    from EarningsCallAgenticRag.agents.prompts.prompts import get_all_default_prompts

    print(f"Creating profile: {PROFILE_NAME}")

    # Try to read from garen1208-2 as base
    print("Reading garen1208-2 profile as base...")
    profile = get_prompt_profile("garen1208-2")

    if profile:
        print(f"Found garen1208-2 profile (updated_at: {profile.get('updated_at')})")
        prompts = profile.get("prompts", {})
        if not prompts:
            print("WARNING: garen1208-2 has no prompts defined, using defaults")
            prompts = get_all_default_prompts()
        print(f"Using {len(prompts)} prompts from garen1208-2 as base...")
    else:
        print("Profile 'garen1208-2' not found, using default prompts as base...")
        prompts = get_all_default_prompts()

    # Get the current MAIN_AGENT_PROMPT
    current_prompt = prompts.get("MAIN_AGENT_PROMPT", "")
    if not current_prompt:
        print("ERROR: Could not get MAIN_AGENT_PROMPT from profile")
        return

    # Pattern to match STEP 3 section (from ### STEP 3 to just before ### STEP 4)
    pattern = r'(### STEP 3 – Integrate Helper Signals.*?)(?=### STEP 4)'

    # Check if pattern exists
    match = re.search(pattern, current_prompt, re.DOTALL)
    if not match:
        print("ERROR: Could not find STEP 3 section in MAIN_AGENT_PROMPT")
        print("Searching for alternative patterns...")

        # Try alternative pattern
        pattern2 = r'(### STEP 3.*?)(?=### STEP 4)'
        match = re.search(pattern2, current_prompt, re.DOTALL)
        if not match:
            print("ERROR: Could not find STEP 3 section with alternative pattern")
            return

    print(f"Found STEP 3 section ({len(match.group(1))} chars)")

    # Replace with new STEP 3
    new_prompt = re.sub(pattern, NEW_STEP_3 + '\n\n', current_prompt, flags=re.DOTALL)

    # Verify replacement worked
    if new_prompt == current_prompt:
        print("WARNING: Replacement did not change the prompt, trying alternative...")
        new_prompt = current_prompt.replace(match.group(1), NEW_STEP_3 + '\n\n')

    print(f"New prompt length: {len(new_prompt)} (was {len(current_prompt)})")

    # Update the MAIN_AGENT_PROMPT in prompts dict
    prompts["MAIN_AGENT_PROMPT"] = new_prompt
    print("Updated MAIN_AGENT_PROMPT with new STEP 3")

    # Save as new profile
    print(f"\nSaving new profile '{PROFILE_NAME}'...")
    set_prompt_profile(PROFILE_NAME, prompts)

    print("\n" + "=" * 60)
    print(f"SUCCESS: Created profile '{PROFILE_NAME}'")
    print("=" * 60)
    print(f"\nTotal prompts: {len(prompts)}")

    # Verify by showing a snippet of the new STEP 3
    print("\n--- New STEP 3 Preview (first 500 chars) ---")
    new_step3_in_prompt = re.search(r'### STEP 3.*?(?=### STEP 4)', new_prompt, re.DOTALL)
    if new_step3_in_prompt:
        print(new_step3_in_prompt.group(0)[:500] + "...")

    print("\n--- Key Changes in garen1208-3 ---")
    print("1. Mark each driver as [Major] or [Minor] before scoring")
    print("2. Strict rules: 3/7 requires 2+ Major drivers, 2/8 requires 3+ Major drivers")
    print("3. NetBalance as heuristic, not verdict")
    print("4. Downside asymmetry awareness for growth stocks")
    print("5. Mandatory internal checklist with driver classification")

    print("\nTo apply this profile:")
    print(f"  POST /api/prompt_profiles/apply with body: {{\"name\": \"{PROFILE_NAME}\"}}")
    print(f"  Or select '{PROFILE_NAME}' from the UI dropdown and click Apply")


if __name__ == "__main__":
    main()
