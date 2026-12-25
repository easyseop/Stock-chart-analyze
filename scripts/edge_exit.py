#!/usr/bin/env python3
"""진입 신호의 우위(무작위 대비)와 청산 규칙 비교(오프라인 분석 전용).

대조군 A: 같은 종목, 신호일 ±60거래일 안의 무작위 날(±5일 제외).
대조군 B: 같은 날, 같은 통화의 무작위 다른 종목.
대조군 손절폭은 신호와 같은 ATR14 배수. 체결은 시가, 비용 편도 0.1%.
"""
import json, os, random, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scanner import cache
COST, K = 0.001, 8
# (절반매도 여부, 추적 폭R(None=추적 없음), 목표R, 시간제한 거래일)
RULES = {"현재": (True, 1.5, None, 15), "목표2R": (False, None, 2, 15),
         "목표2R_60일": (False, None, 2, 60), "목표3R_60일": (False, None, 3, 60),
         "절반없이추적": (False, 1.5, None, 15), "넓은추적3R": (True, 3.0, None, 15),
         "시간제한없음": (True, 1.5, None, 120), "손절만60일": (False, None, None, 60)}


def sim(o, h, l, c, ei, risk, rule):
    half, tr, tgt, tmax = rule
    fill = o[ei]; stop = fill - risk; fee = 2 * COST * fill / risk
    armed, high, cut = False, fill, stop
    end = min(ei + 120, len(c))
    for j in range(ei, end):
        if l[j] <= cut:
            px = min(cut, o[j]) if j > ei else cut
            x = (px - fill) / risk
            return (0.5 + 0.5 * x if half and armed else x) - fee, j - ei
        if tgt and h[j] >= fill + tgt * risk:
            return (max(o[j], fill + tgt * risk) - fill) / risk - fee, j - ei
        if tr:
            if not armed and h[j] >= fill + risk:
                armed = True
            if armed:
                high = max(high, h[j]); cut = max(cut, fill, high - tr * risk)
        if not armed and j - ei + 1 >= tmax:
            return (c[j] - fill) / risk - fee, j - ei
    if end - ei < 120:
        return None                                   # 데이터 끝까지 미청산
    x = (c[j] - fill) / risk
    return (0.5 + 0.5 * x if half and armed else x) - fee, j - ei


def main():
    rng = random.Random(7)
    sig = json.load(open(os.path.join(os.path.dirname(__file__), "edge_signals.json")))
    D = {}
    for code in sorted({s[0] for s in sig}):
        d = cache.load(code)
        if d is None or len(d) < 540: continue
        o, h, l, c = (d[x].to_numpy(float) for x in ("Open", "High", "Low", "Close"))
        pc = np.r_[c[0], c[:-1]]
        tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
        atr = np.full(len(c), np.nan); cs = np.cumsum(tr)
        atr[14:] = (cs[14:] - cs[:-14]) / 14
        D[code] = (o, h, l, c, atr, {str(x.date()): i for i, x in enumerate(d.index)})
    pool = {k: [x for x in D if x[:5].isdigit() == k] for k in (True, False)}

    def run(code, ei, mult):
        o, h, l, c, atr, _ = D[code]
        risk = mult * atr[ei - 1]
        if not (o[ei] > 0 and risk > 0 and 0.01 <= risk / o[ei] <= 0.4): return None
        res = {k: sim(o, h, l, c, ei, risk, r) for k, r in RULES.items()}
        if any(v is None for v in res.values()): return None
        fw = [float((c[ei + n] - o[ei]) / risk) if ei + n < len(c) else None for n in (5, 15, 60)]
        return {"r": [round(float(v[0]), 3) for v in res.values()],
                "h": [v[1] for v in res.values()], "fw": fw}

    rows, skip = [], 0
    for code, day, stage, mode, risk in sig:
        ei = D[code][5].get(day) if code in D else None
        if ei is None or ei < 30: skip += 1; continue
        atr = D[code][4][ei - 1]; mult = risk * D[code][0][ei] / atr if atr > 0 else 0
        me = run(code, ei, mult) if mult else None
        if me is None: skip += 1; continue
        n = len(D[code][3]); A, B = [], []
        for _ in range(K * 4):
            if len(A) >= K: break
            off = rng.choice((-1, 1)) * rng.randint(6, 60)
            if 30 <= ei + off < n:
                x = run(code, ei + off, mult)
                if x: A.append(x)
        for _ in range(K * 4):
            if len(B) >= K: break
            other = rng.choice(pool[code[:5].isdigit()]); k = D[other][5].get(day)
            if other != code and k and k >= 30:
                x = run(other, k, mult)
                if x: B.append(x)
        rows.append({"code": code, "d": day, "stage": stage, "mode": mode, "mult": mult,
                     "s": me, "A": A, "B": B})
    json.dump({"rules": list(RULES), "rows": rows, "skip": skip}, open("edge.json", "w"))
    print("완료", len(sig), len(rows), skip)


if __name__ == "__main__":
    main()
