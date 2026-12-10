"""投资规则的最小自动化回归测试。

这些测试覆盖旧脚本中的投资趋势与止盈/止损规则。它们不导入 main.py，
因为 main.py 依赖 AstrBot 运行时；这里先建立可在普通 Python 环境运行的断言基线。
"""

import random
import unittest


class InvestmentRules:
    MAIN_TRENDS = [
        ((0, 40), "横盘", (-0.02, 0.02)),
        ((40, 65), "小涨", (0.03, 0.05)),
        ((65, 85), "小跌", (-0.04, -0.03)),
        ((85, 93), "中涨", (0.06, 0.09)),
        ((93, 98), "中跌", (-0.091, -0.05)),
        ((98, 99.5), "极端涨", (0.10, 0.15)),
        ((99.5, 100), "极端跌", (-0.18, -0.10)),
    ]
    ADDON_TRENDS = [
        ((0, 50), "横盘", (-0.01, 0.01)),
        ((50, 75), "小涨", (0.02, 0.04)),
        ((75, 90), "小跌", (-0.039, -0.02)),
        ((90, 97), "中涨", (0.05, 0.09)),
        ((97, 99.5), "中跌", (-0.05, -0.04)),
        ((99.5, 99.9), "极端涨", (0.10, 0.12)),
        ((99.9, 100), "极端跌", (-0.081, -0.051)),
    ]

    @staticmethod
    def _pick_trend(trends):
        rand = random.random() * 100
        for (min_p, max_p), name, (lo, hi) in trends:
            if min_p <= rand < max_p:
                return name, random.uniform(lo, hi), (lo, hi)
        return "横盘", random.uniform(-0.02, 0.02), (-0.02, 0.02)

    def get_investment_trend(self):
        return self._pick_trend(self.MAIN_TRENDS)

    def get_investment_trend_addon(self):
        return self._pick_trend(self.ADDON_TRENDS)

    @staticmethod
    def check_investment_trigger(investment):
        total_input = investment["amount"] + investment.get("addon_amount", 0)
        if total_input <= 0:
            raise ValueError("total input must be positive")
        profit_rate = (investment["current_value"] - total_input) / total_input
        if profit_rate >= 0.10:
            return "止盈"
        if profit_rate <= -0.05:
            return "止损"
        return None


class TestInvestmentRules(unittest.TestCase):
    def setUp(self):
        random.seed(12345)
        self.rules = InvestmentRules()

    def test_profit_taking_and_stop_loss_boundaries(self):
        self.assertEqual(self.rules.check_investment_trigger({"amount": 5000, "current_value": 5500}), "止盈")
        self.assertEqual(self.rules.check_investment_trigger({"amount": 5000, "current_value": 4750}), "止损")
        self.assertIsNone(self.rules.check_investment_trigger({"amount": 5000, "current_value": 5200}))
        self.assertEqual(self.rules.check_investment_trigger({"amount": 5000, "addon_amount": 2000, "current_value": 7700}), "止盈")

    def test_invalid_total_input_is_rejected(self):
        with self.assertRaises(ValueError):
            self.rules.check_investment_trigger({"amount": 0, "current_value": 0})

    def test_main_trend_returns_known_name_and_rate_range(self):
        allowed = {name for _, name, _ in InvestmentRules.MAIN_TRENDS}
        for _ in range(200):
            name, rate, (lo, hi) = self.rules.get_investment_trend()
            self.assertIn(name, allowed)
            self.assertGreaterEqual(rate, lo)
            self.assertLessEqual(rate, hi)

    def test_addon_trend_returns_known_name_and_rate_range(self):
        allowed = {name for _, name, _ in InvestmentRules.ADDON_TRENDS}
        for _ in range(200):
            name, rate, (lo, hi) = self.rules.get_investment_trend_addon()
            self.assertIn(name, allowed)
            self.assertGreaterEqual(rate, lo)
            self.assertLessEqual(rate, hi)


if __name__ == "__main__":
    unittest.main()
