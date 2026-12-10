import asyncio
import copy
import json
import os
import tempfile
import threading
import time
import unittest
from collections import UserDict
from pathlib import Path
from types import SimpleNamespace

import yaml

from test_group_profile_tombstone import _load_main_module


class _WaitableSessionLocks:
    """Small awaitable replacement for AstrBot's keyed session locks."""

    def __init__(self):
        self._locks = {}

    def acquire_lock(self, key):
        lock = self._locks.setdefault(str(key), asyncio.Lock())

        class _Guard:
            async def __aenter__(guard_self):
                await lock.acquire()
                return guard_self

            async def __aexit__(guard_self, exc_type, exc, tb):
                lock.release()
                return False

        return _Guard()


class _CommandEvent:
    def __init__(self, sender_id, message_str, group_id):
        self.message_str = message_str
        self.message_obj = SimpleNamespace(group_id=str(group_id), message=[])
        self._sender_id = str(sender_id)

    def get_sender_id(self):
        return self._sender_id

    def plain_result(self, value):
        return value


class TestStorageHardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main_module = _load_main_module()

    def _harness(self):
        main = self.main_module
        plugin = main.Main.__new__(main.Main)
        plugin.pet_data = {}
        plugin.global_user_data = {}
        plugin.group_profile_overrides = {}
        plugin._plugin_config = {}
        plugin._config_fallback = {}
        plugin.context = object()
        plugin._data_load_failed = False
        plugin._file_load_failed = {}
        plugin._dirty = False
        plugin._dirty_version = 0
        plugin._data_write_lock = threading.RLock()
        plugin._casino_data = {}
        plugin._casino_committed_snapshot = {}
        plugin._casino_file = None
        return plugin

    def _production_harness(self, root):
        """Build a minimal instance and exercise decorated command methods."""
        main = self.main_module
        plugin = self._harness()
        plugin._persistence_transaction_lock = asyncio.Lock()
        plugin._persistence_transaction_depth = 0
        plugin._company_committed_snapshot = {}
        plugin._pending_cleanups = {}
        plugin._last_casino_replenish_time = 0
        plugin._check_value_zero_and_unlock = lambda *args, **kwargs: False
        plugin._is_admin = lambda user_id: True
        plugin._casino_file = root / "casino_data.json"
        plugin.COMPANY_FILE = root / "company_data.json"
        main.DATA_FILE = root / "pet_data.yml"
        main.BACKUP_DIR = root / "backups"
        main.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        return plugin

    def _market_cycle_harness(self, root):
        """Build a small real Main instance around a controllable market store."""
        main = self.main_module
        plugin = self._production_harness(root)
        plugin.WORLD_NEWS_FILE = root / "world_news.json"
        plugin._world_news = {}
        plugin._pending_notifications = {}
        plugin._plugin_config = {"notify_market_change": False}
        plugin.context = SimpleNamespace(bots=[])

        class _Market:
            def __init__(self):
                self.data_file = root / "market_data.json"
                self.market_data = {
                    "last_update": 0,
                    "instruments": {"X": {"current_price": 10, "name": "X"}},
                }
                self._market_committed_snapshot = copy.deepcopy(self.market_data)
                self._load_failed = False
                self.fail_save = False

            def refresh_config(self, *_args, **_kwargs):
                return {}

            def update_market(self):
                self.market_data["instruments"]["X"]["current_price"] = 12
                self.market_data["last_update"] = 1
                return True

            def save_market(self):
                if self.fail_save:
                    return False
                main.atomic_write_json(self.data_file, self.market_data)
                self._market_committed_snapshot = copy.deepcopy(self.market_data)
                return True

        plugin.market_manager = _Market()
        plugin._check_and_trigger_world_news = lambda: None
        plugin._process_auto_delist_events = lambda: set()
        plugin._clear_delisted_holdings = lambda: None
        plugin._ensure_career_profile = lambda *_args, **_kwargs: None
        main.atomic_write_yaml(main.DATA_FILE, plugin._build_data_snapshot())
        main.atomic_write_json(plugin.market_manager.data_file, plugin.market_manager.market_data)
        main.atomic_write_json(plugin.WORLD_NEWS_FILE, plugin._world_news)
        return plugin

    def test_remove_user_data_keeps_global_for_cleared_group(self):
        plugin = self._harness()
        plugin.pet_data = {
            "A": {"u": {"coins": 1}},
            "B": {"u": {"coins": 2}},
        }
        plugin.global_user_data = {"u": {"coins": 99}}
        plugin.group_profile_overrides = {"A": {"mode": "cleared", "users": {"u": {"coins": 1}}}}

        plugin._remove_user_data("A", "u")

        self.assertNotIn("u", plugin.pet_data["A"])
        self.assertNotIn("u", plugin.group_profile_overrides["A"]["users"])
        self.assertEqual(plugin.global_user_data["u"]["coins"], 99)
        self.assertIn("u", plugin.pet_data["B"])

    def test_company_shape_rejects_nested_scalar_and_bad_members(self):
        validator = self.main_module.Main._is_valid_company_data_shape
        self.assertTrue(validator({"1": {"boss": {"members": ["boss"]}}}))
        self.assertFalse(validator({"1": {"boss": []}}))
        self.assertFalse(validator({"1": {"boss": {"members": "boss"}}}))
        self.assertFalse(validator({"1": {"boss": {"members": [["nested"]]}}}))

    def test_structurally_invalid_yaml_is_quarantined_before_backup_recovery(self):
        main = self.main_module
        plugin = self._harness()
        plugin._load_status = {}
        plugin._normalize_global_user_storage = lambda: None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_file = root / "pet_data.yml"
            backup_dir = root / "backups"
            backup_dir.mkdir()
            data_file.write_text("groups: []\n", encoding="utf-8")
            backup = backup_dir / "pet_data_old.yml"
            backup.write_text(
                yaml.safe_dump({"groups": {"G": {"u": {"coins": 7}}}, "global_users": {}}, allow_unicode=True),
                encoding="utf-8",
            )
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            main.DATA_FILE, main.BACKUP_DIR = data_file, backup_dir
            try:
                plugin._load_data()
                self.assertEqual(plugin.pet_data["G"]["u"]["coins"], 7)
                self.assertTrue(data_file.exists())
                corrupt = list(root.glob("pet_data.yml.corrupt.*"))
                self.assertEqual(len(corrupt), 1)
                self.assertIn("groups: []", corrupt[0].read_text(encoding="utf-8"))
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_structurally_invalid_yaml_without_backup_fails_closed(self):
        main = self.main_module
        plugin = self._harness()
        plugin._load_status = {}
        plugin._normalize_global_user_storage = lambda: None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_file = root / "pet_data.yml"
            backup_dir = root / "backups"
            backup_dir.mkdir()
            data_file.write_text("groups: []\n", encoding="utf-8")
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            main.DATA_FILE, main.BACKUP_DIR = data_file, backup_dir
            try:
                plugin._load_data()
                self.assertTrue(plugin._data_load_failed)
                self.assertFalse(data_file.exists())
                self.assertEqual(len(list(root.glob("pet_data.yml.corrupt.*"))), 1)
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_company_transaction_restores_both_files_when_company_save_fails(self):
        main = self.main_module
        plugin = self._harness()
        plugin.pet_data = {"G": {"u": {"coins": 10}}}
        plugin.global_user_data = {"u": {"coins": 10}}
        plugin.company_data = {"G": {"boss": {"boss_id": "boss", "members": ["boss"]}}}

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_file = root / "pet_data.yml"
            company_file = root / "company_data.json"
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            main.DATA_FILE, main.BACKUP_DIR = data_file, root / "backups"
            plugin.COMPANY_FILE = company_file
            main.BACKUP_DIR.mkdir()
            from persistence_utils import atomic_write_json, atomic_write_yaml

            try:
                atomic_write_yaml(data_file, plugin._build_data_snapshot())
                atomic_write_json(company_file, plugin.company_data)
                transaction = plugin._begin_company_transaction()
                plugin.pet_data["G"]["u"]["coins"] = 0
                plugin.global_user_data["u"]["coins"] = 0
                plugin.company_data["G"]["boss"]["members"].append("u")
                atomic_write_yaml(data_file, plugin._build_data_snapshot())
                atomic_write_json(company_file, plugin.company_data)
                self.assertFalse(plugin._finish_company_transaction(transaction, True, False))
                self.assertEqual(yaml.safe_load(data_file.read_text(encoding="utf-8"))["groups"]["G"]["u"]["coins"], 10)
                self.assertEqual(json.loads(company_file.read_text(encoding="utf-8"))["G"]["boss"]["members"], ["boss"])
                self.assertEqual(plugin.pet_data["G"]["u"]["coins"], 10)
                self.assertEqual(plugin.company_data["G"]["boss"]["members"], ["boss"])
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_casino_transaction_restores_both_files_when_casino_save_fails(self):
        main = self.main_module
        plugin = self._harness()
        plugin.pet_data = {"G": {"u": {"coins": 10}}}
        plugin.global_user_data = {"u": {"coins": 10}}
        plugin._casino_data = {"G": {"bankroll": 100}}
        plugin._casino_committed_snapshot = {"G": {"bankroll": 100}}

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_file = root / "pet_data.yml"
            casino_file = root / "casino_data.json"
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            main.DATA_FILE, main.BACKUP_DIR = data_file, root / "backups"
            plugin._casino_file = casino_file
            main.BACKUP_DIR.mkdir()
            from persistence_utils import atomic_write_json, atomic_write_yaml

            try:
                atomic_write_yaml(data_file, plugin._build_data_snapshot())
                atomic_write_json(casino_file, plugin._casino_data)
                transaction = plugin._begin_casino_transaction()
                self.assertIsNotNone(transaction)
                plugin.pet_data["G"]["u"]["coins"] = 0
                plugin.global_user_data["u"]["coins"] = 0
                plugin._casino_data["G"]["bankroll"] = 0
                plugin._mark_dirty()
                plugin._save_casino_data = lambda: False

                self.assertFalse(plugin._commit_casino_transaction(transaction))
                self.assertEqual(yaml.safe_load(data_file.read_text(encoding="utf-8"))["groups"]["G"]["u"]["coins"], 10)
                self.assertEqual(json.loads(casino_file.read_text(encoding="utf-8"))["G"]["bankroll"], 100)
                self.assertEqual(plugin.pet_data["G"]["u"]["coins"], 10)
                self.assertEqual(plugin.global_user_data["u"]["coins"], 10)
                self.assertEqual(plugin._casino_data["G"]["bankroll"], 100)
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_company_rollback_restores_committed_baseline_after_incremental_save(self):
        main = self.main_module
        plugin = self._harness()
        plugin.pet_data = {"G": {"u": {"coins": 10}}}
        plugin.global_user_data = {"u": {"coins": 10}}
        plugin.company_data = {"G": {"boss": {"boss_id": "boss", "members": ["boss"]}}}
        plugin._company_committed_snapshot = copy.deepcopy(plugin.company_data)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_file = root / "pet_data.yml"
            company_file = root / "company_data.json"
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            main.DATA_FILE, main.BACKUP_DIR = data_file, root / "backups"
            plugin.COMPANY_FILE = company_file
            main.BACKUP_DIR.mkdir()
            try:
                main.atomic_write_yaml(data_file, plugin._build_data_snapshot())
                main.atomic_write_json(company_file, plugin.company_data)
                transaction = plugin._begin_company_transaction()
                plugin.company_data["G"]["boss"]["members"].append("u")
                self.assertTrue(plugin._save_company_data())
                self.assertEqual(plugin._company_committed_snapshot["G"]["boss"]["members"], ["boss", "u"])

                self.assertFalse(plugin._finish_company_transaction(transaction, False, True))
                self.assertEqual(plugin.company_data, transaction["company_data"])
                self.assertEqual(plugin._company_committed_snapshot, transaction["company_committed_snapshot"])
                self.assertEqual(
                    json.loads(company_file.read_text(encoding="utf-8")),
                    transaction["company_payload"],
                )

                # A later save must use the old committed baseline rather than
                # resurrecting the company membership that was rolled back.
                self.assertTrue(plugin._save_company_data())
                self.assertEqual(
                    json.loads(company_file.read_text(encoding="utf-8")),
                    transaction["company_data"],
                )
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_quarantine_exception_fails_closed_without_backup_overwrite(self):
        main = self.main_module
        plugin = self._harness()
        plugin._load_status = {}
        plugin._normalize_global_user_storage = lambda: None

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_file = root / "pet_data.yml"
            backup_dir = root / "backups"
            backup_dir.mkdir()
            original = "groups: []\n"
            data_file.write_text(original, encoding="utf-8")
            main.atomic_write_yaml(
                backup_dir / "pet_data_old.yml",
                {"groups": {"G": {"u": {"coins": 7}}}, "global_users": {}},
            )
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            old_quarantine = main.quarantine_corrupt_file

            def raise_quarantine(path):
                raise RuntimeError("quarantine unavailable")

            main.DATA_FILE, main.BACKUP_DIR = data_file, backup_dir
            main.quarantine_corrupt_file = raise_quarantine
            try:
                plugin._load_data()
                self.assertTrue(plugin._data_load_failed)
                self.assertEqual(data_file.read_text(encoding="utf-8"), original)
                self.assertEqual(plugin.pet_data, {})
            finally:
                main.quarantine_corrupt_file = old_quarantine
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_replenish_failure_restores_casino_data_and_keeps_retry_window_open(self):
        plugin = self._harness()
        plugin.pet_data = {"G": {}}
        plugin._casino_data = {"bankroll_G": 0}
        plugin._casino_committed_snapshot = {"bankroll_G": 0}
        plugin._last_casino_replenish_time = 0

        class _CasinoManager:
            def __init__(self, data):
                self.data = data

            def get_house_bankroll(self, group_id):
                return self.data.get(f"bankroll_{group_id}", 0)

            def add_house_bankroll(self, group_id, amount):
                self.data[f"bankroll_{group_id}"] = self.get_house_bankroll(group_id) + amount

            def set_last_replenish_amount(self, group_id, amount):
                self.data[f"last_replenish_{group_id}"] = amount

        plugin.casino_manager = _CasinoManager(plugin._casino_data)
        plugin._save_casino_data = lambda: False
        self.assertFalse(plugin._replenish_casino_bankroll_if_zero())
        self.assertEqual(plugin._casino_data, {"bankroll_G": 0})
        self.assertEqual(plugin._last_casino_replenish_time, 0)
        self.assertTrue(plugin._dirty)

    def test_public_command_fails_closed_when_primary_data_is_unavailable(self):
        main = self.main_module
        plugin = self._harness()
        plugin._persistence_transaction_lock = asyncio.Lock()
        plugin._persistence_transaction_depth = 0
        plugin._data_load_failed = True

        async def scenario():
            event = _CommandEvent("u", "/开赌局 100", "G")
            results = [item async for item in plugin.underground_create(event)]
            return results

        results = asyncio.run(scenario())
        self.assertEqual(len(results), 1)
        self.assertIn("数据存储当前不可用", results[0])
        self.assertEqual(plugin.pet_data, {})

    def test_company_cleanup_compensation_failure_is_not_reported_as_restored(self):
        main = self.main_module
        plugin = self._harness()
        plugin._persistence_transaction_lock = asyncio.Lock()
        plugin._persistence_transaction_depth = 0
        plugin._pending_cleanups = {
            ("G", "admin"): {
                "token": "ABC123",
                "expires_at": time.monotonic() + 60,
                "removed": 1,
            }
        }
        plugin._is_admin = lambda user_id: user_id == "admin"
        plugin.pet_data = {"G": {"u": {"coins": 10}}}
        plugin.global_user_data = {"u": {"coins": 10}}
        plugin.company_data = {
            "G": {"boss": {"boss_id": "boss", "members": ["boss"], "name": "old"}}
        }
        plugin._company_committed_snapshot = copy.deepcopy(plugin.company_data)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            main.DATA_FILE, main.BACKUP_DIR = root / "pet_data.yml", root / "backups"
            plugin.COMPANY_FILE = root / "company_data.json"
            main.BACKUP_DIR.mkdir()
            main.atomic_write_yaml(main.DATA_FILE, plugin._build_data_snapshot())
            main.atomic_write_json(plugin.COMPANY_FILE, plugin.company_data)
            old_session_manager = main.session_lock_manager
            old_save_data = plugin._save_data
            save_calls = 0

            def save_data_with_failed_compensation():
                nonlocal save_calls
                save_calls += 1
                if save_calls == 2:
                    return False
                return old_save_data()

            main.session_lock_manager = _WaitableSessionLocks()
            plugin._save_data = save_data_with_failed_compensation
            plugin._save_company_data = lambda: False
            try:
                async def scenario():
                    event = _CommandEvent("admin", "/确认清理 ABC123", "G")
                    return [item async for item in plugin.confirm_cleanup(event)]

                results = asyncio.run(scenario())
                self.assertEqual(len(results), 1)
                self.assertIn("数据状态无法确认", results[0])
                self.assertNotIn("已恢复", results[0])
                self.assertTrue(plugin._data_load_failed)
                self.assertTrue(plugin._dirty)
                self.assertEqual(plugin.pet_data["G"]["u"]["coins"], 10)
                self.assertEqual(plugin.company_data["G"]["boss"]["name"], "old")
            finally:
                main.session_lock_manager = old_session_manager
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_underground_concurrent_failure_does_not_erase_other_success(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            plugin = self._production_harness(Path(root))
            plugin.pet_data = {
                "A": {"a": {"coins": 500}},
                "B": {"b": {"coins": 500}},
            }
            plugin.global_user_data = {"a": {"coins": 500}, "b": {"coins": 500}}
            plugin._casino_data = {
                "ug_A": [{"id": "ga", "creator": "x", "amount": 100, "participants": ["x"], "pool": 100, "status": "open"}],
                "ug_B": [{"id": "gb", "creator": "x", "amount": 100, "participants": ["x"], "pool": 100, "status": "open"}],
            }
            plugin._casino_committed_snapshot = copy.deepcopy(plugin._casino_data)
            main.atomic_write_yaml(main.DATA_FILE, plugin._build_data_snapshot())
            main.atomic_write_json(plugin._casino_file, plugin._casino_data)
            old_session_manager = main.session_lock_manager
            old_save_casino = plugin._save_casino_data
            save_calls = 0

            def fail_first_casino_save():
                nonlocal save_calls
                save_calls += 1
                if save_calls == 1:
                    return False
                return old_save_casino()

            main.session_lock_manager = _WaitableSessionLocks()
            plugin._save_casino_data = fail_first_casino_save
            try:
                async def scenario():
                    tasks = [
                        plugin.underground_join(_CommandEvent("a", "/参与赌局 ga", "A")),
                        plugin.underground_join(_CommandEvent("b", "/参与赌局 gb", "B")),
                    ]
                    return await asyncio.wait_for(asyncio.gather(*(self._collect(task) for task in tasks)), 2)

                results = asyncio.run(scenario())
                flat = [item for result in results for item in result]
                self.assertTrue(any("保存失败" in item for item in flat))
                self.assertTrue(any("已参与赌局 gb" in item for item in flat))
                self.assertEqual(plugin._casino_data["ug_A"][0]["participants"], ["x"])
                self.assertEqual(plugin._casino_data["ug_B"][0]["participants"], ["x", "b"])
                self.assertEqual(plugin.pet_data["A"]["a"]["coins"], 500)
                self.assertEqual(plugin.pet_data["B"]["b"]["coins"], 400)
            finally:
                main.session_lock_manager = old_session_manager
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_autosave_and_company_command_share_async_persistence_boundary(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            old_sleep = main.asyncio.sleep
            plugin = self._production_harness(root)
            plugin.pet_data = {"G": {}}
            plugin.global_user_data = {}
            plugin.company_data = {}
            plugin._company_committed_snapshot = {}
            main.atomic_write_yaml(main.DATA_FILE, plugin._build_data_snapshot())
            main.atomic_write_json(plugin.COMPANY_FILE, plugin.company_data)
            old_session_manager = main.session_lock_manager
            main.session_lock_manager = _WaitableSessionLocks()
            first_wake = asyncio.Event()
            stop_sleep = asyncio.Event()
            autosave_entered = asyncio.Event()
            release_autosave = asyncio.Event()
            first_sleep = True

            async def controlled_sleep(delay):
                nonlocal first_sleep
                if delay == 60:
                    if first_sleep:
                        first_sleep = False
                        await first_wake.wait()
                    else:
                        await stop_sleep.wait()
                    return
                await old_sleep(delay)

            async def blocked_save_data_async():
                autosave_entered.set()
                await release_autosave.wait()
                return True

            async def no_debt_processing():
                return None

            plugin._dirty = True
            plugin._dirty_version = 1
            plugin._process_debt_queue = no_debt_processing
            plugin._replenish_casino_bankroll_if_zero = lambda: None
            plugin._save_casino_data = lambda: True
            plugin._save_data_async = blocked_save_data_async
            main.asyncio.sleep = controlled_sleep
            autosave_task = None
            command_task = None
            try:
                async def scenario():
                    nonlocal autosave_task, command_task
                    autosave_task = asyncio.create_task(plugin._auto_save_loop())
                    try:
                        first_wake.set()
                        await asyncio.wait_for(autosave_entered.wait(), 1)
                        command_task = asyncio.create_task(
                            self._collect(
                                plugin.company_create(_CommandEvent("u", "/创建公司 Alpha", "G"))
                            )
                        )
                        await old_sleep(0)
                        self.assertFalse(command_task.done())
                        release_autosave.set()
                        return await asyncio.wait_for(command_task, 2)
                    finally:
                        stop_sleep.set()
                        release_autosave.set()
                        if command_task is not None and not command_task.done():
                            command_task.cancel()
                        if autosave_task is not None and not autosave_task.done():
                            autosave_task.cancel()
                        await asyncio.gather(
                            *(task for task in (command_task, autosave_task) if task is not None),
                            return_exceptions=True,
                        )

                results = asyncio.run(scenario())
                self.assertEqual(len(results), 1)
                self.assertIn("创建成功", results[0])
            finally:
                main.asyncio.sleep = old_sleep
                main.session_lock_manager = old_session_manager
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_guarded_command_releases_lock_while_consumer_is_paused(self):
        main = self.main_module
        plugin = self._harness()
        plugin._persistence_transaction_lock = asyncio.Lock()
        plugin._persistence_transaction_depth = 0
        first_item = asyncio.Event()
        allow_second = asyncio.Event()
        inner_closed = asyncio.Event()

        async def inner_command(_plugin, _event):
            try:
                yield "first"
                first_item.set()
                await allow_second.wait()
                yield "second"
            finally:
                inner_closed.set()

        guarded = main._state_guarded_command(inner_command)

        async def acquire_boundary():
            async with plugin._persistence_transaction_scope():
                return "boundary"

        async def scenario():
            generator = guarded(plugin, _CommandEvent("u", "/测试", "G"))
            self.assertEqual(await asyncio.wait_for(generator.__anext__(), 1), "first")
            self.assertEqual(await asyncio.wait_for(acquire_boundary(), 1), "boundary")

            allow_second.set()
            self.assertEqual(await asyncio.wait_for(generator.__anext__(), 1), "second")
            await generator.aclose()
            self.assertTrue(inner_closed.is_set())
            self.assertEqual(plugin._persistence_transaction_depth, 0)
            self.assertEqual(await asyncio.wait_for(acquire_boundary(), 1), "boundary")

        asyncio.run(scenario())

    def test_guarded_command_releases_lock_after_inner_exception(self):
        main = self.main_module
        plugin = self._harness()
        plugin._persistence_transaction_lock = asyncio.Lock()
        plugin._persistence_transaction_depth = 0
        inner_closed = asyncio.Event()

        async def failing_command(_plugin, _event):
            try:
                raise RuntimeError("inner failure")
                yield "unreachable"
            finally:
                inner_closed.set()

        guarded = main._state_guarded_command(failing_command)

        async def acquire_boundary():
            async with plugin._persistence_transaction_scope():
                return "boundary"

        async def scenario():
            generator = guarded(plugin, _CommandEvent("u", "/测试", "G"))
            with self.assertRaises(RuntimeError):
                await asyncio.wait_for(generator.__anext__(), 1)
            self.assertTrue(inner_closed.is_set())
            self.assertEqual(plugin._persistence_transaction_depth, 0)
            self.assertEqual(await asyncio.wait_for(acquire_boundary(), 1), "boundary")

        asyncio.run(scenario())

    def test_paused_production_command_does_not_block_autosave_or_terminate(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            old_session_manager = main.session_lock_manager
            old_sleep = main.asyncio.sleep
            plugin = self._production_harness(root)
            plugin.company_data = {}
            plugin._company_committed_snapshot = {}
            plugin._background_tasks = set()
            plugin._save_user_data = lambda *_args, **_kwargs: True
            plugin._save_data = lambda: True
            plugin._save_company_data = lambda: True
            plugin._save_casino_data = lambda: None
            plugin._save_world_news = lambda: None
            plugin.market_manager = SimpleNamespace(save_market=lambda: None)
            main.session_lock_manager = _WaitableSessionLocks()

            auto_cycle_done = asyncio.Event()
            stop_auto_save = asyncio.Event()
            first_sleep = True

            async def no_debt_processing():
                auto_cycle_done.set()

            async def controlled_sleep(delay):
                nonlocal first_sleep
                if delay == 60:
                    if first_sleep:
                        first_sleep = False
                        return
                    await stop_auto_save.wait()
                    return
                await old_sleep(delay)

            plugin._process_debt_queue = no_debt_processing
            plugin._replenish_casino_bankroll_if_zero = lambda: None
            main.asyncio.sleep = controlled_sleep

            async def scenario():
                first_command = plugin.company_create(
                    _CommandEvent("u1", "/创建公司 Alpha", "G")
                )
                first_result = await asyncio.wait_for(first_command.__anext__(), 1)
                self.assertIn("创建成功", first_result)

                # The consumer intentionally leaves the first generator open
                # at its result yield.  A second command must still run.
                second_result = await asyncio.wait_for(
                    self._collect(plugin.company_create(_CommandEvent("u2", "/创建公司 Beta", "G"))),
                    1,
                )
                self.assertEqual(len(second_result), 1)
                self.assertIn("创建成功", second_result[0])

                auto_task = asyncio.create_task(plugin._auto_save_loop())
                await asyncio.wait_for(auto_cycle_done.wait(), 1)
                stop_auto_save.set()
                auto_task.cancel()
                await asyncio.gather(auto_task, return_exceptions=True)

                await asyncio.wait_for(plugin.terminate(), 1)
                self.assertEqual(plugin._persistence_transaction_depth, 0)
                await first_command.aclose()

                async def acquire_boundary():
                    async with plugin._persistence_transaction_scope():
                        return "boundary"

                self.assertEqual(await asyncio.wait_for(acquire_boundary(), 1), "boundary")

            try:
                asyncio.run(scenario())
            finally:
                main.asyncio.sleep = old_sleep
                main.session_lock_manager = old_session_manager
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    async def _collect(self, async_generator):
        return [item async for item in async_generator]

    def test_async_and_sync_saves_cannot_leave_old_snapshot_on_disk(self):
        main = self.main_module

        async def scenario():
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
                main.DATA_FILE, main.BACKUP_DIR = root / "pet_data.yml", root / "backups"
                main.BACKUP_DIR.mkdir()
                plugin = self._harness()
                plugin.pet_data = {"G": {"u": {"value": 1}}}
                entered = threading.Event()
                release = threading.Event()
                original_write = main.atomic_write_yaml

                def blocked_write(path, data):
                    if data["groups"]["G"]["u"]["value"] == 1 and not entered.is_set():
                        entered.set()
                        release.wait(3)
                    return original_write(path, data)

                main.atomic_write_yaml = blocked_write
                try:
                    plugin._dirty = True
                    plugin._dirty_version = 1
                    async_save = asyncio.create_task(plugin._save_data_async())
                    self.assertTrue(await asyncio.to_thread(entered.wait, 3))

                    plugin.pet_data["G"]["u"]["value"] = 2
                    plugin._mark_dirty()
                    sync_save = asyncio.create_task(asyncio.to_thread(plugin._save_data))
                    await asyncio.sleep(0.05)
                    release.set()
                    self.assertTrue(await async_save)
                    self.assertTrue(await sync_save)
                    saved = yaml.safe_load(main.DATA_FILE.read_text(encoding="utf-8"))
                    self.assertEqual(saved["groups"]["G"]["u"]["value"], 2)
                    self.assertFalse(plugin._dirty)
                finally:
                    main.atomic_write_yaml = original_write
                    main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

        asyncio.run(scenario())

    def test_market_manager_copies_any_mapping_config(self):
        with tempfile.TemporaryDirectory() as td:
            manager = self.main_module.MarketManager(Path(td) / "market.json", UserDict({"market_relist_hours": 3}))
            self.assertIs(type(manager.config), dict)
            self.assertEqual(manager.config["market_relist_hours"], 3)

    def test_png_cleanup_uses_exact_owner_format_and_total_cap(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            owned = [main._generated_png_path(root, "kline") for _ in range(4)]
            for path in owned:
                path.write_bytes(b"x")
                old = time.time() - 1000
                os.utime(path, (old, old))
            # A same-prefix but non-plugin filename must not be removed.
            foreign = root / "kline_foreign_123.png"
            foreign.write_bytes(b"x")

            removed = main._reap_generated_pngs(
                root,
                "kline",
                current_path=owned[-1],
                ttl_seconds=1,
                keep_count=2,
                grace_seconds=0,
            )

            self.assertEqual(removed, 2)
            self.assertTrue(foreign.exists())
            self.assertTrue(owned[-1].exists())
            self.assertEqual(
                len(list(root.glob(f"{main.PNG_OWNER_PREFIX}_kline_*.png"))),
                2,
            )

    def test_market_cycle_keeps_network_broadcast_outside_persistence_lock(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            plugin = self._market_cycle_harness(root)
            plugin.pet_data = {
                "1": {"u1": {"holdings": {}, "net_worth_snapshot": {"time": int(time.time())}}},
                "2": {"u2": {"holdings": {}, "net_worth_snapshot": {"time": int(time.time())}}},
            }
            entered = asyncio.Event()
            release = asyncio.Event()
            calls = []

            class _Api:
                async def call_action(self, action, **kwargs):
                    calls.append((action, kwargs))
                    if kwargs.get("group_id") == 1:
                        entered.set()
                        await release.wait()

            plugin.context = SimpleNamespace(bots=[SimpleNamespace(api=_Api())])

            def trigger_news():
                plugin._world_news = {
                    "active_id": "n1",
                    "message": "news",
                    "until_ts": int(time.time()) + 3600,
                    "effects": {},
                }
                return plugin._world_news

            plugin._check_and_trigger_world_news = trigger_news

            async def scenario():
                broadcasts = await plugin._run_market_update_cycle()
                self.assertEqual(len(broadcasts), 2)
                delivery = asyncio.create_task(plugin._broadcast_market_events(broadcasts))
                await asyncio.wait_for(entered.wait(), 1)
                async with plugin._persistence_transaction_scope():
                    pass
                release.set()
                await asyncio.wait_for(delivery, 1)

            try:
                asyncio.run(scenario())
                self.assertEqual([item[1]["group_id"] for item in calls], [1, 2])
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_market_cycle_rolls_back_each_store_failure_without_broadcast(self):
        main = self.main_module
        for failure in ("market", "world_news", "yaml"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
                plugin = self._market_cycle_harness(root)
                baseline_market = copy.deepcopy(plugin.market_manager.market_data)
                baseline_news = copy.deepcopy(plugin._world_news)
                baseline_yaml = yaml.safe_load(main.DATA_FILE.read_text(encoding="utf-8"))
                plugin._pending_notifications = {"u": ["old"]}
                baseline_pending = copy.deepcopy(plugin._pending_notifications)
                if failure == "market":
                    plugin.market_manager.fail_save = True
                elif failure == "world_news":
                    plugin._save_world_news = lambda: False
                else:
                    plugin._save_data = lambda: False
                try:
                    result = asyncio.run(plugin._run_market_update_cycle())
                    self.assertEqual(result, ())
                    self.assertEqual(plugin.market_manager.market_data, baseline_market)
                    self.assertEqual(plugin._world_news, baseline_news)
                    self.assertEqual(plugin._pending_notifications, baseline_pending)
                    self.assertEqual(
                        json.loads(plugin.market_manager.data_file.read_text(encoding="utf-8")),
                        baseline_market,
                    )
                    self.assertEqual(
                        json.loads(plugin.WORLD_NEWS_FILE.read_text(encoding="utf-8")),
                        baseline_news,
                    )
                    self.assertEqual(
                        yaml.safe_load(main.DATA_FILE.read_text(encoding="utf-8")),
                        baseline_yaml,
                    )
                finally:
                    main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_one_group_broadcast_failure_does_not_rollback_or_stop_other_groups(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            plugin = self._market_cycle_harness(root)
            plugin.pet_data = {
                "1": {"u1": {"holdings": {}, "net_worth_snapshot": {"time": int(time.time())}}},
                "2": {"u2": {"holdings": {}, "net_worth_snapshot": {"time": int(time.time())}}},
            }
            plugin._check_and_trigger_world_news = lambda: plugin._world_news.update(
                {"active_id": "n1", "message": "news", "until_ts": int(time.time()) + 3600, "effects": {}}
            ) or plugin._world_news
            calls = []

            class _Api:
                async def call_action(self, action, **kwargs):
                    calls.append(kwargs["group_id"])
                    if kwargs["group_id"] == 1:
                        raise RuntimeError("group unavailable")

            plugin.context = SimpleNamespace(bots=[SimpleNamespace(api=_Api())])
            try:
                async def scenario():
                    broadcasts = await plugin._run_market_update_cycle()
                    await plugin._broadcast_market_events(broadcasts)

                asyncio.run(scenario())
                self.assertEqual(calls, [1, 2])
                self.assertEqual(plugin.market_manager.market_data["instruments"]["X"]["current_price"], 12)
                self.assertFalse(plugin._data_load_failed)
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_market_cycle_compensation_failure_enters_fail_closed_state(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            plugin = self._market_cycle_harness(root)
            plugin.market_manager.fail_save = True
            plugin._restore_transaction_file = lambda *_args, **_kwargs: False
            try:
                self.assertEqual(asyncio.run(plugin._run_market_update_cycle()), ())
                self.assertTrue(plugin._data_load_failed)
                self.assertTrue(plugin._dirty)
            finally:
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_market_cycle_and_autosave_serialize_and_keep_latest_generation(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            old_sleep = main.asyncio.sleep
            plugin = self._market_cycle_harness(root)
            plugin.pet_data = {"G": {"u": {"holdings": {}, "net_worth_snapshot": {"time": int(time.time())}}}}
            plugin._dirty = True
            plugin._dirty_version = 1
            autosave_entered = asyncio.Event()
            release_autosave = asyncio.Event()
            stop_autosave = asyncio.Event()
            first_sleep = True

            async def controlled_sleep(delay):
                nonlocal first_sleep
                if delay == 60:
                    if first_sleep:
                        first_sleep = False
                        return
                    await stop_autosave.wait()
                    return
                await old_sleep(delay)

            async def blocked_save_data_async():
                autosave_entered.set()
                await release_autosave.wait()
                return True

            async def no_debt_processing():
                return None

            plugin._process_debt_queue = no_debt_processing
            plugin._replenish_casino_bankroll_if_zero = lambda: None
            plugin._save_casino_data = lambda: True
            plugin._save_data_async = blocked_save_data_async

            def update_with_generation():
                plugin.market_manager.market_data["instruments"]["X"]["current_price"] = 12
                plugin.market_manager.market_data["last_update"] = 1
                plugin._mark_dirty()
                return True

            plugin.market_manager.update_market = update_with_generation
            main.asyncio.sleep = controlled_sleep
            try:
                async def scenario():
                    autosave_task = asyncio.create_task(plugin._auto_save_loop())
                    try:
                        await asyncio.wait_for(autosave_entered.wait(), 1)
                        market_task = asyncio.create_task(plugin._run_market_update_cycle())
                        await old_sleep(0)
                        self.assertFalse(market_task.done())
                        release_autosave.set()
                        self.assertEqual(await asyncio.wait_for(market_task, 1), ())
                        self.assertFalse(plugin._dirty)
                        self.assertEqual(plugin._dirty_version, 2)
                    finally:
                        release_autosave.set()
                        stop_autosave.set()
                        if not autosave_task.done():
                            autosave_task.cancel()
                        await asyncio.gather(autosave_task, return_exceptions=True)

                asyncio.run(scenario())
            finally:
                main.asyncio.sleep = old_sleep
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_cleanup_removes_only_target_group_global_company_mapping(self):
        main = self.main_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
            old_session_manager = main.session_lock_manager
            plugin = self._production_harness(root)
            main.session_lock_manager = _WaitableSessionLocks()
            plugin._pending_cleanups = {
                ("G", "admin"): {
                    "token": "ABC123",
                    "expires_at": time.monotonic() + 60,
                    "removed": 1,
                }
            }
            plugin._is_admin = lambda user_id: user_id == "admin"
            plugin.pet_data = {"G": {"u": {"coins": 1}}, "H": {"v": {"coins": 2}}}
            plugin.global_user_data = {
                "u": {
                    "coins": 99,
                    "company_boss_by_group": {"G": "boss", "H": "other"},
                    "company_boss_id": "legacy",
                    "untouched": "yes",
                },
                "v": {"coins": 50},
            }
            plugin.group_profile_overrides = {}
            plugin.company_data = {
                "G": {"boss": {"boss_id": "boss", "members": ["boss"]}},
                "H": {"other": {"boss_id": "other", "members": ["other"]}},
            }
            plugin._company_committed_snapshot = copy.deepcopy(plugin.company_data)
            main.atomic_write_yaml(main.DATA_FILE, plugin._build_data_snapshot())
            main.atomic_write_json(plugin.COMPANY_FILE, plugin.company_data)
            try:
                async def scenario():
                    event = _CommandEvent("admin", "/确认清理 ABC123", "G")
                    return [item async for item in plugin.confirm_cleanup(event)]

                result = asyncio.run(scenario())
                self.assertIn("已清空本群", result[0])
                self.assertNotIn("G", plugin.global_user_data["u"]["company_boss_by_group"])
                self.assertEqual(plugin.global_user_data["u"]["company_boss_by_group"]["H"], "other")
                self.assertEqual(plugin.global_user_data["u"]["company_boss_id"], "legacy")
                self.assertEqual(plugin.global_user_data["u"]["untouched"], "yes")
                self.assertNotIn("company_boss_by_group", plugin.global_user_data["v"])
                persisted = yaml.safe_load(main.DATA_FILE.read_text(encoding="utf-8"))
                self.assertNotIn("G", persisted["global_users"]["u"]["company_boss_by_group"])
                self.assertEqual(persisted["global_users"]["u"]["company_boss_by_group"]["H"], "other")
            finally:
                main.session_lock_manager = old_session_manager
                main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir

    def test_cleanup_yaml_and_company_failures_restore_mapping_and_confirmation(self):
        main = self.main_module
        for failure in ("yaml", "company"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                old_data_file, old_backup_dir = main.DATA_FILE, main.BACKUP_DIR
                old_session_manager = main.session_lock_manager
                plugin = self._production_harness(root)
                main.session_lock_manager = _WaitableSessionLocks()
                plugin._pending_cleanups = {
                    ("G", "admin"): {
                        "token": "ABC123",
                        "expires_at": time.monotonic() + 60,
                        "removed": 1,
                    }
                }
                plugin._is_admin = lambda user_id: user_id == "admin"
                plugin.pet_data = {"G": {"u": {"coins": 1}}}
                plugin.global_user_data = {"u": {"company_boss_by_group": {"G": "boss", "H": "other"}}}
                plugin.group_profile_overrides = {}
                plugin.company_data = {"G": {"boss": {"boss_id": "boss", "members": ["boss"]}}}
                plugin._company_committed_snapshot = copy.deepcopy(plugin.company_data)
                main.atomic_write_yaml(main.DATA_FILE, plugin._build_data_snapshot())
                main.atomic_write_json(plugin.COMPANY_FILE, plugin.company_data)
                baseline_yaml = yaml.safe_load(main.DATA_FILE.read_text(encoding="utf-8"))
                baseline_company = plugin.COMPANY_FILE.read_text(encoding="utf-8")
                if failure == "yaml":
                    plugin._save_data = lambda: False
                else:
                    plugin._save_company_data = lambda: False
                try:
                    async def scenario():
                        event = _CommandEvent("admin", "/确认清理 ABC123", "G")
                        return [item async for item in plugin.confirm_cleanup(event)]

                    result = asyncio.run(scenario())
                    self.assertIn("保存失败", result[0])
                    self.assertEqual(plugin.global_user_data["u"]["company_boss_by_group"], {"G": "boss", "H": "other"})
                    self.assertIn(("G", "admin"), plugin._pending_cleanups)
                    restored_yaml = yaml.safe_load(main.DATA_FILE.read_text(encoding="utf-8"))
                    self.assertEqual(restored_yaml["groups"], baseline_yaml["groups"])
                    self.assertEqual(restored_yaml["global_users"], baseline_yaml["global_users"])
                    self.assertEqual(restored_yaml["group_profile_overrides"], baseline_yaml["group_profile_overrides"])
                    self.assertEqual(plugin.COMPANY_FILE.read_text(encoding="utf-8"), baseline_company)
                finally:
                    main.session_lock_manager = old_session_manager
                    main.DATA_FILE, main.BACKUP_DIR = old_data_file, old_backup_dir


if __name__ == "__main__":
    unittest.main()
