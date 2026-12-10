"""职业状态函数的源码契约测试。

main.py 依赖 AstrBot 运行时，当前测试不直接导入主模块；这里约束
职业状态辅助函数只保留单一定义，且老职业与新增职业映射都存在。
"""

import unittest
from pathlib import Path


from _contract_test_utils import combined_plugin_source, find_constant_assignment, method_source

SOURCE = combined_plugin_source()


def _function_source(name):
    return method_source(name)


def _constant_source(name, _next_marker=None):
    return find_constant_assignment(name)[1]


class TestCareerStatusContracts(unittest.TestCase):
    def test_career_status_helpers_have_single_definition(self):
        self.assertEqual(SOURCE.count("def _get_career_status_flavor("), 1)
        self.assertEqual(SOURCE.count("def _get_career_status_event_text("), 1)
        self.assertEqual(SOURCE.count("def _get_career_status_modifiers("), 1)

    def test_status_flavor_keeps_legacy_and_extended_careers(self):
        body = _constant_source("CAREER_STATUS_FLAVOR_MAP", "CAREER_STATUS_EVENT_TEXT_MAP = {")
        self.assertIn('"merchant"', body)
        self.assertIn('"smuggler"', body)
        self.assertIn('"broker"', body)
        self.assertIn('"medical_bankrupt"', body)
        self.assertNotIn('def _get_career_status_flavor(', body)

    def test_status_rule_maps_are_module_level_constants(self):
        self.assertIn("CAREER_STATUS_FLAVOR_MAP = {", SOURCE)
        self.assertIn("CAREER_STATUS_EVENT_TEXT_MAP = {", SOURCE)

    def test_status_flavor_reads_from_module_rule_map_with_panel_fallback(self):
        body = _function_source("_get_career_status_flavor")
        self.assertIn("scene_map = CAREER_STATUS_FLAVOR_MAP", body)
        self.assertIn('by_career.get("panel", {}).get(status, "")', body)
        self.assertNotIn('scene_map = {', body)

    def test_status_event_text_keeps_legacy_and_extended_careers(self):
        body = _constant_source("CAREER_STATUS_EVENT_TEXT_MAP", "CAREER_SKILL_BRANCHES: Dict[str, Dict[str, str]] = {")
        self.assertIn('"merchant"', body)
        self.assertIn('"doctor"', body)
        self.assertIn('"worker"', body)
        self.assertIn('"smuggler"', body)
        self.assertIn('"broker"', body)
        self.assertIn('"tamer"', body)
        self.assertNotIn('def _get_career_status_event_text(', body)

    def test_status_event_text_reads_from_module_rule_map_and_keeps_random_selection(self):
        body = _function_source("_get_career_status_event_text")
        self.assertIn("text_map = CAREER_STATUS_EVENT_TEXT_MAP", body)
        self.assertIn("isinstance(options, str)", body)
        self.assertIn("return random.choice(options) if options else \"\"", body)
        self.assertNotIn('text_map = {', body)

    def test_work_encounter_continues_to_consume_status_helpers(self):
        body = _function_source("_try_work_encounter")
        self.assertIn('event_text = self._get_career_status_event_text(user_data, career_id, "work")', body)
        self.assertIn('status_mods = self._get_career_status_modifiers(user_data, career_id, "work")', body)
        self.assertNotIn("CAREER_STATUS_EVENT_TEXT_MAP", body)

    def test_status_modifiers_keeps_legacy_and_extended_careers(self):
        body = _function_source("_get_career_status_modifiers")
        self.assertIn('"merchant"', body)
        self.assertIn('"doctor"', body)
        self.assertIn('"worker"', body)
        self.assertIn('"smuggler"', body)
        self.assertIn('"broker"', body)
        self.assertIn('"medical_bankrupt"', body)


if __name__ == "__main__":
    unittest.main()
