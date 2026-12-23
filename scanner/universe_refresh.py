"""주간 종목 목록 갱신 — 새 상장 종목은 추가하고, 가격이 끊긴 종목은 표시만 한다.

  · 추가만 한다. 기존 행은 지우거나 바꾸지 않는다(이력·즉석조회 등록분 보존).
  · 미국: NASDAQ 공식 심볼 디렉터리의 보통주. 한국: 시총 상위(KOSPI 200·KOSDAQ 100).
  · 가격이 끊겼거나 한 번도 못 받은 종목은 universe_status.csv에 따로 적는다.
    매매 규칙·수집 대상은 이 파일을 읽지 않는다(사람이 보는 점검표).
  · 원천이 잘렸거나 이상하면 그 시장은 건너뛴다 — 부분 목록으로 판단하지 않는다.

새 종목은 이력 게이트(config.NEWHIGH_LOOKBACK봉)를 채울 때까지 매수 대상이 아니다.
실행: python -m scanner.universe_refresh [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import datetime
import gzip
import re
import urllib.request

from scanner import cache, universe

STATUS_PATH = "universe_status.csv"
STATUS_FIELDS = ["code", "name", "ccy", "reason", "last_bar", "listed"]
STALE_DAYS = 14              # 같은 시장 최신 봉보다 이만큼 뒤처지면 '가격 끊김'
KOSPI_TOP, KOSDAQ_TOP = 200, 100
MIN_US_ELIGIBLE = 3000       # 이보다 적으면 원천이 잘린 것으로 본다
MIN_KR_ROWS = 500
MAX_ADD = 500                # 한 번에 이보다 많이 늘면 원천 형식 변경을 의심
# universe._NAME_SKIP은 단수형만 거른다 — 새로 넣을 종목은 복수형도 막는다.
_SKIP_PLURAL = re.compile(r"\b(Warrants|Units|Rights|Depository)\b", re.IGNORECASE)


class SourceError(RuntimeError):
    """상장목록 원천을 믿을 수 없음 — 해당 시장은 이번 주 건너뛴다."""


def _download(url: str) -> str:
    with urllib.request.urlopen(url, timeout=40) as resp:
        return resp.read().decode("latin-1")


def _rows(text: str) -> list[list[str]]:
    lines = text.splitlines()
    # 마지막 줄의 생성시각은 파일이 끝까지 왔다는 표식이다.
    if len(lines) < 2 or not lines[-1].startswith("File Creation Time"):
        raise SourceError("심볼 파일이 잘렸거나 형식이 다름")
    return [line.split("|") for line in lines[1:-1]]


def us_listing(download=_download) -> tuple[list[dict], set[str]]:
    """(추가 가능한 보통주, 상장된 모든 심볼). 원천 이상이면 SourceError."""
    # (URL, ETF 열, 테스트종목 열)
    sources = ((universe._NASDAQ_LISTED, 6, 3), (universe._OTHER_LISTED, 4, 6))
    eligible: dict[str, dict] = {}
    listed: set[str] = set()
    for url, etf, test in sources:
        for r in _rows(download(url)):
            if len(r) <= max(etf, test):
                continue
            sym, name = r[0].strip().upper(), r[1]
            listed.add(sym)
            if (r[etf] == "Y" or r[test] == "Y"
                    or not universe._SYM_RE.match(sym)
                    or universe._NAME_SKIP.search(name)
                    or _SKIP_PLURAL.search(name)):
                continue
            eligible.setdefault(sym, {
                "code": sym, "name": universe._clean_name(name, sym), "ccy": "USD"})
    if len(eligible) < MIN_US_ELIGIBLE:
        raise SourceError(f"미국 보통주가 {len(eligible)}개뿐")
    return list(eligible.values()), listed


def _krx(market: str):
    import FinanceDataReader as fdr
    return fdr.StockListing(market)


def kr_top(fetch=_krx) -> list[dict]:
    """시총 상위 N을 **먼저** 자르고 돌려준다.

    universe._krx_rows는 이미 있는 종목을 빼고 N개를 채우므로, 주기 실행하면
    매주 N개씩 하위 종목으로 내려간다. 그래서 여기서는 쓰지 않는다."""
    out = []
    for market, top in (("KOSPI", KOSPI_TOP), ("KOSDAQ", KOSDAQ_TOP)):
        df = fetch(market)
        if len(df) < MIN_KR_ROWS or not {"Code", "Name", "Marcap"} <= set(df.columns):
            raise SourceError(f"{market} 목록 이상({len(df)}행)")
        for _, r in df.sort_values("Marcap", ascending=False).head(top).iterrows():
            code = str(r["Code"]).strip().zfill(6)
            if len(code) == 6 and code[:5].isdigit():
                out.append({"code": code, "name": str(r["Name"]), "ccy": "KRW"})
    return out


def last_bar(code: str) -> datetime.date | None:
    """캐시 마지막 봉 날짜. 캐시가 없거나 읽을 수 없으면 None."""
    try:
        with gzip.open(cache._path(code), "rt", encoding="utf-8") as fp:
            last = ""
            for line in fp:
                if line.strip():
                    last = line
        return datetime.date.fromisoformat(last[:10])
    except (OSError, EOFError, ValueError):
        return None


def status_rows(rows: list[dict], listed: set[str] | None,
                bar_of=last_bar) -> list[dict]:
    """가격이 끊긴 종목 점검표. listed=None이면 상장 여부는 '?'."""
    bars = {r["code"]: bar_of(r["code"]) for r in rows}
    newest: dict[str, datetime.date] = {}
    for r in rows:
        bar = bars[r["code"]]
        if bar and bar > newest.get(r["ccy"], datetime.date.min):
            newest[r["ccy"]] = bar
    out = []
    for r in rows:
        bar, top = bars[r["code"]], newest.get(r["ccy"])
        if top is None:                       # 그 시장 캐시가 통째로 없음 → 판단 불가
            continue
        if bar is None:
            reason = "가격 미수집"
        elif (top - bar).days > STALE_DAYS:
            reason = "가격 끊김"
        else:
            continue
        seen = "?"
        if r["ccy"] == "USD" and listed is not None:
            seen = "Y" if r["code"].replace("-", ".") in listed else "N"
        out.append({"code": r["code"], "name": r["name"], "ccy": r["ccy"],
                    "reason": reason, "last_bar": bar.isoformat() if bar else "",
                    "listed": seen})
    return sorted(out, key=lambda x: (x["ccy"], x["reason"], x["code"]))


def refresh(path: str = universe.DEFAULT_PATH, status_path: str = STATUS_PATH,
            *, dry_run: bool = False, download=_download, krx=_krx,
            bar_of=last_bar) -> dict:
    rows = universe.load(path)
    have = {r["code"].upper() for r in rows}
    found: list[dict] = []
    skipped: list[str] = []
    listed = None
    try:
        us, listed = us_listing(download)
        found += us
    except Exception as exc:
        skipped.append(f"미국({type(exc).__name__}: {exc})")
    try:
        found += kr_top(krx)
    except Exception as exc:
        skipped.append(f"한국({type(exc).__name__}: {exc})")

    added = [r for r in found if r["code"] not in have]
    if len(added) > MAX_ADD:
        raise SourceError(f"신규 {len(added)}개 — 한도 {MAX_ADD} 초과, 저장 안 함")
    status = status_rows(rows, listed, bar_of)      # 이번에 추가한 종목은 제외
    if not dry_run:
        if added:
            universe.save(rows + added, path)
        if status:
            with open(status_path, "w", newline="", encoding="utf-8-sig") as fp:
                w = csv.DictWriter(fp, fieldnames=STATUS_FIELDS)
                w.writeheader()
                w.writerows(status)
    return {"before": len(rows), "added": added, "status": status, "skipped": skipped}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    r = refresh(dry_run=ap.parse_args().dry_run)
    us = sum(a["ccy"] == "USD" for a in r["added"])
    print(f"종목 목록: {r['before']} → {r['before'] + len(r['added'])} "
          f"(미국 +{us} · 한국 +{len(r['added']) - us})")
    print("추가:", ", ".join(a["code"] for a in r["added"]) or "없음")
    for reason in ("가격 끊김", "가격 미수집"):
        print(f"{reason}: {sum(s['reason'] == reason for s in r['status'])}종목")
    for s in r["skipped"]:
        print(f"::warning::이번 주 건너뜀 — {s}")
    return 1 if len(r["skipped"]) == 2 else 0       # 두 시장 모두 실패면 눈에 띄게


if __name__ == "__main__":
    raise SystemExit(main())
