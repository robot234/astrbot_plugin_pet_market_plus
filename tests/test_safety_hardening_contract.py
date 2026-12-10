from _contract_test_utils import method_source, registered_command_names


def test_cleanup_requires_one_time_confirmation_and_is_menu_discoverable():
    commands = registered_command_names()
    assert {"手动清理", "确认清理", "取消清理"} <= commands
    manual = method_source("manual_cleanup")
    confirm = method_source("confirm_cleanup")
    assert "_pending_cleanups" in manual
    assert "self.pet_data[group_id] = {}" not in manual
    assert "self._pending_cleanups.pop(key, None)" in confirm
    assert "if not self._save_data():" in confirm


def test_compound_interest_has_overflow_cap_and_preserves_hour_remainder():
    helper = method_source("_calculate_compound_interest")
    settlement = method_source("_settle_bank_interest")
    collect = method_source("collect_interest")
    assert "OverflowError" in helper
    assert "math.isfinite(final_amount)" in helper
    assert "MAX_COMPOUND_INTEREST" in helper
    assert "last_interest + hours * 3600" in settlement
    assert "if hours < 1:" in settlement
    before_partial = settlement.split("if hours < 1:", 1)[1].split("self._calculate_compound_interest(", 1)[0]
    assert 'user["last_interest_time"] = now' not in before_partial
    assert "elapsed_hours =" in collect
    assert 'user["last_interest_time"] = now if elapsed_hours' in collect
