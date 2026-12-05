[![make.fun · u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/Vera-musee/makefun-roblox-radar/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/Vera-musee/makefun-roblox-radar/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

# Undervisited Radar: Rank the Next Roblox Breakout

Entry for the make.fun bounty
[u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
($500, entries close 2026-12-07 04:00 Beijing).

## What it does

`main.py` reads one snapshot of Roblox games and ranks the undervisited
ones — under 25,000 total visits — by how likely they are to reach
100,000 visits in the 30 days after the snapshot. That is the
competition's definition of a breakout.

## How to run

```bash
python3 main.py /path/to/<id>.in /path/to/<id>.out
```

With no arguments it reads the first `*.in` file in `/input` and writes
`/output/<id>.out`, matching the grader's file layout. Python 3.13,
**standard library only**, no network, deterministic, well under the
2-second wall cap per case.

Output: `{"ranked": ["g123", ...]}`, at most 10 ids, each an eligible
game from the snapshot, strongest first. An empty list is a valid
answer — it is what the program returns when the whole platform is
shrinking and nothing looks likely to break out.

## Method

Validated on the kit's 13 public examples (the brief's example plus 12
practice snapshots): every example at or above its pass bar, for
**100/100 dev points** — brief example 1.00; quiet weeks 0.47–0.61;
normal weeks 0.49–0.67; viral weeks 0.63–0.87; no-breakout weeks 1.00
via empty lists.

1. **Baseline** — median of the positive daily visits in the last
   7 days. A median ignores the one-day spikes the kit warns fade
   within days.
2. **Momentum that must still be happening** — the Theil-Sen slope of
   log daily visits over all 14 days, and the same slope over the most
   recent 5 nonzero days. The rate used is the smaller of the two, so a
   spike followed by a decaying tail earns no forward growth. Rates are
   clamped to [−0.05, +0.18] per day.
3. **Spike check** — when the biggest single day is more than 4x the
   baseline, the rate is capped at +0.03/day.
4. **30-day projection** — the baseline compounded at the vetted rate
   with growth fading 2% a day (closed-form geometric sum), multiplied
   by a stickiness factor from the favorites share and the average
   session length, and scaled by the **platform trend** — the median
   growth rate of the established games (25,000+ visits). Viral weeks
   lift everyone, quiet weeks drag down, dead weeks drag down hardest.
5. **Young launches discounted** — games with fewer than 5 active days
   get a x0.3 discount: too little history to tell a real explosion
   from a launch bump. They only fill leftover slots in hot weeks.
6. **Probability and gate** — breakout probability is a logistic on
   (projected 30-day visits / visits still needed − 1) / 0.3, where
   visits still needed = 100,000 − visits. Picks are the games above
   the gate (0.35 normally, 0.55 when the platform trend is ≤ −0.015,
   i.e. a dead week), at most 10. List length adapts to the week: short
   lists in quiet weeks (a long list caps the score even when the picks
   are right), a full 10 in viral weeks.

## Data sources

No live data is used at run time. The program works purely from the
snapshot the grader supplies (`/input/<id>.in`): per-game `visits`,
`favorites`, `avg_session_min`, `days_since_release`, and the 14-day
`daily_visits` series. The snapshots are simulated by make.fun (not
recorded from Roblox), so the model was tuned only on the competition
kit's public examples, never on live Roblox data.

## Files

- `main.py` — the entry (Python 3.13, stdlib only)
- `README.md` — this file
- `LICENSE` — MIT
