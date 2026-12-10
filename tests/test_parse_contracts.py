"""金额/目标解析边界的源码契约测试。

main.py 依赖 AstrBot 运行时，当前测试不直接导入主模块；这里约束
目标与金额解析的关键形态，防止回退到互相猜测的脆弱实现。
"""

import re
import unittest
from pathlib import Path

from _contract_test_utils import find_call_sites, method_source as _function_source


class TestParseContracts(unittest.TestCase):
    def test_extract_target_no_longer_depends_on_amount_backtracking(self):
        body = _function_source("_extract_target")
        self.assertIn("return candidates[0]", body)
        self.assertNotIn("amount = self._extract_amount(event)", body)
        self.assertNotIn("if int(token) != amount", body)

    def test_extract_target_and_amount_uses_positional_plain_qq_parsing(self):
        body = _function_source("_extract_target_and_amount")
        self.assertIn("if at_targets:", body)
        self.assertIn("return target_id, amount", body)
        self.assertIn("plain_target = parts[1].strip()", body)
        self.assertIn("re.fullmatch(r'\\d{5,11}'", body)
        self.assertIn("target_id = plain_target", body)
        self.assertIn("if len(parts) < 3:", body)
        self.assertIn("return target_id, None", body)
        self.assertIn("for token in parts[2:]", body)
        self.assertNotIn("for token in parts[1:]", body)
        self.assertIn("return target_id, int(match.group(1))", body)

    def test_extract_target_and_amount_keeps_real_at_path_ahead_of_plain_qq_fallback(self):
        body = _function_source("_extract_target_and_amount")
        self.assertIn("target_id = self._extract_target(event)", body)
        self.assertIn("amount = self._extract_amount(event)", body)
        self.assertIn("for comp in event.message_obj.message:", body)
        self.assertIn("if isinstance(comp, At):", body)
        self.assertIn("if at_targets:", body)
        self.assertIn("return target_id, amount", body)
        self.assertNotIn("_extract_amount_and_count(event", body)

    def test_loan_and_admin_commands_use_combined_helper(self):
        for func_name in ("request_personal_loan", "repay_personal_loan", "admin_give_coins"):
            with self.subTest(func_name=func_name):
                body = _function_source(func_name)
                self.assertIn(
                    "target_id, amount = self._extract_target_and_amount(event)",
                    body,
                )
                self.assertNotIn("_extract_amount_and_count(event", body)

    def test_combined_helper_call_sites_are_explicitly_whitelisted(self):
        call_sites = find_call_sites(r"self\._extract_target_and_amount\(event\)")
        self.assertEqual(
            {"request_personal_loan", "repay_personal_loan", "admin_give_coins"},
            call_sites,
        )

    def test_amount_and_count_helper_uses_positional_tokens_instead_of_number_pool(self):
        body = _function_source("_extract_amount_and_count")
        self.assertIn("parts = event.message_str.split()", body)
        self.assertIn('amount_token = parts[1].strip() if len(parts) >= 2 else ""', body)
        self.assertIn("re.fullmatch(r'\\d{1,8}', amount_token)", body)
        self.assertIn('count_token = parts[2].strip() if len(parts) >= 3 else ""', body)
        self.assertIn("count = int(count_token)", body)
        self.assertIn("count = max(1, min(count, max_count))", body)
        self.assertNotIn("_extract_amounts(event)", body)

    def test_batch_casino_commands_keep_using_shared_amount_count_helper(self):
        for func_name in ("casino_blackjack", "casino_slots", "casino_pet_race"):
            with self.subTest(func_name=func_name):
                body = _function_source(func_name)
                self.assertIn(
                    "amount, count = self._extract_amount_and_count(event, max_batch)",
                    body,
                )

    def test_amount_and_count_helper_call_sites_are_explicitly_whitelisted(self):
        call_sites = find_call_sites(r"self\._extract_amount_and_count\(event, max_batch\)")
        self.assertEqual(
            {"casino_blackjack", "casino_slots", "casino_pet_race"},
            call_sites,
        )

    def test_non_helper_batch_like_commands_remain_out_of_scope(self):
        roulette_body = _function_source("casino_roulette")
        self.assertIn("parts = event.message_str.split()", roulette_body)
        self.assertNotIn("_extract_amount_and_count(event, max_batch)", roulette_body)

        gem_body = _function_source("gem_stone")
        self.assertIn("args = event.message_str.split()", gem_body)
        self.assertIn("if len(args) >= 2 and args[1].isdigit():", gem_body)
        self.assertIn('max_batch = int(self.config.get("gem_stone_batch_max", 100))', gem_body)
        self.assertNotIn("_extract_amount_and_count(", gem_body)


    def test_strict_at_commands_require_real_at_before_target_parsing(self):
        cases = {
            "list_pet_for_sale": "用法：/挂牌 @宠物 [价格]",
            "police_bounty": "请使用 @ 指定通缉对象。",
            "tip_off": "请使用 @ 指定你提供线索的对象。",
            "bribe_informant": "请使用 @ 指定要贿赂的线人（某警察名下的线人）。",
            "prison_trade": "用法：/监狱交易 @对方 金额",
            "prison_external_transfer": "用法：/监狱汇款 @狱中玩家 金额",
        }
        for func_name, expected_text in cases.items():
            with self.subTest(func_name=func_name):
                body = _function_source(func_name)
                self.assertIn(
                    "at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]",
                    body,
                )
                self.assertIn("if not at_targets:", body)
                self.assertIn(expected_text, body)
                self.assertIn("_extract_target(event)", body)
                self.assertNotIn("_extract_target_and_amount(event)", body)
                guard_index = body.index("if not at_targets:")
                target_index = body.index("_extract_target(event)")
                self.assertLess(
                    guard_index,
                    target_index,
                    f"{func_name} must reject missing real At before target parsing",
                )
                if "_extract_amount(event)" in body:
                    self.assertLess(target_index, body.index("_extract_amount(event)"))

    def test_transfer_still_requires_real_at_before_amount_parsing(self):
        body = _function_source("transfer")
        self.assertIn(
            "at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]",
            body,
        )
        self.assertIn("if not at_targets:", body)
        self.assertIn("请使用 @ 指定转账目标。", body)
        self.assertIn("amount = self._extract_amount(event)", body)
        self.assertNotIn("_extract_target_and_amount(event)", body)
        guard_index = body.index("if not at_targets:")
        target_index = body.index("_extract_target(event)")
        amount_index = body.index("_extract_amount(event)")
        self.assertLess(guard_index, target_index)
        self.assertLess(target_index, amount_index)


if __name__ == "__main__":
    unittest.main()