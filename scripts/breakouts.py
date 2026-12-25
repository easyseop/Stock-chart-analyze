#!/usr/bin/env python3
"""돌파·강세 진입 후보를 같은 날 무작위 종목과 비교(오프라인 분석 전용).

post  : SNS 게시물 규칙 — 하락추세선 종가 돌파+양봉+거래량 1.5배, 손절=신호일 저가
high  : 52주 신고가 종가 돌파+거래량 1.5배+직전 25일 폭 25% 이내+50일선 위(쟁거식 근사)
rs    : 126일 수익률 상위 10%+20일 신고가 돌파+거래량 1.5배
pull  : 200일선 위 정배열+상위 20% 강도, 20일선까지 눌린 뒤 전일 고가 회복
공통  : 다음날 시가 체결, 갭 3% 초과·손절폭 8% 초과 제외, 편도 비용 0.1%.
대조군: 같은 날·같은 통화의 유동성 통과 종목, 같은 ATR14 배수 손절.
"""
import json, os, random, sys
import numpy as np, pandas as pd
from numpy.lib.stride_tricks import sliding_window_view as win
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scanner import cache
COST, K, CAP, W = 0.001, 5, 7000, 5
EXITS = ("현재봇", "2R전량", "2R절반+추세선", "추세선전량")


def roll(x, n, f):
    """직전 n일(당일 제외) 통계."""
    out = np.full(len(x), np.nan)
    if len(x) > n: out[n:] = f(win(x, n)[:-1], axis=1)
    return out


def line(x, hi):
    """확정된 최근 전환점 두 개를 잇는 선의 당일 값. hi=하락 저항선, 아니면 상승 지지선."""
    y = x if hi else -x
    n = len(y); v = win(y, 2 * W + 1); mid = v[:, W]
    pv = [k + W for k in np.flatnonzero((mid == v.max(1)) & ((v == mid[:, None]).sum(1) == 1))]
    out = np.full(n, np.nan)
    for a, b, nxt in zip(pv, pv[1:], pv[2:] + [n]):
        if x[b] < x[a] if hi else x[b] > x[a]:
            js = np.arange(b + W, min(n, nxt + W))
            out[js] = x[b] + (x[b] - x[a]) / (b - a) * (js - b)
    return out


def sim(S, ei, risk, mode):
    o, h, l, c, sup = S["o"], S["h"], S["l"], S["c"], S["sup"]
    fill = o[ei]; stop = cut = fill - risk; high = fill; half = False; booked = 0.0
    fee = 2 * COST * fill / risk; end = min(ei + 120, len(c))
    for j in range(ei, end):
        if l[j] <= cut:
            x = ((min(cut, o[j]) if j > ei else cut) - fill) / risk
            return booked + (0.5 if half else 1) * x - fee
        if mode == 0:
            if not half and h[j] >= fill + risk: half, booked = True, 0.5
            if half: high = max(high, h[j]); cut = max(cut, fill, high - 1.5 * risk)
            elif j - ei + 1 >= 15: return (c[j] - fill) / risk - fee
        elif mode in (1, 2) and not half and h[j] >= fill + 2 * risk:
            x = (max(o[j], fill + 2 * risk) - fill) / risk
            if mode == 1: return x - fee
            half, booked, cut = True, 0.5 * x, fill
            continue
        if (mode == 3 or (mode == 2 and half)) and c[j] < sup[j]:
            if j + 1 >= len(c): return None
            return booked + (0.5 if half else 1) * (o[j + 1] - fill) / risk - fee
    if end - ei < 120: return None
    return booked + (0.5 if half else 1) * (c[j] - fill) / risk - fee


