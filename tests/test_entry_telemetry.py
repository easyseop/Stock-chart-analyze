"""진입 근거 기록 검증 — 값이 맞는가, 그리고 매매 판단을 바꾸지 않는가.

실행: python -m tests.test_entry_telemetry
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import kis_buyloop as BL, kis_orders, ledger          # noqa: E402
from scanner import analyze as A, gates, screener, telemetry   # noqa: E402
from scripts import entry_telemetry_report as RP               # noqa: E402
from tests.test_kis_buyloop import _run, _sig                  # noqa: E402
from tests.test_shadow_signals import _result                  # noqa: E402

UTC = datetime.timezone.utc
META = {"code": "TST", "name": "TST", "ccy": "USD"}


def _frames(last: str, bars: int = 300):
    idx = pd.bdate_range(end=last, periods=bars)
    close = np.linspace(80, 100, bars)
    d = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1,
                      "Close": close, "Volume": 2e6}, index=idx)
    return {"D": d}


def _now_result(mult=0.4):
    return {**_result(ma50=95.0, ma200=90.0, slope=0.01),
            "volume": {"mult": mult}, "rsi": {"rsi": 55.0}, "market": {"score": 2}}


def test_prior_close_excludes_todays_bar_and_benchmark():
    """미국 장중(UTC 15시): 오늘 봉과 지수의 오늘 봉이 모두 빠져야 한다."""
    frames = _frames("2026-12-22")
    bench = frames["D"].copy()
    seen = {}

    def fake(fr, meta, bench=None):
        seen["last"], seen["bench"] = fr["D"].index[-1], bench.index[-1]
        return {**_now_result(mult=1.6), "transition_stage": 4}

    with mock.patch.object(A, "analyze", side_effect=fake):
        t = telemetry.compute(_now_result(), frames, META, bench=bench,
                              now=datetime.datetime(2026, 12, 22, 15, tzinfo=UTC))
    assert seen["last"].date() == seen["bench"].date() == datetime.date(2026, 12, 21)
    assert t["today_bar"] is True and t["prev_close_now"] is True
    assert t["vol_confirmed"] is False and t["prev_vol_confirmed"] is True
    assert t["prev_stage"] == 4 and t["market_score"] == 2


def test_market_local_date_not_utc():
    """KST 새벽에도 미국 세션 날짜로 가른다(UTC 00:30 = 뉴욕 전날 저녁)."""
    with mock.patch.object(A, "analyze", return_value=_now_result()) as an:
        t = telemetry.compute(_now_result(), _frames("2026-12-22"), META,
                              now=datetime.datetime(2026, 12, 23, 0, 30, tzinfo=UTC))
    assert an.called and t["today_bar"] is True
    kr = telemetry.compute(_now_result(), _frames("2026-12-22"),
                           {**META, "ccy": "KRW"},
                           now=datetime.datetime(2026, 12, 23, 0, 30, tzinfo=UTC))
    assert kr["today_bar"] is False and kr["prev_close_now"] is True


def test_signal_missing_yesterday_is_false_and_failure_is_none():
    when = datetime.datetime(2026, 12, 22, 15, tzinfo=UTC)
    gone = {**_now_result(), "transition_stage": 0}
    with mock.patch.object(A, "analyze", return_value=gone):
        assert telemetry.compute(_now_result(), _frames("2026-12-22"), META,
                                 now=when)["prev_close_now"] is False
    with mock.patch.object(A, "analyze", side_effect=ValueError("x")):
        t = telemetry.compute(_now_result(), _frames("2026-12-22"), META, now=when)
    assert t["prev_close_now"] is None and t["prev_vol_confirmed"] is None


def test_real_analyze_runs_end_to_end():
    from scanner import data
    d = _frames("2026-12-22")["D"]
    frames = data.frames_from_daily(d)
    with mock.patch.object(gates, "classify", return_value={"group": "now", "reasons": []}):
        r = telemetry.attach(A.analyze(frames, META, bench=d), frames, META, bench=d,
                             now=datetime.datetime(2026, 12, 22, 15, tzinfo=UTC))
    assert r["entry_telemetry"]["prev_close_now"] is True
    assert r["entry_telemetry"]["prev_vol_mult"] is not None


def test_attach_never_blocks_and_only_tags_now():
    r = _now_result()
    assert "entry_telemetry" not in telemetry.attach(r, {}, META)   # D 없음 → 생략
    watch = {**_now_result(), "transition_stage": 1}
    assert "entry_telemetry" not in telemetry.attach(
        watch, _frames("2026-12-22"), META)


def test_signal_json_same_except_telemetry():
    plain, tagged = _now_result(), _now_result()
    tagged["entry_telemetry"] = {"v": 1, "prev_close_now": False}
    a = json.loads(screener._signals_json([plain]))["signals"]
    b = json.loads(screener._signals_json([tagged]))["signals"]
    assert a[0].pop("telemetry") is None
    assert b[0].pop("telemetry") == {"v": 1, "prev_close_now": False}
    assert a == b


def test_buyloop_decision_identical_with_any_telemetry():
    base_res, base_ex, *_ = _run([_sig()], holdings={})
    base = dict(base_ex.call_args.kwargs)
    base_meta = dict(base.pop("order_meta")); base_meta.pop("telemetry")
    for tel in ({"prev_close_now": False, "vol_mult": 0.2}, None, "x", [1],
                {"prev_close_now": {"a": 1}, "vol_mult": float("nan"), "evil": 1}):
        res, ex, *_ = _run([_sig(telemetry=tel)], holdings={})
        kw = dict(ex.call_args.kwargs)
        meta = dict(kw.pop("order_meta")); saved = meta.pop("telemetry")
        assert res == base_res and kw == base and meta == base_meta
        assert "evil" not in saved and saved["stage"] == 3
    assert "vol_mult" not in saved and "prev_close_now" not in saved


def test_telemetry_reaches_ledger_file():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "l.jsonl")
        tel = {"prev_close_now": True, "vol_mult": 0.5}
        with mock.patch.object(ledger, "LEDGER_PATH", path):
            captured = {}

            def grab(*a, meta=None, **k):
                captured.update(meta); return False    # 전송 전에 멈춤
            with mock.patch.object(ledger, "try_record_submit", side_effect=grab), \
                 mock.patch.object(kis_orders, "orders_allowed", return_value=(True, "")), \
                 mock.patch.object(kis_orders.kis, "account",
                                   return_value={"CANO": "0", "ACNT_PRDT_CD": "01"}), \
                 mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
                kis_orders.place_order(
                    "kb:TST:1", "TST", "BUY", 1, 10.0,
                    order_meta={"pos_key": "kb:TST:1", "telemetry": tel, "junk": 1})
        assert captured.get("telemetry") == tel and "junk" not in captured, captured


def test_report_joins_closed_positions_only():
    def buy(k, v):
        return {"ev": "submit", "key": k, "meta": {
            "side": "BUY", "pos_key": k, "telemetry": {"prev_close_now": v}}}
    led = [buy("a", True), buy("b", False), buy("c", True)]
    cost = [{"ev": "add", "key": k, "qty": 2, "cost_krw": 100, "event_id": f"{k}+"}
            for k in "abc"]
    cost += [{"ev": "close", "key": "a", "qty": 2, "realized_pnl_krw": 10, "event_id": "a-"},
             {"ev": "close", "key": "a", "qty": 2, "realized_pnl_krw": 10, "event_id": "a-"},
             {"ev": "close", "key": "b", "qty": 2, "realized_pnl_krw": -5, "event_id": "b-"},
             {"ev": "close", "key": "c", "qty": 1, "realized_pnl_krw": 9, "event_id": "c-"}]
    text = "\n".join(RP.report(led, cost))
    assert "기록된 진입 3건 · 체결 3건 · 청산 완료 2건" in text
    assert "예: 1건 · 승률 100% · 평균 +10.00%" in text
    assert "아니오: 1건 · 승률 0% · 평균 -5.00%" in text


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"  ✓ {name}")
    print("PASS test_entry_telemetry")
