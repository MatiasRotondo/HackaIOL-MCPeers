from __future__ import annotations

import json
import math
import statistics as st
from collections import defaultdict

from trading.env import STATE

PAIRS = [("AL30", "AL30D"), ("GD30", "GD30D"), ("AE38", "AE38D"), ("AL41", "AL41D"), ("SPY", "SPYD"),
         ("IBIT", "IBITD"), ("GGAL", "GGALD"), ("YPFD", "YPFDD"), ("NVDA", "NVDAD")]


def load() -> dict[str, list[dict]]:
    series: dict[str, list[dict]] = defaultdict(list)
    for line in (STATE / "ticks.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("b") and r.get("a"):
            r["m"] = (r["b"] + r["a"]) / 2
            series[r["s"]].append(r)
    return series


def autocorr(x: list[float], lag: int = 1) -> float:
    if len(x) <= lag + 2:
        return float("nan")
    a, b = x[:-lag], x[lag:]
    ma, mb = st.mean(a), st.mean(b)
    num = sum((p - ma) * (q - mb) for p, q in zip(a, b))
    den = math.sqrt(sum((p - ma) ** 2 for p in a) * sum((q - mb) ** 2 for q in b))
    return num / den if den else float("nan")


def main() -> None:
    series = load()
    print(f"{'sym':7}{'n':>5}{'chg%':>6}{'spr bps':>8}{'σ/tick bps':>11}{'ac1':>7}{'ac5':>7}{'drift bps':>10}{'min':>6}")
    rows = []
    for sym, rs in sorted(series.items()):
        mids = [r["m"] for r in rs]
        changes = sum(1 for p, q in zip(mids, mids[1:]) if p != q)
        rets = [math.log(q / p) for p, q in zip(mids, mids[1:]) if p != q]
        spr = st.median((r["a"] - r["b"]) / r["m"] * 1e4 for r in rs)
        sig = st.pstdev(rets) * 1e4 if len(rets) > 2 else float("nan")
        mins = (rs[-1]["ts"] - rs[0]["ts"]) / 60
        drift = math.log(mids[-1] / mids[0]) * 1e4
        rows.append((sym, len(rs), changes / max(1, len(mids) - 1) * 100, spr, sig, autocorr(rets, 1), autocorr(rets, 5),
                     drift, mins))
    for r in rows:
        print(f"{r[0]:7}{r[1]:5d}{r[2]:6.0f}{r[3]:8.1f}{r[4]:11.1f}{r[5]:7.2f}{r[6]:7.2f}{r[7]:10.1f}{r[8]:6.1f}")
    print("\nMEP implícito por par (último, y rango en bps):")
    for ars, usd in PAIRS:
        if ars in series and usd in series:
            a = {round(r["ts"] / 3): r["m"] for r in series[ars]}
            u = {round(r["ts"] / 3): r["m"] for r in series[usd]}
            fx = [a[k] / u[k] for k in sorted(set(a) & set(u))]
            if fx:
                print(f"  {ars:5}/{usd:6} {fx[-1]:9.2f}  rango {(max(fx) / min(fx) - 1) * 1e4:6.0f} bps  n={len(fx)}")


if __name__ == "__main__":
    main()
