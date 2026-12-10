"""重构契约与端到端冒烟回归测试（覆盖 173 条命令注册、缓存一致性、克隆隔离、统一单模式闭环与十大领域真实调用）。"""

import asyncio
from contextlib import asynccontextmanager
import importlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest

from test_group_profile_tombstone import _load_main_module

ROOT = Path(__file__).resolve().parent.parent


class _DummyLockManager:
    @asynccontextmanager
    async def acquire_lock(self, _key):
        yield


class _FakeAt:
    def __init__(self, qq: str):
        self.qq = str(qq)


def _make_at(at_cls, qq: str):
    obj = at_cls()
    obj.qq = str(qq)
    return obj


class _FakeEvent:
    def __init__(self, group_id: str, sender_id: str, text: str, *, ats=(), nickname: str = "测试玩家", at_cls=_FakeAt):
        self.message_str = text
        self._sender_id = str(sender_id)
        self.message_obj = types.SimpleNamespace(
            group_id=str(group_id),
            message=[_make_at(at_cls, q) for q in ats],
            sender=types.SimpleNamespace(card="", nickname=nickname),
        )
        self.sent = []

    def get_sender_id(self):
        return self._sender_id

    def get_platform_name(self):
        return "test"

    def plain_result(self, text: str):
        return str(text)

    async def send(self, msg):
        self.sent.append(msg)


async def _collect_outputs(gen):
    out = []
    async for item in gen:
        out.append(str(item))
    return "\n".join(out)


class TestRefactorContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main_mod = _load_main_module()

    def _make_plugin(self, tmp: Path):
        m = self.main_mod
        self._saved_attrs = (m.DATA_DIR, m.DATA_FILE, m.BACKUP_DIR, m.session_lock_manager)
        m.DATA_DIR = tmp
        m.DATA_FILE = tmp / "pet_data.yml"
        m.BACKUP_DIR = tmp / "backups"
        m.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        m.session_lock_manager = _DummyLockManager()

        cp_spec = importlib.util.spec_from_file_location("casino_prison", str(ROOT / "casino_prison.py"))
        cp_mod = importlib.util.module_from_spec(cp_spec)
        cp_spec.loader.exec_module(cp_mod)

        plugin = m.Main.__new__(m.Main)
        plugin.context = object()
        plugin._plugin_config = {"backup_keep_count": 5, "admin_ids": ["999999"]}
        plugin._config_fallback = {}
        plugin.pet_data = {}
        plugin.global_user_data = {}
        plugin.group_profile_overrides = {}
        plugin._data_load_failed = False
        plugin._file_load_failed = {}
        plugin._load_status = {}
        plugin._company_migration_ambiguities = []
        plugin.copywriting = {"success": ["打工顺利完成！"], "failure": ["打工小插曲..."]}
        plugin.train_copywriting = {"success": ["{name} 训练成功 +{increase} -> {value}"], "failure": ["{name} 训练失手 -{decrease} -> {value}"]}
        plugin._dirty = False
        plugin._dirty_version = 0
        plugin._save_task = plugin._market_task = None
        plugin._background_tasks = set()
        plugin._data_write_lock = threading.RLock()
        plugin._persistence_transaction_lock = asyncio.Lock()
        plugin._persistence_transaction_depth = 0
        plugin._user_fast_cache = {}
        plugin._user_cache_by_uid = {}
        plugin.COMPANY_FILE = tmp / "company_data.json"
        plugin.WORLD_NEWS_FILE = tmp / "world_news.json"
        plugin._casino_file = tmp / "casino_data.json"
        plugin.admins = {"999999"}
        plugin.debt_queue = []
        plugin._pending_cleanups = {}
        plugin._pending_notifications = {}
        plugin._last_arrest_by_officer = {}
        plugin.market_manager = m.MarketManager(tmp / "market_data.json", config=plugin._plugin_config, config_provider=lambda: plugin.config)
        plugin._casino_data = {}
        plugin._casino_committed_snapshot = {}
        plugin._world_news = {}
        plugin._last_casino_replenish_time = 0
        plugin._casino_prison = cp_mod
        plugin.casino_manager = cp_mod.CasinoManager(plugin._casino_data, plugin.config)
        plugin.prison_manager = cp_mod.PrisonManager(plugin.config)
        plugin.company_data = {}
        plugin._company_committed_snapshot = {}
        return plugin

    def _restore_main_attrs(self):
        m = self.main_mod
        m.DATA_DIR, m.DATA_FILE, m.BACKUP_DIR, m.session_lock_manager = self._saved_attrs

    def test_all_173_commands_registered_and_bound_to_main_module(self):
        routes = self.main_mod.COMMAND_ROUTES
        self.assertEqual(len(routes), 173)
        seen_methods = set()
        seen_cmds = set()
        for method_name, cmd, aliases in routes:
            self.assertNotIn(method_name, seen_methods, f"Duplicate route method: {method_name}")
            seen_methods.add(method_name)
            self.assertNotIn(cmd, seen_cmds, f"Duplicate primary command: {cmd}")
            seen_cmds.add(cmd)
            fn = getattr(self.main_mod.Main, method_name, None)
            self.assertIsNotNone(fn, f"Missing method on Main: {method_name}")
            self.assertTrue(callable(fn))
            self.assertEqual(
                getattr(fn, "__module__", None),
                self.main_mod.__name__,
                f"AstrBot handler registration requires __module__ == main.__name__ for {method_name}",
            )
        self.assertIn("assassinate", seen_methods)
        self.assertIn("暗杀", seen_cmds)
        for retired in ("pet_interact", "guide_specialty", "reshape_trait", "evolution_routes", "evolution_debug", "repair_pet_evolution", "evolve_pet", "pet_collection"):
            self.assertNotIn(retired, seen_methods)

    def test_dual_stack_package_import_compatibility(self):
        """Simulate AstrBot loading main.py inside a nested plugin package namespace."""
        pkg_name = "_astrbot_pkg_sim_pet_market"
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(ROOT)]
        pkg.__package__ = pkg_name
        sys.modules[pkg_name] = pkg
        saved_mod_name = None
        try:
            from pet_market import runtime_bridge as rb_top
            saved_mod_name = rb_top._MAIN_MODULE_NAME
            spec = importlib.util.spec_from_file_location(f"{pkg_name}.main", str(ROOT / "main.py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            self.assertEqual(len(mod.COMMAND_ROUTES), 173)
            self.assertEqual(mod.Main.pet_menu.__module__, spec.name)
            self.assertEqual(mod.Main.prison_labor.__module__, spec.name)
        finally:
            for k in [k for k in list(sys.modules) if k == pkg_name or k.startswith(f"{pkg_name}.")]:
                sys.modules.pop(k, None)
            if saved_mod_name is not None:
                from pet_market import runtime_bridge as rb_top
                rb_top.bind_main_module(saved_mod_name)

    def test_fast_clone_and_tree_isolation_and_types(self):
        from pet_market.runtime_bridge import fast_clone, fast_clone_tree

        sample = {
            "flag_true": True,
            "flag_false": False,
            "num": 1,
            "zero": 0,
            "flt": 3.14,
            "none": None,
            "empty_d": {},
            "empty_l": [],
            "nested": {"a": [1, {"k": "v"}], "b": {"c": 2}},
        }
        c1 = fast_clone(sample)
        c2 = fast_clone_tree(sample)
        self.assertEqual(c1, sample)
        self.assertEqual(c2, sample)
        self.assertIs(type(c1["flag_true"]), bool)
        self.assertIs(type(c2["flag_true"]), bool)
        self.assertIs(type(c1["num"]), int)
        self.assertIs(type(c2["num"]), int)

        c1["nested"]["a"][1]["k"] = "mut1"
        c2["nested"]["b"]["c"] = 999
        self.assertEqual(sample["nested"]["a"][1]["k"], "v")
        self.assertEqual(sample["nested"]["b"]["c"], 2)

        # Fallback path for non-marshalable objects
        class _Custom:
            def __init__(self, v):
                self.v = v

        custom_obj = {"x": _Custom(42)}
        cloned_custom = fast_clone_tree(custom_obj)
        self.assertIsNot(cloned_custom["x"], custom_obj["x"])
        self.assertEqual(cloned_custom["x"].v, 42)

    def test_user_cache_consistency_across_groups_and_mutations(self):
        with tempfile.TemporaryDirectory() as td:
            plugin = self._make_plugin(Path(td))
            try:
                u1 = plugin._get_user_data("g1", "u1")
                u1["coins"] = 12345
                plugin._save_user_data("g1", "u1", u1)

                # Same user read in g2 syncs canonical data; subsequent read hits O(1) cache
                u2 = plugin._get_user_data("g2", "u1")
                self.assertEqual(u2["coins"], 12345)
                self.assertIs(plugin._get_user_data("g2", "u1"), u2)
                u2["coins"] = 54321
                plugin._save_user_data("g2", "u1", u2)
                self.assertEqual(plugin._get_user_data("g2", "u1")["coins"], 54321)

                # External dict save clones and isolates caller dict
                ext = dict(u1, coins=77777, pets=["p9"])
                plugin._save_user_data("g1", "u1", ext)
                ext["coins"] = -1
                ext["pets"].append("bad")
                reloaded = plugin._get_user_data("g2", "u1")
                self.assertEqual(reloaded["coins"], 77777)
                self.assertEqual(reloaded["pets"], ["p9"])

                # Removal clears cache cleanly
                plugin._remove_user_data("g1", "u1")
                plugin._remove_user_data("g2", "u1")
                fresh = plugin._get_user_data("g1", "u1")
                self.assertEqual(fresh["coins"], self.main_mod.INITIAL_COINS)
            finally:
                self._restore_main_attrs()

    def test_end_to_end_smoke_across_all_10_domains(self):
        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u1, u2 = "10001", "20001", "20002"
                    ev = lambda uid, txt, ats=(): _FakeEvent(gid, uid, txt, ats=ats, at_cls=at_cls)

                    # Seed balances for rich E2E flow
                    d1 = plugin._get_user_data(gid, u1)
                    d1["coins"] = 500000
                    plugin._save_user_data(gid, u1, d1)
                    d2 = plugin._get_user_data(gid, u2)
                    d2["coins"] = 10000
                    d2["value"] = 200
                    plugin._save_user_data(gid, u2, d2)

                    # 1. Menus
                    out = await _collect_outputs(plugin.pet_menu(ev(u1, "/宠物菜单")))
                    self.assertIn("宠物", out)

                    # 2. Life & Assets: checkin, house, mansion buy/mortgage/redeem, shop/buy/inventory
                    out = await _collect_outputs(plugin.daily_checkin(ev(u1, "/每日签到")))
                    self.assertIn("签到成功", out)
                    out = await _collect_outputs(plugin.buy_house(ev(u1, "/购买公寓")))
                    self.assertIn("购房成功", out)
                    out = await _collect_outputs(plugin.buy_mansion(ev(u1, "/购买豪宅 1")))
                    self.assertIn("成功购入", out)
                    out = await _collect_outputs(plugin.mortgage_mansion(ev(u1, "/抵押豪宅 1")))
                    self.assertIn("已抵押", out)
                    out = await _collect_outputs(plugin.redeem_mansion(ev(u1, "/赎回豪宅 1")))
                    self.assertIn("已赎回", out)
                    out = await _collect_outputs(plugin.buy_item(ev(u1, "/购买道具 101 *2")))
                    self.assertIn("购买成功", out)
                    out = await _collect_outputs(plugin.my_inventory(ev(u1, "/我的背包")))
                    self.assertIn("101", out)

                    # 3. Banking: deposit, withdraw, loan, repay, bank_info
                    out = await _collect_outputs(plugin.deposit(ev(u1, "/存款 500")))
                    self.assertIn("存入", out)
                    out = await _collect_outputs(plugin.withdraw(ev(u1, "/取款 200")))
                    self.assertIn("取出", out)
                    out = await _collect_outputs(plugin.take_loan(ev(u1, "/贷款 500")))
                    self.assertIn("贷款", out)
                    out = await _collect_outputs(plugin.repay_loan(ev(u1, "/还款 500")))
                    self.assertIn("还款", out)
                    out = await _collect_outputs(plugin.bank_info(ev(u1, "/银行信息")))
                    self.assertIn("银行", out)

                    # 4. Work & Career & Company
                    out = await _collect_outputs(plugin.choose_career(ev(u1, "/选择职业 商人")))
                    self.assertIn("商人", out)
                    out = await _collect_outputs(plugin.career_profile(ev(u1, "/职业")))
                    self.assertIn("商人", out)
                    out = await _collect_outputs(plugin.work(ev(u1, "/打工")))
                    self.assertTrue(len(out) > 5)
                    out = await _collect_outputs(plugin.company_create(ev(u1, "/ 创建公司 银河宠业")))
                    self.assertIn("银河宠业", out)
                    out = await _collect_outputs(plugin.company_info(ev(u1, "/我的公司")))
                    self.assertIn("银河宠业", out)

                    # 5. Pets: seller lists pet -> buyer purchases listed pet -> my_pets -> release
                    u3 = "20003"
                    d3 = plugin._get_user_data(gid, u3)
                    d3["pets"] = [u2]
                    plugin._save_user_data(gid, u3, d3)
                    d2_live = plugin._get_user_data(gid, u2)
                    d2_live["master"] = u3
                    plugin._save_user_data(gid, u2, d2_live)
                    out = await _collect_outputs(plugin.list_pet_for_sale(ev(u3, "/挂牌 200", ats=(u2,))))
                    self.assertIn("挂牌", out)
                    out = await _collect_outputs(plugin.purchase_pet(ev(u1, "/购买宠物", ats=(u2,))))
                    self.assertIn("购买", out)
                    out = await _collect_outputs(plugin.my_pets(ev(u1, "/我的宠物")))
                    self.assertIn("宠物", out)
                    out = await _collect_outputs(plugin.release_pet(ev(u1, "/放生宠物", ats=(u2,))))
                    self.assertIn("放生", out)

                    # 6. Finance: market_view, buy_instrument, my_portfolio, sell_instrument
                    out = await _collect_outputs(plugin.market_view(ev(u1, "/金融市场")))
                    self.assertTrue(len(out) > 10)
                    first_code = next(iter(plugin.market_manager.market_data["instruments"]))
                    out = await _collect_outputs(plugin.buy_instrument(ev(u1, f"/买入 {first_code} 500")))
                    self.assertIn(first_code, out)
                    out = await _collect_outputs(plugin.my_portfolio(ev(u1, "/我的持仓")))
                    self.assertIn(first_code, out)
                    u1_live = plugin._get_user_data(gid, u1)
                    u1_live["cooldowns"] = {}
                    plugin._save_user_data(gid, u1, u1_live)
                    out = await _collect_outputs(plugin.sell_instrument(ev(u1, f"/卖出 {first_code} 全部")))
                    self.assertIn("卖出成功", out)

                    # 7. Casino & Lottery
                    out = await _collect_outputs(plugin.casino_hall(ev(u1, "/赌场")))
                    self.assertIn("赌场", out)
                    out = await _collect_outputs(plugin.casino_blackjack(ev(u1, "/21点 100")))
                    self.assertTrue(len(out) > 5)
                    out = await _collect_outputs(plugin.welfare_lottery(ev(u1, "/福利彩票 1 2 3 4 5 6 7")))
                    self.assertTrue(len(out) > 5)

                    # 8. Crime & Police
                    out = await _collect_outputs(plugin.criminal_record(ev(u1, "/犯罪记录")))
                    self.assertTrue(len(out) > 3)
                    out = await _collect_outputs(plugin.wanted_list(ev(u1, "/通缉名单")))
                    self.assertTrue(len(out) > 3)

                    # 9. Prison (jailed path)
                    d2 = plugin._get_user_data(gid, u2)
                    d2["jailed_until"] = int(time.time()) + 3600
                    plugin._save_user_data(gid, u2, d2)
                    out = await _collect_outputs(plugin.prison_status(ev(u2, "/监狱状态")))
                    self.assertTrue(len(out) > 5)
                    out = await _collect_outputs(plugin.prison_list(ev(u2, "/监狱名单")))
                    self.assertIn("监狱名单", out)
                    out = await _collect_outputs(plugin.prison_labor(ev(u2, "/监狱劳动")))
                    self.assertTrue(len(out) > 5)

                    # 10. Admin confirmation gate
                    out = await _collect_outputs(plugin.manual_cleanup(ev("999999", "/手动清理")))
                    self.assertIn("确认清理", out)
                    import re
                    m = re.search(r"/取消清理\s+(\S+)", out)
                    self.assertIsNotNone(m, f"Expected cancel token in: {out}")
                    out = await _collect_outputs(plugin.cancel_cleanup(ev("999999", f"/取消清理 {m.group(1)}")))
                    self.assertIn("取消", out)
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_unified_assassination_bounty_amulet_and_prison_bridge(self):
        from unittest.mock import patch
        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, killer, victim = "10001", "30001", "30002"
                    ev = lambda uid, txt, ats=(): _FakeEvent(gid, uid, txt, ats=ats, at_cls=at_cls)

                    # 1. Amulet 102 blocks free assassination and gets consumed
                    dk = plugin._get_user_data(gid, killer)
                    dk["coins"] = 50000
                    plugin._save_user_data(gid, killer, dk)
                    dv = plugin._get_user_data(gid, victim)
                    dv["coins"] = 20000
                    dv["loan_amount"] = 3000
                    dv["loan_principal"] = 3000
                    dv["inventory"] = {"102": 1}
                    plugin._save_user_data(gid, victim, dv)

                    out = await _collect_outputs(plugin.assassinate(ev(killer, "/暗杀", ats=(victim,))))
                    self.assertIn("护身符", out)
                    self.assertEqual(plugin._get_user_data(gid, victim).get("inventory", {}).get("102", 0), 0)
                    self.assertEqual(plugin._get_user_data(gid, victim)["coins"], 20000)

                    # 2. Successful free assassination claims wanted bounty and preserves victim debt
                    dk = plugin._get_user_data(gid, killer)
                    dk["cooldowns"] = {}
                    plugin._save_user_data(gid, killer, dk)
                    g, w = plugin._wanted_state(gid)
                    w[victim] = {"bounty": 8000, "set_by": "999", "until": int(time.time()) + 3600}
                    g["_wanted_bounty_pool"] = 8000
                    with patch("pet_market.domains.crime_police.random.random", return_value=0.0):
                        out = await _collect_outputs(plugin.assassinate(ev(killer, "/暗杀", ats=(victim,))))
                    self.assertIn("暗杀得手", out)
                    self.assertIn("8000", out)
                    self.assertNotIn(victim, plugin.pet_data[gid]["_wanted"])
                    self.assertEqual(plugin._get_user_data(gid, killer)["coins"], 50000 - 5000 - 5000 + 8000)
                    v_after = plugin._get_user_data(gid, victim)
                    self.assertEqual(v_after["coins"], self.main_mod.INITIAL_COINS)
                    self.assertEqual(v_after["loan_amount"], 3000)

                    # 3. Jailed attacker delegates to prison_assassinate when target is also jailed
                    now = int(time.time())
                    dk = plugin._get_user_data(gid, killer)
                    dk["jailed_until"] = now + 7200
                    dk["prison_class"] = "light"
                    plugin._save_user_data(gid, killer, dk)
                    dv = plugin._get_user_data(gid, victim)
                    dv["jailed_until"] = now + 7200
                    plugin._save_user_data(gid, victim, dv)
                    out = await _collect_outputs(plugin.assassinate(ev(killer, "/暗杀", ats=(victim,))))
                    self.assertIn("轻刑犯", out)
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_club_bonuses_parser_fixes_and_authentic_single_mode(self):
        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u1, u2 = "10002", "40001", "40002"
                    ev = lambda uid, txt, ats=(): _FakeEvent(gid, uid, txt, ats=ats, at_cls=at_cls)

                    # 1. Company parser handles both "/创建公司 名称" and "/加入公司 名称"
                    out = await _collect_outputs(plugin.company_create(ev(u1, "/创建公司 星河宠业")))
                    self.assertIn("星河宠业", out)
                    out = await _collect_outputs(plugin.company_join(ev(u2, "/加入公司 星河宠业")))
                    self.assertIn("星河宠业", out)

                    # 2. Club level + role bonuses + weekly Top-3 dividend payout
                    out = await _collect_outputs(plugin.pet_club(ev(u1, "/社团 创建 星河社")))
                    self.assertIn("星河社", out)
                    out = await _collect_outputs(plugin.pet_club(ev(u2, "/社团 加入 星河社")))
                    self.assertIn("星河社", out)
                    out = await _collect_outputs(plugin.pet_club_manage(ev(u1, "/社团管理 任命 打手", ats=(u2,))))
                    self.assertIn("打手", out)
                    plugin._update_club_contrib(gid, u1, 60)
                    plugin._update_club_contrib(gid, u2, 20)
                    b2 = plugin._get_club_bonuses(gid, plugin._get_user_data(gid, u2))
                    self.assertGreater(b2["work_mult"], 0.0)
                    self.assertGreater(b2["crime_bonus"], 0.0)
                    out = await _collect_outputs(plugin.pet_club(ev(u1, "/社团")))
                    self.assertIn("Lv.", out)
                    self.assertIn("生效加成", out)

                    # Trigger week rollover -> Top-3 dividend (+1500) + pending notification
                    before_u1 = plugin._get_user_data(gid, u1)["coins"]
                    plugin.pet_data[gid]["_club_weekly_state"]["week"] = "2000-W01"
                    plugin._refresh_club_weekly_state(gid)
                    self.assertEqual(plugin._get_user_data(gid, u1)["coins"], before_u1 + 1500)
                    notifs = await _collect_outputs(plugin.my_notifications(ev(u1, "/我的通知")))
                    self.assertIn("分红到账 +1500", notifs)

                    # 3. Authentic single mode: no silent 6h jail cap or 1.25x debt clamp, death row active, idle works
                    now = int(time.time())
                    d2 = plugin._get_user_data(gid, u2)
                    d2["jailed_until"] = now + 80 * 3600
                    d2["prison_class"] = "death"
                    d2["loan_amount"] = 5000
                    d2["loan_principal"] = 1000
                    plugin._save_user_data(gid, u2, d2)
                    reloaded = plugin._get_user_data(gid, u2)
                    self.assertGreater(reloaded["jailed_until"], now + 70 * 3600)
                    self.assertEqual(reloaded["loan_amount"], 5000)
                    self.assertTrue(plugin._maybe_start_death_row(gid, u2, reloaded))
                    self.assertGreater(reloaded["death_countdown_until"], now)

                    out = await _collect_outputs(plugin.idle_settlement(ev(u1, "/挂机结算")))
                    self.assertIn("挂机结算完成", out)
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_plus_plugin_metadata_and_legacy_data_migration(self):
        import yaml
        from pet_market.storage import _migrate_legacy_data_dir_if_needed

        self.assertEqual(self.main_mod.PLUGIN_NAME, "astrbot_plugin_pet_market_plus")
        meta = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], "astrbot_plugin_pet_market_plus")
        self.assertEqual(meta["display_name"], "🐾 宠物市场改")
        self.assertEqual(meta["category"], "entertainment")
        self.assertIn("astrbot_plugin_pet_market_plus", meta["repo"])

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            legacy = base / "astrbot_plugin_pet_market"
            new_dir = base / "astrbot_plugin_pet_market_plus"
            (legacy / "backups").mkdir(parents=True)
            (legacy / "pet_data.yml").write_text("schema_version: 3\ngroups: {}\n", encoding="utf-8")
            (legacy / "company_data.json").write_text("{}", encoding="utf-8")
            (legacy / "backups" / "pet_data_old.yml").write_text("backup", encoding="utf-8")

            self.assertTrue(_migrate_legacy_data_dir_if_needed(new_dir))
            self.assertTrue((new_dir / "pet_data.yml").exists())
            self.assertTrue((new_dir / "company_data.json").exists())
            self.assertTrue((new_dir / "backups" / "pet_data_old.yml").exists())
            # Legacy files are preserved untouched and second call is a no-op
            self.assertTrue((legacy / "pet_data.yml").exists())
            (new_dir / "pet_data.yml").write_text("updated", encoding="utf-8")
            self.assertFalse(_migrate_legacy_data_dir_if_needed(new_dir))
            self.assertEqual((new_dir / "pet_data.yml").read_text(encoding="utf-8"), "updated")

    def test_malformed_group_metadata_and_clubs_list_never_crash_commands(self):
        from unittest.mock import patch
        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u1, u2 = "10099", "50001", "50002"
                    ev = lambda uid, txt, ats=(): _FakeEvent(gid, uid, txt, ats=ats, at_cls=at_cls)
                    d1 = plugin._get_user_data(gid, u1); d1["coins"] = 50000; plugin._save_user_data(gid, u1, d1)
                    d2 = plugin._get_user_data(gid, u2); d2["coins"] = 10000; plugin._save_user_data(gid, u2, d2)

                    # Inject dirty/legacy group containers: list entry inside _clubs, list-style members,
                    # non-dict entries in _wanted / _pet_contest, and _crime_log / _wanted_bounty_pool in group root.
                    g = plugin.pet_data[gid]
                    g["_clubs"] = {
                        "legacy_history": ["not_a_club_dict"],
                        "club_1": {"name": "旧社团", "leader_id": u1, "weekly_contrib": 10, "members": [u1, u2]},
                    }
                    g["_club_weekly_state"] = {"week": "2000-W01", "last_rank": ["bad_entry"]}
                    g["_wanted"] = {"bad": ["not_a_dict"]}
                    g["_wanted_bounty_pool"] = 0
                    g["_crime_log"] = [{"user_id": u1, "time": "2026-01-01", "reason": "test"}, "bad_log"]
                    g["_pet_contest"] = {"date": "2000-01-01", "type": "选美", "entries": {"bad": ["x"]}, "votes": {}}

                    # 1. Assassination succeeds across week rollover without 'list' object has no attribute 'get'
                    with patch("pet_market.domains.crime_police.random.random", return_value=0.0):
                        out = await _collect_outputs(plugin.assassinate(ev(u1, "/暗杀", ats=(u2,))))
                    self.assertIn("暗杀得手", out)
                    self.assertNotIn("legacy_history", g["_clubs"])
                    self.assertIsInstance(g["_clubs"]["club_1"]["members"], dict)

                    # 2. _get_pets_in_group excludes all _-prefixed metadata keys; /宠物市场 & /赛马 work cleanly
                    pets_map = plugin._get_pets_in_group(gid)
                    self.assertTrue(all(not k.startswith("_") for k in pets_map))
                    out = await _collect_outputs(plugin.pet_list(ev(u1, "/宠物市场")))
                    self.assertNotIn("_clubs", out)
                    out = await _collect_outputs(plugin.casino_pet_race(ev(u1, "/赛马 100")))
                    self.assertTrue(len(out) > 5)

                    # 3. /社团 & /宠物比赛 handle sanitized legacy metadata cleanly
                    out = await _collect_outputs(plugin.pet_club(ev(u1, "/社团")))
                    self.assertIn("旧社团", out)
                    out = await _collect_outputs(plugin.pet_contest(ev(u1, "/宠物比赛")))
                    self.assertIn("宠物比赛", out)
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_menu_instant_text_no_tx_lock_and_p0_p1_balance_guards(self):
        from unittest.mock import patch
        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u1 = "10088", "60001"
                    ev = lambda txt, ats=(): _FakeEvent(gid, u1, txt, ats=ats, at_cls=at_cls)

                    # 1. Menu returns instant text without acquiring _persistence_transaction_lock
                    async with plugin._persistence_transaction_lock:
                        out = await asyncio.wait_for(_collect_outputs(plugin.crime_menu(ev("/黑市菜单"))), timeout=1.0)
                    self.assertIn("/暗杀", out)

                    # 2. Amulet 102 holding cap (max 3) & Energy Potion 101 daily limit (max 2) & preserves assassinate cd
                    d1 = plugin._get_user_data(gid, u1)
                    d1["coins"] = 100000
                    plugin._save_user_data(gid, u1, d1)
                    out = await _collect_outputs(plugin.buy_item(ev("/购买道具 102 *4")))
                    self.assertIn("最多持有 3", out)
                    out = await _collect_outputs(plugin.buy_item(ev("/购买道具 102 *3")))
                    self.assertIn("购买成功", out)

                    await _collect_outputs(plugin.buy_item(ev("/购买道具 101 *3")))
                    d1 = plugin._get_user_data(gid, u1)
                    now = int(time.time())
                    d1["cooldowns"] = {"work": now, "assassinate": now}
                    plugin._save_user_data(gid, u1, d1)
                    out1 = await _collect_outputs(plugin.use_item(ev("/使用道具 101")))
                    self.assertIn("1/2", out1)
                    cds = plugin._get_user_data(gid, u1)["cooldowns"]
                    self.assertNotIn("work", cds)
                    self.assertIn("assassinate", cds)
                    await _collect_outputs(plugin.use_item(ev("/使用道具 101")))
                    out3 = await _collect_outputs(plugin.use_item(ev("/使用道具 101")))
                    self.assertIn("使用上限", out3)

                    # 3. PPO insurance waives accidental injury bill & discounts hospital treatment more than HMO
                    d1 = plugin._get_user_data(gid, u1)
                    d1["active_insurance"], d1["insurance_expiry"] = "ppo", now + 86400
                    with patch("pet_market.helpers.random.random", return_value=0.0):
                        inj = plugin._try_injury_event(gid, u1, d1, 1.0)
                    self.assertIsNotNone(inj)
                    self.assertEqual(inj[1], 0)
                    self.assertEqual(inj[2], 0)
                    self.assertIn("PPO", inj[0])

                    # 4. Daily checkin safe drop pool never contains illegal contraband
                    for iid in self.main_mod.CHECKIN_SAFE_DROP_ITEM_IDS:
                        self.assertFalse(plugin._is_illegal_item(iid))
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_career_aligned_shift_plan_a(self):
        from unittest.mock import patch

        m = self.main_mod
        expected_16 = {
            "merchant", "tamer", "broker", "collector", "unemployed",
            "gambler", "worker", "outlaw", "police", "smuggler",
            "doctor", "insurance_agent", "wall_street_wolf",
            "phoenix", "beggar_king", "medical_bankrupt",
        }
        all_16 = set(m.CAREER_DEFINITIONS) | set(m.HIDDEN_CAREERS)
        self.assertEqual(all_16, expected_16)
        self.assertEqual(len(all_16), 16)
        self.assertEqual(len(m.CAREER_DEFINITIONS), 13)
        for cid in all_16:
            self.assertIn(cid, m.CAREER_SHIFT_CONFIG)
            cfg = m.CAREER_SHIFT_CONFIG[cid]
            self.assertTrue(str(cfg.get("name", "")).strip())
            self.assertTrue(str(cfg.get("name_end", "")).strip())

        with tempfile.TemporaryDirectory() as td:
            plugin = self._make_plugin(Path(td))
            try:
                gid = "20001"
                default_cases = {
                    "police": "police_patrol",
                    "doctor": "doctor_clinic",
                    "worker": "white_collar",
                    "outlaw": "protection_fee",
                    "smuggler": "smuggler_run",
                    "merchant": "merchant_stall",
                    "wall_street_wolf": "wolf_roadshow",
                    "unemployed": "default",
                }
                for cid, expected_wt in default_cases.items():
                    wt_id, wt_cfg = plugin._resolve_work_type("", {"career": {"id": cid}})
                    self.assertEqual(wt_id, expected_wt)
                    self.assertEqual(wt_cfg, m.WORK_TYPES[expected_wt])

                now = int(time.time())
                # Permission matrix on shift
                for cid, allowed, forbidden in (
                    ("gambler", ("casino",), ("rob", "smuggle", "assassinate", "crime")),
                    ("smuggler", ("smuggle",), ("casino", "rob", "assassinate", "crime")),
                    ("outlaw", ("rob", "assassinate", "crime"), ("casino", "smuggle")),
                    ("wall_street_wolf", ("finance",), ("casino", "rob", "smuggle", "assassinate", "crime")),
                    ("worker", (), ("casino", "rob", "smuggle", "assassinate", "crime")),
                    ("police", (), ("casino", "rob", "smuggle", "assassinate", "crime")),
                    ("doctor", (), ("casino", "rob", "smuggle", "assassinate", "crime")),
                ):
                    uid = f"u_{cid}"
                    ud = plugin._get_user_data(gid, uid)
                    ud["career"] = {"id": cid}
                    ud["shift_start"] = now - 60
                    ud["shift_career"] = cid
                    ud["shift_work_count"] = 0
                    plugin._save_user_data(gid, uid, ud)

                    for act in allowed:
                        blocked, msg = plugin._check_shift_block_illegal(gid, uid, act)
                        self.assertFalse(blocked, f"{cid} should allow {act} on shift")
                        self.assertEqual(msg, "")
                        self.assertTrue(plugin._record_shift_career_action(ud, act))

                    for act in forbidden:
                        blocked, msg = plugin._check_shift_block_illegal(gid, uid, act)
                        self.assertTrue(blocked, f"{cid} should block {act} on shift")
                        self.assertEqual(msg, m.SHIFT_BLOCK_MSG)
                        self.assertFalse(plugin._record_shift_career_action(ud, act))

                    if allowed:
                        self.assertEqual(ud["shift_work_count"], len(allowed))
                    else:
                        self.assertEqual(ud["shift_work_count"], 0)

                # _record_shift_career_action returns False when not on shift
                off_ud = {"career": {"id": "gambler"}, "shift_start": 0, "shift_work_count": 2}
                self.assertFalse(plugin._record_shift_career_action(off_ud, "casino"))
                self.assertEqual(off_ud["shift_work_count"], 2)

                # Workplace accident pool isolation for outlaw / smuggler / gambler / police
                forbidden_phrases = ("电脑蓝屏", "办公室空调", "被领导抓包摸鱼")
                for cid in ("outlaw", "smuggler", "gambler", "police"):
                    ud = {"career": {"id": cid}, "shift_start": now - 120, "shift_career": cid, "coins": 500, "fatigue": 0}
                    with patch("pet_market.helpers.random.random", return_value=0.0):
                        accident_msg = plugin._try_workplace_accident(gid, f"acc_{cid}", ud)
                    self.assertIsNotNone(accident_msg)
                    for phrase in forbidden_phrases:
                        self.assertNotIn(phrase, accident_msg)
            finally:
                self._restore_main_attrs()

    def test_gameplay_audit_p0_p1_p2_fixes(self):
        from unittest.mock import patch

        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u1, u2, u3 = "30001", "999999", "31002", "31003"
                    plugin.admin_uins = [u1]
                    plugin.config["admin_uins"] = [u1]
                    ev = lambda uid, txt, ats=(): _FakeEvent(gid, uid, txt, ats=ats, at_cls=at_cls)
                    now = int(time.time())

                    # 1. /释放监狱 clears all jail/prison/death fields
                    d2 = plugin._get_user_data(gid, u2)
                    d2.update(
                        coins=100000,
                        jailed_until=now + 3600,
                        jailed_reason="测试入狱",
                        prison_class="death",
                        death_countdown_until=now + 600,
                        death_accept=True,
                        prison_confinement_until=now + 300,
                        prison_rest_until=now + 300,
                        prison_wound_level=2,
                    )
                    plugin._save_user_data(gid, u2, d2)
                    out = await _collect_outputs(plugin.release_jail(ev(u1, "/释放监狱", ats=(u2,))))
                    self.assertIn("释放", out)
                    d2_after = plugin._get_user_data(gid, u2)
                    self.assertEqual(d2_after.get("jailed_until", 0), 0)
                    self.assertEqual(d2_after.get("jailed_reason", ""), "")
                    self.assertEqual(d2_after.get("prison_class", ""), "")
                    self.assertEqual(d2_after.get("death_countdown_until", 0), 0)
                    self.assertFalse(d2_after.get("death_accept", False))
                    self.assertEqual(d2_after.get("prison_confinement_until", 0), 0)
                    self.assertEqual(d2_after.get("prison_wound_level", 0), 0)

                    # 2. Pet contest duplicate enrollment blocked
                    d1 = plugin._get_user_data(gid, u1)
                    d1["pets"] = [u2]
                    plugin._save_user_data(gid, u1, d1)
                    c_out1 = await _collect_outputs(plugin.pet_contest(ev(u1, "/宠物比赛 报名", ats=(u2,))))
                    self.assertIn("报名成功", c_out1)
                    c_out2 = await _collect_outputs(plugin.pet_contest(ev(u1, "/宠物比赛 报名", ats=(u2,))))
                    self.assertIn("已经报名", c_out2)

                    # 3. 115 Moonlit Scroll check before 7 days preserves hold start; 117 Ghost System throttled per day
                    d1_art = plugin._get_user_data(gid, u1)
                    d1_art["inventory"] = {"115": 1}
                    d1_art["illegal_art_hold_start"] = now - 3 * 86400
                    plugin._save_user_data(gid, u1, d1_art)
                    art_out = await _collect_outputs(plugin.use_illegal_item_cmd(ev(u1, "/使用违禁品 115")))
                    self.assertIn("还需", art_out)
                    self.assertEqual(plugin._get_user_data(gid, u1).get("illegal_art_hold_start"), now - 3 * 86400)
                    self.assertEqual(plugin._get_user_data(gid, u1).get("inventory", {}).get("115"), 1)

                    d1_sw = plugin._get_user_data(gid, u1)
                    d1_sw.update(
                        illegal_software_active=True,
                        illegal_software_days_left=5,
                        illegal_software_daily_income=300,
                        illegal_software_crash_rate=0.0,
                        illegal_software_last_date="",
                    )
                    first_sw = plugin._settle_illegal_software(gid, u1, d1_sw)
                    second_sw = plugin._settle_illegal_software(gid, u1, d1_sw)
                    self.assertIsNotNone(first_sw)
                    self.assertIsNone(second_sw)
                    self.assertEqual(d1_sw["illegal_software_days_left"], 4)

                    # 4. Morphine (306) genuinely lowers fatigue & disease severity
                    d1_m = plugin._get_user_data(gid, u1)
                    d1_m["fatigue"] = 60
                    d1_m["inventory"] = {"306": 1}
                    d1_m["diseases"] = {"fever": {"severity": 3, "since_ts": now - 100}}
                    plugin._save_user_data(gid, u1, d1_m)
                    with patch("pet_market.domains.life_assets.random.random", return_value=0.99):
                        out_m = await _collect_outputs(plugin.use_item(ev(u1, "/使用道具 306")))
                    self.assertIn("吗啡", out_m)
                    d1_m_after = plugin._get_user_data(gid, u1)
                    self.assertLess(d1_m_after.get("fatigue", 60), 60)
                    self.assertEqual(d1_m_after["diseases"]["fever"]["severity"], 2)

                    # 5. Underground settle rejects non-participant stranger
                    d1_ug = plugin._get_user_data(gid, u1)
                    d1_ug["coins"] = 10000
                    plugin._save_user_data(gid, u1, d1_ug)
                    await _collect_outputs(plugin.underground_create(ev(u1, "/开赌局 500")))
                    open_games = plugin._casino_data.get(f"ug_{gid}", [])
                    self.assertTrue(open_games)
                    game_id = open_games[-1]["id"]
                    await _collect_outputs(plugin.underground_join(ev(u2, f"/参与赌局 {game_id}")))
                    stranger_out = await _collect_outputs(plugin.underground_settle(ev(u3, f"/开奖赌局 {game_id}")))
                    self.assertIn("庄家", stranger_out)

                    # 6. Medical bankrupt unlock via hospital debt + dark pet purification via /治疗宠物
                    d1_mb = plugin._get_user_data(gid, u1)
                    d1_mb["coins"] = 100
                    d1_mb["medical_debt"] = 9900
                    d1_mb["diseases"] = {"fever": {"severity": 2, "since_ts": now - 100}}
                    d1_mb["hidden_careers_unlocked"] = []
                    plugin._save_user_data(gid, u1, d1_mb)
                    await _collect_outputs(plugin.hospital(ev(u1, "/医院 治疗 发烧")))
                    d1_mb_after = plugin._get_user_data(gid, u1)
                    self.assertIn("medical_bankrupt", d1_mb_after.get("hidden_careers_unlocked", []))

                    d1_p = plugin._get_user_data(gid, u1)
                    d1_p["coins"] = 20000
                    d1_p["pets"] = [u2]
                    plugin._save_user_data(gid, u1, d1_p)
                    pet_dark = plugin._get_user_data(gid, u2)
                    pet_dark.update(value=1200, evolution_stage="稀有", evolution_form="dark_pup", evolution_corruption=4, diseases={})
                    plugin._save_user_data(gid, u2, pet_dark)
                    purify_out = await _collect_outputs(plugin.treat_pet(ev(u1, "/治疗宠物", ats=(u2,))))
                    self.assertIn("净化", purify_out)
                    pet_clean = plugin._get_user_data(gid, u2)
                    self.assertEqual(pet_clean.get("evolution_corruption", 0), 0)
                    self.assertGreaterEqual(pet_clean.get("purify_count", 0), 1)
                    self.assertNotIn(pet_clean.get("evolution_form"), self.main_mod.PET_DARK_FORM_IDS)

                    # 7. Dead skills wired: Lv.10 retroactive promotion bonus + analyst/insider real market bias
                    d3 = plugin._get_user_data(gid, u3)
                    d3["career"] = {"id": "worker", "level": 10, "exp": 0, "skills": {}, "skill_points": 5, "skill_points_spent": 0}
                    d3["career_task_progress"] = {"work_count": 14}
                    plugin._inc_career_task_progress(d3, "work_count", 1)
                    self.assertTrue(d3["career"].get("promotion_bonus_claimed"))
                    self.assertEqual(d3["career"]["skill_points"], 6)

                    first_code = next(iter(plugin.market_manager.market_data["instruments"]))
                    d1_f = plugin._get_user_data(gid, u1)
                    d1_f["coins"] = 50000
                    d1_f["career"] = {"id": "wall_street_wolf", "level": 5, "exp": 0, "skills": {"insider_hunter": 2}, "skill_points": 0, "skill_points_spent": 2}
                    plugin._save_user_data(gid, u1, d1_f)
                    with patch("pet_market.domains.finance.random.random", return_value=0.1):
                        out_ar = await _collect_outputs(plugin.analyst_report(ev(u1, f"/分析师报告 {first_code}")))
                    self.assertIn("分析师报告", out_ar)
                    self.assertEqual(plugin._get_user_data(gid, u1)["coins"], 50000 - 420)
                    self.assertIn(first_code, getattr(plugin.market_manager, "_signal_biases", {}))

                    # 8. Ghost prompt strings removed from menus & domain guides
                    menu_texts = "\n".join(
                        item["cmd"] for sec in plugin._build_menu_sections() for item in sec.get("items", [])
                    )
                    for expected in ("/加技能点 [序号]", "/参与赌局 [局号]", "/开奖赌局 [局号]", "/走私 [低级|中级|高级]", "/维持线人 @线人", "/贿赂线人 @线人", "/交滞纳金 [金额]"):
                        self.assertIn(expected, menu_texts)
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_wall_street_wolf_regular_career(self):
        from unittest.mock import patch

        at_cls = sys.modules["astrbot.api.message_components"].At

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u_wolf, u_pol = "40001", "41001", "41002"
                    ev = lambda uid, txt, ats=(): _FakeEvent(gid, uid, txt, ats=ats, at_cls=at_cls)
                    now = int(time.time())

                    # 1. Switch to regular career 华尔街之狼 and check default work type wolf_roadshow
                    uw = plugin._get_user_data(gid, u_wolf)
                    uw["coins"] = 100000
                    plugin._save_user_data(gid, u_wolf, uw)
                    out = await _collect_outputs(plugin.choose_career(ev(u_wolf, "/选择职业 华尔街之狼")))
                    self.assertIn("华尔街之狼", out)
                    uw = plugin._get_user_data(gid, u_wolf)
                    self.assertEqual(uw["career"]["id"], "wall_street_wolf")
                    wt_id, _ = plugin._resolve_work_type("", uw)
                    self.assertEqual(wt_id, "wolf_roadshow")

                    # 2. Clock in on shift, allow finance action, increment shift_work_count & wolf_capital_ops
                    out_in = await _collect_outputs(plugin.shift_clock_in(ev(u_wolf, "/上班")))
                    self.assertIn("敲钟操盘", out_in)
                    first_code = next(iter(plugin.market_manager.market_data["instruments"]))
                    out_buy = await _collect_outputs(plugin.buy_instrument(ev(u_wolf, f"/买入 {first_code} 2000")))
                    self.assertIn("买入成功", out_buy)
                    uw_after_buy = plugin._get_user_data(gid, u_wolf)
                    self.assertEqual(uw_after_buy.get("shift_work_count"), 1)
                    self.assertEqual(uw_after_buy.get("career_task_progress", {}).get("wolf_capital_ops"), 1)
                    self.assertGreater(uw_after_buy.get("career", {}).get("resources", {}).get("capital_heat", 0), 0)

                    # 3. Skills: insider_hunter discount + intel_profit_bonus on sell, offshore_books vs police_anti_corruption
                    uw_sk = plugin._get_user_data(gid, u_wolf)
                    uw_sk["career"]["skills"] = {"quant_harvest": 2, "insider_hunter": 2, "offshore_books": 2}
                    uw_sk["insider_tip"] = {"code": first_code, "direction": "up", "accurate": True, "until": now + 3600}
                    uw_sk["cooldowns"] = {}
                    inst = plugin.market_manager.market_data["instruments"][first_code]
                    cur_p = float(inst["current_price"])
                    uw_sk["holdings"] = {first_code: {"shares": 10.0, "total_cost": cur_p * 5.0, "avg_price": cur_p * 0.5}}
                    plugin._save_user_data(gid, u_wolf, uw_sk)
                    out_sell = await _collect_outputs(plugin.sell_instrument(ev(u_wolf, f"/卖出 {first_code} 全部")))
                    self.assertIn("卖出成功", out_sell)
                    self.assertIn("择时盈利加成", out_sell)

                    # Set up officer and wolf target for anti-corruption counterplay
                    up = plugin._get_user_data(gid, u_pol)
                    up["career"] = {"id": "police", "level": 5, "exp": 0, "skills": {}, "skill_points": 0, "skill_points_spent": 0}
                    plugin._save_user_data(gid, u_pol, up)
                    uw_ac = plugin._get_user_data(gid, u_wolf)
                    uw_ac["net_worth_snapshot"] = {"value": 10000, "time": now - 7200}
                    uw_ac["coins"] = 16000
                    uw_ac["holdings"] = {}
                    plugin._save_user_data(gid, u_wolf, uw_ac)
                    with patch.object(plugin, "_get_net_worth", return_value=16000):
                        out_ac = await _collect_outputs(plugin.police_anti_corruption(ev(u_pol, "/反贪调查", ats=(u_wolf,))))
                    self.assertIn("反贪调查", out_ac)
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())

    def test_nickname_auto_refresh_sender_ttl_and_group_sync(self):
        from unittest.mock import AsyncMock

        async def _run():
            with tempfile.TemporaryDirectory() as td:
                plugin = self._make_plugin(Path(td))
                try:
                    gid, u1, u2, ghost_u = "50001", "51001", "51002", "51099"
                    d1 = plugin._get_user_data(gid, u1)
                    d1["nickname"] = "旧名片一号"
                    d1["nickname_updated_at"] = int(time.time())
                    plugin._save_user_data(gid, u1, d1)

                    # 1. Sender changes group card -> protected command syncs sender nickname automatically
                    ev_sender = _FakeEvent(gid, u1, "/银行信息", nickname="备用昵称")
                    ev_sender.message_obj.sender = types.SimpleNamespace(card="新名片一号", nickname="备用昵称")
                    await _collect_outputs(plugin.bank_info(ev_sender))
                    self.assertEqual(plugin._get_user_data(gid, u1).get("nickname"), "新名片一号")

                    # 2. _fetch_nickname after TTL expiry (including nickname_updated_at=0) refreshes via get_group_member_info
                    d2 = plugin._get_user_data(gid, u2)
                    d2["nickname"] = "旧名片二号"
                    d2["nickname_updated_at"] = 0
                    plugin._save_user_data(gid, u2, d2)

                    api = types.SimpleNamespace(
                        call_action=AsyncMock(return_value={"card": "新名片二号", "nickname": "群昵称二号"})
                    )
                    ev_cq = _FakeEvent(gid, u1, "/查询")
                    ev_cq.get_platform_name = lambda: "aiocqhttp"
                    ev_cq.bot = types.SimpleNamespace(api=api)

                    refreshed_u2 = await plugin._fetch_nickname(ev_cq, u2)
                    self.assertEqual(refreshed_u2, "新名片二号")
                    self.assertEqual(plugin._get_user_data(gid, u2).get("nickname"), "新名片二号")
                    api.call_action.assert_awaited_once_with(
                        "get_group_member_info", group_id=int(gid), user_id=int(u2), no_cache=True
                    )

                    # When API fails/times out, preserve old cached nickname instead of falling back to 用户xxxx
                    d2_fail = plugin._get_user_data(gid, u2)
                    d2_fail["nickname"] = "保留旧名片"
                    d2_fail["nickname_updated_at"] = 0
                    plugin._save_user_data(gid, u2, d2_fail)
                    api.call_action.reset_mock()
                    api.call_action.side_effect = TimeoutError("timeout")
                    fallback_u2 = await plugin._fetch_nickname(ev_cq, u2)
                    self.assertEqual(fallback_u2, "保留旧名片")

                    # 3. _sync_group_nicknames batch updates existing group users only, skips non-existent users, and throttles within TTL
                    api.call_action.reset_mock()
                    api.call_action.side_effect = None
                    api.call_action.return_value = [
                        {"user_id": int(u1), "card": "批量新名片一", "nickname": "n1"},
                        {"user_id": int(u2), "card": "批量新名片二", "nickname": "n2"},
                        {"user_id": int(ghost_u), "card": "路人甲", "nickname": "stranger"},
                    ]
                    updated_cnt = await plugin._sync_group_nicknames(ev_cq, gid)
                    self.assertEqual(updated_cnt, 2)
                    self.assertEqual(plugin._get_user_data(gid, u1).get("nickname"), "批量新名片一")
                    self.assertEqual(plugin._get_user_data(gid, u2).get("nickname"), "批量新名片二")
                    self.assertNotIn(ghost_u, plugin.pet_data.get(gid, {}))
                    api.call_action.assert_awaited_once_with(
                        "get_group_member_list", group_id=int(gid), no_cache=True
                    )

                    # Second call within TTL is throttled and does not call API again
                    api.call_action.reset_mock()
                    throttled_cnt = await plugin._sync_group_nicknames(ev_cq, gid)
                    self.assertEqual(throttled_cnt, 0)
                    api.call_action.assert_not_called()
                finally:
                    self._restore_main_attrs()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
