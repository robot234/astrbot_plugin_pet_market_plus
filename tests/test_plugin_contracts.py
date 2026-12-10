import ast
import json
import re
from pathlib import Path

from _contract_test_utils import (
    SCHEMA_PATH,
    find_constant_assignment,
    find_method_node_and_source,
    iter_trees_and_sources,
    method_source,
    registered_command_names,
)


def test_every_registered_command_is_discoverable_from_menu():
    menu_builder, _ = find_method_node_and_source("_build_menu_sections")
    registered = registered_command_names()

    menu_commands = set()
    for node in ast.walk(menu_builder):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if not node.value.startswith("/"):
            continue
        menu_commands.add(re.split(r"[\s\[]", node.value[1:], maxsplit=1)[0])

    assert registered - menu_commands == set()


def test_direct_plugin_config_reads_exist_in_webui_schema():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8-sig"))
    direct_keys = set()

    for _, tree, _ in iter_trees_and_sources():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not node.args:
                continue
            owner = node.func.value
            is_direct_config_get = (
                node.func.attr == "get"
                and isinstance(owner, ast.Attribute)
                and isinstance(owner.value, ast.Name)
                and owner.value.id == "self"
                and owner.attr == "config"
            )
            is_cfg_helper = (
                node.func.attr in {"_cfg", "_cfg_int", "_cfg_float", "_cfg_bool"}
                and isinstance(owner, ast.Name)
                and owner.id == "self"
            )
            if not (is_direct_config_get or is_cfg_helper):
                continue
            key = node.args[0]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                direct_keys.add(key.value)

    assert direct_keys - set(schema) == set()


def test_plugin_owned_create_task_calls_are_centralized():
    direct_create_task_lines = []
    for path, tree, _ in iter_trees_and_sources():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "asyncio"
                and node.func.attr == "create_task"
            ):
                direct_create_task_lines.append((path.name, node.lineno))

    # The single allowed call lives inside _track_background_task.
    assert len(direct_create_task_lines) == 1


def test_relaxed_daily_tasks_never_require_high_risk_actions():
    assignment, _ = find_constant_assignment("DAILY_TASK_TEMPLATES")
    templates = ast.literal_eval(assignment.value)
    assert {item["progress_type"] for item in templates} == {
        "daily_checkin_count",
        "daily_idle_count",
        "daily_leisure_count",
    }


def test_mansion_portfolio_uses_multi_property_storage_and_targeted_commands():
    assert 'user_data["mansions"] = normalized' in method_source("_ensure_mansion_portfolio")
    assert "sum(float(PET_MANSIONS[mid]" in method_source("_get_mansion_buffs")
    assert 'portfolio[str(tier)] = {"mortgaged": False' in method_source("buy_mansion")
    assert "requested_tier" in method_source("mortgage_mansion")
    assert "requested_tier" in method_source("redeem_mansion")
