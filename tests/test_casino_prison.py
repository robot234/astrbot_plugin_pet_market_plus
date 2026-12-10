"""赌场与监狱纯规则的最小自动化回归测试。"""

import unittest

import casino_prison


class TestBlackjackRules(unittest.TestCase):
    def test_blackjack_ace_uses_best_non_bust_value(self):
        self.assertEqual(casino_prison.blackjack_score([1, 9]), 20)
        self.assertEqual(casino_prison.blackjack_score([1, 9, 9]), 19)
        self.assertEqual(casino_prison.blackjack_score([1, 1, 9]), 21)

    def test_blackjack_face_cards_are_limited_to_ten(self):
        for _ in range(100):
            self.assertIn(casino_prison.blackjack_hit(), range(1, 11))


class TestRouletteRules(unittest.TestCase):
    def test_zero_only_pays_number_zero_bet(self):
        self.assertEqual(casino_prison.roulette_payout("数字", 0, 0), 36.0)
        self.assertEqual(casino_prison.roulette_payout("红", None, 0), 0.0)
        self.assertEqual(casino_prison.roulette_payout("黑", None, 0), 0.0)

    def test_standard_even_money_bets(self):
        self.assertEqual(casino_prison.roulette_payout("红", None, 1), 2.0)
        self.assertEqual(casino_prison.roulette_payout("黑", None, 2), 2.0)
        self.assertEqual(casino_prison.roulette_payout("单", None, 3), 2.0)
        self.assertEqual(casino_prison.roulette_payout("双", None, 4), 2.0)
        self.assertEqual(casino_prison.roulette_payout("小", None, 18), 2.0)
        self.assertEqual(casino_prison.roulette_payout("大", None, 19), 2.0)

    def test_invalid_bet_type_loses(self):
        self.assertEqual(casino_prison.roulette_payout("不存在", None, 7), 0.0)


class TestSlotAndLotteryRules(unittest.TestCase):
    def test_slot_jackpot_and_pair_payouts(self):
        self.assertEqual(casino_prison.slot_payout("7️⃣", "7️⃣", "7️⃣"), (100.0, "777 头奖！"))
        self.assertEqual(casino_prison.slot_payout("🍒", "🍒", "⭐"), (1.5, "两连相同"))
        self.assertEqual(casino_prison.slot_payout("🍒", "🍋", "⭐"), (0.0, "未中奖"))

    def test_lottery_3d_requires_exact_order(self):
        self.assertEqual(casino_prison.lottery_3d_match((1, 2, 3), (1, 2, 3)), 1000)
        self.assertEqual(casino_prison.lottery_3d_match((1, 2, 3), (3, 2, 1)), 0)

    def test_mark_six_top_and_no_prize(self):
        self.assertEqual(casino_prison.lottery_mark_six_match([1, 2, 3, 4, 5, 6], 7, [1, 2, 3, 4, 5, 6, 7]), (10000, "头奖"))
        self.assertEqual(casino_prison.lottery_mark_six_match([8, 9, 10, 11, 12, 13], 14, [1, 2, 3, 4, 5, 6, 7]), (0, "未中奖"))

    def test_pet_race_returns_each_contestant_exactly_once(self):
        order = casino_prison.pet_race_run([100, 200, 300, 400])
        self.assertEqual(sorted(order), [0, 1, 2, 3])


class TestManagerRules(unittest.TestCase):
    def test_casino_bankroll_never_negative(self):
        manager = casino_prison.CasinoManager({}, {"casino_house_bankroll": 500})
        manager.set_house_bankroll("g1", -1)
        self.assertEqual(manager.get_house_bankroll("g1"), 0)
        manager.add_house_bankroll("g1", 25)
        self.assertEqual(manager.get_house_bankroll("g1"), 25)

    def test_prison_labor_reward_respects_configured_bounds(self):
        manager = casino_prison.PrisonManager({"prison_labor_coins_min": 3, "prison_labor_coins_max": 5, "prison_labor_reduce_hours": 1.5})
        for _ in range(50):
            coins, reduce_hours = manager.labor_reward()
            self.assertGreaterEqual(coins, 3)
            self.assertLessEqual(coins, 5)
            self.assertEqual(reduce_hours, 1.5)


if __name__ == "__main__":
    unittest.main()
