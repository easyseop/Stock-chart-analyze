"""휴장일 신규 매수 차단 — 현지 날짜 기준, 손절용 장중 판정은 불변."""
import datetime
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import rollout as R, settings


def _utc(*a):
    return datetime.datetime(*a, tzinfo=datetime.timezone.utc)


def test_holiday_uses_local_date():
    assert R.is_holiday("US", _utc(2026, 12, 25, 15, 0))
    assert R.is_holiday("US", _utc(2026, 12, 26, 2, 0))        # 뉴욕은 아직 25일
    assert not R.is_holiday("US", _utc(2026, 12, 25, 2, 0))    # 뉴욕은 아직 24일
    assert R.is_holiday("KR", _utc(2026, 12, 25, 1, 0))
    assert R.is_holiday("KR", _utc(2026, 12, 30, 16, 0))       # 서울은 이미 31일
    assert not R.is_holiday("KR", _utc(2026, 12, 28, 1, 0))
    assert not R.is_holiday("US", _utc(2026, 12, 31, 15, 0))   # 미국 31일은 정상 개장


def test_listed_days_are_weekdays():
    for days in R._HOLIDAYS.values():
        assert all(datetime.date.fromisoformat(d).weekday() < 5 for d in days)


def test_gate_blocks_buy_only():
    with mock.patch.object(settings, "market_open", return_value=True):
        for closed in (True, False):
            with mock.patch.object(R, "is_holiday", return_value=closed):
                assert R.session_open_for("US") is (not closed)
                assert R.session_open_for("KR") is (not closed)
                assert settings.market_open("USD")             # 보호 매도 판정은 그대로


def main():
    test_holiday_uses_local_date()
    test_listed_days_are_weekdays()
    test_gate_blocks_buy_only()
    print("휴장일 매수 차단 통과.")


if __name__ == "__main__":
    main()
