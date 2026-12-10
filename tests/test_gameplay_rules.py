import pytest

from gameplay_rules import (
    batch_summary,
    bounded_additive_multiplier,
    bounded_probability,
    calculate_release_refund,
)


def test_additive_bonus_is_capped_without_changing_normal_values():
    assert bounded_additive_multiplier([0.1, 0.2], positive_cap=0.75) == pytest.approx(1.3)
    assert bounded_additive_multiplier([0.5, 0.5, 0.5], positive_cap=0.75) == pytest.approx(1.75)


def test_negative_bonus_cannot_make_multiplier_zero_or_negative():
    assert bounded_additive_multiplier([-5], positive_cap=1.0) == pytest.approx(0.1)


def test_probability_bounds_are_explicit():
    assert bounded_probability(-1, minimum=0.05, maximum=0.95) == pytest.approx(0.05)
    assert bounded_probability(2, minimum=0.05, maximum=0.95) == pytest.approx(0.95)


def test_batch_summary_handles_empty_and_normal_batches():
    assert batch_summary(0, 0, 0, 0)["success_rate"] == 0
    result = batch_summary(7, 3, 1200, 500)
    assert result == {
        "rounds": 10,
        "successes": 7,
        "failures": 3,
        "success_rate": pytest.approx(0.7),
        "net": 700,
    }


def test_release_refund_cannot_mint_money_from_kidnapped_pet():
    assert calculate_release_refund(10_000, 0, 0.3) == 0
    assert calculate_release_refund(10_000, 1_000, 0.3) == 300
    assert calculate_release_refund(500, 1_000, 0.3) == 150
