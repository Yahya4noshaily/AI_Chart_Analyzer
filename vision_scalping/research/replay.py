"""Frozen chronological XAUUSD replay. Usage: python research/replay.py /path/to/csvs"""
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np  # offline calibration only

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from candles import Bar, LOOKBACK, describe
from engine import ChartError, DEFAULT, Scene, decide, features

REF = "9d19afba6e1a1c2f9c4fbe85cb2fcf2778584dc7"
HORIZON = 3

def load_side(directory, side, month):
    filename = directory / f"xauusd_{side}_m1_2026_{month}.csv"
    result = {}
    with filename.open() as f:
        for r in csv.DictReader(f):
            t = int(r["timestamp"])
            o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
            if t in result or not 0 < l <= min(o,c) <= max(o,c) <= h:
                raise ValueError(f"Invalid quote in {filename.name} at {t}")
            result[t] = Bar(t, o, h, l, c)
    return result

def aggregate(quotes, minutes):
    if minutes == 1:
        return quotes
    buckets = {}
    width = 60000 * minutes
    for ts in sorted(quotes):
        buckets.setdefault(ts - ts % width, []).append(quotes[ts])
    result = {}
    for ts, bars in buckets.items():
        if [b.time for b in bars] == list(range(ts, ts+width, 60000)):
            result[ts] = Bar(ts, bars[0].o, max(b.h for b in bars), min(b.l for b in bars), bars[-1].c)
    return result

@dataclass(frozen=True)
class Trial:
    scene: Scene
    mid_change: float
    long_net: float
    short_net: float

def sample(directory, month, minutes):
    bid = aggregate(load_side(directory, "bid", month), minutes)
    ask = aggregate(load_side(directory, "ask", month), minutes)
    times = sorted(bid.keys() & ask.keys())
    trials = []
    width = minutes * 60000
    # Use complete consecutive historical windows, and non-overlapping future positions.
    for i in range(LOOKBACK-1, len(times)-HORIZON):
        t = times[i]
        if (t // width) % HORIZON or t-times[i-LOOKBACK+1] != width*(LOOKBACK-1):
            continue
        start, end = times[i+1], times[i+HORIZON]
        if start != t+width or end != t+width*HORIZON:
            continue
        if ask[start].o < bid[start].o or ask[end].c < bid[end].c:
            continue
        past = [bid[x] for x in times[i-LOOKBACK+1:i+1]]
        try:
            scene = describe(past)
            decide(scene, "XAUUSD", f"M{minutes}", weights=DEFAULT)
        except ChartError:
            continue
        b0, a0, b1, a1 = bid[start].o, ask[start].o, bid[end].c, ask[end].c
        trials.append(Trial(scene, (b1+a1-b0-a0)/2, b1-a0, b0-a1))
    return trials

def calibrate(trials):
    data = [t for t in trials if abs(t.mid_change) > .000001]
    x = np.array([features(t.scene) for t in data], dtype=float)
    y = np.array([t.mid_change > 0 for t in data], dtype=float)
    prior = np.array(DEFAULT)
    w = prior.copy()
    # A fixed penalty shrinks weights toward the rules. There is no directional intercept.
    reg = .04
    for _ in range(18):
        p = 1/(1+np.exp(-np.clip(x@w, -25,25)))
        grad = x.T@(p-y)/len(y) + reg*(w-prior)
        h = (x.T*(p*(1-p)))@x/len(y) + reg*np.eye(x.shape[1])
        step = np.linalg.solve(h, grad)
        w -= step
        if np.max(np.abs(step)) < 1.e-8:
            break
    return list(np.round(w, 8))

def replay(trials, minutes, weights, baseline=False):
    wins = correct = buys = flats = 0
    cash = 0.0
    for t in trials:
        if baseline:
            fallback = t.scene.last_move
            if fallback not in {"UP","DOWN"}:
                fallback = t.scene.body
            is_buy = fallback != "DOWN"
        else:
            is_buy = decide(t.scene, "XAUUSD", f"M{minutes}", weights=weights) == "BUY"
        pnl = t.long_net if is_buy else t.short_net
        wins += pnl > .000001
        correct += (t.mid_change if is_buy else -t.mid_change) > .000001
        flats += abs(t.mid_change) <= .000001
        cash += pnl
        buys += is_buy
    n = len(trials)
    return {"signals":n, "buy":buys, "sell":n-buys, "unchanged_mid":flats,
            "direction_correct": correct, "positive_after_spread":wins,
            "direction_pct":round(100*correct/n,2), "positive_after_spread_pct":round(100*wins/n,2),
            "mean_after_spread_usd_per_oz":round(cash/n,5)}

def main():
    data = Path(sys.argv[1])
    profiles = {"XAUUSD":{}}
    report = {"asset":"XAUUSD", "horizon_bars":HORIZON, "mode":"balanced", "source":"kevingtlin/Market-Data-Lab",
              "source_commit":REF, "train":"2026-07", "selection":"2026-08", "holdout":"2026-09",
              "fees":"Quoted bid/ask spread included. No commissions, slippage, latency or financing.",
              "coverage":"Numerical candles, not image extraction. Non-overlapping positions; flat exits are not wins.",
              "frames":{}}
    # Select and freeze BOTH profiles before examining either September result.
    for minutes in (1,5):
        tf = f"M{minutes}"
        train = sample(data, "07", minutes)
        candidate = calibrate(train)
        val = sample(data, "08", minutes)
        base, fitted = (replay(val, minutes, w) for w in (DEFAULT,candidate))
        selected = fitted["direction_correct"] > base["direction_correct"] and (
            fitted["mean_after_spread_usd_per_oz"] >= base["mean_after_spread_usd_per_oz"])
        profiles["XAUUSD"][tf] = candidate if selected else list(DEFAULT)
        report["frames"][tf] = {"train_signals":len(train),"august_rules":base,"august_fitted":fitted,
                                "frozen_model":"calibrated" if selected else "rules"}
    (ROOT/"profiles.json").write_text(json.dumps(profiles,indent=2)+"\n")
    for minutes in (1,5):
        tf = f"M{minutes}"
        trials = sample(data, "09", minutes)
        report["frames"][tf].update({
            "holdout":replay(trials,minutes,profiles["XAUUSD"][tf]),
            "last_move_baseline":replay(trials,minutes,DEFAULT,baseline=True)})
    (ROOT/"benchmark.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report["frames"],indent=2))

if __name__=="__main__":
    main()
