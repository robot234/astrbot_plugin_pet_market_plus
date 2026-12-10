"""Lifecycle, high-speed persistence, locking, transaction rollback, and user/group state storage."""
import asyncio
from collections.abc import Mapping
from contextlib import asynccontextmanager
import copy
from datetime import datetime
import importlib.util
import inspect
import json
import os
from pathlib import Path
import random
import shutil
import threading
import time
from typing import Awaitable, Dict, List, Optional, Tuple

from astrbot.api import logger
from astrbot.api.star import Context, StarTools
from astrbot.core.utils.astrbot_path import get_astrbot_data_path
import yaml

from .constants import (
    COMPANY_BANKRUPTCY_DAYS, COMPANY_DAILY_TAX_BASE, COMPANY_DATA_SCHEMA_VERSION,
    COMPANY_INCOME_PER_EMPLOYEE_PER_LEVEL, COMPANY_MAX_LEVEL, COMPANY_SALARY_PER_EMPLOYEE,
    COPYWRITING_FILE, CRYPTO_NAME_POOL, INITIAL_COINS, LEGACY_PLUGIN_NAME,
    PET_DATA_SCHEMA_VERSION, PET_MOOD_IDS, PET_SPECIALTY_IDS, PET_TRAIT_IDS, PLUGIN_DIR,
    PLUGIN_NAME, PNG_GRACE_SECONDS, STOCK_NAME_POOL, TRAIN_COPYWRITING_FILE, WORLD_NEWS, _executor,
)
from .market_manager import MarketManager
from .runtime_bridge import (
    BACKUP_DIR, DATA_DIR, DATA_FILE, LOAD_MISSING, LOAD_RECOVERED, LOAD_UNRECOVERABLE,
    LOAD_VALID, USER_SCHEMA_VERSION, PersistenceUnavailableError, _pu, atomic_write_json,
    atomic_write_yaml, bridge_sleep, copy_to_unique_backup,
    fast_clone, fast_clone_tree, load_state_with_backups, load_yaml_or_default,
    migrate_user_data_schema, normalize_user_containers,
    quarantine_corrupt_file, rotate_backups, session_lock_manager, set_main_attr,
)

_YAML_LOADER = _pu._YAML_LOADER
_MERGE_LIST_KEYS = ("pets", "criminal_records", "transfer_history", "personal_loans", "personal_loans_out", "hidden_careers_unlocked")


def _safe_int(value, default: int = 0) -> int:
    if type(value) is int: return value
    try: return int(value or 0)
    except (TypeError, ValueError, OverflowError): return default


def _next_mansion_expiry(user: Dict) -> int:
    mansions = user.get("mansions")
    if type(mansions) is not dict or not mansions: return 0
    earliest = 0
    for st in mansions.values():
        if type(st) is dict and st.get("mortgaged"):
            u = _safe_int(st.get("mortgage_until", 0))
            if u > 0 and (earliest == 0 or u < earliest): earliest = u
    return earliest


def _resolve_plugin_data_dir(plugin_name: str) -> Path:
    getter = getattr(StarTools, "get_data_dir", None)
    if callable(getter):
        return Path(getter(plugin_name))
    return Path(get_astrbot_data_path()) / "plugin_data" / plugin_name


def _migrate_legacy_data_dir_if_needed(data_dir: Path, legacy_name: str = LEGACY_PLUGIN_NAME) -> bool:
    if not legacy_name or data_dir.name == legacy_name or (data_dir / "pet_data.yml").exists():
        return False
    legacy_dir = data_dir.parent / legacy_name
    if not (legacy_dir / "pet_data.yml").exists():
        return False
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        copied = []
        for fname in ("pet_data.yml", "company_data.json", "casino_data.json", "market_data.json", "world_news.json"):
            src, dst = legacy_dir / fname, data_dir / fname
            if src.is_file() and not dst.exists():
                shutil.copy2(src, dst)
                copied.append(fname)
        src_bak, dst_bak = legacy_dir / "backups", data_dir / "backups"
        if src_bak.is_dir() and not dst_bak.exists():
            shutil.copytree(src_bak, dst_bak)
            copied.append("backups/")
        if copied:
            logger.info(f"[宠物市场] 已从旧版目录 {legacy_name} 自动复制迁移存档至 {data_dir.name}（原目录保留）：{', '.join(copied)}")
            return True
    except Exception as exc:
        logger.warning(f"[宠物市场] 从旧版目录 {legacy_name} 自动迁移存档失败: {exc}")
    return False


