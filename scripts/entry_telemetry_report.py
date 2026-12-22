#!/usr/bin/env python3
"""진입 근거별 성적 비교(읽기 전용) — 전일 확정 여부·거래량 확인 여부.

주문 원장의 BUY 제출에 남은 telemetry를 원가 장부의 실현손익과 pos_key로 잇는다.
전량 청산된 포지션만 센다. 주문 0 · 계좌 조회 0 · 쓰기 0.
수수료는 장부에 없으므로 손익은 비용 차감 전이다.
실행: python3 scripts/entry_telemetry_report.py
"""
from __future__ import annotations

import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MIN_SAMPLE = 30          # 이보다 작으면 비교 결론을 내지 않는다


def read_jsonl(path: str) -> list[dict]:
    rows = []
    try:
        with open(path, encoding="utf-8") as fp:
            for number, line in enumerate(fp, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    raise SystemExit(f"✗ {path} {number}행 손상 — 집계 중단")
                if isinstance(row, dict):
                    rows.append(row)
    except FileNotFoundError:
        pass
    return rows


def entries(ledger_rows: list[dict]) -> dict[str, dict]:
    """pos_key → 첫 BUY 제출의 telemetry."""
    out: dict[str, dict] = {}
    for row in ledger_rows:
        meta = row.get("meta")
        if row.get("ev") != "submit" or not isinstance(meta, dict):
            continue
        if str(meta.get("side") or "").upper() != "BUY":
            continue
        tel = meta.get("telemetry")
        key = str(meta.get("pos_key") or row.get("key") or "")
        if key and isinstance(tel, dict):
            out.setdefault(key, tel)
    return out


def positions(cost_rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    seen: set[str] = set()
    for row in cost_rows:
        event_id = str(row.get("event_id") or "")
        if event_id and event_id in seen:          # 장부 fold와 같은 중복 제거
            continue
        if event_id:
            seen.add(event_id)
        pos = out.setdefault(str(row.get("key")), {"qty": 0, "cost": 0.0, "pnl": 0.0})
        if row.get("ev") == "add":
            pos["qty"] += int(row.get("qty") or 0)
            pos["cost"] += float(row.get("cost_krw") or 0)
        elif row.get("ev") == "close":
            pos["qty"] -= int(row.get("qty") or 0)
            pos["pnl"] += float(row.get("realized_pnl_krw") or 0)
    return out


def summarize(items: list[dict]) -> str:
    if not items:
        return "0건"
    rets = [100 * p["pnl"] / p["cost"] for p in items]
    wins = sum(p["pnl"] > 0 for p in items)
    note = "" if len(items) >= MIN_SAMPLE else "  (표본 부족 — 결론 금지)"
    return (f"{len(items)}건 · 승률 {100 * wins / len(items):.0f}% · "
            f"평균 {statistics.fmean(rets):+.2f}% · "
            f"손익 {sum(p['pnl'] for p in items):+,.0f}원{note}")


def report(ledger_rows: list[dict], cost_rows: list[dict]) -> list[str]:
    tagged = entries(ledger_rows)
    joined = [{**pos, "tel": tagged[key]}
              for key, pos in positions(cost_rows).items()
              if key in tagged and pos["cost"] > 0]
    closed = [p for p in joined if p["qty"] == 0]
    lines = [f"기록된 진입 {len(tagged)}건 · 체결 {len(joined)}건 · 청산 완료 {len(closed)}건"]
    for title, field in (("전일 종가 기준으로도 신호였나", "prev_close_now"),
                         ("전일 거래량 확인", "prev_vol_confirmed"),
                         ("매수 시점 거래량 확인", "vol_confirmed")):
        lines.append(f"\n{title}")
        for label, value in (("예", True), ("아니오", False), ("판정 불가", None)):
            lines.append(f"  {label}: " + summarize(
                [p for p in closed if p["tel"].get(field) is value]))
    return lines


def main() -> int:
    from bot import costbook, ledger
    print("\n".join(report(read_jsonl(str(ledger.LEDGER_PATH)),
                           read_jsonl(costbook._path()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
