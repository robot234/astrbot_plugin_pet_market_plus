"""Financial market simulator (stocks, funds, crypto, circuit breakers, delisting)."""
import math
import random
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Dict, Optional

from astrbot.api import logger

from .runtime_bridge import (
    LOAD_MISSING,
    LOAD_RECOVERED,
    LOAD_UNRECOVERABLE,
    LOAD_VALID,
    atomic_write_json,
    copy_to_unique_backup,
    fast_clone,
    load_state_with_backups,
    rotate_backups,
)

# (code, name, type, base_price, volatility, drift, desc)
_DEFAULT_INSTRUMENT_SPECS = (
    ("F101", "国债逆回购", "fund", 1.0, 0.001, 0.00005, "几乎无风险，收益如止水"),
    ("F102", "稳健债基A", "fund", 1.1, 0.002, 0.00008, "主投债券，稳稳的幸福"),
    ("F103", "沪深300ETF", "fund", 3.5, 0.010, 0.00012, "跟随大盘，长期投资首选"),
    ("F104", "纳指科技基", "fund", 2.8, 0.015, 0.00015, "聚焦海外科技，波动稍大"),
    ("S201", "橘猫科技", "stock", 25.0, 0.12, 0.0001, "互联网巨头，业绩优良"),
    ("S202", "汪汪半导体", "stock", 45.0, 0.18, 0.0, "国产芯片之光，受周期影响"),
    ("S203", "锦鲤酒业", "stock", 120.0, 0.08, 0.0001, "高端酱香型，永远的神"),
    ("S204", "治愈生物", "stock", 30.0, 0.10, 0.0, "创新药企，研发风险较高"),
    ("S205", "阿柴重工", "stock", 12.0, 0.06, 0.0, "基建狂魔，低估值高分红"),
    ("S206", "二哈新能源", "stock", 18.0, 0.15, 0.0, "光伏锂电，大起大落"),
    ("S207", "幻影传媒", "stock", 9.0, 0.20, 0.0, "短剧游戏概念，妖股体质"),
    ("C301", "比特币 BTC", "crypto", 60000.0, 0.25, 0.0003, "数字黄金，相对抗跌"),
    ("C302", "以太坊 ETH", "crypto", 3000.0, 0.30, 0.0003, "智能合约之王，应用广泛"),
    ("C303", "狗狗币 DOGE", "crypto", 1.0, 0.45, 0.0, "Meme币鼻祖，马斯克带货"),
    ("C304", "笑脸币 SLILE", "crypto", 0.5, 0.80, 0.0, "土狗项目，归零或百倍"),
)


def _num(val, fallback: float, lo: Optional[float] = None) -> float:
    try:
        v = float(val)
        if not math.isfinite(v):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        v = float(fallback)
    return max(lo, v) if lo is not None else v


def _nonneg_int(val) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


