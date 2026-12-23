"""주간 종목 목록 갱신: 추가만 하고, 이상한 원천은 믿지 않는다."""
import csv
import datetime as dt
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from scanner import universe, universe_refresh as ur

END = "File Creation Time: 1222202621:31|||||||"


def files(nasdaq=(), other=(), end=END):
    n = ["Symbol|Security Name|Cat|Test|Fin|Lot|ETF|Next", *nasdaq, end]
    o = ["ACT Symbol|Security Name|Exch|CQS|ETF|Lot|Test|NASDAQ", *other, end]
    return lambda url: "\n".join(n if url == universe._NASDAQ_LISTED else o)


class Frame:
    """StockListing 대역 — pandas 없이 필요한 동작만."""
    columns = ("Code", "Name", "Marcap")

    def __init__(self, rows): self.rows = rows
    def __len__(self): return len(self.rows)
    def sort_values(self, k, ascending):
        return Frame(sorted(self.rows, key=lambda r: r[k], reverse=not ascending))
    def head(self, n): return Frame(self.rows[:n])
    def iterrows(self): return enumerate(self.rows)


def krx(market):
    base = 0 if market == "KOSPI" else 500000
    return Frame([{"Code": str(base + i * 10), "Name": f"{market}{i}", "Marcap": i}
                  for i in range(1, 601)])


def no_krx(market): raise OSError("차단")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "u.csv")
        self.status = os.path.join(self.dir.name, "s.csv")
        self.rows = [{"code": "OLD", "name": "Old, Inc.", "ccy": "USD"},
                     {"code": "BF-B", "name": "Brown", "ccy": "USD"}]
        universe.save(self.rows, self.path)
        p = mock.patch.object(ur, "MIN_US_ELIGIBLE", 1); p.start(); self.addCleanup(p.stop)

    def run_it(self, **kw):
        kw.setdefault("bar_of", lambda c: dt.date(2026, 12, 22))
        return ur.refresh(self.path, self.status, **kw)


class Adds(Base):
    def test_adds_common_stock_only_and_keeps_existing_rows(self):
        d = files(["NEWCO|New Co. - Common Stock|Q|N|N|100|N|N",
                   "NEWCW|New Co. - Warrants|Q|N|N|100|N|N",
                   "NEWCU|New Co. - Units|Q|N|N|100|N|N",
                   "FUNDY|Some ETF|Q|N|N|100|Y|N",
                   "ZTEST|Test Co - Common Stock|Q|Y|N|100|N|N"],
                  ["NYCO|Ny Co Common Stock|N|NYCO|N|100|N|NYCO",
                   "BF.B|Brown Class B|N|BF.B|N|100|N|BF.B"])
        r = self.run_it(download=d, krx=no_krx)
        self.assertEqual([a["code"] for a in r["added"]], ["NEWCO", "NYCO"])
        self.assertEqual(universe.load(self.path)[:2], self.rows)
        # 다시 돌려도 늘지 않는다
        self.assertEqual(self.run_it(download=d, krx=no_krx)["added"], [])

    def test_korean_top_does_not_creep_down_each_week(self):
        d = files(["OLD|Old - Common Stock|Q|N|N|100|N|N"])
        self.assertEqual(len(self.run_it(download=d, krx=krx)["added"]), 300)
        self.assertEqual(self.run_it(download=d, krx=krx)["added"], [])

    def test_dry_run_writes_nothing(self):
        before = pathlib.Path(self.path).read_bytes()
        self.run_it(download=files(["NEWCO|N - Common Stock|Q|N|N|100|N|N"]),
                    krx=krx, dry_run=True, bar_of=lambda c: None)
        self.assertEqual(pathlib.Path(self.path).read_bytes(), before)
        self.assertFalse(os.path.exists(self.status))


class Guards(Base):
    def test_truncated_file_skips_market(self):
        r = self.run_it(download=files(["NEWCO|N - Common Stock|Q|N|N|100|N|N"], end="CUT|"),
                        krx=no_krx)
        self.assertEqual(r["added"], []); self.assertEqual(len(r["skipped"]), 2)

    def test_too_many_new_rows_saves_nothing(self):
        before = pathlib.Path(self.path).read_bytes()
        with mock.patch.object(ur, "MAX_ADD", 10), self.assertRaises(ur.SourceError):
            self.run_it(download=files(["OLD|Old|Q|N|N|100|N|N"]), krx=krx)
        self.assertEqual(pathlib.Path(self.path).read_bytes(), before)


class Status(Base):
    def test_marks_stale_and_missing_without_removing(self):
        rows = self.rows + [{"code": "GONE", "name": "Gone", "ccy": "USD"},
                            {"code": "005930", "name": "삼성", "ccy": "KRW"}]
        universe.save(rows, self.path)
        bars = {"OLD": dt.date(2026, 12, 22), "BF-B": dt.date(2026, 11, 1)}
        self.run_it(download=files(["OLD|Old|Q|N|N|100|N|N"],
                                   ["BF.B|Brown|N|BF.B|N|100|N|BF.B"]),
                    krx=no_krx, bar_of=bars.get)
        with open(self.status, encoding="utf-8-sig") as fp:
            got = {r["code"]: (r["reason"], r["listed"]) for r in csv.DictReader(fp)}
        self.assertEqual(got, {"BF-B": ("가격 끊김", "Y"), "GONE": ("가격 미수집", "N")})
        self.assertEqual(len(universe.load(self.path)), 4)

    def test_boundary_is_fourteen_days(self):
        bars = {"OLD": dt.date(2026, 12, 22), "BF-B": dt.date(2026, 12, 8)}
        self.assertEqual(ur.status_rows(self.rows, None, bars.get), [])


if __name__ == "__main__":
    unittest.main()
