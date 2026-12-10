"""Tests for daily offline idle settlement rules (gameplay_rules.py)."""

from gameplay_rules import calculate_idle_income, idle_window

DAY = 86400


def test_idle_window_claims_once_daily_and_caps_at_three_days():
    now = 10 * DAY
    assert idle_window(0, now) == (DAY, 0)
    assert idle_window(now - 19 * 3600, now, 72, 20) == (0, 3600)
    assert idle_window(now - 2 * DAY, now, 72, 20) == (2 * DAY, 0)
    assert idle_window(now - 5 * DAY, now, 72, 20) == (3 * DAY, 0)


def test_idle_income_is_positive_and_multiplier_is_capped():
    normal = calculate_idle_income(1, 2, base_daily=300, per_pet_daily=120, multiplier=1.5)
    extreme = calculate_idle_income(1, 2, base_daily=300, per_pet_daily=120, multiplier=99, multiplier_cap=2)
    assert normal == 810
    assert extreme == 1080


def test_thirty_daily_idle_claims_grow_steadily():
    coins = 150
    last = 0
    now = DAY
    for _ in range(30):
        claim, cooldown = idle_window(last, now, 72, 20)
        assert cooldown == 0
        coins += calculate_idle_income(claim / DAY, 2)
        last = now
        now += DAY
    assert coins > 15_000
