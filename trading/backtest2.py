from __future__ import annotations

import json
from collections import defaultdict

from trading.env import STATE

FEE = 0.005


def load():
    s = defaultdict(list)
    for line in (STATE / "ticks.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("b") and r.get("a") and r["ts"] > 1797094690:
            s[r["s"]].append((r["ts"], r["b"], r["a"]))
    return s


def sim(ticks, entry_bps, target_bps, alpha, i0, i1):
    anchor = None
    pnl = 0.0
    trades = 0
    pos = None
    last_bid = None
    for i, (_, b, a) in enumerate(ticks[:i1]):
        m = (b + a) / 2
        anchor = m if anchor is None else anchor + alpha * (m - anchor)
        if i < max(i0, 20):
            continue
        last_bid = b
        if pos is None:
            limit = anchor * (1 - entry_bps / 1e4)
            if a <= limit:
                pos = a
        elif b >= pos * (1 + target_bps / 1e4):
            pnl += b * (1 - FEE) / (pos * (1 + FEE)) - 1
            trades += 1
            pos = None
    if pos is not None and last_bid:
        pnl += last_bid * (1 - FEE) / (pos * (1 + FEE)) - 1
    return pnl, trades, pos is not None


def main():
    s = load()
    syms = [k for k, v in s.items() if len(v) > 150 and not k.endswith("D")]
    n = min(len(s[k]) for k in syms)
    cut = n // 2
    mins = (s[syms[0]][n - 1][0] - s[syms[0]][0][0]) / 60
    print(f"{len(syms)} símbolos · {n} ticks (~{mins:.0f} min) · train [0,{cut}) test [{cut},{n})")
    res = []
    for alpha in (0.003, 0.01, 0.03, 0.1):
        for entry in (0, 20, 40, 60, 80):
            for target in (105, 115, 130, 150, 180):
                tr = [sim(s[k], entry, target, alpha, 0, cut) for k in syms]
                te = [sim(s[k], entry, target, alpha, cut, n) for k in syms]
                full = [sim(s[k], entry, target, alpha, 0, n) for k in syms]
                res.append((sum(x[0] for x in te) / len(syms) * 1e4, sum(x[0] for x in tr) / len(syms) * 1e4,
                            sum(x[1] for x in tr), sum(x[1] for x in te), sum(x[0] for x in full) / len(syms) * 1e4,
                            sum(x[1] for x in full), sum(x[2] for x in full), alpha, entry, target))
    res.sort(key=lambda r: r[0] + r[1], reverse=True)
    print(f"{'test':>7}{'train':>7}{'#tr':>5}{'#te':>5}{'full':>7}{'#full':>6}{'open':>5}  alpha entry target  (bps/símbolo)")
    for r in res[:15]:
        print(f"{r[0]:7.1f}{r[1]:7.1f}{r[2]:5d}{r[3]:5d}{r[4]:7.1f}{r[5]:6d}{r[6]:5d}  {r[7]:<6}{r[8]:<6}{r[9]}")


if __name__ == "__main__":
    main()