class MarketManager:
    def __init__(self, data_file: Path, config: Optional[Mapping] = None, config_provider=None):
        self.data_file = data_file
        self._config_provider = config_provider
        self.config = dict(config) if isinstance(config, Mapping) else {}
        self._load_status = LOAD_MISSING
        self._load_failed = False
        self.market_data = {"last_update": 0, "instruments": {}}
        self.default_instruments = {
            c: {"name": n, "type": t, "base_price": p, "volatility": v, "drift": dr, "desc": d}
            for c, n, t, p, v, dr, d in _DEFAULT_INSTRUMENT_SPECS
        }
        self.refresh_config(config)
        self._load_market()
        self._market_committed_snapshot = fast_clone(self.market_data)
        self._signal_biases: Dict[str, Dict[str, float]] = {}

    def register_signal_bias(self, code: str, direction: str, strength: float = 0.02) -> None:
        if not code:
            return
        sign = 1.0 if direction in ("up", "涨", "bull", "+") else (-1.0 if direction in ("down", "跌", "bear", "-") else 0.0)
        if sign == 0.0:
            return
        mag = max(0.015, min(0.03, abs(float(strength or 0.02))))
        self._signal_biases[str(code)] = {"delta": sign * mag}

    def refresh_config(self, config: Optional[Mapping] = None) -> Dict:
        cand = config
        if cand is None and callable(self._config_provider):
            try:
                cand = self._config_provider()
            except Exception:
                cand = None
        if isinstance(cand, Mapping):
            self.config = dict(cand)
        elif not isinstance(self.config, dict):
            self.config = {}
        return self.config

    @staticmethod
    def _valid_payload(value) -> bool:
        if not isinstance(value, dict):
            return False
        inst = value.get("instruments")
        return "instruments" not in value or (isinstance(inst, dict) and all(isinstance(v, dict) for v in inst.values()))

    def _load_market(self):
        self.refresh_config()
        res = load_state_with_backups(
            self.data_file, kind="json", default={},
            backup_directory=self.data_file.parent / "backups",
            backup_pattern="market_data_*.json", validator=self._valid_payload,
        )
        self._load_status = res.status
        if res.status == LOAD_UNRECOVERABLE:
            self._load_failed = True
            logger.error(f"加载市场数据不可恢复，拒绝初始化空文件：{self.data_file}")
            return
        if res.status in (LOAD_VALID, LOAD_RECOVERED):
            if res.status == LOAD_RECOVERED:
                try:
                    atomic_write_json(self.data_file, res.value)
                except Exception as exc:
                    self._load_failed = True
                    logger.error(f"市场数据备份恢复写回失败，拒绝继续运行：{exc}")
                    return
            self.market_data.update(res.value)
            if not isinstance(self.market_data.get("instruments"), dict):
                self._load_failed = True
                logger.error(f"市场数据结构无效，拒绝覆盖：{self.data_file}")
                return
            self.market_data["instruments"] = {
                str(c): self._normalize_instrument(str(c), raw)
                for c, raw in self.market_data["instruments"].items() if isinstance(raw, dict)
            }
            for code, info in self.default_instruments.items():
                if code not in self.market_data["instruments"]:
                    self._init_instrument(code, info)
            return
        self._init_market()

    def _init_market(self):
        self.market_data["last_update"] = int(time.time())
        self.market_data["instruments"] = {}
        for code, info in self.default_instruments.items():
            self._init_instrument(code, info)
        if not self.save_market():
            self._load_failed = True

    def _init_instrument(self, code, info):
        p = info["base_price"]
        self.market_data["instruments"][code] = {
            "name": info["name"], "type": info["type"], "current_price": p, "price_history": [p] * 10,
            "change_24h": 0.0, "desc": info["desc"], "status": "normal", "suspend_until": 0,
            "delist_until": 0, "low_price_counter": 0, "last_risk_action_ts": 0,
            "daily_open_price": p, "last_day_ts": 0,
        }

    def _normalize_instrument(self, code: str, data: Dict) -> Dict:
        d = self.default_instruments.get(code, {})
        cur = _num(data.get("current_price"), d.get("base_price", 1.0), 0.0001)
        hist = [_num(v, cur, 0.0001) for v in (data.get("price_history") if isinstance(data.get("price_history"), list) else [])]
        status = str(data.get("status", "normal"))
        return {
            **data,
            "name": str(data.get("name") or d.get("name") or code),
            "type": str(data.get("type") or d.get("type") or "stock"),
            "current_price": cur,
            "price_history": hist or [cur] * 10,
            "change_24h": _num(data.get("change_24h"), 0.0),
            "desc": str(data.get("desc") or d.get("desc") or ""),
            "status": status if status in {"normal", "suspended", "delisted"} else "normal",
            "suspend_until": _nonneg_int(data.get("suspend_until")),
            "delist_until": _nonneg_int(data.get("delist_until")),
            "low_price_counter": _nonneg_int(data.get("low_price_counter")),
            "last_risk_action_ts": _nonneg_int(data.get("last_risk_action_ts")),
            "daily_open_price": _num(data.get("daily_open_price"), cur, 0.0001),
            "last_day_ts": _nonneg_int(data.get("last_day_ts")),
        }

    def save_market(self):
        self.refresh_config()
        if self._load_failed or not self._valid_payload(self.market_data) or not isinstance(self.market_data.get("instruments"), dict):
            self._restore_committed_market_data()
            return False
        try:
            backup_dir = self.data_file.parent / "backups"
            if self.data_file.exists():
                copy_to_unique_backup(self.data_file, backup_dir, "market_data", ".json")
                rotate_backups(backup_dir, "market_data_*.json", int(self.config.get("backup_keep_count", 20)))
            atomic_write_json(self.data_file, self.market_data)
            self._market_committed_snapshot = fast_clone(self.market_data)
            return True
        except Exception as e:
            logger.error(f"保存市场数据失败: {e}")
            self._restore_committed_market_data()
            return False

    def _restore_committed_market_data(self):
        committed = getattr(self, "_market_committed_snapshot", None)
        if isinstance(committed, dict):
            self.market_data = fast_clone(committed)

    def _step_price(self, data: Dict, default: Dict, itype: str, cfg: Dict, code: str = "") -> float:
        vol, drift = default.get("volatility", 0.05), default.get("drift", 0.0)
        delta = max(min(drift + random.gauss(0, 1) * vol, vol * 2), -vol * 2)
        sb = getattr(self, "_signal_biases", {}).pop(code, None) if code else None
        if isinstance(sb, dict):
            delta += float(sb.get("delta", 0.0) or 0.0)
        new_price = data["current_price"] * (1 + delta)
        dopen = float(data.get("daily_open_price", data["current_price"]))
        up = float(cfg.get(f"market_{itype}_daily_up_limit", 0) or 0)
        down = float(cfg.get(f"market_{itype}_daily_down_limit", 0) or 0)
        if up > 0:
            new_price = min(new_price, dopen * (1 + up))
        if down > 0:
            new_price = max(new_price, dopen * (1 - down))
        return new_price

    @staticmethod
    def _reset_flat(data: Dict, price: float, status: str = "normal") -> None:
        data.update({"status": status, "price_history": [price] * 10, "change_24h": 0.0, "low_price_counter": 0})

    def update_market(self):
        self.refresh_config()
        prev = fast_clone(self.market_data)
        instruments = self.market_data["instruments"]
        cfg = self.config if isinstance(self.config, dict) else {}
        now_ts = int(time.time())
        today_start = (now_ts // 86400) * 86400
        relist_hours = int(cfg.get("market_relist_hours", 24))
        low_ratio = float(cfg.get("market_low_price_threshold_ratio", 0.4) or 0.4)
        ext_ratio = float(cfg.get("market_extreme_low_price_threshold_ratio", 0.2) or 0.2)
        susp_trig = int(cfg.get("market_suspend_trigger_count", 20) or 20)
        delist_trig = int(cfg.get("market_delist_trigger_count", 50) or 50)
        susp_prob = float(cfg.get("market_suspend_probability", 0.03) or 0.03)
        delist_prob = float(cfg.get("market_delist_probability", 0.01) or 0.01)
        s_min, s_max = sorted((int(cfg.get("market_suspend_min_hours", 3) or 3), int(cfg.get("market_suspend_max_hours", 12) or 12)))
        s_min = max(1, s_min)
        risk_cd = max(0, int(cfg.get("market_risk_cooldown_hours", 24) or 24)) * 3600

        for raw_code, raw_data in list(instruments.items()):
            if not isinstance(raw_data, dict):
                instruments.pop(raw_code, None)
                continue
            code = str(raw_code)
            data = instruments[code] = self._normalize_instrument(code, raw_data)
            default = self.default_instruments.get(code, {})
            itype = default.get("type", data.get("type", "stock"))

            if data["status"] == "delisted":
                if relist_hours > 0 and now_ts >= data["delist_until"]:
                    self._reset_flat(data, data["current_price"])
                    data["delist_until"] = 0
                else:
                    continue
            if data["status"] == "suspended":
                if now_ts >= data["suspend_until"]:
                    self._reset_flat(data, data["current_price"])
                continue

            if data["last_day_ts"] < today_start:
                data["daily_open_price"], data["last_day_ts"] = data["current_price"], today_start

            old_price = float(data["current_price"])
            new_price = self._step_price(data, default, itype, cfg, code)

            if itype in ("stock", "crypto") and new_price <= 0.1:
                trig = round(max(0.1, new_price), 4)
                self.market_data.setdefault("auto_delist_events", []).append(
                    {"code": code, "type": itype, "trigger_price": trig, "ts": now_ts}
                )
                data["current_price"] = trig
                data["price_history"] = (data["price_history"] + [trig])[-30:]
                data["change_24h"] = (trig - old_price) / old_price if old_price > 0 else 0.0
                continue

            new_price = max(0.1, new_price)
            data["current_price"] = round(new_price, 4)
            data["price_history"] = (data["price_history"] + [data["current_price"]])[-30:]
            data["change_24h"] = (new_price - old_price) / old_price if old_price > 0 else 0.0

            if itype in ("stock", "crypto"):
                base_price = default.get("base_price", old_price)
                data["low_price_counter"] = data["low_price_counter"] + 1 if new_price <= base_price * low_ratio else max(0, data["low_price_counter"] - 1)
                if itype == "crypto" and risk_cd > 0 and data["last_risk_action_ts"] and (now_ts - data["last_risk_action_ts"]) < risk_cd:
                    continue
                if data["low_price_counter"] >= susp_trig and random.random() < susp_prob:
                    data["suspend_until"] = now_ts + random.randint(s_min, s_max) * 3600
                    data["last_risk_action_ts"] = now_ts
                    self._reset_flat(data, data["current_price"], "suspended")
                elif data["low_price_counter"] >= delist_trig and new_price <= base_price * ext_ratio and random.random() < delist_prob:
                    data["status"] = "delisted"
                    data["price_history"] = [data["current_price"]] * 10
                    data["change_24h"] = 0.0
                    data["delist_until"] = now_ts + relist_hours * 3600 if relist_hours > 0 else 0
                    data["last_risk_action_ts"] = now_ts

        self.market_data["last_update"] = int(time.time())
        if getattr(self, "_defer_persistence", False):
            return True
        if not self.save_market():
            self.market_data = prev
            return False
        return True

    def simulate_single_update(self, code: str) -> Optional[str]:
        data = self.market_data["instruments"].get(code)
        if not data or data.get("status") not in ("normal", None):
            return None
        default = self.default_instruments.get(code, {})
        itype = default.get("type", data.get("type", "stock"))
        cfg = self.config if isinstance(self.config, dict) else {}
        new_price = max(0.001 if itype == "crypto" else 0.01, self._step_price(data, default, itype, cfg))
        return "涨" if new_price > data["current_price"] else "跌"

    def get_market_summary(self) -> str:
        lines = ["📊 【金融市场大盘】"]
        grouped = {"fund": [], "stock": [], "crypto": []}
        for code, data in self.market_data["instruments"].items():
            grouped[self.default_instruments.get(code, {}).get("type", "stock")].append((code, data))
        for itype, label in (("fund", "🟢 基金"), ("stock", "🔴 股票"), ("crypto", "⚡ 虚拟币")):
            if not grouped[itype]:
                continue
            lines.append(f"\n{label}:")
            for code, data in grouped[itype]:
                price, chg, st = data.get("current_price", 0.0), data.get("change_24h", 0.0), data.get("status", "normal")
                tag = " [停牌]" if st == "suspended" else (" [退市]" if st == "delisted" else "")
                lines.append(f"  [{code}] {data['name']}{tag}")
                lines.append(
                    f"    现价: {price:.4f} | 状态: 已退市"
                    if st == "delisted"
                    else f"    现价: {price:.4f} | 幅度: {chg:+.2%} {'📈' if chg >= 0 else '📉'}"
                )
        lines.append("\n💡 指令：/买入 [代码] [金额] | /卖出 [代码] [全部/份额]")
        return "\n".join(lines)

    def get_instrument(self, code_or_name: str):
        instruments = self.market_data["instruments"]
        q = code_or_name.strip()
        ql = q.lower()
        for code, data in instruments.items():
            if code.lower() == ql:
                return code, data
        for code, data in instruments.items():
            if q in data["name"]:
                return code, data
        return None, None
