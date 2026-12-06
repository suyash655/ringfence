# Solver spike: does CP-SAT beat simple plans in a surge? (risk R1)

**Throwaway test. SYNTHETIC DATA ONLY.** Households, teams and distances come from seeded random numbers, not a real district. The risk weights (1 / (1 + distance/50 m), with case home = 3) and day values (1.0 / 0.6 / 0.3) are **assumptions** made for this test. These numbers decide whether to build the solver. They are not evidence about real outbreaks.

- Script: `spikes/solver_spike.py`
- Raw output: `spikes/results/*_output.txt` and `*_results.json`
- Run date: 2026-12-03 on the dev laptop (8 workers, 5 s time limit per solve)

```
python spikes/solver_spike.py --seeds 10 --time-limit 5                 # plain   (494.6 s wall)
python spikes/solver_spike.py --seeds 10 --time-limit 5 --floor 0.15    # with rule (380.3 s wall)
```

## Setup

- **Grid:** 3/5/8 simultaneous cases × 2/3/4 teams × kits for 50%/80%/120% of the need. That is 27 scenarios × 10 seeds = **270 runs per mode**.
- **Geography:** cases cluster, so rings overlap. 40–120 homes per 150 m ring.
- **Teams:** 25 homes/day, minus 1 for every 100 m between the team's base and the ring.
- **Time:** 3 days.
- **Plans compared:**
  - **FCFS:** all teams go to the earliest-reported ring until it is done.
  - **SOP split:** equal kits per ring, with teams rotating between rings.
  - **Greedy:** each team-day goes wherever it adds the most value right now.
  - **CP-SAT:** the optimiser.
- **Checker:** every plan goes through the same independent checker (single visit, team capacity, kit stock, score recomputed).

## Results: plain mode (270 runs)

| | CP-SAT gain, median | max | CP-SAT better by >1% | CP-SAT worse |
|---|---|---|---|---|
| vs FCFS | **+50.5%** | +153.9% | 270/270 | 0 |
| vs SOP equal split | **+5.8%** | +20.2% | 260/270 | 0 |
| vs greedy | **+0.3%** | +3.1% | 44/270 | 4 |

- **The gap grows with the surge.**
  - vs FCFS: +30.4% (3 cases) → +52.4% (5) → +67.5% (8).
  - vs SOP split: +3.5% → +6.1% → +8.6%.
- **Coverage near cases.** Homes within 50 m of a case reached by end of day 2 (mean per run):
  - FCFS 22.4
  - SOP split 57.3
  - greedy 60.9
  - CP-SAT 60.7
  - out of 71.1 such homes.
- **Case homes on day 1 (mean):** FCFS 1.05; every other plan 2.89.
- **Speed:**
  - median solve 0.97 s, max 5.66 s;
  - 251 runs OPTIMAL, 19 stopped at the time limit (FEASIBLE), worst gap to the proven bound 3.70%.
- **Checker:** 0 failures across all 4 × 270 plans.
- **The 4 runs where CP-SAT lost to greedy** were all time-limited runs (8 cases, 3 teams).

## Results: rule mode, "every ring gets at least 15% of its homes by end of day 2" (270 runs)

- **The rule was impossible in 90/270 runs.** CP-SAT returned INFEASIBLE, which is a proof that no plan can meet the rule with those teams and kits.
- **In the 180 runs where a rule-abiding plan exists, the rule was broken by:**
  - FCFS in 175;
  - SOP split in 18;
  - greedy in 1;
  - CP-SAT in 0.
- **Score gains in those 180 runs:**
  - vs FCFS: median +40.6%;
  - vs SOP split: +5.2%;
  - vs greedy: +0.4%. There were 2 losses to greedy:
  - one time-limited run;
  - one run where CP-SAT was proven optimal under the rule. Greedy scored higher there only because it broke the rule (its 1 break).

## What this means for the pitch (honest reading)

1. **True, and strong:** a computed plan protects far more high-risk homes early than first-come-first-served (median +50%, +67% with 8 cases), and clearly beats an equal split (+6%).
   - **Caveat:** that FCFS or an equal split is what districts actually do is our **assumption**. Verify it in officer interviews before saying it on stage.
2. **False, so don't claim it:** "the optimiser beats a smart heuristic". Greedy gets within 0.3% (median) of optimal on this model, and beat CP-SAT 4 times when the solver hit its time limit.
3. **What only the solver gives, so pitch this instead:**
   - **Proof that the rules can't be met.** That happened in 1 run in 3 under a mild 15% rule. The system can say "no plan covers every ring; you need more teams or kits", and that is the trigger for the Repair agent.
   - **A quality certificate:** "this plan is within X% of the best possible plan".
   - **New rules are added as constraints,** not as rewritten heuristics. Greedy broke the 15% rule once in 180 runs; the solver never did.
4. **Changes for Layer 2:**
   - Warm-start CP-SAT with the greedy plan as a hint, so it can never come out worse than greedy.
   - Keep greedy as the instant fallback.
   - Show "proven optimal / within X% / rules impossible" on the approval card.

Limits of this test:
- single-day travel model;
- no team–ring language or skill matching;
- no stock that must be carried between depots;
- weights chosen by us.

Real data could widen or shrink every gap above.
