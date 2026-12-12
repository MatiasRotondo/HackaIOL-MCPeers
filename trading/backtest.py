from __future__ import annotations

import json
import sys
from collections import defaultdict

from trading.env import STATE

FEE = 0.005


def load(since: float = 0) -> dict[str, list[tuple[float, float, float]]]:
    series: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for line in (STATE / "ticks.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("b") and r.get("a") and r["ts"] >= since:
            series[r["s"]].append((r["ts"], r["b"], r["a"]))
    return series


def run(ticks: list[tuple[float, float, float]], entry_bps: float, target_bps: float, alpha: float,
        warmup: int, start: int = 0, end: int | None = None) -> tuple[float, int, bool]:
    anchor = None
    pnl = 0.0
    trades = 0
    position = None
    end = len(ticks) if end is None else end
    last_bid = None
    for i, (_, bid, ask) in enumerate(ticks[:end]):
        mid = (bid + ask) / 2
        anchor = mid if anchor is None else anchor + alpha * (mid - anchor)
        if i < max(start, warmup):
            continue
        last_bid = bid
        if position is None:
            if ask <= anchor * (1 - entry_bps / 1e4):
                position = ask
        elif bid >= position * (1 + target_bps / 1e4):
            pnl += bid * (1 - FEE) / (position * (1 + FEE)) - 1
            trades += 1
            position = None
    open_at_end = position is not None
    if open_at_end and last_bid:
        pnl += last_bid * (1 - FEE) / (position * (1 + FEE)) - 1
    return pnl, trades, open_at_end


def main() -> None:
    series = load()
    syms = [s for s, t in series.items() if len(t) > 100 and not s.endswith("D")]
    n = min(len(series[s]) for s in syms)
    half = n // 2
    print(f"{len(syms)} símbolos, {n} ticks c/u; entreno en [0,{half}) y pruebo en [{half},{n})")
    results = []
    for alpha in (0.002, 0.005, 0.01, 0.02):
        for entry in (30, 45, 60, 80, 100):
            for target in (110, 130, 160, 200):
                tr = [run(series[s], entry, target, alpha, 30, 0, half) for s in syms]
                te = [run(series[s], entry, target, alpha, 30, half, n) for s in syms]
                results.append((sum(p for p, _, _ in tr) * 1e4 / len(syms), sum(t for _, t, _ in tr),
                                sum(p for p, _, _ in te) * 1e4 / len(syms), sum(t for _, t, _ in te),
                                sum(o for _, _, o in te), alpha, entry, target))
    results.sort(reverse=True)
    print(f"{'train bps/sym':>14}{'#tr':>5}{'test bps/sym':>14}{'#te':>5}{'open':>5}  alpha entry target")
    for r in results[:15]:
        print(f"{r[0]:14.1f}{r[1]:5d}{r[2]:14.1f}{r[3]:5d}{r[4]:5d}  {r[5]:<6} {r[6]:<5} {r[7]}")
    print("...peores:")
    for r in results[-3:]:
        print(f"{r[0]:14.1f}{r[1]:5d}{r[2]:14.1f}{r[3]:5d}{r[4]:5d}  {r[5]:<6} {r[6]:<5} {r[7]}")


if __name__ == "__main__":
    main()
