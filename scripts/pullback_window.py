#!/usr/bin/env python3
"""눌림 주문 유효기간 비교(오프라인 분석 전용) — 대기 1일 vs 21달력일.

half: 1차는 다음날 시가, 2차는 pb 지정가. pullback: pb 지정가만.
청산은 stage_compare와 같은 봇 규칙의 일봉 근사. 2차 체결 뒤 진입가는 평균단가.
손익 단위 R = 신호 시점 계획 전체 위험(수량 1 기준). 비용 편도 0.1%.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from scanner import cache, data
from scanner.analyze import analyze
from scanner.plan import tactic
COST = 0.001


def sim(o, h, l, c, days, ei, stop, pb, first, wait, max_hold=120):
    """first=1차 수량(0.5 또는 0), 2차 수량은 1-first. 반환 (손익, 비용, 2차 체결일수, 사유)."""
    q, cost_basis, pnl, fee, fill_day = 0.0, 0.0, 0.0, 0.0, None
    if first:
        q, cost_basis, fee = first, first * o[ei], first * o[ei] * COST
    start = ei if first else None
    half, high, trail, pend = False, 0.0, stop, wait > 0
    for j in range(ei, min(ei + max_hold + 20, len(c))):
        if pend and (days[j] - days[ei]).days >= wait:
            pend = False
        if pend and o[j] <= stop:
            pend = False                              # 갭 이탈: 봇은 재제출하지 않음
        if pend and l[j] <= pb:
            px, add = min(pb, o[j]), 1.0 - first
            q += add; cost_basis += add * px; fee += add * px * COST
            fill_day, pend = j - ei, False
            start = j if start is None else start
        if q == 0:
            if not pend:
                return 0.0, 0.0, None, "미체결"
            continue
        avg = cost_basis / q
        risk = avg - stop
        if l[j] <= trail:
            px = min(trail, o[j]) if j > start else trail
            return pnl + q * (px - avg), fee + q * px * COST, fill_day, "추적" if half else "손절"
        if not half:
            if h[j] >= avg + risk and not (fill_day == j - ei):
                sell = q / 2                          # 체결 당일 고가는 체결 전일 수 있어 제외
                pnl += sell * risk; fee += sell * (avg + risk) * COST
                q -= sell; cost_basis -= sell * avg
                half, high, pend = True, h[j], False  # 매도 시 미제출 눌림 계획은 취소됨
                trail = max(avg, high - 1.5 * risk); base = risk
            elif j - start + 1 >= config.TIME_STOP_DAYS:
                return pnl + q * (c[j] - avg), fee + q * c[j] * COST, fill_day, "타임스탑"
        else:
            high = max(high, h[j]); trail = max(trail, high - 1.5 * base)
    if q == 0:
        return 0.0, 0.0, None, "미체결"
    return pnl + q * (c[j] - cost_basis / q), fee + q * c[j] * COST, fill_day, "open"


def main():
    sig = json.load(open(os.path.join(os.path.dirname(__file__), "pullback_signals.json")))
    bench = {k: data.fetch_benchmark(k) for k in ("USD", "KRW")}
    out, skip, frames = [], {}, {}
    def miss(k): skip[k] = skip.get(k, 0) + 1
    for code, day, _ in sig:
        if code not in frames:
            frames = {code: cache.load(code)}
        d = frames[code]
        if d is None: miss("no_data"); continue
        days = [x.date() for x in d.index]
        ei = next((k for k, x in enumerate(days) if str(x) == day), None)
        if ei is None or ei < 520: miss("no_day"); continue
        ccy = "KRW" if code[:5].isdigit() else "USD"
        sub = d.iloc[:ei]
        try:
            r = analyze(data.frames_from_daily(sub), {"code": code, "name": code, "ccy": ccy},
                        bench=bench[ccy].loc[:sub.index[-1]])
            t = tactic(r) or {}
        except Exception: miss("error"); continue
        pb, stop, mode = t.get("pb_price"), float(r["risk"]["stop"]), t.get("mode")
        o, h, l, c = (d[x].to_numpy(float) for x in ("Open", "High", "Low", "Close"))
        if mode not in ("half", "pullback"): miss("mode"); continue
        if not (pb and 0 < stop < pb < c[ei - 1]): miss("pb_invalid"); continue
        if not o[ei] > stop: miss("gap_stop"); continue
        first = 0.5 if mode == "half" else 0.0
        row = {"code": code, "d": day, "mode": mode, "o": o[ei], "pb": pb, "stop": stop}
        for name, w in (("w0", 0), ("w1", 1), ("w21", 21)):
            if w == 0 and not first: continue
            row[name] = sim(o, h, l, c, days, ei, stop, pb, first, w)
        out.append(row)
    json.dump({"rows": out, "skip": skip}, open("pullback.json", "w"), default=float)
    print("완료", len(sig), len(out), skip)


if __name__ == "__main__":
    main()
