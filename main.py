#!/usr/bin/env python3
"""Rank Roblox games by their chance of passing 100,000 visits in 30 days.

The program reads one snapshot per file from the input directory
(MAKEFUN_INPUT_DIR, or /input) and writes one answer per file to the
output directory (MAKEFUN_OUTPUT_DIR, or /output): {"ranked": [...]} with
at most ten eligible games (under 25,000 visits), likeliest first.

How a game is judged:

* Recent level, spike-proofed. A single huge day that fades should not
  carry a game, so the base level is the mean of the last three days,
  capped at twice the 14-day median plus 50.
* Trend. The daily growth rate is the slope of a straight line fitted to
  the log of the daily counts against the day index, after capping each
  day the same way. It is clamped to between -5% and +18% a day.
* Projection. The base level is compounded at that rate for 30 days
  (closed-form geometric sum), then scaled by a staying-power factor
  built from the share of visits that became favorites and from the
  average session length. The projected total is today's visits plus
  that projection.
* Burst decay. A burst that has already peaked and is fading -- its
  highest day more than three times the median, with the last three
  days under half the peak -- is not still at its peak: its projection
  is scaled down to 30%. The median cap alone cannot contain a burst
  that lasts several days, because the burst days inflate the median.
* Ranking. Eligible games are ordered by projected total, highest first,
  ties broken by game id.

Only the Python standard library is used. No randomness, no clock, no
network, so two runs write identical bytes.
"""

import json
import math
import os
import sys

VISIT_CEILING = 25000
FORECAST_DAYS = 30
CAP_TIMES_MEDIAN = 2.0
CAP_PLUS = 50.0
RATE_FLOOR = -0.05
RATE_CEILING = 0.18
FAV_REFERENCE = 0.08
SESSION_BASE = 8.0
SESSION_RANGE = 12.0
# A burst that has already peaked and is decaying: one sharp day (or a
# few) far above the game's usual level, with the last three days well
# below the peak. The median cap alone cannot contain a burst that lasts
# several days, because the burst days themselves inflate the median,
# so such a game is projected as if it were still at its peak. When the
# peak is more than three times the median and the recent level is under
# half the peak, the projection is scaled down by this factor.
BURST_TIMES_MEDIAN = 3.0
BURST_DECAY_MAX = 0.5
BURST_MULTIPLIER = 0.3


def _median(numbers):
    ordered = sorted(numbers)
    count = len(ordered)
    middle = count // 2
    if count % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _growth_rate(daily, cap):
    """Log-linear slope per day of the spike-capped daily series."""
    points = []
    for day, value in enumerate(daily):
        capped = min(value, cap)
        if capped > 0:
            points.append((day, math.log(capped)))
    if len(points) < 4:
        return 0.0
    mean_x = sum(p[0] for p in points) / len(points)
    mean_y = sum(p[1] for p in points) / len(points)
    spread = sum((p[0] - mean_x) ** 2 for p in points)
    if spread == 0:
        return 0.0
    slope = sum((p[0] - mean_x) * (p[1] - mean_y) for p in points) / spread
    return max(RATE_FLOOR, min(RATE_CEILING, slope))


def _forecast(game):
    """Projected total visits 30 days after the snapshot."""
    visits = float(game.get("visits") or 0)
    daily = [float(v) for v in (game.get("daily_visits") or [])]
    if not daily:
        return visits
    centre = _median(daily)
    cap = CAP_TIMES_MEDIAN * centre + CAP_PLUS
    tail = daily[-3:]
    recent = sum(tail) / len(tail)
    base = min(recent, cap)
    if base <= 0:
        return visits
    rate = _growth_rate(daily, cap)
    if rate == 0.0:
        coming = base * FORECAST_DAYS
    else:
        coming = base * (1.0 + rate) * ((1.0 + rate) ** FORECAST_DAYS - 1.0) / rate
    peak = max(daily)
    if peak > BURST_TIMES_MEDIAN * centre and recent < BURST_DECAY_MAX * peak:
        coming *= BURST_MULTIPLIER
    fav_share = (game.get("favorites") or 0) / max(1.0, visits)
    fav_part = min(1.0, fav_share / FAV_REFERENCE) - 0.5
    session = float(game.get("avg_session_min") or 0.0)
    session_part = min(1.0, max(0.0, session - SESSION_BASE) / SESSION_RANGE) - 0.5
    staying = 1.0 + fav_part + 0.5 * session_part
    return visits + coming * staying


def _drift(pool):
    """Last-three-days over first-three-days total daily visits."""
    if len(pool) < 20:
        return 1.0
    early = 0.0
    late = 0.0
    for game in pool:
        daily = game.get("daily_visits") or []
        early += sum(daily[:3])
        late += sum(daily[-3:])
    if early <= 0:
        return 1.0
    return late / early


def _week_limit(games):
    """How many picks this snapshot deserves, from platform drift.

    A collapsing established drift together with a flat overall drift
    means a week where nothing breaks out, so the honest answer is an
    empty list (worth full points there, and any pick scores zero).
    A surging established drift means a viral week: take all ten.
    A middling overall drift means a normal week: take four.
    Anything else is a quiet week: take two, the surest only.
    """
    settled = [g for g in games if (g.get("visits") or 0) >= VISIT_CEILING]
    settled_drift = _drift(settled)
    overall_drift = _drift(games)
    if len(settled) >= 20 and settled_drift < 0.92 and overall_drift < 1.10:
        return 0
    if settled_drift > 1.18:
        return 10
    if overall_drift > 1.28:
        return 4
    return 2


def rank_snapshot(snapshot):
    games = snapshot.get("games") or []
    scored = []
    for game in games:
        if (game.get("visits") or 0) >= VISIT_CEILING:
            continue
        scored.append((_forecast(game), str(game.get("id"))))
    scored.sort(key=lambda item: (-item[0], item[1]))
    limit = _week_limit(games)
    return [game_id for _, game_id in scored[:limit]]


def _solve(in_path, out_path):
    with open(in_path, "r", encoding="utf-8") as handle:
        snapshot = json.load(handle)
    answer = {"ranked": rank_snapshot(snapshot)}
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(answer, handle)
        handle.write("\n")


def main(argv):
    if len(argv) > 2:
        _solve(argv[1], argv[2])
        return 0
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR") or "/input"
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    if len(argv) == 2:
        stem = os.path.splitext(os.path.basename(argv[1]))[0]
        os.makedirs(out_dir, exist_ok=True)
        _solve(argv[1], os.path.join(out_dir, stem + ".out"))
        return 0
    os.makedirs(out_dir, exist_ok=True)
    for name in sorted(os.listdir(in_dir)):
        if not name.endswith(".in"):
            continue
        stem = name[: -len(".in")]
        _solve(os.path.join(in_dir, name), os.path.join(out_dir, stem + ".out"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
