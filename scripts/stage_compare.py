#!/usr/bin/env python3
"""A 신호의 전환 단계·확인 조건별 과거 성과 수집(오프라인 분석 전용).

신호 지점마다 특징과 결과를 모두 남기고, 중복 보유 제거는 집계 단계에서 한다.
(수집 때 건너뛰면 3단계 보유 중에 나온 4단계 신호가 표본에서 사라진다.)
체결 = 다음날 시가, 청산 = 봇 규칙의 일봉 근사:
  손절(갭이면 시가) / +1R 절반 후 본전·최고가−1.5R 추적 / 15거래일 미도달 정리.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from scanner import cache, data, gates
from scanner.analyze import analyze
from scanner.plan import freshness, tactic

COST = 0.001      # 편도 비용 가정(수수료+슬리피지)


def outcome(o, h, l, c, ei, fill, stop, max_hold=120):
    """(비용 차감 전 R, 청산 인덱스, 사유). 끝까지 미청산이면 사유 'open'."""
    risk = fill - stop
    half, high, trail = False, fill, stop
    for j in range(ei, min(ei + max_hold, len(c))):
        if l[j] <= trail:
            px = min(trail, o[j]) if j > ei else trail
            leg = (px - fill) / risk
            return (0.5 + 0.5 * leg if half else leg), j, ("추적" if half else "손절")
        if not half:
            if h[j] >= fill + risk:
                half, high = True, h[j]
                trail = max(fill, high - 1.5 * risk)
            elif j - ei + 1 >= config.TIME_STOP_DAYS:
                return (c[j] - fill) / risk, j, "타임스탑"
        else:
            high = max(high, h[j])
            trail = max(trail, high - 1.5 * risk)
    leg = (c[j] - fill) / risk
    return (0.5 + 0.5 * leg if half else leg), j, ("만기" if j - ei + 1 >= max_hold else "open")


def scan(code, bench, stride, lookback):
    d = cache.load(code)
    if d is None or len(d) < 540:
        return []
    meta = {"code": code, "name": code, "ccy": "KRW" if code[:5].isdigit() else "USD"}
    bm = bench[meta["ccy"]]
    o, h, l, c = (d[x].to_numpy(float) for x in ("Open", "High", "Low", "Close"))
    out = []
    for i in range(max(520, len(d) - lookback), len(d) - 1, stride):
        sub = d.iloc[:i + 1]
        try:
            r = analyze(data.frames_from_daily(sub), meta,
                        bench=bm.loc[:sub.index[-1]] if bm is not None else None)
            if gates.classify(r)["group"] != "now":
                continue
        except Exception:
            continue
        ei, stop = i + 1, float(r["risk"]["stop"])
        fill = o[ei]
        if not fill > stop > 0:
            continue
        gross, xj, why = outcome(o, h, l, c, ei, fill, stop)
        vc = r["trendline"].get("volume_confirmed")
        out.append({
            "code": code, "i": i, "x": xj, "d": str(d.index[ei].date()),
            "stage": r["transition_stage"], "fresh": bool(freshness(r)[0]),
            "uptrend": vc is not None,             # 저점 상승 추세선 형성
            "vol": round(float(r["volume"]["mult"]), 2),
            "rsi": round(float(r["rsi"]["rsi"]), 1),
            "mkt": r["market"]["score"] if bm is not None else None,
            "overhead": (r["supply"].get("pnl") or {}).get("overhead"),
            "mode": (tactic(r) or {}).get("mode"),
            "gap": round(fill / c[i] - 1, 4), "risk": round((fill - stop) / fill, 4),
            "gross": round(gross, 3),
            "r": round(gross - 2 * COST * fill / (fill - stop), 3), "why": why})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int); ap.add_argument("--shards", type=int)
    ap.add_argument("--stride", type=int, default=3)
    ap.add_argument("--lookback", type=int, default=1400)
    ap.add_argument("--out", default="stage.json")
    a = ap.parse_args()
    bench = {}
    for ccy in ("USD", "KRW"):
        try:
            bench[ccy] = data.fetch_benchmark(ccy)
        except Exception as exc:
            print("지수 조회 실패", ccy, type(exc).__name__); bench[ccy] = None
    codes = sorted(cache.cached_codes())[a.shard::a.shards]
    rows, done = [], 0
    for code in codes:
        rows += scan(code, bench, a.stride, a.lookback); done += 1
        if done % 20 == 0:
            print(done, len(codes), len(rows), flush=True)
    with open(a.out, "w", encoding="utf-8") as fp:
        json.dump({"codes": len(codes), "bench": {k: v is not None for k, v in bench.items()},
                   "rows": rows}, fp, ensure_ascii=False, default=float)
    print("완료", len(codes), len(rows))


if __name__ == "__main__":
    main()