class StorageMixin:
    def __init__(self, context: Context, config=None, **kwargs):
        super().__init__(context, config=config)
        self._plugin_config, self._config_fallback, self.context = config, getattr(context, "_config", {}) or {}, context
        self.pet_data: Dict = {}
        self.global_user_data: Dict = {}
        self.group_profile_overrides: Dict[str, Dict] = {}
        self._data_load_failed, self._file_load_failed, self._load_status = False, {}, {}
        self._company_migration_ambiguities: List[Dict] = []
        self.copywriting, self.train_copywriting = {}, {}
        self._dirty, self._dirty_version = False, 0
        self._save_task = self._market_task = None
        self._background_tasks: set[asyncio.Task] = set()
        self._data_write_lock = threading.RLock()
        self._persistence_transaction_lock = asyncio.Lock()
        self._persistence_transaction_depth = 0
        self._user_fast_cache: Dict[Tuple[str, str], Tuple] = {}
        self._user_cache_by_uid: Dict[str, set] = {}

        data_dir = _resolve_plugin_data_dir(PLUGIN_NAME)
        _migrate_legacy_data_dir_if_needed(data_dir)
        set_main_attr("DATA_DIR", data_dir)
        set_main_attr("DATA_FILE", data_dir / "pet_data.yml")
        set_main_attr("BACKUP_DIR", data_dir / "backups")
        self.COMPANY_FILE, self.WORLD_NEWS_FILE, self._casino_file = data_dir / "company_data.json", data_dir / "world_news.json", data_dir / "casino_data.json"

        self.admins = self._init_admins()
        self.debt_queue, self._pending_cleanups, self._pending_notifications, self._last_arrest_by_officer = [], {}, {}, {}
        self.market_manager = MarketManager(data_dir / "market_data.json", config=self.config, config_provider=lambda: self.config)
        self._casino_data = self._load_casino_data(self._casino_file)
        self._casino_committed_snapshot = fast_clone(self._casino_data)
        self._world_news = self._load_world_news()
        self._last_casino_replenish_time = 0
        self._init_env()
        self._load_data()
        self._load_copywriting()

        spec = importlib.util.spec_from_file_location("casino_prison", os.path.join(PLUGIN_DIR, "casino_prison.py"))
        cp = importlib.util.module_from_spec(spec); spec.loader.exec_module(cp)
        self._casino_prison, self.casino_manager, self.prison_manager = cp, cp.CasinoManager(self._casino_data, self.config), cp.PrisonManager(self.config)
        self.company_data: Dict[str, Dict[str, Dict]] = self._load_company_data()
        self._company_committed_snapshot = fast_clone(self.company_data)
        self._migrate_company_boss_mappings()

    @property
    def config(self) -> Dict:
        if self._plugin_config is not None: return self._plugin_config
        for args in ((PLUGIN_NAME,), (LEGACY_PLUGIN_NAME,), ()):
            try:
                cfg = self.context.get_config(*args)
                if isinstance(cfg, dict) and (cfg or not args): return cfg
            except Exception: pass
        cc = getattr(self.context, "_config", None)
        return cc if isinstance(cc, dict) else (self._config_fallback if isinstance(self._config_fallback, dict) else {})

    def _get_persistence_transaction_lock(self):
        lock = getattr(self, "_persistence_transaction_lock", None)
        if lock is None: lock = self._persistence_transaction_lock = asyncio.Lock()
        return lock

    @asynccontextmanager
    async def _persistence_transaction_scope(self):
        task = asyncio.current_task()
        if task is not None and getattr(self, "_persistence_transaction_owner", None) is task:
            self._persistence_transaction_depth = getattr(self, "_persistence_transaction_depth", 0) + 1
            try: yield
            finally: self._persistence_transaction_depth = max(0, getattr(self, "_persistence_transaction_depth", 1) - 1)
            return
        async with self._get_persistence_transaction_lock():
            self._persistence_transaction_owner = task
            self._persistence_transaction_depth = getattr(self, "_persistence_transaction_depth", 0) + 1
            try: yield
            finally:
                self._persistence_transaction_depth = max(0, getattr(self, "_persistence_transaction_depth", 1) - 1)
                if self._persistence_transaction_depth == 0:
                    self._persistence_transaction_owner = None

    def _require_data_available(self):
        if getattr(self, "_data_load_failed", False): raise PersistenceUnavailableError("primary pet data is unavailable")
        return True

    def _get_number_conf(self, key: str, default: float) -> float:
        try: num = float(self.config.get(key, default) if isinstance(self.config, dict) else default)
        except Exception: return default
        return num / 100 if num > 1 else num

    def _png_retention(self, prefix: str = "") -> Tuple[int, int, int]:
        cfg = self.config if isinstance(self.config, dict) else {}
        def _b(k: str, d: int, lo: int) -> int:
            try: return max(lo, int(cfg.get(k, d)))
            except (TypeError, ValueError): return d
        return (_b("chart_png_ttl_seconds", 86400, 60), _b("chart_png_keep_count", 50, 1), _b("chart_png_grace_seconds", PNG_GRACE_SECONDS, 0))

    async def initialize(self):
        logger.info("[宠物市场] 插件初始化")
        self._save_task = self._track_background_task(self._auto_save_loop(), "auto-save")
        self._market_task = self._track_background_task(self._market_update_loop(), "market-update")

    def _track_background_task(self, awaitable: Awaitable, name: str) -> asyncio.Task:
        task = asyncio.create_task(awaitable, name=f"{PLUGIN_NAME}:{name}")
        self._background_tasks.add(task)
        def _on_done(done: asyncio.Task):
            self._background_tasks.discard(done)
            if not done.cancelled():
                try:
                    if (exc := done.exception()) is not None: logger.error(f"[宠物市场] 后台任务 {done.get_name()} 异常退出: {exc}")
                except asyncio.CancelledError: pass
        task.add_done_callback(_on_done)
        return task

    async def terminate(self):
        logger.info("[宠物市场] 插件正在关闭")
        tasks = list(self._background_tasks)
        for t in tasks: t.cancel()
        if tasks: await asyncio.gather(*tasks, return_exceptions=True)
        async with self._persistence_transaction_scope():
            if self._dirty:
                ver = self._dirty_version
                self._dirty = not (await self._save_data_async() and self._dirty_version == ver)
            self.market_manager.save_market(); self._save_casino_data(); self._save_world_news()

    def _pick_random_instrument_name(self, inst_type: str, code: str, current_name: str) -> str:
        pool = CRYPTO_NAME_POOL if inst_type == "crypto" else STOCK_NAME_POOL
        used = {str(d.get("name", "")).strip().split()[0] for d in self.market_manager.market_data.get("instruments", {}).values() if str(d.get("name", "")).strip()}
        cur = str(current_name or "").strip().split()[0] if current_name else ""
        cands = [n for n in pool if n not in used or n == cur]
        return f"{random.choice(cands) if cands else (cur or (pool[0] if pool else '新标的'))} {code}"

    def _iter_active_group_users(self):
        for rg, gd in list(self.pet_data.items()):
            gid = str(rg)
            if gid and not gid.startswith("_") and isinstance(gd, dict):
                for ru, ud in list(gd.items()):
                    uid = str(ru)
                    if not uid.startswith("_") and isinstance(ud, dict): yield gid, gd, uid, ud

    def _clear_delisted_holdings(self):
        delisted = {c for c, d in self.market_manager.market_data.get("instruments", {}).items() if d.get("status") == "delisted"}
        if not delisted: return
        cleared = 0
        for _, _, _, ud in self._iter_active_group_users():
            if isinstance((h := ud.get("holdings", {})), dict):
                for code in [c for c in h if c in delisted]: del h[code]; cleared += 1
        if cleared > 0:
            self._mark_dirty(); logger.info(f"[宠物市场] 已清空 {cleared} 笔退市股份持仓")

    def _scan_auto_delist_settlements(self, events: List[Dict], instruments: Dict) -> List[Dict]:
        plans = []
        for ev in events:
            code = ev.get("code")
            if not code or code not in instruments: continue
            inst_data = instruments[code]
            settle_price = max(0.1, float(ev.get("trigger_price") or inst_data.get("current_price", 0)))
            if settle_price <= 0: continue
            settlements = []
            for group_id, _, uid, ud in self._iter_active_group_users():
                holdings = ud.get("holdings", {})
                if isinstance(holdings, dict) and code in holdings:
                    if (shares := float((holdings.get(code) or {}).get("shares", 0) or 0)) > 0:
                        payout = int(shares * settle_price)
                        settlements.append({"group_id": group_id, "uid": uid, "payout": payout})
            plans.append({"code": code, "inst_type": ev.get("type") or inst_data.get("type", "stock"), "inst_name": inst_data.get("name", code), "settle_price": settle_price, "settlements": settlements})
        return plans

    def _process_auto_delist_events(self) -> set:
        events = self.market_manager.market_data.pop("auto_delist_events", [])
        if not events: return set()
        instruments, now_ts, day_seconds = self.market_manager.market_data.get("instruments", {}), int(time.time()), 86400
        plans = self._scan_auto_delist_settlements(events, instruments)
        processed_codes, settled_count = set(), 0
        for plan in plans:
            code = plan["code"]
            if code in processed_codes:
                continue
            inst_data = instruments.get(code)
            if not inst_data: continue
            settle_price, inst_name = plan["settle_price"], plan["inst_name"]
            for s in plan["settlements"]:
                ud = (self.pet_data.get(s["group_id"], {}) or {}).get(s["uid"])
                holdings = ud.get("holdings", {}) if isinstance(ud, dict) else None
                if not isinstance(holdings, dict) or code not in holdings: continue
                del holdings[code]
                payout = int(s["payout"] or 0)
                if payout <= 0: continue
                ud["coins"] = ud.get("coins", 0) + payout; settled_count += 1
                self._pending_notifications.setdefault(self._notification_key(s["uid"]), []).append(f"🏦 你持有的 {inst_name}({code}) 已触及保底价 {settle_price:.2f} 并自动退市，系统已按保底价自动卖出，返还 {payout} 金币。")
            base_price = float(self.market_manager.default_instruments.get(code, {}).get("base_price", inst_data.get("current_price", 1.0)))
            new_name = self._pick_random_instrument_name(plan["inst_type"], code, inst_data.get("name", code))
            inst_data["name"] = new_name
            inst_data["status"] = "normal"
            inst_data["suspend_until"] = 0
            inst_data["delist_until"] = 0
            inst_data["low_price_counter"] = 0
            inst_data["last_risk_action_ts"] = 0
            inst_data["current_price"] = round(base_price, 4)
            inst_data["price_history"] = [inst_data["current_price"]] * 10
            inst_data["change_24h"] = 0.0
            inst_data["daily_open_price"] = inst_data["current_price"]
            inst_data["last_day_ts"] = (now_ts // day_seconds) * day_seconds
            processed_codes.add(code)

        self._mark_dirty()
        if settled_count > 0:
            logger.info(f"[宠物市场] 自动退市已结算 {settled_count} 笔持仓并重置标的")
        return processed_codes

    def _capture_market_cycle_file(self, path, kind: str):
        if not path: return {"path": None, "kind": kind, "existed": False, "payload": None, "raw": None}
        path = Path(path); existed, payload, ok = self._read_transaction_file(path, kind)
        if not ok: raise PersistenceUnavailableError(f"unreadable market-cycle file: {path}")
        try: raw = path.read_bytes() if existed else None
        except OSError as exc: raise PersistenceUnavailableError(f"unreadable market-cycle file: {path}") from exc
        return {"path": path, "kind": kind, "existed": existed, "payload": fast_clone_tree(payload), "raw": raw}

    def _begin_market_cycle_transaction(self):
        failed, mgr = getattr(self, "_file_load_failed", {}), getattr(self, "market_manager", None)
        if getattr(self, "_data_load_failed", False) or (isinstance(failed, dict) and any(failed.get(k) for k in ("market", "world_news"))) or mgr is None or getattr(mgr, "_load_failed", False) or not isinstance(getattr(mgr, "market_data", None), dict) or not isinstance(mgr.market_data.get("instruments"), dict):
            return None
        try:
            files = {"data": self._capture_market_cycle_file(DATA_FILE, "yaml"), "market": self._capture_market_cycle_file(getattr(mgr, "data_file", None), "json"), "world_news": self._capture_market_cycle_file(getattr(self, "WORLD_NEWS_FILE", None), "json")}
        except Exception:
            logger.error("[宠物市场] 市场事务前置状态不可读，拒绝本轮更新"); return None
        mp = files["market"]["payload"]
        if (files["data"]["existed"] and not self._is_valid_pet_data_yaml(files["data"]["payload"])) or (files["market"]["existed"] and (not isinstance(mp, dict) or ("instruments" in mp and not isinstance(mp.get("instruments"), dict)))) or (files["world_news"]["existed"] and not isinstance(files["world_news"]["payload"], dict)):
            logger.error("[宠物市场] 市场事务前置结构无效，拒绝本轮更新"); return None
        ps, gs, os_ = fast_clone_tree((self.pet_data, self.global_user_data, getattr(self, "group_profile_overrides", {})))
        return {"pet_data": ps, "global_user_data": gs, "group_profile_overrides": os_, "market_data": fast_clone_tree(mgr.market_data), "market_committed_snapshot": fast_clone_tree(getattr(mgr, "_market_committed_snapshot", mgr.market_data)), "world_news": fast_clone(getattr(self, "_world_news", {})), "pending_notifications": fast_clone(getattr(self, "_pending_notifications", {})), "dirty": bool(getattr(self, "_dirty", False)), "dirty_version": int(getattr(self, "_dirty_version", 0)), "files": files}

    def _rollback_market_cycle_transaction(self, tx) -> bool:
        if not isinstance(tx, dict): return False
        mgr = getattr(self, "market_manager", None)
        try:
            self.pet_data, self.global_user_data, self.group_profile_overrides = fast_clone_tree((tx["pet_data"], tx["global_user_data"], tx["group_profile_overrides"]))
            self._invalidate_user_cache()
            if mgr is not None: mgr.market_data, mgr._market_committed_snapshot = fast_clone_tree(tx["market_data"]), fast_clone_tree(tx["market_committed_snapshot"])
            self._world_news, self._pending_notifications = fast_clone(tx["world_news"]), fast_clone(tx["pending_notifications"])
        except Exception as exc:
            logger.error(f"[宠物市场] 市场事务内存回滚失败: {exc}"); self._data_load_failed = True; return False
        fok = True
        for item in tx.get("files", {}).values():
            try: fok = bool(self._restore_transaction_file(item.get("path"), item.get("kind", "json"), bool(item.get("existed")), item.get("payload"))) and fok
            except Exception as exc: logger.error(f"[宠物市场] 市场事务文件回滚失败 {item.get('path')}: {exc}"); fok = False
        self._dirty, self._dirty_version = bool(tx.get("dirty", False)), int(tx.get("dirty_version", 0))
        if not fok: self._mark_fail_closed("market", "world_news", "pet_data"); return False
        return True

    async def _run_market_update_cycle(self):
        async with self._persistence_transaction_scope():
            tx = self._begin_market_cycle_transaction()
            if tx is None: return ()
            mgr = self.market_manager
            old_prices = {str(c): d.get("current_price", 0) for c, d in mgr.market_data.get("instruments", {}).items() if isinstance(d, dict)}
            prev_nid = getattr(self, "_world_news", {}).get("active_id")
            pdef, pndef, broadcasts = getattr(mgr, "_defer_persistence", False), getattr(self, "_defer_world_news_persistence", False), []
            try:
                mgr._defer_persistence = self._defer_world_news_persistence = True
                self._check_and_trigger_world_news()
                if callable(getattr(mgr, "refresh_config", None)): mgr.refresh_config(self.config)
                res = getattr(mgr, "update_market")()
                if inspect.isawaitable(res): res = await res
                if res is False: raise PersistenceUnavailableError("market update did not complete")
                delist_processor = getattr(self, "_process_auto_delist_events")
                auto_reset_codes = delist_processor() or set()
                holdings_cleanup = getattr(self, "_clear_delisted_holdings")
                holdings_cleanup()
                now_ts = int(time.time()); rstr = datetime.fromtimestamp(mgr.market_data.get("last_update", now_ts)).strftime("%m/%d %H:%M")
                cfg = self.config if isinstance(self.config, dict) else {}; nwave = bool(cfg.get("notify_market_change", True))
                try: thr = float(cfg.get("notify_market_change_threshold", 0.1))
                except (TypeError, ValueError): thr = 0.1
                nnews = fast_clone(getattr(self, "_world_news", {}))
                if not nnews.get("active_id") or nnews.get("active_id") == prev_nid: nnews = None
                nmsg = f"📢 【世界见闻】{nnews.get('message', '')} | 刷新 {rstr}" if nnews else ""
                wseen, nseen, bgroups, insts = set(), set(), set(), mgr.market_data.get("instruments", {})
                for gid, gdata, uid, ud in self._iter_active_group_users():
                    if nwave and uid not in wseen and isinstance(ud.get("holdings"), dict):
                        for code in ud["holdings"]:
                            code = str(code)
                            if code in auto_reset_codes:
                                # 该标的本轮已触发自动退市并重置，由专门通知负责，这里跳过波动提示
                                continue
                            old_price = old_prices.get(code); nd = insts.get(code, {})
                            np = nd.get("current_price") if isinstance(nd, dict) else None
                            if old_price and np and old_price > 0 and abs(chg := (np - old_price) / old_price) >= thr:
                                wseen.add(uid); self._pending_notifications.setdefault(self._notification_key(uid), []).append(f"{'📈' if chg > 0 else '📉'} {nd.get('name', code)}({code}) 波动 {chg:+.1%} | 刷新 {rstr}"); break
                    if nnews:
                        if uid not in nseen: nseen.add(uid); self._pending_notifications.setdefault(self._notification_key(uid), []).append(nmsg)
                        if gid not in bgroups: bgroups.add(gid); broadcasts.append((gid, nmsg))
                    self._ensure_career_profile(ud)
                    if ud.get("career", {}).get("id") == "police":
                        infs = self._get_group_informants(ud, gid)
                        if infs and random.random() <= 0.15:
                            iid = random.choice(list(infs)); ilv = self._informant_tier_info(infs[iid].get("tier", "street")).get("intel_level", 1)
                            cands = [str(x) for x, d in gdata.items() if not str(x).startswith("_") and str(x) not in (uid, str(iid)) and isinstance(d, dict)]
                            if cands:
                                td = self._get_user_data(gid, (tuid := random.choice(cands)))
                                if td.get("intel_block_until", 0) <= now_ts:
                                    tn, inv = td.get("nickname") or tuid, td.get("inventory") or {}
                                    ln = f"🕵️ 线人密报：{tn} 刚刚在黑市/违禁品相关活动中有动静，疑似违禁品 {sum(inv.get(p, 0) for p in inv if self._is_illegal_item(p))} 件。" if ilv >= 2 else f"🕵️ 线人密报：听说 {tn} 今天赚了不少，身上大概 {td.get('coins', 0)} 金币。"
                                    self._pending_notifications.setdefault(self._notification_key(uid), []).append(ln)
                    sts = _safe_int((ud.get("net_worth_snapshot") or {}).get("time", 0)) if isinstance(ud.get("net_worth_snapshot"), dict) else 0
                    if now_ts - sts >= 86400:
                        try: ud["net_worth_snapshot"] = {"value": self._get_net_worth(gid, uid, ud), "time": now_ts}; self._mark_dirty()
                        except Exception: logger.debug("[宠物市场] 资产快照计算失败 group=%s user=%s", gid, uid)
                if nnews:
                    for rg, gd in list(self.pet_data.items()):
                        gid = str(rg)
                        if gid and not gid.startswith("_") and isinstance(gd, dict) and gid not in bgroups: bgroups.add(gid); broadcasts.append((gid, nmsg))
                if mgr.save_market() is False or self._save_world_news() is False or self._save_data() is False:
                    raise PersistenceUnavailableError("market-cycle persistence failed")
                logger.info("[宠物市场] 市场行情已刷新"); return tuple((str(g), str(m)) for g, m in broadcasts)
            except asyncio.CancelledError:
                if not self._rollback_market_cycle_transaction(tx): logger.error("[宠物市场] 市场事务取消后回滚失败，已进入只读保护")
                raise
            except Exception as exc:
                ok = self._rollback_market_cycle_transaction(tx); logger.error(f"[宠物市场] 市场更新{'已恢复事务前状态' if ok else '回滚失败，已进入只读保护'}: {exc}"); return ()
            finally:
                for obj, attr, prev in ((mgr, "_defer_persistence", pdef), (self, "_defer_world_news_persistence", pndef)):
                    if prev: setattr(obj, attr, prev)
                    elif hasattr(obj, attr): delattr(obj, attr)

    async def _broadcast_market_events(self, broadcasts):
        bots = getattr(self.context, "bots", None)
        bot = (bots[0] if bots else None) if isinstance(bots, (list, tuple)) else bots
        api = getattr(bot, "api", None) if bot is not None else None
        if not api: return
        for gid, msg in tuple(broadcasts or ()):
            try: await api.call_action("send_group_msg", group_id=int(gid) if str(gid).isdigit() else str(gid), message=str(msg))
            except Exception as exc: logger.debug(f"[宠物市场] 世界见闻群广播失败 group={gid}: {exc}")

    async def _market_update_loop(self):
        while True:
            try:
                await bridge_sleep(1800)
                broadcasts = await self._run_market_update_cycle()
                await self._broadcast_market_events(broadcasts)
            except asyncio.CancelledError: break
            except Exception as exc: logger.error(f"[宠物市场] 市场更新失败: {exc}"); await bridge_sleep(60)
        logger.info("[宠物市场] 插件已关闭")

    async def _process_debt_queue(self):
        if not self.debt_queue: return
        tasks, self.debt_queue = self.debt_queue[:], []
        for t in tasks:
            gid, did, tid = t["group_id"], t["debtor_id"], t["target_id"]; l1, l2 = sorted([did, tid])
            try:
                async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{l1}"):
                    async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{l2}"):
                        deb, tgt = self._get_user_data(gid, did), self._get_user_data(gid, tid)
                        if (debt := deb.get("loan_amount", 0)) <= 0: continue
                        need = min(t["amount"], debt); dc = min(tgt.get("coins", 0), need); tgt["coins"] -= dc; rem = need - dc
                        db = min(tgt.get("bank", 0), rem) if rem > 0 else 0; tgt["bank"] -= db; rem -= db
                        if rem > 0: tgt["coins"] -= rem; dc += rem
                        if (tot := dc + db) > 0:
                            deb["loan_amount"] -= tot; deb["last_clawback_msg"] = f"成功从 {t.get('target_name', tid)} 处追回 {tot} 金币抵债"
                            tgt["last_clawback_msg"] = f"因 {did} 贷款逾期，银行强制收回了您获得的资金 {tot} 金币。" + ("您当前余额为负，需打工/赚取收入填补，还清前无法消费。" if tgt.get("coins", 0) < 0 else "")
                            self._save_user_data(gid, did, deb); self._save_user_data(gid, tid, tgt)
            except Exception as e: logger.error(f"[追债] 处理任务失败 {t}: {e}")

    async def _auto_save_loop(self):
        try:
            while True:
                await bridge_sleep(60)
                async with self._persistence_transaction_scope():
                    await self._process_debt_queue(); self._replenish_casino_bankroll_if_zero(); self._save_casino_data()
                    if self._dirty:
                        ver = self._dirty_version; ok = await self._save_data_async()
                        self._dirty = not (ok and self._dirty_version == ver)
                        if not ok: logger.error("[宠物市场] 自动保存失败，保持脏标记以便重试")
        except asyncio.CancelledError: logger.debug("[宠物市场] 自动保存任务已取消"); raise

    def _init_env(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True); BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    def _quarantine_and_recover_primary(self, label: str) -> None:
        qpath, qfail = None, False
        try: qpath = quarantine_corrupt_file(DATA_FILE)
        except Exception as exc: qfail = True; logger.error(f"[宠物市场] {label}证据隔离失败：{exc}")
        if qfail or (qpath is None and DATA_FILE.exists()):
            logger.error(f"[宠物市场] {label}证据无法隔离，拒绝继续恢复或覆盖原文件")
            self.pet_data, self.global_user_data, self._data_load_failed, self._load_status["pet_data"] = {}, {}, True, LOAD_UNRECOVERABLE; return
        logger.error(f"[宠物市场] {label}，已隔离为 {qpath or DATA_FILE}，尝试从备份恢复")
        if not self._try_restore_backup():
            self.pet_data, self.global_user_data, self._data_load_failed, self._load_status["pet_data"] = {}, {}, True, LOAD_UNRECOVERABLE

    def _load_data(self):
        load_failed = object()
        data_file_existed = DATA_FILE.exists()
        try: backups_existed = BACKUP_DIR.exists() and any(BACKUP_DIR.glob("pet_data_*.yml"))
        except OSError: backups_existed = True
        data = load_yaml_or_default(DATA_FILE, load_failed)
        self._load_status["pet_data"] = LOAD_VALID if data is not load_failed else LOAD_UNRECOVERABLE
        if data is load_failed and not DATA_FILE.exists():
            if not self._try_restore_backup():
                self.pet_data, self.global_user_data = {}, {}
                if data_file_existed: refuse_empty = True
                else: refuse_empty = bool(backups_existed)
                if refuse_empty:
                    self._data_load_failed = True; self._load_status["pet_data"] = LOAD_UNRECOVERABLE
                    logger.error(f"[宠物市场] 主数据文件已隔离且无可用备份，拒绝初始化空文件：{DATA_FILE}")
                else:
                    self._data_load_failed = False
                    try: atomic_write_yaml(DATA_FILE, self._build_data_snapshot())
                    except Exception as exc: self._data_load_failed = True; logger.error(f"[宠物市场] 初始化空数据文件失败：{exc}"); return
                    self._load_status["pet_data"] = LOAD_MISSING
            return
        if data is load_failed:
            self.pet_data, self.global_user_data, self._load_status["pet_data"] = {}, {}, LOAD_UNRECOVERABLE
            self._data_load_failed = True; logger.error(f"[宠物市场] 数据文件读取失败但仍存在，已阻止后续自动覆盖：{DATA_FILE}"); return
        if data_file_existed and data is None:
            self._quarantine_and_recover_primary("主数据文件为空"); return
        if data is not None and not self._is_valid_pet_data_yaml(data):
            self._quarantine_and_recover_primary("主数据文件结构无效"); return
        try:
            self._apply_loaded_pet_data(data); self._normalize_global_user_storage()
            self._data_load_failed, self._load_status["pet_data"] = False, LOAD_VALID
        except Exception as e:
            logger.error(f"[宠物市场] 数据加载失败: {e}，尝试恢复备份...")
            if not self._try_restore_backup():
                self.pet_data, self.global_user_data, self._data_load_failed, self._load_status["pet_data"] = {}, {}, True, LOAD_UNRECOVERABLE

    def _apply_loaded_pet_data(self, data):
        self._invalidate_user_cache()
        if isinstance(data, dict) and "groups" in data:
            self.pet_data = data.get("groups") if isinstance(data.get("groups"), dict) else {}
            self.global_user_data = data.get("global_users") if isinstance(data.get("global_users"), dict) else {}
            self.group_profile_overrides = {}
            for rg, ov in (data.get("group_profile_overrides") or {}).items() if isinstance(data.get("group_profile_overrides"), dict) else ():
                if isinstance(ov, dict):
                    n = fast_clone(ov); n["mode"] = str(n.get("mode", "normal")) if str(n.get("mode", "normal")) in {"normal", "cleared"} else "normal"
                    if not isinstance(n.get("users"), dict): n["users"] = {}
                    self.group_profile_overrides[str(rg)] = n
        else:
            self.pet_data, self.global_user_data, self.group_profile_overrides = (data if isinstance(data, dict) else {}), {}, {}
        for gid, ov in self.group_profile_overrides.items():
            if isinstance(ov, dict) and ov.get("mode") == "cleared":
                ru = ov.get("users") if isinstance(ov.get("users"), dict) else {}
                lu = {str(u): fast_clone(ud) for u, ud in ru.items() if not str(u).startswith("_") and isinstance(ud, dict)}
                ov["users"] = lu; self._discard_group_profile_mirror(gid)
                if lu: self.pet_data[str(gid)] = fast_clone(lu)

    def _discard_group_profile_mirror(self, group_id: str) -> None:
        self._invalidate_user_cache(group_id=group_id)
        if not isinstance((g := getattr(self, "pet_data", None)), dict): return
        gid = str(group_id); matches = [rk for rk in g if str(rk) == gid]
        if matches:
            g[gid] = {}
            for rk in matches:
                if rk != gid: g.pop(rk, None)

    def _build_data_snapshot(self) -> Dict:
        groups, gusers, ovs = fast_clone_tree((self.pet_data, self.global_user_data, self.group_profile_overrides))
        return {"schema_version": PET_DATA_SCHEMA_VERSION, "saved_at": int(time.time()), "groups": groups, "global_users": gusers, "group_profile_overrides": ovs}

    def _is_valid_pet_data_yaml(self, data):
        if not isinstance(data, dict): return False
        if "groups" in data:
            return all(isinstance(b, dict) and all(isinstance(v, dict) for v in b.values()) for b in (data.get("groups", {}), data.get("global_users", {}), data.get("group_profile_overrides", {})))
        return all(isinstance(v, dict) for v in data.values())

    def _save_data(self):
        if self._data_load_failed:
            logger.error("[宠物市场] 数据加载失败状态未解除，拒绝同步保存以避免覆盖原始数据"); return False
        ver = self._dirty_version
        try:
            if not self._write_data_file(self._build_data_snapshot(), ver): return False
            if self._dirty_version == ver: self._dirty = False
            return True
        except Exception as e: logger.error(f"[宠物市场] 数据保存失败: {e}"); return False

    def _try_restore_backup(self):
        try:
            if not BACKUP_DIR.exists(): return False
            backup_files = sorted(BACKUP_DIR.glob("pet_data_*.yml"), key=lambda x: (x.stat().st_mtime_ns, x.name), reverse=True)
            load_failed = object()
            for backup_file in backup_files:
                data = load_yaml_or_default(backup_file, load_failed)
                if data is load_failed or not self._is_valid_pet_data_yaml(data):
                    continue
                self._apply_loaded_pet_data(data); self._normalize_global_user_storage()
                atomic_write_yaml(DATA_FILE, self._build_data_snapshot())
                self._data_load_failed = False; self._load_status["pet_data"] = LOAD_RECOVERED
                return True
            return False
        except Exception as e: logger.error(f"[宠物市场] 备份恢复失败: {e}"); return False

    async def _save_data_async(self):
        ver, snap = self._dirty_version, self._build_data_snapshot()
        try: return bool(await asyncio.get_event_loop().run_in_executor(_executor, self._write_data_file, snap, ver))
        except Exception as exc: logger.error(f"[宠物市场] 数据异步保存失败: {exc}"); return False

    def _get_data_write_lock(self):
        if (lock := getattr(self, "_data_write_lock", None)) is None: lock = self._data_write_lock = threading.RLock()
        return lock

    def _write_data_file(self, snapshot: Dict, generation: Optional[int] = None):
        with self._get_data_write_lock():
            if self._data_load_failed:
                logger.error("[宠物市场] 数据加载失败状态未解除，拒绝异步保存以避免覆盖原始数据"); return False
            if generation is not None and generation != getattr(self, "_dirty_version", 0): return True
            for _ in range(3):
                wgen = getattr(self, "_dirty_version", 0) if generation is not None else None
                if DATA_FILE.exists():
                    copy_to_unique_backup(DATA_FILE, BACKUP_DIR, "pet_data", ".yml")
                    rotate_backups(BACKUP_DIR, "pet_data_*.yml", int(self.config.get("backup_keep_count", 20)))
                atomic_write_yaml(DATA_FILE, snapshot)
                lgen = getattr(self, "_dirty_version", 0)
                if generation is None or lgen == wgen: return True
                generation, snapshot = lgen, self._build_data_snapshot()
            return True

    def _load_copywriting(self):
        for attr, fp, fb in (("copywriting", COPYWRITING_FILE, {"success": ["打工成功！"], "failure": ["打工失败..."]}), ("train_copywriting", TRAIN_COPYWRITING_FILE, {"success": ["{name} 训练成功，身价提升 {increase}，当前 {value} 金币。"], "failure": ["{name} 训练失败，身价下降 {decrease}，当前 {value} 金币。"]})):
            try: setattr(self, attr, json.loads(Path(fp).read_text(encoding="utf-8")) if os.path.exists(fp) else fb)
            except Exception as e: logger.error(f"[宠物市场] {attr} 加载失败: {e}"); setattr(self, attr, fb)

    def _mark_fail_closed(self, *store_keys: str) -> None:
        self._data_load_failed = self._dirty = True
        if not isinstance((f := getattr(self, "_file_load_failed", None)), dict): f = self._file_load_failed = {}
        for k in store_keys: f[k] = True

    def _load_json_substore(self, key: str, path: Optional[Path], prefix: str, validator=None) -> Tuple[Dict, str]:
        if not path: self._load_status[key] = LOAD_MISSING; return {}, LOAD_MISSING
        try:
            res = load_state_with_backups(path, kind="json", default={}, backup_directory=path.parent / "backups", backup_pattern=f"{prefix}_*.json", validator=validator or (lambda v: isinstance(v, dict)))
            self._load_status[key] = res.status
            if res.status == LOAD_UNRECOVERABLE: self._file_load_failed[key] = True; return {}, LOAD_UNRECOVERABLE
            if res.status == LOAD_RECOVERED: atomic_write_json(path, res.value)
            return (res.value if isinstance(res.value, dict) else {}), res.status
        except Exception as e:
            logger.error(f"[宠物市场] {key} 数据加载失败: {e}"); self._load_status[key], self._file_load_failed[key] = LOAD_UNRECOVERABLE, True; return {}, LOAD_UNRECOVERABLE

    def _backup_json_substore(self, path: Path, prefix: str) -> None:
        if path.exists():
            copy_to_unique_backup(path, path.parent / "backups", prefix, ".json")
            rotate_backups(path.parent / "backups", f"{prefix}_*.json", int(self.config.get("backup_keep_count", 20)))

    def _restore_dict_snapshot(self, target_attr: str, snapshot_attr: str) -> None:
        c, t = getattr(self, snapshot_attr, None), getattr(self, target_attr, None)
        if isinstance(c, dict) and isinstance(t, dict): t.clear(); t.update(fast_clone(c))

    def _load_casino_data(self, path: Path) -> Dict: return self._load_json_substore("casino", path, "casino_data")[0]

    def _save_casino_data(self):
        path = getattr(self, "_casino_file", None)
        if not path or getattr(self, "_data_load_failed", False) or getattr(self, "_file_load_failed", {}).get("casino") or not isinstance(getattr(self, "_casino_data", None), dict):
            self._restore_committed_casino_data(); return False
        try:
            self._backup_json_substore(path, "casino_data"); atomic_write_json(path, self._casino_data)
            self._casino_committed_snapshot = fast_clone(self._casino_data); return True
        except Exception as e: logger.error(f"[宠物市场] 赌场数据保存失败: {e}"); self._restore_committed_casino_data(); return False

    def _restore_committed_casino_data(self): self._restore_dict_snapshot("_casino_data", "_casino_committed_snapshot")

    @staticmethod
    def _find_mapping_key(mapping, normalized_key):
        if not isinstance(mapping, dict): return None
        t = str(normalized_key); return t if t in mapping else next((k for k in mapping if str(k) == t), None)

    def _normalize_transaction_scope(self, scope):
        if scope is None: return None
        if isinstance(scope, str): scope = {"group_ids": [scope]}
        if not isinstance(scope, Mapping): return None
        rg, ru, rk = scope.get("group_ids", scope.get("groups", [])), scope.get("user_ids", scope.get("users", [])), scope.get("casino_keys", scope.get("keys", []))
        groups = {str(v) for v in ([rg] if isinstance(rg, (str, int)) else (rg or []))}
        users = set()
        for v in ([ru] if isinstance(ru, (str, int)) else (ru or [])):
            if isinstance(v, (tuple, list)) and len(v) >= 2: users.add((str(v[0]), str(v[1])))
            elif groups: users.update((g, str(v)) for g in groups)
        return {"group_ids": groups, "user_ids": users, "casino_keys": {str(v) for v in ([rk] if isinstance(rk, str) else (rk or []))} | {f"ug_{g}" for g in groups}}

    def _capture_keyed_entry(self, mapping, key):
        rk = self._find_mapping_key(mapping, key)
        return {"present": rk is not None, "raw_key": rk, "value": fast_clone(mapping.get(rk)) if rk is not None else None}

    def _restore_keyed_entry(self, mapping: Dict, norm_key: str, entry: Dict) -> None:
        rk = entry.get("raw_key", norm_key)
        for k in [k for k in mapping if str(k) == str(norm_key)]:
            if not entry.get("present") or k != rk: mapping.pop(k, None)
        if entry.get("present"): mapping[rk] = fast_clone(entry.get("value"))

    def _capture_scoped_user_snapshot(self, scope):
        pd = self.pet_data if isinstance(getattr(self, "pet_data", None), dict) else {}
        gs = {g: {"present": (rk := self._find_mapping_key(pd, g)) is not None, "raw_key": rk, "value": fast_clone(pd.get(rk)) if rk is not None and not isinstance(pd.get(rk), dict) else None, "users": {}} for g in scope["group_ids"]}
        for g, u in scope["user_ids"]:
            s = gs.setdefault(g, {"present": False, "raw_key": None, "value": None, "users": {}})
            s["users"][u] = self._capture_keyed_entry(pd.get(s["raw_key"]) if s["present"] else None, u)
        gd = self.global_user_data if isinstance(getattr(self, "global_user_data", None), dict) else {}
        ovm = getattr(self, "group_profile_overrides", {}); ovm = ovm if isinstance(ovm, dict) else {}; osn = {}
        for g in scope["group_ids"]:
            rk = self._find_mapping_key(ovm, g); ov = ovm.get(rk) if rk is not None else None
            osn[g] = {"present": rk is not None, "raw_key": rk, "value": fast_clone(ov) if rk is not None and not isinstance(ov, dict) else None, "users": {u: self._capture_keyed_entry(ov.get("users"), u) for sg, u in scope["user_ids"] if sg == g} if isinstance(ov, dict) else {}}
        return {"groups": gs, "global_users": {u: self._capture_keyed_entry(gd, u) for _, u in scope["user_ids"]}, "overrides": osn}

    def _restore_scoped_bucket(self, target: Dict, snaps: Dict, *, nested_key: Optional[str] = None, pop_empty: bool = False):
        for g, s in snaps.items():
            rk = self._find_mapping_key(target, g)
            if s.get("present") and s.get("value") is not None:
                target[rk if rk is not None else s.get("raw_key", g)] = fast_clone(s["value"]); continue
            if rk is None: continue
            item = target.get(rk)
            if not isinstance(item, dict):
                if s.get("present"): target[rk] = fast_clone(s.get("value"))
                else: target.pop(rk, None)
                continue
            b = item.setdefault(nested_key, {}) if nested_key else item
            if nested_key and not isinstance(b, dict): b = item[nested_key] = {}
            for u, us in s.get("users", {}).items(): self._restore_keyed_entry(b, u, us)
            if pop_empty and not s.get("present") and not item: target.pop(rk, None)

    def _restore_scoped_user_snapshot(self, snapshot):
        if not isinstance(snapshot, dict): return
        self._invalidate_user_cache()
        if not isinstance(self.pet_data, dict): self.pet_data = {}
        if not isinstance(self.global_user_data, dict): self.global_user_data = {}
        if not isinstance(getattr(self, "group_profile_overrides", None), dict): self.group_profile_overrides = {}
        self._restore_scoped_bucket(self.pet_data, snapshot.get("groups", {}), pop_empty=True)
        for u, us in snapshot.get("global_users", {}).items(): self._restore_keyed_entry(self.global_user_data, u, us)
        self._restore_scoped_bucket(self.group_profile_overrides, snapshot.get("overrides", {}), nested_key="users")

    @staticmethod
    def _capture_mapping_entries(mapping, keys):
        m = mapping if isinstance(mapping, dict) else {}; return {k: {"present": k in m, "value": fast_clone(m.get(k))} for k in keys}

    def _restore_mapping_entries(self, mapping_name, entries):
        m = getattr(self, mapping_name, None)
        if not isinstance(m, dict): m = {}; setattr(self, mapping_name, m)
        for k, e in entries.items():
            if e.get("present"): m[k] = fast_clone(e.get("value"))
            else: m.pop(k, None)

    def _begin_casino_transaction(self, scope=None):
        cp = getattr(self, "_casino_file", None)
        if getattr(self, "_data_load_failed", False) or getattr(self, "_file_load_failed", {}).get("casino") or not cp: return None
        dex, dpl, dok = self._read_transaction_file(DATA_FILE, "yaml"); cex, cpl, cok = self._read_transaction_file(cp, "json")
        if not dok or not cok or (dex and not self._is_valid_pet_data_yaml(dpl)) or (cex and not isinstance(cpl, dict)):
            logger.error("[宠物市场] 赌场事务前置状态不可读，拒绝执行"); return None
        ns = self._normalize_transaction_scope(scope)
        tx = {"dirty": bool(getattr(self, "_dirty", False)), "dirty_version": int(getattr(self, "_dirty_version", 0)), "data_path": Path(DATA_FILE), "casino_path": Path(cp), "data_exists": dex, "data_payload": dpl, "casino_exists": cex, "casino_payload": cpl, "scoped": ns is not None}
        if ns is None:
            ps, gs, os_ = fast_clone_tree((self.pet_data, self.global_user_data, getattr(self, "group_profile_overrides", {})))
            tx.update(pet_data=ps, global_user_data=gs, group_profile_overrides=os_, casino_data=fast_clone(self._casino_data), casino_committed_snapshot=fast_clone(getattr(self, "_casino_committed_snapshot", self._casino_data)))
        else:
            tx.update(scope=ns, user_snapshot=self._capture_scoped_user_snapshot(ns), casino_entries=self._capture_mapping_entries(self._casino_data, ns["casino_keys"]), casino_committed_entries=self._capture_mapping_entries(getattr(self, "_casino_committed_snapshot", self._casino_data), ns["casino_keys"]))
        return tx

    def _rollback_casino_transaction(self, tx) -> bool:
        if not isinstance(tx, dict): return False
        self._invalidate_user_cache()
        if tx.get("scoped"):
            self._restore_scoped_user_snapshot(tx.get("user_snapshot"))
            self._restore_mapping_entries("_casino_data", tx.get("casino_entries", {}))
            self._restore_mapping_entries("_casino_committed_snapshot", tx.get("casino_committed_entries", {}))
            self._dirty = bool(tx.get("dirty", False)) or bool(getattr(self, "_dirty", False))
            self._dirty_version = max(int(tx.get("dirty_version", 0)), int(getattr(self, "_dirty_version", 0)))
        else:
            self.pet_data, self.global_user_data, self.group_profile_overrides = fast_clone_tree((tx["pet_data"], tx["global_user_data"], tx["group_profile_overrides"]))
            cd = tx["casino_data"]
            if isinstance(getattr(self, "_casino_data", None), dict) and isinstance(cd, dict): self._casino_data.clear(); self._casino_data.update(fast_clone(cd))
            else: self._casino_data = fast_clone(cd)
            self._casino_committed_snapshot, self._dirty, self._dirty_version = fast_clone(tx["casino_committed_snapshot"]), bool(tx["dirty"]), int(tx["dirty_version"])
        ok1, ok2 = self._restore_transaction_file(tx["data_path"], "yaml", tx["data_exists"], tx["data_payload"]), self._restore_transaction_file(tx["casino_path"], "json", tx["casino_exists"], tx["casino_payload"])
        if not ok1 or not ok2: self._mark_fail_closed("casino"); return False
        return True

    def _finish_casino_transaction(self, tx, ds: bool, cs: bool) -> bool:
        if ds and cs: return True
        self._rollback_casino_transaction(tx); return False

    def _commit_casino_transaction(self, tx) -> bool:
        if tx is None: return False
        ds = cs = False
        try: ds = bool(self._save_data()); cs = bool(self._save_casino_data()) if ds else False
        except Exception as exc: logger.error(f"[宠物市场] 赌场事务保存失败: {exc}")
        return self._finish_casino_transaction(tx, ds, cs)

    def _load_company_data(self) -> Dict[str, Dict[str, Dict]]:
        data, st = self._load_json_substore("company", getattr(self, "COMPANY_FILE", None), "company_data", validator=self._is_valid_company_data_shape)
        if st in (LOAD_MISSING, LOAD_UNRECOVERABLE): return {}
        try:
            norm = {}
            for rg, comps in data.items():
                if str(rg).startswith("_"): continue
                if not isinstance(comps, dict): raise ValueError(f"company group {rg!r} is not a mapping")
                gid = str(rg); norm[gid] = {}
                for rb, comp in comps.items():
                    if not isinstance(comp, dict) or not isinstance(comp.get("members", []), list): raise ValueError(f"invalid company {rg!r}/{rb!r}")
                    bid, c = str(comp.get("boss_id") or rb), fast_clone(comp)
                    c["boss_id"], c["members"] = bid, [str(m) for m in c.get("members", [])]
                    if bid not in c["members"]: c["members"].insert(0, bid)
                    c.setdefault("paused_reason", "")
                    norm[gid][bid] = c
            self._load_status["company"] = st; return norm
        except Exception as e:
            logger.error(f"[宠物市场] 公司数据加载失败: {e}"); self._load_status["company"], self._file_load_failed["company"] = LOAD_UNRECOVERABLE, True; return {}

    @staticmethod
    def _is_valid_company_data_shape(value) -> bool:
        if not isinstance(value, dict): return False
        for comps in value.values():
            if not isinstance(comps, dict): return False
            for c in comps.values():
                if not isinstance(c, dict) or not isinstance(c.get("members"), list) or any(not isinstance(m, (str, int)) for m in c["members"]) or ("boss_id" in c and not isinstance(c["boss_id"], (str, int))) or ("level" in c and (isinstance(c["level"], bool) or not isinstance(c["level"], (str, int, float)))):
                    return False
        return True

    def _save_company_data(self):
        path = getattr(self, "COMPANY_FILE", None)
        if not path or getattr(self, "_data_load_failed", False) or getattr(self, "_file_load_failed", {}).get("company") or not self._is_valid_company_data_shape(getattr(self, "company_data", None)):
            self._restore_committed_company_data(); return False
        try:
            self._backup_json_substore(path, "company_data"); atomic_write_json(path, self.company_data)
            self._company_committed_snapshot = fast_clone(self.company_data); return True
        except Exception as e: logger.error(f"[宠物市场] 公司数据保存失败: {e}"); self._restore_committed_company_data(); return False

    def _restore_committed_company_data(self): self._restore_dict_snapshot("company_data", "_company_committed_snapshot")

    def _read_transaction_file(self, path, kind: str):
        if not path: return False, None, True
        path = Path(path)
        with self._get_data_write_lock():
            if not path.exists(): return False, None, True
            try:
                text = path.read_text(encoding="utf-8")
                if kind == "json": return True, json.loads(text), True
                if not text.strip(): return True, None, True
                if text.lstrip()[:1] in ("{", "["):
                    try: return True, json.loads(text), True
                    except ValueError: pass
                return True, yaml.load(text, Loader=_YAML_LOADER), True
            except Exception: return True, None, False

    def _restore_transaction_file(self, path, kind: str, existed: bool, payload) -> bool:
        if not path: return True
        path = Path(path)
        with self._get_data_write_lock():
            try:
                if not existed:
                    if path.exists(): path.unlink()
                    return True
                if kind == "yaml" and path == Path(DATA_FILE):
                    return bool(self._write_data_file(payload, generation=int(getattr(self, "_dirty_version", 0))))
                (atomic_write_json if kind == "json" else atomic_write_yaml)(path, payload); return True
            except Exception as exc: logger.error(f"[宠物市场] 事务回滚文件失败 {path}: {exc}"); return False

    def _begin_company_transaction(self):
        if getattr(self, "_data_load_failed", False) or getattr(self, "_file_load_failed", {}).get("company"): return None
        dex, dpl, dok = self._read_transaction_file(DATA_FILE, "yaml"); cex, cpl, cok = self._read_transaction_file(getattr(self, "COMPANY_FILE", None), "json")
        if not dok or not cok or (dex and not self._is_valid_pet_data_yaml(dpl)) or (cex and not self._is_valid_company_data_shape(cpl)):
            logger.error("[宠物市场] 事务前置状态不可读，拒绝公司操作"); return None
        ps, gs, os_ = fast_clone_tree((self.pet_data, self.global_user_data, getattr(self, "group_profile_overrides", {})))
        return {"pet_data": ps, "global_user_data": gs, "group_profile_overrides": os_, "company_data": fast_clone(getattr(self, "company_data", {})), "company_committed_snapshot": fast_clone(getattr(self, "_company_committed_snapshot", getattr(self, "company_data", {}))), "pending_cleanups": fast_clone(getattr(self, "_pending_cleanups", {})), "dirty": bool(getattr(self, "_dirty", False)), "dirty_version": int(getattr(self, "_dirty_version", 0)), "data_path": Path(DATA_FILE), "data_exists": dex, "data_payload": dpl, "company_exists": cex, "company_payload": cpl}

    def _rollback_company_transaction(self, tx) -> bool:
        if not isinstance(tx, dict): return False
        self._invalidate_user_cache()
        self.pet_data, self.global_user_data, self.group_profile_overrides = fast_clone_tree((tx["pet_data"], tx["global_user_data"], tx["group_profile_overrides"]))
        self.company_data, self._company_committed_snapshot = fast_clone(tx["company_data"]), fast_clone(tx.get("company_committed_snapshot", tx["company_data"]))
        self._pending_cleanups, self._dirty, self._dirty_version = fast_clone(tx.get("pending_cleanups", {})), bool(tx["dirty"]), int(tx["dirty_version"])
        ok1 = self._restore_transaction_file(tx.get("data_path", DATA_FILE), "yaml", tx["data_exists"], tx["data_payload"])
        ok2 = self._restore_transaction_file(getattr(self, "COMPANY_FILE", None), "json", tx["company_exists"], tx["company_payload"])
        if not ok1 or not ok2: self._mark_fail_closed("company"); return False
        return True

    def _finish_company_transaction(self, tx, ds: bool, cs: bool) -> bool:
        if ds and cs: return True
        self._rollback_company_transaction(tx); return False

    def _company_relationship_exists(self, group_id: str, boss_id: str, user_id: Optional[str] = None) -> bool:
        gid, bid = str(group_id), str(boss_id); comp = self._get_company(gid, bid)
        if not isinstance(comp, dict) or str(comp.get("boss_id", bid)) != bid or user_id is None: return False
        uid, ms = str(user_id), comp.get("members", [])
        return uid == bid or (isinstance(ms, list) and uid in {str(v) for v in ms})

    def _set_user_company_boss(self, group_id: str, user_data: Dict, boss_id: Optional[str]) -> None:
        m = user_data.get("company_boss_by_group")
        if not isinstance(m, dict): m = user_data["company_boss_by_group"] = {}
        gid = str(group_id)
        if boss_id: m[gid] = user_data["company_boss_id"] = str(boss_id)
        else: m.pop(gid, None); user_data["company_boss_id"] = None

    def _record_company_ambiguity(self, group_id: str, user_id: str, boss_id: str) -> None:
        it = {"group_id": str(group_id), "user_id": str(user_id), "legacy_boss_id": str(boss_id)}
        if it not in self._company_migration_ambiguities: self._company_migration_ambiguities.append(it)

    def _migrate_company_boss_mappings(self) -> None:
        chg = False
        for gid, _, uid, ud in self._iter_active_group_users():
            if not isinstance(ud.get("company_boss_by_group"), dict): ud["company_boss_by_group"], chg = {}, True
            leg = ud.get("company_boss_id")
            if leg and self._company_relationship_exists(gid, str(leg), uid):
                if ud["company_boss_by_group"].get(gid) != str(leg) or ud.get("company_boss_id") != str(leg):
                    ud["company_boss_by_group"][gid] = ud["company_boss_id"] = str(leg); chg = True
                if self._group_profile_mode(gid) != "cleared" and isinstance((gu := self.global_user_data.get(uid)), dict):
                    m = gu.get("company_boss_by_group")
                    if not isinstance(m, dict): m, chg = gu.setdefault("company_boss_by_group", {}), True
                    if m.get(gid) != str(leg): m[gid], chg = str(leg), True
            elif leg: self._record_company_ambiguity(gid, uid, str(leg))
        for ud in self.global_user_data.values():
            if isinstance(ud, dict) and not isinstance(ud.get("company_boss_by_group"), dict): ud["company_boss_by_group"], chg = {}, True
        if chg: self._mark_dirty()

    def company_migration_dry_run(self, *, production: bool = False) -> Dict[str, object]:
        res = {"schema_version": COMPANY_DATA_SCHEMA_VERSION, "ambiguities": fast_clone(self._company_migration_ambiguities), "ambiguous_count": len(self._company_migration_ambiguities)}
        if production and res["ambiguous_count"]: raise RuntimeError("company migration has ambiguous legacy relationships")
        return res

    def _get_user_company_boss(self, group_id: str, user_data: Dict, user_id: Optional[str] = None) -> Optional[str]:
        gid = str(group_id)
        if user_id is None and isinstance((gd := self.pet_data.get(gid, {})), dict):
            ms = [str(u) for u, r in gd.items() if r is user_data]
            if len(ms) != 1: ms = [str(u) for u, r in gd.items() if isinstance(r, dict) and r == user_data]
            user_id = ms[0] if len(ms) == 1 else None
        m = user_data.get("company_boss_by_group")
        if isinstance(m, dict) and m.get(gid) and user_id is not None and self._company_relationship_exists(gid, str(m[gid]), user_id): return str(m[gid])
        if (leg := user_data.get("company_boss_id")) and user_id is not None and self._company_relationship_exists(gid, str(leg), user_id):
            self._set_user_company_boss(gid, user_data, str(leg)); return str(leg)
        if leg: self._record_company_ambiguity(gid, str(user_id or ""), str(leg))
        return None

    def _get_company(self, group_id: str, boss_id: str) -> Optional[Dict]:
        gid, bid = str(group_id), str(boss_id)
        if (d := (self.company_data.get(gid) or {}).get(bid)) is not None: return d
        rg = next((v for k, v in self.company_data.items() if str(k) == gid), {})
        return next((c for k, c in rg.items() if str(k) == bid), None) if isinstance(rg, dict) else None

    def _build_company_daily_settlement_plan(self, boss_id: str, company: Dict) -> Dict:
        level = max(1, min(COMPANY_MAX_LEVEL, int(company.get("level", 1))))
        members = company.get("members", [])
        if boss_id not in members: members = [boss_id] + [m for m in members if m != boss_id]
        emp = max(0, len(members) - 1)
        return {"name": company.get("name", "未命名公司"), "members": members, "members_changed": members != company.get("members", []), "employee_count": emp, "tax": level * COMPANY_DAILY_TAX_BASE, "income": emp * level * COMPANY_INCOME_PER_EMPLOYEE_PER_LEVEL, "salary_total": emp * COMPANY_SALARY_PER_EMPLOYEE}

    def _settle_company_daily(self, group_id: str) -> List[str]:
        today, groups = datetime.now().strftime("%Y-%m-%d"), self.company_data.get(group_id, {})
        if not groups: return []
        fail_msg = ["❌ 公司数据暂时无法保存，本次结算未执行。"]
        tx = self._begin_company_transaction()
        if tx is None: return fail_msg
        messages, to_remove = [], []
        for boss_id, company in list(groups.items()):
            if company.get("last_settle_date", "") == today: continue
            company["last_settle_date"] = today
            plan = self._build_company_daily_settlement_plan(boss_id, company)
            name, members, emp_cnt, tax, income, salary_total = plan["name"], plan["members"], plan["employee_count"], plan["tax"], plan["income"], plan["salary_total"]
            if plan["members_changed"]: company["members"] = members
            boss_data = self._get_user_data(group_id, boss_id); boss_coins = int(boss_data.get("coins", 0) or 0)
            boss_data["coins"] = boss_coins - tax + income
            self._save_user_data(group_id, boss_id, boss_data)
            messages.append(f"📊 【{name}】今日：税收 -{tax}，老板收入 +{income}（{emp_cnt} 名员工），余额已更新。")
            if boss_data["coins"] < salary_total:
                countdown = int(company.get("bankruptcy_countdown", 0)) + 1; company["bankruptcy_countdown"] = countdown
                messages.append(f"⚠️ 【{name}】老板资金不足，无法发放今日工资！破产倒计时 {countdown}/{COMPANY_BANKRUPTCY_DAYS} 天。")
                if countdown >= COMPANY_BANKRUPTCY_DAYS:
                    for uid in members:
                        u = self._get_user_data(group_id, uid); self._set_user_company_boss(group_id, u, None); u["company_boss_id"] = None
                        self._save_user_data(group_id, uid, u)
                    to_remove.append(boss_id); messages.append(f"💀 【{name}】连续 {COMPANY_BANKRUPTCY_DAYS} 天无法发工资，公司已破产解散。")
                if not self._save_company_data(): self._rollback_company_transaction(tx); return fail_msg
                continue
            company["bankruptcy_countdown"] = 0; company["paused_reason"] = ""
            for uid in members:
                if uid == boss_id: continue
                ud = self._get_user_data(group_id, uid); ud["coins"] = int(ud.get("coins", 0) or 0) + COMPANY_SALARY_PER_EMPLOYEE
                self._save_user_data(group_id, uid, ud)
            boss_data["coins"] = int(boss_data.get("coins", 0) or 0) - salary_total
            self._save_user_data(group_id, boss_id, boss_data)
            messages.append(f"💰 【{name}】已发放工资：每位员工 {COMPANY_SALARY_PER_EMPLOYEE} 金币，共 {emp_cnt} 人。")
            if not self._save_company_data(): self._rollback_company_transaction(tx); return fail_msg
        for boss_id in to_remove: self.company_data.get(group_id, {}).pop(boss_id, None)
        if not self._save_company_data(): self._rollback_company_transaction(tx); return fail_msg
        try: ds = bool(self._save_data()); cs = bool(self._save_company_data()) if ds else False
        except Exception: ds = cs = False
        return messages if self._finish_company_transaction(tx, ds, cs) else fail_msg

    def _replenish_casino_bankroll_if_zero(self):
        now, prev = int(time.time()), getattr(self, "_last_casino_replenish_time", 0)
        if now - prev < 3600 or (amt := int(self.config.get("casino_bankroll_replenish_per_hour", 1000))) <= 0: return
        pd, pc, rep = fast_clone(getattr(self, "_casino_data", {})), fast_clone(getattr(self, "_casino_committed_snapshot", getattr(self, "_casino_data", {}))), 0
        for rg in self.pet_data:
            gid = str(rg)
            if not gid.startswith("_") and self.casino_manager.get_house_bankroll(gid) == 0:
                self.casino_manager.add_house_bankroll(gid, amt); self.casino_manager.set_last_replenish_amount(gid, amt); rep += 1
        if rep > 0:
            if self._save_casino_data(): self._last_casino_replenish_time = now; return True
            if isinstance(getattr(self, "_casino_data", None), dict): self._casino_data.clear(); self._casino_data.update(fast_clone(pd))
            else: self._casino_data = fast_clone(pd)
            if getattr(self, "casino_manager", None) is not None: self.casino_manager.data = self._casino_data
            self._casino_committed_snapshot, self._last_casino_replenish_time, self._dirty = pc, prev, True; return False
        self._last_casino_replenish_time = now; return True

    def _load_world_news(self) -> Dict: return self._load_json_substore("world_news", getattr(self, "WORLD_NEWS_FILE", None), "world_news")[0]

    def _save_world_news(self):
        path = getattr(self, "WORLD_NEWS_FILE", None)
        if not path or getattr(self, "_file_load_failed", {}).get("world_news"): return False
        try: self._backup_json_substore(path, "world_news"); atomic_write_json(path, self._world_news); return True
        except Exception as e: logger.error(f"[宠物市场] 世界新闻保存失败: {e}"); return False

    def _check_and_trigger_world_news(self) -> Optional[Dict]:
        now = int(time.time())
        if self._world_news.get("until_ts", 0) > 0 and now >= self._world_news["until_ts"]:
            self._world_news = {}
            if not getattr(self, "_defer_world_news_persistence", False): self._save_world_news()
        if self._world_news.get("active_id"): return self._world_news
        for n in WORLD_NEWS:
            if random.random() < n.get("prob", 0):
                self._world_news = {"active_id": n["id"], "message": n["message"], "until_ts": now + n.get("duration_hours", 1) * 3600, "effects": n.get("effects", {})}
                if not getattr(self, "_defer_world_news_persistence", False): self._save_world_news()
                return self._world_news
        return None

    def _get_world_news_effects(self) -> Dict:
        n = self._check_and_trigger_world_news(); return n.get("effects", {}) if n else {}

    async def _send_private_notify(self, event, user_id: str, message: str):
        try:
            if api := getattr(getattr(event, "bot", None), "api", None): await api.call_action("send_private_msg", user_id=int(user_id), message=message)
        except Exception as e: logger.debug(f"[宠物市场] 私聊通知失败 (user={user_id}): {e}")

    def _get_user_fast_cache(self) -> Dict:
        if (c := getattr(self, "_user_fast_cache", None)) is None: c = self._user_fast_cache = {}
        return c

    def _put_user_cache(self, gid: str, uid: str, entry: Tuple) -> None:
        self._get_user_fast_cache()[(gid, uid)] = entry
        if (idx := getattr(self, "_user_cache_by_uid", None)) is None: idx = self._user_cache_by_uid = {}
        if (b := idx.get(uid)) is None: idx[uid] = {gid}
        else: b.add(gid)

    def _invalidate_user_cache(self, group_id: Optional[str] = None, user_id: Optional[str] = None) -> None:
        cache = getattr(self, "_user_fast_cache", None); idx = getattr(self, "_user_cache_by_uid", None)
        if not cache: return
        if group_id is None and user_id is None:
            cache.clear()
            if idx: idx.clear()
        elif group_id is not None and user_id is not None:
            g, u = str(group_id), str(user_id); cache.pop((g, u), None)
            if idx and (b := idx.get(u)): b.discard(g)
        elif user_id is not None:
            u = str(user_id)
            if idx is not None:
                if b := idx.pop(u, None):
                    for g in b: cache.pop((g, u), None)
            else:
                for k in [k for k in cache if k[1] == u]: cache.pop(k, None)
        else:
            g = str(group_id)
            for k in [k for k in cache if k[0] == g]:
                cache.pop(k, None)
                if idx and (b := idx.get(k[1])): b.discard(g)

    def _merge_user_profiles(self, base: Dict, incoming: Dict) -> Dict:
        if not isinstance(base, dict): return fast_clone(incoming) if isinstance(incoming, dict) else {}
        if not isinstance(incoming, dict): return fast_clone(base)
        pri, sec = (incoming, base) if max(0, _safe_int(incoming.get("last_active", 0))) > max(0, _safe_int(base.get("last_active", 0))) else (base, incoming)
        m = fast_clone(pri)
        for k in _MERGE_LIST_KEYS:
            l, r = m.get(k, []), sec.get(k, [])
            if isinstance(l, list) and isinstance(r, list) and r:
                seen, comb = set(), []
                for it in l + fast_clone(r):
                    mk = json.dumps(it, ensure_ascii=False, sort_keys=True) if isinstance(it, (dict, list)) else str(it)
                    if mk not in seen: seen.add(mk); comb.append(it)
                m[k] = comb
        if isinstance(m.get("cooldowns"), dict) and isinstance(sec.get("cooldowns"), dict):
            for k, v in sec["cooldowns"].items(): m["cooldowns"][k] = max(0, _safe_int(m["cooldowns"].get(k, 0)), _safe_int(v))
        if isinstance(m.get("company_boss_by_group"), dict) and isinstance(sec.get("company_boss_by_group"), dict):
            for gid, bid in sec["company_boss_by_group"].items(): m["company_boss_by_group"].setdefault(str(gid), str(bid))
        return m

    def _bind_group_user(self, group_id: str, user_id: str, user_data: Dict):
        if isinstance((g := self.pet_data.setdefault(str(group_id), {})), dict): g[str(user_id)] = user_data

    def _group_profile_mode(self, group_id: str) -> str:
        ovm = getattr(self, "group_profile_overrides", None)
        if not isinstance(ovm, dict): self.group_profile_overrides = ovm = {}
        ov = ovm.get(str(group_id))
        return str(ov.get("mode", "normal")) if isinstance(ov, dict) else "normal"

    def _group_profile_users(self, group_id: str) -> Dict:
        gid = str(group_id); ovm = getattr(self, "group_profile_overrides", None)
        if not isinstance(ovm, dict): self.group_profile_overrides = ovm = {}
        if not isinstance((ov := ovm.get(gid)), dict): ov = ovm[gid] = {"mode": "normal"}
        if not isinstance((u := ov.get("users")), dict): u = ov["users"] = {}
        return u

    def _set_group_profile_cleared(self, group_id: str, *, tombstone: Optional[Dict] = None) -> None:
        gid = str(group_id); ovm = getattr(self, "group_profile_overrides", None)
        if not isinstance(ovm, dict): self.group_profile_overrides = ovm = {}
        if not isinstance((ov := ovm.get(gid)), dict): ov = ovm[gid] = {}
        ov.update(mode="cleared", cleared_at=int(time.time()), users={})
        if tombstone is not None: ov["tombstone"] = fast_clone(tombstone)
        self._discard_group_profile_mirror(gid)

    def _fresh_user_profile(self) -> Dict:
        now = int(time.time())
        u = {"schema_version": USER_SCHEMA_VERSION, "coins": INITIAL_COINS, "value": 100, "pets": [], "master": "", "nickname": "", "initialized": True, "last_active": now, "work_profile": self._default_work_profile()}
        migrate_user_data_schema(u, now_ts=now, initial_coins=INITIAL_COINS, default_work_profile=self._default_work_profile, random_choice=random.choice, pet_trait_ids=PET_TRAIT_IDS, pet_mood_ids=PET_MOOD_IDS, pet_specialty_ids=PET_SPECIALTY_IDS)
        self._ensure_career_profile(u); self._ensure_work_profile(u); return u

    def _notification_key(self, user_id: str) -> str: return str(user_id)

    def _get_group_informants(self, officer_data: Dict, group_id: str, ensure: bool = False) -> Dict:
        bg = officer_data.get("informants_by_group"); bg = bg if isinstance(bg, dict) else {}
        if (leg := officer_data.get("informants")) and isinstance(leg, dict) and group_id not in bg: bg[group_id] = fast_clone(leg)
        raw_grp = bg.get(group_id)
        if not isinstance(raw_grp, dict):
            raw_grp = {}
            if ensure or group_id in bg: bg[group_id] = raw_grp
        elif any(not isinstance(v, dict) for v in raw_grp.values()):
            raw_grp = bg[group_id] = {str(k): v for k, v in raw_grp.items() if isinstance(v, dict)}
        elif ensure:
            bg.setdefault(group_id, raw_grp)
        officer_data["informants_by_group"] = bg; return raw_grp

    def _normalize_global_user_storage(self):
        self._invalidate_user_cache(); norm: Dict[str, Dict] = {}
        for rg, gd in list(self.pet_data.items()):
            gid = str(rg)
            if gid != rg: self.pet_data[gid] = self.pet_data.pop(rg)
            if not isinstance(gd, dict): self.pet_data[gid] = {}; continue
            if self._group_profile_mode(gid) == "cleared":
                for u, ud in list(gd.items()):
                    if not str(u).startswith("_") and isinstance(ud, dict): normalize_user_containers(ud)
                continue
            for ru, ud in list(gd.items()):
                uid = str(ru)
                if uid != ru: gd[uid] = gd.pop(ru)
                if not uid.startswith("_") and isinstance(ud, dict): norm[uid] = self._merge_user_profiles(norm.get(uid, {}), ud)
        for ru, ud in list(self.global_user_data.items()):
            uid = str(ru)
            if uid != ru: self.global_user_data[uid] = self.global_user_data.pop(ru)
            if isinstance(ud, dict): norm[uid] = self._merge_user_profiles(norm.get(uid, {}), ud)
        self.global_user_data = norm
        for gid, gd in list(self.pet_data.items()):
            if isinstance(gd, dict) and self._group_profile_mode(gid) != "cleared":
                for u in list(gd):
                    if not str(u).startswith("_") and str(u) in self.global_user_data: gd[str(u)] = self.global_user_data[str(u)]

    def _get_user_data(self, group_id: str, user_id: str) -> Dict:
        self._require_data_available(); group_id, user_id = str(group_id), str(user_id)
        group_data = self.pet_data.get(group_id)
        if not isinstance(group_data, dict): group_data = self.pet_data[group_id] = {}
        global_data = self.global_user_data
        if not isinstance(global_data, dict): global_data = self.global_user_data = {}
        is_cleared = self._group_profile_mode(group_id) == "cleared"
        group_user, global_user = group_data.get(user_id), global_data.get(user_id)
        cache, ckey = self._get_user_fast_cache(), (group_id, user_id)
        if not is_cleared and type(global_user) is dict and type(group_user) is dict:
            cached = cache.get(ckey)
            if cached is not None and cached[0] == id(global_user) and cached[1] == id(group_user) and global_user.get("schema_version") == USER_SCHEMA_VERSION and (cached[2] == 0 or int(time.time()) < cached[2]):
                return global_user
        if global_user is not None and not isinstance(global_user, dict): global_data.pop(user_id, None); global_user = None
        if is_cleared and not isinstance(group_user, dict):
            lu = self._fresh_user_profile(); group_data[user_id] = lu
            self._group_profile_users(group_id)[user_id] = fast_clone(lu); self._mark_dirty(); return lu
        now_ts = int(time.time())
        if isinstance(global_user, dict) or isinstance(group_user, dict):
            if is_cleared: user = fast_clone(group_user or self._fresh_user_profile())
            elif isinstance(group_user, dict) and isinstance(global_user, dict): user = fast_clone(global_user) if group_user is global_user else self._merge_user_profiles(global_user, group_user)
            else: user = fast_clone(global_user if isinstance(global_user, dict) else group_user)
            user_before_migration = copy.deepcopy(user)
            migrate_user_data_schema(user, now_ts=now_ts, initial_coins=INITIAL_COINS, default_work_profile=self._default_work_profile, random_choice=random.choice, pet_trait_ids=PET_TRAIT_IDS, pet_mood_ids=PET_MOOD_IDS, pet_specialty_ids=PET_SPECIALTY_IDS)
            portfolio = self._ensure_mansion_portfolio(user)
            for mkey, st in list(portfolio.items()):
                if st.get("mortgaged") and _safe_int(st.get("mortgage_until", 0)) < now_ts: portfolio.pop(mkey, None)
            self._ensure_mansion_portfolio(user)
            self._ensure_career_profile(user); self._ensure_work_profile(user)
            if user != user_before_migration:
                self._mark_dirty()
            if is_cleared:
                self._bind_group_user(group_id, user_id, user); self._group_profile_users(group_id)[user_id] = fast_clone(user); return user
            global_data[user_id] = user; self._bind_group_user(group_id, user_id, user)
            self._put_user_cache(group_id, user_id, (id(user), id(user), _next_mansion_expiry(user)))
            return user
        if user_id not in global_data:
            new_user = {"schema_version": USER_SCHEMA_VERSION, "coins": INITIAL_COINS, "value": 100}
            migrate_user_data_schema(new_user, now_ts=now_ts, initial_coins=INITIAL_COINS, default_work_profile=self._default_work_profile, random_choice=random.choice, pet_trait_ids=PET_TRAIT_IDS, pet_mood_ids=PET_MOOD_IDS, pet_specialty_ids=PET_SPECIALTY_IDS)
            self._ensure_career_profile(new_user); self._ensure_work_profile(new_user)
            global_data[user_id] = new_user; self._bind_group_user(group_id, user_id, new_user)
            self._put_user_cache(group_id, user_id, (id(new_user), id(new_user), 0)); self._mark_dirty()
        if is_cleared:
            lu = fast_clone(global_data[user_id]); group_data[user_id] = lu
            self._group_profile_users(group_id)[user_id] = fast_clone(lu); self._mark_dirty(); return lu
        return global_data[user_id]

    def _mark_dirty(self):
        self._dirty = True; self._dirty_version += 1

    def _save_user_data(self, group_id: str, user_id: str, data: Dict):
        self._require_data_available()
        group_id, user_id = str(group_id), str(user_id)
        if type(data) is not dict and not isinstance(data, dict): raise TypeError("user data must be a dict")
        normalize_user_containers(data)
        data["last_active"] = int(time.time())
        ovm = getattr(self, "group_profile_overrides", None)
        if ovm and self._group_profile_mode(group_id) == "cleared":
            cloned = fast_clone(data)
            self._bind_group_user(group_id, user_id, cloned)
            self._group_profile_users(group_id)[user_id] = fast_clone(data)
            self._invalidate_user_cache(group_id, user_id)
        else:
            prev = self.global_user_data.get(user_id)
            if data is prev:
                saved = data
                grp = self.pet_data.get(group_id)
                if type(grp) is dict: grp[user_id] = saved
                else: self._bind_group_user(group_id, user_id, saved)
                if saved.get("schema_version") == USER_SCHEMA_VERSION:
                    entry = (id(saved), id(saved), _next_mansion_expiry(saved))
                    cache = self._get_user_fast_cache(); idx = getattr(self, "_user_cache_by_uid", None)
                    if idx and (gset := idx.get(user_id)):
                        for g in gset: cache[(g, user_id)] = entry
                    self._put_user_cache(group_id, user_id, entry)
                else:
                    self._invalidate_user_cache(user_id=user_id)
            else:
                saved = fast_clone(data); self.global_user_data[user_id] = saved
                grp = self.pet_data.get(group_id)
                if type(grp) is dict: grp[user_id] = saved
                else: self._bind_group_user(group_id, user_id, saved)
                self._invalidate_user_cache(user_id=user_id)
                if saved.get("schema_version") == USER_SCHEMA_VERSION:
                    self._put_user_cache(group_id, user_id, (id(saved), id(saved), _next_mansion_expiry(saved)))
        self._mark_dirty()
        self._check_value_zero_and_unlock(data, group_id, user_id)

    def _get_pets_in_group(self, group_id: str) -> Dict:
        gd = self.pet_data.get(str(group_id), {})
        if not isinstance(gd, dict): return {}
        return {str(u): d for u, d in gd.items() if not str(u).startswith("_") and isinstance(d, dict)}

    def _get_user_pets(self, user_data: Dict) -> List[str]:
        if not isinstance(user_data, dict): return []
        pets = user_data.get("pets")
        if not isinstance(pets, list): user_data["pets"] = []; return []
        if not pets or all(type(p) is str and p for p in pets): return pets
        norm = [str(p) for p in pets if isinstance(p, (str, int)) and str(p)]
        if norm != pets: user_data["pets"] = norm
        return norm

    def _get_user_pet_equipment(self, user_data: Dict) -> Dict:
        if not isinstance(user_data, dict): return {}
        if not isinstance((eq := user_data.get("pet_equipment")), dict): eq = user_data["pet_equipment"] = {}
        return eq

    def _get_user_bond_map(self, user_data: Dict) -> Dict:
        if not isinstance(user_data, dict): return {}
        if not isinstance((bm := user_data.get("bond_map")), dict): bm = user_data["bond_map"] = {}
        return bm

    def _remove_user_data(self, group_id: str, user_id: str):
        gid, uid = str(group_id), str(user_id); self._invalidate_user_cache(user_id=uid)
        for rg, g in self.pet_data.items():
            if str(rg) == gid and isinstance(g, dict):
                for ru in [k for k in g if str(k) == uid]: g.pop(ru, None)
        ovm = getattr(self, "group_profile_overrides", {})
        ov = next((v for rk, v in ovm.items() if str(rk) == gid and isinstance(v, dict)), None) if isinstance(ovm, dict) else None
        lu = ov.get("users") if isinstance(ov, dict) else None
        is_local = isinstance(ov, dict) and (str(ov.get("mode", "normal")) == "cleared" or isinstance(lu, dict))
        if is_local and isinstance(lu, dict):
            for ru in [k for k in lu if str(k) == uid]: lu.pop(ru, None)
        if not is_local and not any(isinstance(gd, dict) and any(str(k) == uid for k in gd) for og, gd in self.pet_data.items() if str(og) != gid and self._group_profile_mode(str(og)) != "cleared"):
            self.global_user_data.pop(uid, None)
        self._mark_dirty()
