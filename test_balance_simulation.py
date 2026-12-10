"""Deterministic high-volume checks for the pure probability rules."""

import random

import casino_prison


ROUNDS = 100_000


def test_slot_expected_return_stays_below_break_even():
    random.seed(20260711)
    payout = sum(casino_prison.slot_payout(*casino_prison.slot_spin())[0] for _ in range(ROUNDS))
    return_rate = payout / ROUNDS
    # Wide enough to avoid a flaky test, narrow enough to catch payout-table inflation.
    assert 0.85 <= return_rate < 1.0


def test_roulette_even_money_expected_return_matches_single_zero_wheel():
    random.seed(20260711)
    payout = 0.0
    for _ in range(ROUNDS):
        result = casino_prison.roulette_spin()
        payout += 2.0 if result in {
            1, 3, 5, 7, 9, 12, 14, 16, 18,
            19, 21, 23, 25, 27, 30, 32, 34, 36,
        } else 0.0
    return_rate = payout / ROUNDS
    assert 0.94 <= return_rate <= 1.0


def test_gem_stone_probabilities_and_rewards_remain_bounded():
    random.seed(20260711)
    rewards = [casino_prison.gem_stone_open()["gold"] for _ in range(ROUNDS)]
    assert min(rewards) >= 0
    assert max(rewards) <= 15_000
    # Detect accidental order-of-magnitude inflation in either probabilities or ranges.
    assert 500 <= sum(rewards) / ROUNDS <= 1_200


def test_pet_race_higher_value_contestant_wins_more_often():
    random.seed(20260711)
    wins = [0, 0, 0]
    values = [100, 500, 2_000]
    for _ in range(ROUNDS):
        order = casino_prison.pet_race_run(values)
        wins[order[0]] += 1

    assert wins[2] > wins[1] > wins[0]
