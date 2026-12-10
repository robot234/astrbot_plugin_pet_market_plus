"""跨用户锁策略的源码契约测试。

main.py 依赖 AstrBot 运行时，当前测试不直接导入主模块；这里用源码片段约束
高风险命令的锁形态，防止放生链退回只锁 owner 却修改 target 的实现。
"""

import unittest
from pathlib import Path


from _contract_test_utils import combined_plugin_source, method_source as _function_source


class TestCrossUserLockContracts(unittest.TestCase):
    def test_release_pet_locks_owner_and_target_in_sorted_order(self):
        body = _function_source("release_pet")
        self.assertIn("if target_id == user_id:", body)
        self.assertIn("不能放生自己", body)
        self.assertIn("lock_ids = sorted([user_id, target_id])", body)
        self.assertIn('pet_market_{group_id}_{lock_ids[0]}', body)
        self.assertIn('pet_market_{group_id}_{lock_ids[1]}', body)
        self.assertNotIn('acquire_lock(f"pet_market_{group_id}_{user_id}")', body)

    def test_release_pet_validates_bidirectional_ownership_before_mutation(self):
        body = _function_source("release_pet")
        master_check = 'if target_data.get("master", "") != user_id:'
        mutation = 'target_data["master"] = ""'
        self.assertIn(master_check, body)
        self.assertIn("宠物归属异常，无法放生", body)
        self.assertLess(body.index(master_check), body.index(mutation))

    def test_release_pet_still_updates_both_user_records(self):
        body = _function_source("release_pet")
        self.assertIn('acquisition_costs = user_data.setdefault("pet_acquisition_costs", {})', body)
        self.assertIn("refund = calculate_release_refund(pet_value, refund_basis, refund_rate)", body)
        self.assertIn('user_data["coins"] = user_data.get("coins", 0) + refund', body)
        self.assertIn('target_data["master"] = ""', body)
        self.assertIn("user_data[\"pets\"].remove(target_id)", body)
        self.assertIn('user_data.get("bond_map", {}).pop(target_id, None)', body)
        self.assertIn('self._record_pet_story(target_data, "被放生")', body)
        self.assertIn('self._record_pet_event(target_data, f"被放生，返还主人 {refund} 金币", event_type="freedom")', body)
        self.assertIn('self._set_cooldown(user_data, "release")', body)
        self.assertIn("self._save_user_data(group_id, user_id, user_data)", body)
        self.assertIn("self._save_user_data(group_id, target_id, target_data)", body)

    def test_batch_market_helpers_use_mark_dirty_instead_of_direct_dirty_flag(self):
        clear_body = _function_source("_clear_delisted_holdings")
        self.assertIn("self._mark_dirty()", clear_body)
        self.assertNotIn("self._dirty = True", clear_body)

        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn("self._mark_dirty()", auto_delist_body)
        self.assertNotIn("self._dirty = True", auto_delist_body)

    def test_read_market_commands_still_trigger_auto_delist_side_effects(self):
        market_view_body = _function_source("market_view")
        self.assertIn("self.market_manager.update_market()", market_view_body)
        self.assertIn("self._process_auto_delist_events()", market_view_body)
        self.assertIn("self._clear_delisted_holdings()", market_view_body)
        self.assertNotIn("session_lock_manager.acquire_lock", market_view_body)

        portfolio_body = _function_source("my_portfolio")
        self.assertIn("self.market_manager.update_market()", portfolio_body)
        self.assertIn("self._process_auto_delist_events()", portfolio_body)
        self.assertIn("self._clear_delisted_holdings()", portfolio_body)
        self.assertIn('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")', portfolio_body)
        self.assertLess(portfolio_body.index("self._process_auto_delist_events()"), portfolio_body.index("session_lock_manager.acquire_lock"))

    def test_market_batch_write_triggers_remain_limited_to_three_known_paths_with_same_order(self):
        full_source = combined_plugin_source()
        loop_body = _function_source("_market_update_loop")
        cycle_body = _function_source("_run_market_update_cycle")
        self.assertIn("self._run_market_update_cycle()", loop_body)
        self.assertIn("self._broadcast_market_events(broadcasts)", loop_body)
        self.assertLess(cycle_body.index("update_market"), cycle_body.index("delist_processor"))
        self.assertLess(cycle_body.index("delist_processor"), cycle_body.index("holdings_cleanup"))
        self.assertEqual(full_source.count("self.market_manager.update_market()"), 2)
        self.assertEqual(full_source.count("self._process_auto_delist_events()"), 2)
        self.assertEqual(full_source.count("self._clear_delisted_holdings()"), 2)

    def test_market_batch_write_lock_posture_matrix_remains_unchanged(self):
        loop_body = _function_source("_market_update_loop")
        cycle_body = _function_source("_run_market_update_cycle")
        self.assertIn("self._run_market_update_cycle()", loop_body)
        self.assertIn("self._broadcast_market_events(broadcasts)", loop_body)
        self.assertNotIn("send_group_msg", loop_body)
        self.assertIn("async with self._persistence_transaction_scope()", cycle_body)

        market_view_body = _function_source("market_view")
        self.assertNotIn("session_lock_manager.acquire_lock", market_view_body)
        self.assertLess(market_view_body.index("self.market_manager.update_market()"), market_view_body.index("self._process_auto_delist_events()"))
        self.assertLess(market_view_body.index("self._process_auto_delist_events()"), market_view_body.index("self._clear_delisted_holdings()"))
        self.assertLess(market_view_body.index("self._clear_delisted_holdings()"), market_view_body.index("yield event.plain_result(summary)"))

        portfolio_body = _function_source("my_portfolio")
        self.assertLess(portfolio_body.index("self.market_manager.update_market()"), portfolio_body.index("self._process_auto_delist_events()"))
        self.assertLess(portfolio_body.index("self._process_auto_delist_events()"), portfolio_body.index("self._clear_delisted_holdings()"))
        self.assertLess(portfolio_body.index("self._clear_delisted_holdings()"), portfolio_body.index("session_lock_manager.acquire_lock"))
        self.assertLess(portfolio_body.index("session_lock_manager.acquire_lock"), portfolio_body.index('user = self._get_user_data(group_id, user_id)'))

    def test_company_daily_settlement_lock_coverage_remains_mixed(self):
        company_info_body = _function_source("company_info")
        self.assertIn("settle_msgs = self._settle_company_daily(group_id)", company_info_body)
        self.assertNotIn("session_lock_manager.acquire_lock", company_info_body)

        company_list_body = _function_source("company_list")
        self.assertIn("self._settle_company_daily(group_id)", company_list_body)
        self.assertNotIn("session_lock_manager.acquire_lock", company_list_body)

        self.assertIn("self._settle_company_daily(group_id)", _function_source("work"))
        self.assertIn('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")', _function_source("work"))

        team_building_body = _function_source("company_team_building")
        self.assertIn("self._settle_company_daily(group_id)", team_building_body)
        self.assertIn('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")', team_building_body)
        self.assertLess(team_building_body.index('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")'), team_building_body.index("self._settle_company_daily(group_id)"))

    def test_market_batch_write_path_still_mixes_immediate_save_and_dirty_marking(self):
        update_market_body = _function_source("update_market")
        self.assertIn("self.save_market()", update_market_body)

        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn("self._mark_dirty()", auto_delist_body)
        self.assertNotIn("self.save_market()", auto_delist_body)

        clear_body = _function_source("_clear_delisted_holdings")
        self.assertIn("self._mark_dirty()", clear_body)
        self.assertNotIn("self.save_market()", clear_body)

    def test_market_update_loop_still_skips_wave_notifications_for_auto_reset_codes(self):
        cycle_body = _function_source("_run_market_update_cycle")
        self.assertIn("auto_reset_codes = delist_processor()", cycle_body)
        self.assertIn("if code in auto_reset_codes:", cycle_body)
        self.assertIn("# 该标的本轮已触发自动退市并重置，由专门通知负责，这里跳过波动提示", cycle_body)
        self.assertLess(cycle_body.index("auto_reset_codes = delist_processor()"), cycle_body.index("if code in auto_reset_codes:"))
        self.assertLess(cycle_body.index("if code in auto_reset_codes:"), cycle_body.index("continue", cycle_body.index("if code in auto_reset_codes:")))
        self.assertLess(cycle_body.index("continue", cycle_body.index("if code in auto_reset_codes:")), cycle_body.index("old_price = old_prices.get(code)"))

    def test_auto_delist_scan_helper_stays_pure_rule_layer(self):
        helper_body = _function_source("_scan_auto_delist_settlements")
        self.assertIn("payout = int(shares * settle_price)", helper_body)
        self.assertIn("plans.append({", helper_body)
        self.assertNotIn("del holdings[code]", helper_body)
        self.assertNotIn('ud["coins"]', helper_body)
        self.assertNotIn("_pending_notifications", helper_body)
        self.assertNotIn("self._mark_dirty(", helper_body)
        self.assertNotIn("self._save_user_data(", helper_body)
        self.assertNotIn("self._pick_random_instrument_name(", helper_body)
        self.assertIn("plans = self._scan_auto_delist_settlements(events, instruments)", _function_source("_process_auto_delist_events"))

    def test_auto_delist_event_queue_consumption_stays_in_orchestrator(self):
        update_market_body = _function_source("update_market")
        self.assertIn('self.market_data.setdefault("auto_delist_events", [])', update_market_body)

        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn('self.market_manager.market_data.pop("auto_delist_events", [])', auto_delist_body)

        helper_body = _function_source("_scan_auto_delist_settlements")
        self.assertNotIn("auto_delist_events", helper_body)

    def test_process_auto_delist_events_still_owns_market_reset_phase(self):
        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn("plans = self._scan_auto_delist_settlements(events, instruments)", auto_delist_body)
        self.assertIn("new_name = self._pick_random_instrument_name(", auto_delist_body)
        self.assertIn('inst_data["daily_open_price"] = inst_data["current_price"]', auto_delist_body)
        self.assertIn('inst_data["last_day_ts"] = (now_ts // day_seconds) * day_seconds', auto_delist_body)
        self.assertIn("processed_codes.add(code)", auto_delist_body)

    def test_process_auto_delist_events_preserves_market_reset_field_set(self):
        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn('inst_data["status"] = "normal"', auto_delist_body)
        self.assertIn('inst_data["suspend_until"] = 0', auto_delist_body)
        self.assertIn('inst_data["delist_until"] = 0', auto_delist_body)
        self.assertIn('inst_data["low_price_counter"] = 0', auto_delist_body)
        self.assertIn('inst_data["last_risk_action_ts"] = 0', auto_delist_body)
        self.assertIn('inst_data["current_price"] = round(base_price, 4)', auto_delist_body)
        self.assertIn('inst_data["price_history"] = [inst_data["current_price"]] * 10', auto_delist_body)
        self.assertIn('inst_data["change_24h"] = 0.0', auto_delist_body)
        self.assertIn('inst_data["daily_open_price"] = inst_data["current_price"]', auto_delist_body)
        self.assertIn('inst_data["last_day_ts"] = (now_ts // day_seconds) * day_seconds', auto_delist_body)

    def test_process_auto_delist_events_marks_dirty_even_without_positive_payouts(self):
        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn('events = self.market_manager.market_data.pop("auto_delist_events", [])', auto_delist_body)
        self.assertIn('del holdings[code]', auto_delist_body)
        self.assertIn('if payout <= 0:', auto_delist_body)
        self.assertIn('processed_codes.add(code)', auto_delist_body)
        self.assertNotIn('if settled_count > 0:\n            self._mark_dirty()', auto_delist_body)
        self.assertIn('\n        self._mark_dirty()\n        if settled_count > 0:', auto_delist_body)

    def test_process_auto_delist_events_skips_duplicate_codes_before_reset(self):
        helper_body = _function_source("_scan_auto_delist_settlements")
        self.assertIn("for ev in events:", helper_body)
        self.assertIn("plans.append({", helper_body)

        auto_delist_body = _function_source("_process_auto_delist_events")
        self.assertIn("for plan in plans:", auto_delist_body)
        self.assertIn("if code in processed_codes:", auto_delist_body)
        self.assertIn("continue", auto_delist_body[auto_delist_body.index("if code in processed_codes:"):])
        self.assertLess(auto_delist_body.index("if code in processed_codes:"), auto_delist_body.index('inst_data["name"] = new_name'))

    def test_persistence_boundaries_remain_split_between_dirty_user_and_immediate_market_company(self):
        user_save_body = _function_source("_save_user_data")
        self.assertIn("self._mark_dirty()", user_save_body)
        self.assertNotIn("atomic_write_json", user_save_body)
        self.assertNotIn("atomic_write_yaml", user_save_body)

        company_save_body = _function_source("_save_company_data")
        self.assertIn("atomic_write_json(path, self.company_data)", company_save_body)
        self.assertNotIn("self._mark_dirty()", company_save_body)

        market_save_body = _function_source("save_market")
        self.assertIn("atomic_write_json(self.data_file, self.market_data)", market_save_body)
        self.assertNotIn("self._mark_dirty()", market_save_body)

    def test_company_daily_settlement_preserves_incremental_save_order_contract(self):
        settle_body = _function_source("_settle_company_daily")

        first_boss_save = settle_body.index("self._save_user_data(group_id, boss_id, boss_data)")
        second_boss_save = settle_body.find("self._save_user_data(group_id, boss_id, boss_data)", first_boss_save + 1)
        first_company_save = settle_body.index("self._save_company_data()")
        second_company_save = settle_body.find("self._save_company_data()", first_company_save + 1)
        third_company_save = settle_body.find("self._save_company_data()", second_company_save + 1)
        bankruptcy_continue = settle_body.find("continue", first_company_save)

        self.assertLess(settle_body.index('company["last_settle_date"] = today'), first_boss_save)

        self.assertLess(settle_body.index('company["bankruptcy_countdown"] = countdown'), first_company_save)
        self.assertLess(first_company_save, bankruptcy_continue)

        employee_loop = settle_body.index("for uid in members:\n                if uid == boss_id:")
        employee_save = settle_body.index("self._save_user_data(group_id, uid, ud)")
        boss_salary_deduction = settle_body.index('boss_data["coins"] = int(boss_data.get("coins", 0) or 0) - salary_total')
        self.assertLess(employee_loop, employee_save)
        self.assertLess(employee_save, boss_salary_deduction)
        self.assertLess(boss_salary_deduction, second_boss_save)
        self.assertLess(second_boss_save, second_company_save)

        final_company_pop = settle_body.index("self.company_data.get(group_id, {}).pop(boss_id, None)")
        self.assertLess(final_company_pop, third_company_save)

    def test_company_daily_settlement_planner_helper_stays_pure_rule_layer(self):
        planner_body = _function_source("_build_company_daily_settlement_plan")
        self.assertIn('members = company.get("members", [])', planner_body)
        self.assertIn("return {", planner_body)
        self.assertNotIn("self._save_user_data(", planner_body)
        self.assertNotIn("self._save_company_data(", planner_body)
        self.assertNotIn("self._mark_dirty(", planner_body)
        self.assertNotIn("atomic_write_", planner_body)
        self.assertIn("plan = self._build_company_daily_settlement_plan(boss_id, company)", _function_source("_settle_company_daily"))

    def test_company_daily_settlement_still_performs_incremental_multi_save(self):
        settle_body = _function_source("_settle_company_daily")
        self.assertGreaterEqual(settle_body.count("self._save_user_data("), 4)
        self.assertGreaterEqual(settle_body.count("self._save_company_data()"), 3)
        self.assertIn('boss_data["coins"] = boss_coins - tax + income', settle_body)
        self.assertIn('boss_data["coins"] = int(boss_data.get("coins", 0) or 0) - salary_total', settle_body)
        self.assertIn('company["bankruptcy_countdown"] = countdown', settle_body)
        self.assertIn('company["bankruptcy_countdown"] = 0', settle_body)

    def test_company_list_still_performs_silent_daily_settlement_side_effect(self):
        company_list_body = _function_source("company_list")
        self.assertIn("self._settle_company_daily(group_id)", company_list_body)
        self.assertNotIn("session_lock_manager.acquire_lock", company_list_body)
        self.assertNotIn("settle_msgs =", company_list_body)
        self.assertLess(company_list_body.index("self._settle_company_daily(group_id)"), company_list_body.index("groups = self.company_data.get(group_id, {})"))

    def test_company_team_building_still_writes_boss_members_and_company_under_single_user_lock(self):
        body = _function_source("company_team_building")
        lock_index = body.index('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")')
        settle_index = body.index("self._settle_company_daily(group_id)")
        boss_coin_write_index = body.index('boss_data["coins"] = int(boss_data.get("coins", 0) or 0) - total_cost')
        boss_save_index = body.index("self._save_user_data(group_id, boss_id, boss_data)")
        member_loop_index = body.index("for uid in members:")
        member_save_index = body.index("self._save_user_data(group_id, uid, ud)")
        company_flag_index = body.index('company["last_team_building_date"] = today')
        company_save_index = body.index("self._save_company_data()")
        self.assertLess(lock_index, settle_index)
        self.assertLess(settle_index, boss_coin_write_index)
        self.assertLess(boss_coin_write_index, boss_save_index)
        self.assertLess(boss_save_index, member_loop_index)
        self.assertLess(member_loop_index, member_save_index)
        self.assertLess(member_save_index, company_flag_index)
        self.assertLess(company_flag_index, company_save_index)

    def test_company_info_unaffiliated_branch_still_prefixes_settlement_messages_before_no_company_hint(self):
        body = _function_source("company_info")
        no_company_branch = body[body.index("if not boss_id:"):body.index("company = self._get_company(group_id, boss_id)")]
        settle_guard_index = no_company_branch.index("if settle_msgs:")
        settle_yield_index = no_company_branch.index('yield event.plain_result("📋 今日公司结算：\\n" + "\\n".join(settle_msgs) + "\\n\\n你未加入任何公司。")')
        empty_yield_index = no_company_branch.index('yield event.plain_result("❌ 你未加入任何公司。可用 /公司列表 查看群内公司，/加入公司 @老板 加入。")')
        self.assertLess(settle_guard_index, settle_yield_index)
        self.assertLess(settle_yield_index, empty_yield_index)
        self.assertIn('"📋 今日公司结算：\\n" + "\\n".join(settle_msgs) + "\\n\\n你未加入任何公司。"', no_company_branch)

    def test_company_team_building_still_uses_raw_member_list_for_cost_and_recovery_without_boss_dedup(self):
        body = _function_source("company_team_building")
        members_read_index = body.index('members = company.get("members", [])')
        total_cost_index = body.index("total_cost = len(members) * cost_per")
        member_loop_index = body.index("for uid in members:")
        boss_save_index = body.index("self._save_user_data(group_id, boss_id, boss_data)")
        member_save_index = body.index("self._save_user_data(group_id, uid, ud)")
        self.assertLess(members_read_index, total_cost_index)
        self.assertLess(total_cost_index, boss_save_index)
        self.assertLess(boss_save_index, member_loop_index)
        self.assertLess(member_loop_index, member_save_index)
        self.assertNotIn("members = list(set(members))", body)
        self.assertNotIn("if uid == boss_id:", body)
        self.assertNotIn("if boss_id not in members:", body)

    def test_company_join_still_uses_single_user_lock_and_appends_member_before_user_and_company_save(self):
        body = _function_source("company_join")
        lock_index = body.index('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")')
        in_company_guard_index = body.index('if user_data.get("company_boss_id"):')
        duplicate_guard_index = body.index('if user_id in company.get("members", []):')
        members_init_index = body.index('company.setdefault("members", [boss_id])')
        append_guard_index = body.index('if user_id not in company["members"]:')
        append_index = body.index('company["members"].append(user_id)')
        user_company_index = body.index('user_data["company_boss_id"] = boss_id')
        user_save_index = body.index("self._save_user_data(group_id, user_id, user_data)")
        company_save_index = body.index("self._save_company_data()")
        self.assertLess(lock_index, in_company_guard_index)
        self.assertLess(duplicate_guard_index, members_init_index)
        self.assertLess(members_init_index, append_guard_index)
        self.assertLess(append_guard_index, append_index)
        self.assertLess(append_index, user_company_index)
        self.assertLess(user_company_index, user_save_index)
        self.assertLess(user_save_index, company_save_index)

    def test_company_leave_missing_company_branch_still_only_clears_user_state_without_company_save(self):
        body = _function_source("company_leave")
        missing_company_branch = body[body.index("if not company:"):body.index("if boss_id == user_id:")]
        clear_index = missing_company_branch.index('user_data["company_boss_id"] = None')
        user_save_index = missing_company_branch.index("self._save_user_data(group_id, user_id, user_data)")
        yield_index = missing_company_branch.index('yield event.plain_result("❌ 原公司已不存在，已清除你的公司状态。")')
        self.assertLess(clear_index, user_save_index)
        self.assertLess(user_save_index, yield_index)
        self.assertNotIn("self._save_company_data()", missing_company_branch)

    def test_company_leave_member_branch_still_blocks_boss_then_removes_member_before_user_and_company_save(self):
        body = _function_source("company_leave")
        boss_guard_index = body.index("if boss_id == user_id:")
        remove_member_index = body.index('company["members"] = [m for m in company.get("members", []) if m != user_id]')
        clear_index = body.index('user_data["company_boss_id"] = None', boss_guard_index)
        user_save_index = body.index("self._save_user_data(group_id, user_id, user_data)", boss_guard_index)
        company_save_index = body.index("self._save_company_data()", boss_guard_index)
        self.assertLess(boss_guard_index, remove_member_index)
        self.assertLess(remove_member_index, clear_index)
        self.assertLess(clear_index, user_save_index)
        self.assertLess(user_save_index, company_save_index)

    def test_company_disband_still_clears_all_member_company_states_then_pops_company_under_single_user_lock(self):
        body = _function_source("company_disband")
        lock_index = body.index('async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}")')
        company_load_index = body.index("company = self._get_company(group_id, user_id)")
        boss_guard_index = body.index('if not company or company.get("boss_id") != user_id:')
        member_loop_index = body.index('for uid in company.get("members", []):')
        member_clear_index = body.index('ud["company_boss_id"] = None')
        member_save_index = body.index("self._save_user_data(group_id, uid, ud)")
        company_pop_index = body.index("self.company_data.get(group_id, {}).pop(user_id, None)")
        company_save_index = body.index("self._save_company_data()")
        self.assertLess(lock_index, company_load_index)
        self.assertLess(company_load_index, boss_guard_index)
        self.assertLess(boss_guard_index, member_loop_index)
        self.assertLess(member_loop_index, member_clear_index)
        self.assertLess(member_clear_index, member_save_index)
        self.assertLess(member_save_index, company_pop_index)
        self.assertLess(company_pop_index, company_save_index)

    def test_company_daily_settlement_still_mixes_dirty_user_and_immediate_company_save(self):
        settle_body = _function_source("_settle_company_daily")
        self.assertIn("self._save_user_data(group_id, boss_id, boss_data)", settle_body)
        self.assertIn("self._save_user_data(group_id, uid, ud)", settle_body)
        self.assertIn("self._save_company_data()", settle_body)

        user_save_body = _function_source("_save_user_data")
        self.assertIn("self._mark_dirty()", user_save_body)

        company_save_body = _function_source("_save_company_data")
        self.assertIn("atomic_write_json(path, self.company_data)", company_save_body)


if __name__ == "__main__":
    unittest.main()
