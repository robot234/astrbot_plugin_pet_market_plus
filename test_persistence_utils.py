"""持久化工具的自动化回归测试。"""

import json
import tempfile
import unittest
from pathlib import Path

import yaml

try:
    from . import persistence_utils
except ImportError:
    import persistence_utils


class TestPersistenceUtils(unittest.TestCase):
    def test_rotate_backups_keeps_newest_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = []
            for index in range(5):
                path = root / f"pet_data_{index}.yml"
                path.write_text(str(index), encoding="utf-8")
                path.touch()
                files.append(path)
            # Make ordering deterministic on filesystems with coarse mtime precision.
            for index, path in enumerate(files):
                import os
                os.utime(path, (index + 1, index + 1))

            removed = persistence_utils.rotate_backups(root, "pet_data_*.yml", 2)

            self.assertEqual(removed, 3)
            self.assertEqual(
                sorted(path.name for path in root.glob("pet_data_*.yml")),
                ["pet_data_3.yml", "pet_data_4.yml"],
            )

    def test_atomic_write_json_writes_complete_file_and_removes_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            persistence_utils.atomic_write_json(path, {"金币": 100, "items": [1, 2]})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"金币": 100, "items": [1, 2]})
            self.assertEqual(list(Path(td).glob("*.tmp")), [])

    def test_atomic_write_yaml_writes_complete_file_and_removes_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "pet_data.yml"
            data = {"groups": {"g1": {"u1": {"coins": 10}}}, "global_users": {"u1": {"coins": 10}}}
            persistence_utils.atomic_write_yaml(path, data)
            self.assertEqual(yaml.safe_load(path.read_text(encoding="utf-8")), data)
            self.assertEqual(list(Path(td).glob("*.tmp")), [])

    def test_atomic_write_accepts_string_path_and_creates_parent_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "nested" / "state.json"
            persistence_utils.atomic_write_json(str(path), {"ok": True})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"ok": True})

    def test_atomic_write_failure_keeps_existing_file_and_removes_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            path.write_text('{"old": true}', encoding="utf-8")

            def failing_writer(f):
                f.write('{"new":')
                raise RuntimeError("write interrupted")

            with self.assertRaises(RuntimeError):
                persistence_utils._atomic_write(path, failing_writer)

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"old": True})
            self.assertEqual(list(Path(td).glob("*.tmp")), [])

    def test_load_json_missing_file_returns_default_without_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "missing.json"
            self.assertEqual(persistence_utils.load_json_or_default(path, {"ok": True}), {"ok": True})
            self.assertEqual(list(Path(td).glob("*.corrupt.*")), [])

    def test_load_json_corrupt_file_is_quarantined_before_default(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "casino_data.json"
            path.write_text("{ broken json", encoding="utf-8")
            self.assertEqual(persistence_utils.load_json_or_default(path, {}), {})
            self.assertFalse(path.exists())
            corrupt_files = list(Path(td).glob("casino_data.json.corrupt.*"))
            self.assertEqual(len(corrupt_files), 1)
            self.assertEqual(corrupt_files[0].read_text(encoding="utf-8"), "{ broken json")

    def test_load_json_os_error_returns_default_without_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            directory_path = Path(td) / "not_a_json_file"
            directory_path.mkdir()
            self.assertEqual(persistence_utils.load_json_or_default(directory_path, {"safe": True}), {"safe": True})
            self.assertEqual(list(Path(td).glob("not_a_json_file.corrupt.*")), [])

    def test_load_yaml_missing_file_returns_default_without_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "missing.yml"
            self.assertEqual(persistence_utils.load_yaml_or_default(path, {"ok": True}), {"ok": True})
            self.assertEqual(list(Path(td).glob("*.corrupt.*")), [])

    def test_load_yaml_empty_file_returns_none_without_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            sentinel = object()
            path = Path(td) / "empty.yml"
            path.write_text("", encoding="utf-8")
            self.assertIsNone(persistence_utils.load_yaml_or_default(path, sentinel))
            self.assertTrue(path.exists())
            self.assertEqual(list(Path(td).glob("empty.yml.corrupt.*")), [])

    def test_load_yaml_corrupt_file_is_quarantined_before_default(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "pet_data.yml"
            path.write_text("groups: [broken", encoding="utf-8")
            self.assertEqual(persistence_utils.load_yaml_or_default(path, {}), {})
            self.assertFalse(path.exists())
            corrupt_files = list(Path(td).glob("pet_data.yml.corrupt.*"))
            self.assertEqual(len(corrupt_files), 1)
            self.assertEqual(corrupt_files[0].read_text(encoding="utf-8"), "groups: [broken")

    def test_load_yaml_corrupt_file_returns_sentinel_and_quarantines(self):
        with tempfile.TemporaryDirectory() as td:
            sentinel = object()
            path = Path(td) / "pet_data.yml"
            path.write_text("groups: [broken", encoding="utf-8")
            self.assertIs(persistence_utils.load_yaml_or_default(path, sentinel), sentinel)
            self.assertFalse(path.exists())
            self.assertEqual(len(list(Path(td).glob("pet_data.yml.corrupt.*"))), 1)

    def test_load_yaml_os_error_returns_default_without_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            directory_path = Path(td) / "not_a_yaml_file"
            directory_path.mkdir()
            self.assertEqual(persistence_utils.load_yaml_or_default(directory_path, {"safe": True}), {"safe": True})
            self.assertEqual(list(Path(td).glob("not_a_yaml_file.corrupt.*")), [])

    def test_quarantine_uses_unique_name_when_timestamp_collides(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "market_data.json"
            path.write_text("bad", encoding="utf-8")
            first = persistence_utils.quarantine_corrupt_file(path)
            path.write_text("bad2", encoding="utf-8")
            second = persistence_utils.quarantine_corrupt_file(path)
            self.assertNotEqual(first, second)
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())


if __name__ == "__main__":
    unittest.main()
