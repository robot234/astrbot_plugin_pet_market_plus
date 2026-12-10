"""用户数据 schema 迁移回归测试。"""

import copy
import unittest
from pathlib import Path

try:
    from .user_schema import USER_SCHEMA_VERSION, migrate_user_data_schema
except ImportError:
    from user_schema import USER_SCHEMA_VERSION, migrate_user_data_schema


from _contract_test_utils import method_source as _function_source


def _choice(values):
    return list(values)[0]


def _work_profile():
    return {"stats": {"str": 1}, "proficiency": {}, "dominant_type": "", "total_jobs": 0, "successful_jobs": 0}


def _migrate(user):
    return migrate_user_data_schema(
        user,
        now_ts=123456,
        initial_coins=150,
        default_work_profile=_work_profile,
        random_choice=_choice,
        pet_trait_ids=["brave"],
        pet_mood_ids=["happy"],
        pet_specialty_ids=["combat"],
    )


def _indented_block_after(body, marker):
    marker_index = body.index(marker)
    lines = body[marker_index:].splitlines()
    if not lines:
        raise AssertionError(f"marker {marker!r} block not found")
    base_indent = len(lines[0]) - len(lines[0].lstrip())
    block = [lines[0]]
    for line in lines[1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= base_indent:
            break
        block.append(line)
    return "\n".join(block)


class TestUserSchemaMigration(unittest.TestCase):
    def test_empty_legacy_user_gets_schema_defaults(self):
        user = _migrate({})
        self.assertEqual(user["schema_version"], USER_SCHEMA_VERSION)
        self.assertEqual(user["coins"], 150)
        self.assertEqual(user["pets"], [])
        self.assertEqual(user["cooldowns"], {})
        self.assertEqual(user["pet_trait"], "brave")
        self.assertEqual(user["pet_mood"], "happy")
        self.assertEqual(user["pet_specialty"], "combat")
        self.assertEqual(user["work_profile"], _work_profile())
        self.assertEqual(user["aml_frozen_inflows"], [])
        self.assertEqual(user["prison_assassinate_prep"], {})
        self.assertEqual(user["prison_assassinate_fail_count"], 0)
        self.assertEqual(user["prison_assassinate_heavy_fail_count"], 0)
        self.assertEqual(user["prison_assassinate_weapon_bonus"], 0.0)
        self.assertEqual(user["prison_confinement_until"], 0)
        self.assertEqual(user["prison_wound_level"], 0)
        self.assertEqual(user["prison_wound_reason"], "")
        self.assertEqual(user["prison_riot_fail_count"], 0)

    def test_existing_business_values_are_preserved(self):
        user = {"coins": 999, "pets": ["p1"], "master": "m1", "nickname": "name", "work_profile": {"stats": {}, "proficiency": {}}}
        migrated = _migrate(user)
        self.assertEqual(migrated["coins"], 999)
        self.assertEqual(migrated["pets"], ["p1"])
        self.assertEqual(migrated["master"], "m1")
        self.assertEqual(migrated["nickname"], "name")

    def test_invalid_container_fields_are_repaired(self):
        user = _migrate({"pets": "bad", "cooldowns": [], "criminal_records": "bad", "work_profile": "bad", "aml_frozen_inflows": {}, "prison_assassinate_prep": []})
        self.assertEqual(user["pets"], [])
        self.assertEqual(user["cooldowns"], {})
        self.assertEqual(user["criminal_records"], [])
        self.assertEqual(user["aml_frozen_inflows"], [])
        self.assertEqual(user["prison_assassinate_prep"], {})
        self.assertEqual(user["work_profile"], _work_profile())

    def test_migration_is_idempotent(self):
        user = _migrate({"coins": 7, "pet_trait": "brave", "pet_mood": "happy", "pet_specialty": "combat"})
        first = copy.deepcopy(user)
        second = _migrate(user)
        self.assertEqual(second, first)

    def test_main_wires_user_schema_migration(self):
        body = _function_source("_get_user_data")
        self.assertIn("user_before_migration = copy.deepcopy(user)", body)
        self.assertIn("migrate_user_data_schema(", body)
        dirty_block = _indented_block_after(body, "if user != user_before_migration:")
        self.assertIn("self._mark_dirty()", dirty_block)
        self.assertLess(body.index("migrate_user_data_schema("), body.index("if user != user_before_migration:"))
        self.assertIn('"schema_version": USER_SCHEMA_VERSION', body)
        self.assertGreaterEqual(body.count("migrate_user_data_schema("), 2)

    def test_new_user_default_path_also_uses_schema_migration(self):
        body = _function_source("_get_user_data")
        new_user_marker = "if user_id not in global_data:"
        new_user_block = body[body.index(new_user_marker):]
        self.assertIn('"schema_version": USER_SCHEMA_VERSION', new_user_block)
        self.assertIn("migrate_user_data_schema(", new_user_block)


if __name__ == "__main__":
    unittest.main()
