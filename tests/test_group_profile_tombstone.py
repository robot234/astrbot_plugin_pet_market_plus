"""回归测试：群组清空 tombstone 必须压过旧的群组 mirror。"""

import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent


def _load_main_module():
    """Import main.py with the tiny AstrBot surface needed at definition time."""
    if "astrbot.api" not in sys.modules:
        astrbot = types.ModuleType("astrbot")
        api = types.ModuleType("astrbot.api")
        api.star = types.SimpleNamespace(Plain=lambda value: value)
        api.logger = types.SimpleNamespace(
            debug=lambda *args, **kwargs: None,
            info=lambda *args, **kwargs: None,
            warning=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: None,
        )

        class _Star:
            def __init__(self, *args, **kwargs):
                pass

        star_module = types.ModuleType("astrbot.api.star")
        star_module.Star = _Star
        star_module.Context = object
        star_module.StarTools = object

        class _Filter:
            def command(self, *args, **kwargs):
                return lambda function: function

        event_module = types.ModuleType("astrbot.api.event")
        event_module.filter = _Filter()
        event_module.AstrMessageEvent = object

        message_components = types.ModuleType("astrbot.api.message_components")
        message_components.At = type("At", (), {})

        result_module = types.ModuleType("astrbot.core.message.message_event_result")
        result_module.MessageChain = list

        session_lock = types.ModuleType("astrbot.core.utils.session_lock")
        session_lock.session_lock_manager = object()

        path_module = types.ModuleType("astrbot.core.utils.astrbot_path")
        path_module.get_astrbot_data_path = lambda: str(ROOT / ".test-data")

        astrbot.api = api
        sys.modules.update(
            {
                "astrbot": astrbot,
                "astrbot.api": api,
                "astrbot.api.star": star_module,
                "astrbot.api.event": event_module,
                "astrbot.api.message_components": message_components,
                "astrbot.core": types.ModuleType("astrbot.core"),
                "astrbot.core.message": types.ModuleType("astrbot.core.message"),
                "astrbot.core.message.message_event_result": result_module,
                "astrbot.core.utils": types.ModuleType("astrbot.core.utils"),
                "astrbot.core.utils.session_lock": session_lock,
                "astrbot.core.utils.astrbot_path": path_module,
            }
        )
    sys.path.insert(0, str(ROOT))
    return importlib.import_module("main")


class TestGroupProfileTombstone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main_module = _load_main_module()

    def _new_harness(self):
        plugin = self.main_module.Main.__new__(self.main_module.Main)
        plugin.pet_data = {}
        plugin.global_user_data = {}
        plugin.group_profile_overrides = {}
        plugin._plugin_config = {}
        plugin._config_fallback = {}
        plugin.context = object()
        plugin._dirty = False
        plugin._dirty_version = 0
        plugin._mark_dirty = lambda: setattr(plugin, "_dirty_version", plugin._dirty_version + 1)
        plugin._fresh_user_profile = lambda: {"coins": 150, "pets": [], "fresh": True}
        return plugin

    def test_cleared_group_discards_stale_mirror_but_keeps_global_and_other_groups(self):
        plugin = self._new_harness()
        old_snapshot = {
            "schema_version": 3,
            "groups": {
                1: {"u": {"coins": 1, "pets": ["old"]}},
                "B": {"u": {"coins": 20, "pets": ["b"]}},
            },
            "global_users": {"u": {"coins": 999, "pets": ["global"]}},
            "group_profile_overrides": {"1": {"mode": "cleared", "users": {}}},
        }

        plugin._apply_loaded_pet_data(old_snapshot)

        self.assertEqual(plugin.pet_data["1"], {})
        self.assertNotIn(1, plugin.pet_data)
        self.assertEqual(plugin.pet_data["B"]["u"]["coins"], 20)
        self.assertEqual(plugin.global_user_data["u"]["coins"], 999)

        fresh = plugin._get_user_data("1", "u")
        self.assertTrue(fresh["fresh"])
        self.assertEqual(fresh["coins"], 150)
        self.assertEqual(plugin.global_user_data["u"]["coins"], 999)
        self.assertEqual(plugin.pet_data["B"]["u"]["coins"], 20)

    def test_save_reload_keeps_cleared_tombstone_authoritative(self):
        plugin = self._new_harness()
        snapshot = {
            "groups": {
                "A": {"u": {"coins": 1}},
                "B": {"u": {"coins": 20}},
            },
            "global_users": {"u": {"coins": 999}},
            "group_profile_overrides": {"A": {"mode": "cleared", "users": {}}},
        }
        plugin._apply_loaded_pet_data(snapshot)
        self.assertEqual(plugin._get_user_data("A", "u")["fresh"], True)

        persisted = plugin._build_data_snapshot()
        # A stale group mirror must never override the authoritative local
        # profile kept under the cleared-group tombstone.
        persisted["groups"]["A"]["u"] = {"coins": 1, "fresh": False}

        reloaded = self._new_harness()
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "pet_data.yml"
            from persistence_utils import atomic_write_yaml

            atomic_write_yaml(state_path, persisted)
            on_disk = yaml.safe_load(state_path.read_text(encoding="utf-8"))
            reloaded._apply_loaded_pet_data(on_disk)

        self.assertTrue(reloaded.pet_data["A"]["u"]["fresh"])
        self.assertEqual(reloaded.global_user_data["u"]["coins"], 999)
        self.assertEqual(reloaded.pet_data["B"]["u"]["coins"], 20)
        self.assertEqual(reloaded._get_user_data("A", "u")["fresh"], True)

    def test_setting_tombstone_also_discards_existing_local_mirror(self):
        plugin = self._new_harness()
        plugin.pet_data = {
            "A": {"u": {"coins": 1}},
            "B": {"u": {"coins": 20}},
        }

        plugin._set_group_profile_cleared("A")

        self.assertEqual(plugin.pet_data["A"], {})
        self.assertEqual(plugin.pet_data["B"]["u"]["coins"], 20)


if __name__ == "__main__":
    unittest.main()
