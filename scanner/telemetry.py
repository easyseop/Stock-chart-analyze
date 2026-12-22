"""A('now') 신호의 진입 근거 기록 — 관측 전용. 판정·정렬·수량·주문에 쓰지 않는다.

왜(2026-12-22 전략 점검): 스캐너는 장중 15분마다 돌고 일봉은 진행 중인 봉까지
포함하므로 돌파·거래대금이 종가에 뒤집힐 수 있다. 또 거래량 확인은 단계 3/4만
가를 뿐 매수 필수 조건이 아니다. 두 가지가 손실과 관련 있는지 가르려면 매수
시점의 값을 남겨야 한다. 이 모듈은 그 값만 만든다.

  prev_close_now       오늘 봉을 뺀 자료(전 거래일 종가 기준)로도 now였나.
                       판정 불가(이력 부족·분석 실패)는 False가 아니라 None.
  today_bar            마지막 일봉이 오늘(시장 현지 날짜) 봉인가.
  vol_mult             현재 봉 거래대금 ÷ 20일 평균(장중이면 부분 봉이라 낮게 나온다).
  prev_vol_mult        전 거래일 봉 기준 같은 값.
  vol_confirmed        vol_mult가 전환 확정 기준(config.TRANSITION_VOL_MULT) 이상인가.
  prev_vol_confirmed   prev_vol_mult 기준 같은 판정.
"""
from __future__ import annotations

import datetime
import math
from zoneinfo import ZoneInfo

import config

VERSION = 1
_TZ = {"USD": "America/New_York", "KRW": "Asia/Seoul"}


def _num(value, digits: int = 4) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return round(number, digits) if math.isfinite(number) else None


def _confirmed(mult: float | None) -> bool | None:
    return None if mult is None else mult >= config.TRANSITION_VOL_MULT


def _session_date(ccy: str, now: datetime.datetime | None) -> datetime.date:
    current = now or datetime.datetime.now(datetime.timezone.utc)
    return current.astimezone(ZoneInfo(_TZ.get(ccy, _TZ["USD"]))).date()


def _before(df, day: datetime.date):
    """day 이전 봉만. 인덱스에 시간대가 있어도 표기된 날짜로 비교한다."""
    return df[[stamp.date() < day for stamp in df.index]]


def compute(result: dict, frames: dict, meta: dict, bench=None,
            now: datetime.datetime | None = None) -> dict:
    from scanner import data, gates
    from scanner.analyze import analyze

    daily = frames["D"]
    day = _session_date(meta.get("ccy", "USD"), now)
    prior = _before(daily, day)
    today_bar = len(prior) < len(daily)
    mult = _num((result.get("volume") or {}).get("mult"))
    out = {
        "v": VERSION, "today_bar": today_bar,
        "vol_mult": mult, "vol_confirmed": _confirmed(mult),
        "rsi": _num((result.get("rsi") or {}).get("rsi"), 1),
        "market_score": _num((result.get("market") or {}).get("score"), 1),
        "prev_close_now": None, "prev_stage": None,
        "prev_vol_mult": None, "prev_vol_confirmed": None,
    }
    try:
        if today_bar:
            prev_bench = _before(bench, day) if bench is not None else None
            prev = analyze(data.frames_from_daily(prior), meta, bench=prev_bench)
        else:
            prev = result                      # 자료 자체가 이미 전 거래일 종가 기준
        prev_mult = _num((prev.get("volume") or {}).get("mult"))
        prev_values = {
            "prev_close_now": gates.classify(prev)["group"] == "now",
            "prev_stage": int(prev.get("transition_stage", 0) or 0),
            "prev_vol_mult": prev_mult,
            "prev_vol_confirmed": _confirmed(prev_mult),
        }
    except Exception:
        return out                             # 전일 판정 불가 = None 유지
    out.update(prev_values)
    return out


def attach(result: dict, frames: dict, meta: dict, bench=None,
           now: datetime.datetime | None = None) -> dict:
    """now 후보에만 result["entry_telemetry"]를 붙인다. 어떤 실패도 신호를 막지 않는다."""
    try:
        from scanner import gates
        if gates.classify(result)["group"] == "now":
            result["entry_telemetry"] = compute(
                result, frames, meta, bench=bench, now=now)
    except Exception as exc:
        print(f"[진입기록] {meta.get('code', '?')} 생략: {type(exc).__name__}",
              flush=True)
    return result