def main():
    rng = random.Random(7); D, ret = {}, {True: {}, False: {}}
    for code in sorted(cache.cached_codes()):
        d = cache.load(code)
        if d is None or len(d) < 300: continue
        d = d[~d.index.duplicated()]
        o, h, l, c, v = (d[x].to_numpy(float) for x in ("Open", "High", "Low", "Close", "Volume"))
        if not (np.isfinite(o) & np.isfinite(c) & (o > 0) & (l > 0)).all(): continue
        kr = code[:5].isdigit(); pc = np.r_[c[0], c[:-1]]
        tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))
        s = pd.Series(c); r = s.pct_change(126)
        days = [str(x.date()) for x in d.index]; r.index = days; ret[kr][code] = r.astype("float32")
        liq = (pd.Series(c * v).rolling(20).mean().to_numpy() >= (5e9 if kr else 5e6)) & (c >= (1000 if kr else 5))
        vr = v / np.where((q := roll(v, 20, np.mean)) > 0, q, np.nan)
        m20, m50, m200 = (s.rolling(n).mean().to_numpy() for n in (20, 50, 200))
        res = line(h, True); prev = np.r_[np.nan, res[:-1]]
        up, rng25 = c > o, roll(h, 25, np.max) / roll(l, 25, np.min) - 1
        pl = np.r_[np.nan, l[:-1]]; pm = np.r_[np.nan, m20[:-1]]; ph = np.r_[np.nan, h[:-1]]
        with np.errstate(invalid="ignore"):
            sig = {"post": (c > res) & (pc <= prev) & up & (vr >= 1.5),
                   "high": (c > roll(h, 252, np.max)) & (vr >= 1.5) & (rng25 <= .25) & (c > m50),
                   "rs": (c > roll(h, 20, np.max)) & (vr >= 1.5),
                   "pull": (c > m200) & (m50 > m200) & (np.fmin(l, pl) <= np.fmax(m20, pm)) & (c > ph) & up & (c > m20)}
        D[code] = dict(o=o, h=h, l=l, c=c, kr=kr, days=days, ix={x: i for i, x in enumerate(days)},
                       atr=pd.Series(tr).rolling(14).mean().to_numpy(), liq=liq, sup=line(l, False),
                       sig={k: np.flatnonzero(x & liq) for k, x in sig.items()})
    print("종목", len(D), flush=True)
    rank = {kr: pd.DataFrame(x).sort_index().rank(axis=1, pct=True) for kr, x in ret.items() if x}
    pool = {kr: [x for x in D if D[x]["kr"] == kr] for kr in (True, False)}
    out = {}
    for name, need in (("post", 0), ("high", 0), ("rs", .9), ("pull", .8)):
        cand = []
        for code, S in D.items():
            last = -99; rk = rank[S["kr"]][code] if need else None
            for i in S["sig"][name]:
                ei = i + 1
                if ei >= len(S["c"]) or S["days"][ei] < "2021-06-01" or i - last < 15 or i < 252: continue
                if need and not rk[S["days"][i]] >= need: continue
                fill, stop = S["o"][ei], S["l"][i]
                if name == "pull": stop = min(stop, S["l"][i - 1])
                risk = fill - stop
                if not (0.01 <= risk / fill <= 0.08 and fill / S["c"][i] <= 1.03 and S["atr"][i] > 0): continue
                last = i; cand.append((code, ei, risk))
        total = len(cand)
        if total > CAP: cand = rng.sample(cand, CAP)
        rows = []
        for code, ei, risk in cand:
            S = D[code]; me = [sim(S, ei, risk, m) for m in range(4)]
            if None in me: continue
            mult = risk / S["atr"][ei - 1]; day = S["days"][ei]; C = []
            for _ in range(K * 12):
                if len(C) >= K: break
                T = D[rng.choice(pool[S["kr"]])]; k = T["ix"].get(day)
                if T is S or not k or k < 252 or not T["liq"][k - 1]: continue
                rk2 = mult * T["atr"][k - 1]
                if not 0.005 <= rk2 / T["o"][k] <= 0.3: continue
                x = [sim(T, k, rk2, m) for m in range(4)]
                if None not in x: C.append(x)
            if C: rows.append([day, int(S["kr"]), round(risk / S["o"][ei], 4),
                               [round(float(x), 3) for x in me],
                               [round(float(np.mean([x[m] for x in C])), 3) for m in range(4)]])
        out[name] = {"total": total, "rows": rows}
        print(name, total, len(rows), flush=True)
    json.dump({"exits": EXITS, "codes": len(D), "out": out}, open("breakouts.json", "w"), ensure_ascii=False)


if __name__ == "__main__":
    main()
