"""Domain-shared helper methods: career, fatigue, medical, parsing, mansions, loans, liquidation."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from functools import lru_cache
import math
import os
from pathlib import Path
import random
import re
import time
from typing import Dict, List, Optional, Tuple, Union

from astrbot.api import logger, star
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At
from astrbot.core.message.message_event_result import MessageChain

from .config_loader import get_config_default
from .constants import *
from .constants import _generated_png_path, _reap_generated_pngs, _setup_matplotlib_chinese_font
from .runtime_bridge import DATA_DIR, fast_clone, main_attr, session_lock_manager

_ALL_CAREER_IDS = frozenset(CAREER_DEFINITIONS) | frozenset(HIDDEN_CAREERS)
_CAREER_RESOURCE_SPEC = tuple((m["key"], int(m.get("cap", 100))) for m in CAREER_RESOURCE_META.values())
_NUM_CAREER_RESOURCES = len(_CAREER_RESOURCE_SPEC)
_CAREER_TITLE_INDEX = {(cid, lv): next((t for ml, t in reversed(ts) if lv >= ml), ts[0][1]) for cid, ts in CAREER_TITLES.items() for lv in range(1, 16)}
_CAREER_STATUS_LABELS: Dict[str, Tuple[str, str]] = {
    "merchant": ("金字招牌", "口碑低迷"), "doctor": ("名医坐镇", "门可罗雀"), "worker": ("季度冲刺", "绩效低迷"),
    "smuggler": ("路线过热", "线路生疏"), "broker": ("明星顾问", "信任危机"), "collector": ("馆藏名家", "眼力失准"),
    "insurance_agent": ("金牌保代", "客源流失"), "tamer": ("万物亲和", "兽缘低迷"), "gambler": ("手气正热", "霉运缠身"),
    "wall_street_wolf": ("资本狂潮", "资金冰点"),
    "phoenix": ("浴火回响", "余烬黯淡"), "beggar_king": ("街头王气", "人情冷暖"), "medical_bankrupt": ("苦尽甘来", "债压难行"),
}
_CAREER_RESOURCE_EFFECTS = {
    "merchant": ((("merchant_stall_bonus", 0.08), ("trade_purchase_discount", 0.05)), (("merchant_trade_rebate", 0.03),), (("merchant_stall_bonus", 0.05), ("trade_purchase_discount", 0.03)), ()),
    "doctor": ((("shift_salary_bonus", 0.06), ("doctor_treat_refund", 0.05)), (("doctor_treat_refund", 0.04), ("shift_salary_bonus", 0.03)), (), ()),
    "worker": ((("shift_salary_bonus", 0.07), ("work_fatigue_reduce", 0.08), ("shift_attendance_bonus", 0.1)), (("shift_overtime_bonus", 0.15), ("worker_burnout_risk", 0.12)), (("work_fatigue_reduce", 0.04),), ()),
    "smuggler": ((("smuggle_success_bonus", 0.05), ("smuggle_trade_detection_reduce", 0.12), ("smuggle_black_market_discount", 0.06)), (("smuggle_profit_bonus", 0.04), ("smuggle_pressure_risk", 0.1)), (("smuggle_success_bonus", 0.03),), ()),
    "broker": ((("invest_return_bonus", 0.08), ("shift_salary_bonus", 0.05)), (), (("invest_return_bonus", 0.03),), (("invest_fee_mult", 0.78, 0.12),)),
    "collector": ((("gem_stone_gold_bonus", 0.08), ("gem_stone_item_bonus", 0.06), ("merchant_stall_bonus", 0.04)), (), (("gem_stone_gold_bonus", 0.03),), ()),
    "insurance_agent": ((("insurance_sale_discount", 0.08), ("insurance_sale_rebate", 0.05), ("shift_salary_bonus", 0.04)), (), (("insurance_sale_discount", 0.03),), ()),
    "tamer": ((("pet_escape_bonus", 0.06), ("train_loss_reduce", 0.08), ("work_fit_bonus", 0.03)), (("pet_fatigue_reduce", 0.06),), (), ()),
    "gambler": ((("casino_odds_bonus", 0.05), ("work_fit_bonus", 0.02)), (), (("casino_odds_bonus", 0.02),), ()),
    "wall_street_wolf": ((("invest_return_bonus", 0.07), ("shift_salary_bonus", 0.04), ("intel_profit_bonus", 0.03)), (), (("invest_return_bonus", 0.02),), (("invest_fee_mult", 0.82, 0.12),)),
    "phoenix": ((("work_fit_bonus", 0.05), ("injury_cooldown_reduce", 0.06)), (), (), ()),
    "beggar_king": ((("work_income_bonus", 0.08), ("shift_attendance_bonus", 0.06)), (), (), (("transfer_fee_mult", 0.8, 0.1),)),
    "medical_bankrupt": ((("medical_cost_reduce", 0.08), ("medical_debt_payment_bonus", 0.12), ("work_income_bonus", 0.04)), (), (("work_income_bonus", 0.02),), ()),
}
_REDUCE_TO_MULT = {"jail_time_reduce": "jail_time_mult", "fine_reduce": "fine_mult", "invest_fee_reduce": "invest_fee_mult", "transfer_fee_reduce": "transfer_fee_mult"}
_EFFECT_SUMMARY_SPECS = (
    ("work_income_bonus", "打工收入", "+"), ("work_fit_bonus", "岗位适配", "+"), ("shift_salary_bonus", "上班工资", "+"), ("shift_attendance_bonus", "全勤奖", "+"),
    ("jail_time_mult", "刑期", "m"), ("fine_mult", "罚款", "m"), ("rob_success_bonus", "抢劫成功率", "+"), ("smuggle_success_bonus", "走私成功率", "+"),
    ("smuggle_profit_bonus", "走私售价", "+"), ("prison_escape_bonus", "越狱成功率", "+"), ("prison_labor_reduce_bonus", "劳动减刑", "+"),
    ("prison_assassinate_bonus", "监狱行刺", "+"), ("prison_assassinate_exposure_reduce", "行刺暴露", "-"), ("medical_cost_reduce", "医疗费用", "-"),
    ("medical_debt_payment_bonus", "医疗还债", "+"), ("invest_return_bonus", "投资收益", "+"), ("invest_fee_mult", "投资手续费", "m"),
    ("intel_discount", "情报折扣", "+"), ("intel_profit_bonus", "择时盈利", "+"), ("bookkeeping_power_bonus", "做账遮蔽", "+"), ("anti_corruption_resist", "反贪抵抗", "+"),
    ("transfer_fee_mult", "转账手续费", "m"), ("casino_odds_bonus", "赌场赔率", "+"), ("casino_inspect_success_bonus", "验牌成功率", "+"),
    ("casino_dealer_revenge_fracture_reduce", "庄家报复骨折", "-"), ("pet_escape_bonus", "宠物逃跑", "+"), ("search_success_bonus", "搜查成功率", "+"),
    ("search_reward_bonus", "搜查奖金", "+"), ("informant_capacity_bonus", "线人容量", "i"), ("informant_maintain_discount", "线人维护费", "-"),
    ("search_warrant_cost_reduce", "搜查令成本", "-"), ("casino_raid_jail_reduce", "突袭入狱", "-"), ("gem_stone_gold_bonus", "赌石收益", "+"),
    ("gem_stone_item_bonus", "赌石道具", "+"), ("trade_value_crit_bonus", "购买暴击", "+"), ("merchant_stall_bonus", "摊位收益", "+"),
    ("trade_purchase_discount", "采购折扣", "+"), ("merchant_trade_rebate", "采购返利", "+"), ("doctor_treat_discount", "看病费用", "-"),
    ("doctor_pet_treat_discount", "宠物治疗", "-"), ("doctor_treat_refund", "治疗返现", "+"), ("work_fatigue_reduce", "工作疲劳", "-"),
    ("shift_overtime_bonus", "加班收益", "+"), ("worker_burnout_risk", "过劳风险", "+"), ("smuggle_black_market_discount", "黑市采购", "-"),
    ("smuggle_trade_detection_reduce", "走私监控", "-"), ("smuggle_pressure_risk", "路线热度", "+"), ("insurance_sale_discount", "保单折扣", "+"),
)
_EFFECT_HINT_SIMPLE = {
    "work": (("work_income_bonus", "打工", "+"), ("work_fit_bonus", "适岗", "+"), ("work_fatigue_reduce", "疲劳", "-")),
    "jail": (("jail_time_mult", "刑期减免", "m0"),), "rob": (("rob_success_bonus", "成功率", "+"),),
    "prison_escape": (("prison_escape_bonus", "越狱", "+"),), "prison_labor": (("prison_labor_reduce_bonus", "减刑", "+"),),
    "transfer": (("transfer_fee_mult", "手续费", "m"),), "casino": (("casino_odds_bonus", "赔率", "+"),),
    "pet_escape": (("pet_escape_bonus", "逃跑", "+"),), "trade": (("trade_value_crit_bonus", "购买暴击", "+"), ("bookkeeping_power_bonus", "做账遮蔽", "+")),
}
_EFFECT_HINT_GROUPED = {
    "smuggle": ("走私", ("smuggle_success_bonus", "smuggle_profit_bonus"), (("smuggle_success_bonus", "成功率", "+"), ("smuggle_profit_bonus", "售价", "+"), ("smuggle_trade_detection_reduce", "监控", "-"))),
    "prison_assassinate": ("行刺", ("prison_assassinate_bonus", "prison_assassinate_exposure_reduce"), (("prison_assassinate_bonus", "成功率", "+"), ("prison_assassinate_exposure_reduce", "暴露", "-"))),
    "invest": ("投资", ("invest_return_bonus", "invest_fee_mult"), (("invest_return_bonus", "收益", "+"), ("invest_fee_mult", "手续费", "m"))),
    "search": ("搜查", ("search_success_bonus", "search_reward_bonus"), (("search_success_bonus", "成功率", "+"), ("search_reward_bonus", "奖金", "+"), ("search_warrant_cost_reduce", "搜查令成本", "-"))),
    "gem_stone": ("赌石", ("gem_stone_gold_bonus", "gem_stone_item_bonus"), (("gem_stone_gold_bonus", "金币", "+"), ("gem_stone_item_bonus", "道具", "+"))),
}
_PET_SPECIALTY_SCENE_KEY = {"worker": "work", "fighter": "battle", "social": "social", "collector": "collect", "finance": "finance"}
_PET_SPECIALTY_SCENES = {
    "work": {True: {"work": ("它把流程安排得明明白白，今天的活干得格外顺。", "打工模范"), "train": ("它训练时很能吃苦，动作一遍遍打磨得更稳了。", "训练耐压"), "pk": ("它在对局里非常稳，几乎没给对手抓破绽的机会。", "稳健作战")}, False: {"work": ("它今天明显有点摆，像是上班魂没完全上线。", "上班摸鱼"), "train": ("它训练时分神了几次，节奏有点乱。", "训练走神"), "pk": ("它打到一半思路断了，关键时刻没续上。", "决斗失误")}},
    "battle": {True: {"work": ("它把普通打工硬生生做出了出征前演练的气势。", "战斗气场"), "train": ("它越练越上头，像是已经进入热血状态。", "越练越燃"), "pk": ("它这一场打得极凶，开局就把气势压过去了。", "强势压制")}, False: {"work": ("它总想整点大的，结果在日常工作上反而用力过猛。", "过度出力"), "train": ("它太想求快，动作反而变形了。", "急躁翻车"), "pk": ("它这场有点上头，冲得太深被反打了。", "上头反噬")}},
    "social": {True: {"work": ("它边干活边活跃气氛，围观群友都觉得它今天特别会来事。", "人气打工"), "train": ("它训练时还顺手带起了氛围，越练越有镜头感。", "训练出圈"), "pk": ("它刚上场就把全场注意力吸过去了，气势值直接拉满。", "人气爆棚")}, False: {"work": ("它忙着和大家打招呼，效率多少受了点影响。", "社交分心"), "train": ("它太在意观感，动作反而不够扎实。", "表演过头"), "pk": ("它顾着耍帅，结果在关键回合漏了拍。", "帅不过三秒")}},
    "collect": {True: {"work": ("它把今天遇到的稀有见闻都记了下来，连打工都像在刷图鉴。", "收集新条目"), "train": ("它训练后认真复盘，像是在给自己的成长做存档。", "训练存档"), "pk": ("它把这场对局当成珍贵样本，边打边记住了很多细节。", "收藏名局")}, False: {"work": ("它注意力飘到旁边的新鲜小玩意上了，效率略受影响。", "见异思迁"), "train": ("它研究细节太久，练习节奏被拖慢了。", "钻研过头"), "pk": ("它太想把每个细节都记住，反而慢了一拍。", "观察过量")}},
    "finance": {True: {"work": ("它精准找到了最划算的干活路线，今天这波很赚。", "收益最大化"), "train": ("它训练时连体力分配都算得很精，几乎没有浪费。", "精算训练"), "pk": ("它在对局里像个冷静交易员，每次出手都很讲赔率。", "精算对局")}, False: {"work": ("它花了太多时间权衡利弊，错过了最好的出手机会。", "犹豫成本"), "train": ("它总想把收益算到最满，结果动作反而迟疑了。", "算太细"), "pk": ("它算得太多，出手慢了半拍，被对手先抓住节奏。", "决策迟疑")}},
}
_PET_TIMELINE_ICONS = {"story": "📚", "trade": "💱", "contest": "🎪", "bond": "💞", "work": "💼", "train": "🏋️", "combat": "⚔️", "freedom": "🕊️", "daily": "📅"}
_CLUB_LEVEL_TIERS = ((150, 4, "顶流社团", 0.10, 0.08), (60, 3, "兴旺社团", 0.06, 0.05), (20, 2, "活跃社团", 0.03, 0.03), (0, 1, "新兴社团", 0.0, 0.0))
_CLUB_ROLE_BONUSES: Dict[str, Dict[str, float]] = {
    "团长": {"work_mult": 0.05, "idle_mult": 0.05},
    "门面": {"contest_score_bonus": 12.0, "work_mult": 0.04},
    "打手": {"pk_mult": 0.06, "crime_bonus": 0.03},
    "吉祥物": {"checkin_mult": 0.15, "train_mult": 0.05},
    "经纪宠": {"market_fee_reduce": 0.15, "shop_discount": 0.03},
}
_CLUB_WEEKLY_DIVIDENDS = (1500, 800, 400)
_RE_QQ_TARGET = re.compile(r"\b(\d{5,11})\b")
_RE_AMOUNT = re.compile(r"\b(\d{1,8})\b")
_CAREER_STATUS_MODS_CACHE = None
_TODAY_CACHE = (0, "")
NICKNAME_CACHE_TTL_SECONDS = 900


def _nonneg_int(val, default: int = 0) -> int:
    if type(val) is int: return val if val >= 0 else 0
    try: return max(0, int(val or 0))
    except (TypeError, ValueError, OverflowError): return default


def _today_str() -> str:
    global _TODAY_CACHE
    b = int(time.time()) // 15
    if _TODAY_CACHE[0] != b: _TODAY_CACHE = (b, time.strftime("%Y-%m-%d"))
    return _TODAY_CACHE[1]


def _fmt_effect_item(effects: Dict[str, float], key: str, label: str, mode: str) -> Optional[str]:
    if mode in ("m", "m0"):
        v = effects.get(key, 1.0)
        return f"{label}{'' if mode == 'm0' else '-'}{int((1 - v) * 100)}%" if v < 1.0 else None
    v = effects.get(key, 0)
    return None if v <= 0 else (f"{label}+{int(v)}" if mode == "i" else f"{label}{mode}{int(v * 100)}%")


@lru_cache(maxsize=1024)
def _compute_career_effects_cached(career_id: str, skills_items: Tuple[Tuple[str, int], ...], resource_value: int) -> Tuple[Tuple[str, float], ...]:
    scfg, raw = CAREER_SKILLS.get(career_id, {}), {}
    for sid, lvl in skills_items:
        meta = scfg.get(sid)
        if lvl > 0 and meta:
            for ek, pl in (meta.get("effects") or {}).items():
                raw[ek] = raw.get(ek, 0.0) + lvl * float(pl)
    out = {_REDUCE_TO_MULT[k]: max(0.5, 1.0 - min(0.5, t)) for k, t in raw.items() if k in _REDUCE_TO_MULT}
    for k, t in raw.items():
        if k not in _REDUCE_TO_MULT: out[k] = t
    ratio, spec = min(1.0, resource_value / 100.0), _CAREER_RESOURCE_EFFECTS.get(career_id)
    if spec and ratio > 0:
        linear, hi85, lo20, mm = spec
        for k, sc in linear: out[k] = out.get(k, 0.0) + ratio * sc
        if resource_value >= 85:
            for k, d in hi85: out[k] = out.get(k, 0.0) + d
        elif resource_value <= 20:
            for k, d in lo20: out[k] = max(0.0, out.get(k, 0.0) - d)
        for k, fl, sc in mm: out[k] = min(out.get(k, 1.0), max(fl, 1.0 - ratio * sc))
    return tuple(out.items())


class HelpersMixin:
    def _try_encounter(self, user_data: Dict, group_id: str, user_id: str, trigger: str, event, extra: Optional[Dict] = None) -> Optional[str]:
        extra = extra or {}
        if random.random() >= 0.02: return None
        cands = [e for e in ENCOUNTERS if e.get("trigger") == trigger]
        if not cands: return None
        enc = random.choice(cands); choices = enc.get("choices", [])
        if not choices: return None
        r, cum, ch = random.random(), 0.0, choices[0]
        for c in choices:
            cum += c.get("prob", 0.5)
            if r < cum: ch = c; break
        cost, coins = ch.get("cost", 0), user_data.get("coins", 0)
        if cost > coins:
            return f"\n\n🌟 奇遇：{enc['npc']}「{enc['msg']}」\n你囊中羞涩，无法选择「{ch['desc']}」。"
        user_data["coins"] = coins - cost
        rtype, rval = ch.get("reward", "nothing"), ch.get("reward_val", 0)
        parts = [f"\n\n🌟 奇遇：{enc['npc']}「{enc['msg']}」", f"你选择了「{ch['desc']}」"]
        if rtype == "coins" and rval > 0:
            user_data["coins"] = user_data.get("coins", 0) + rval; parts.append(f"获得 {rval} 金币！")
        elif rtype == "value" and rval > 0 and extra.get("pet_id"):
            pid = extra["pet_id"]; pet = self.pet_data.get(group_id, {}).get(pid, {})
            if pet:
                pet["value"] = pet.get("value", 100) + rval; self._sync_pet_evolution_state(pet); self._save_user_data(group_id, pid, pet)
                parts.append(f"宠物身价 +{rval}！")
        self._save_user_data(group_id, user_id, user_data)
        return "".join(parts)

    def _try_work_encounter(self, group_id: str, user_id: str, user_data: Dict) -> Optional[str]:
        if random.random() >= float(self.config.get("work_encounter_base_prob", 0.04)): return None
        cands = [e for e in WORK_ENCOUNTERS if random.random() < e.get("prob", 0.02)]
        if not cands: return None
        enc = random.choice(cands); msg, eff = enc.get("msg", ""), enc.get("effect", "flavor")
        fmax, ceff = int(self.config.get("fatigue_max", 100)), self._get_career_effects(user_data)
        career_id = (user_data.get("career") or {}).get("id", "unemployed")
        event_text = self._get_career_status_event_text(user_data, career_id, "work")
        status_mods = self._get_career_status_modifiers(user_data, career_id, "work")
        head = f"\n\n🌟 职场奇遇：{event_text + chr(10) if event_text else ''}{msg}"
        if eff == "fake_buff": return f"{head}{enc.get('fake_text', '')}"
        if eff == "fatigue_recover_cost":
            cost, coins = enc.get("cost", 100), user_data.get("coins", 0)
            if coins < cost: return f"{head}\n（钱包空空，没能参加。）"
            user_data["coins"] = coins - cost; d = enc.get("fatigue", 20)
            user_data["fatigue"] = max(0, min(fmax, int(user_data.get("fatigue", 0) or 0) - d))
            return f"{head}\n花费 {cost} 金币，疲劳 -{d}。"
        if eff == "force_unemployed":
            self._ensure_career_profile(user_data); user_data["career"] = self._default_career_profile("unemployed")
            self._save_user_data(group_id, user_id, user_data)
            return f"{head}\n你的职业已变为【无业游民】。"
        if eff == "coins_gain":
            amt = random.randint(enc.get("min", 50), enc.get("max", 150))
            if enc.get("id") == "overtime_pay": amt = int(amt * (1.0 + ceff.get("shift_overtime_bonus", 0.0)))
            amt = max(1, int(amt * status_mods.get("income_mult", 1.0)))
            user_data["coins"] = user_data.get("coins", 0) + amt; return f"{head}\n获得 {amt} 金币！"
        if eff == "coins_loss":
            amt = min(user_data.get("coins", 0), random.randint(enc.get("min", 20), enc.get("max", 80)))
            if amt > 0: user_data["coins"] = user_data.get("coins", 0) - amt
            return f"{head}\n扣除 {amt} 金币。"
        if eff == "fatigue_recover":
            d = enc.get("fatigue", 15); user_data["fatigue"] = max(0, min(fmax, int(user_data.get("fatigue", 0) or 0) - d))
            return f"{head}\n疲劳 -{d}。"
        if eff == "fatigue_add":
            d = max(0, int(enc.get("fatigue", 10) * (1.0 - ceff.get("work_fatigue_reduce", 0.0))))
            d = int(int(d * (1.0 + ceff.get("worker_burnout_risk", 0.0))) * status_mods.get("fatigue_mult", 1.0))
            user_data["fatigue"] = min(fmax, int(user_data.get("fatigue", 0) or 0) + d)
            return f"{head}\n疲劳 +{d}。"
        return head

    def _get_career_meta(self, career_id: str) -> Dict:
        return CAREER_DEFINITIONS.get(career_id) or HIDDEN_CAREERS.get(career_id) or CAREER_DEFINITIONS["unemployed"]

    def _career_title_for_level(self, career_id: str, level: int) -> str:
        hit = _CAREER_TITLE_INDEX.get((career_id, level))
        if hit is not None: return hit
        ts = CAREER_TITLES.get(career_id, CAREER_TITLES.get("unemployed", [(1, "无")]))
        return next((t for lv, t in reversed(ts) if level >= lv), ts[0][1])

    def _default_career_profile(self, career_id: str = "unemployed") -> Dict:
        cid = career_id if career_id in _ALL_CAREER_IDS else "unemployed"
        return {"id": cid, "level": 1, "exp": 0, "skill_points": 1, "skill_points_spent": 0, "title": self._career_title_for_level(cid, 1), "switch_cd_until": 0, "hidden_titles": [], "skills": {}, "resources": {}}

    def _migrate_legacy_career(self, career: Dict):
        if career.get("id") != "mob": return
        ls = career.get("skills") if isinstance(career.get("skills"), dict) else {}
        mig: Dict[str, int] = {}
        if (ll := _nonneg_int(ls.get("crime_boss", 0))) > 0:
            mig["notorious"], mig["prison_fixer"] = min(5, ll), min(3, max(1, ll // 2))
        for sid, lv in ls.items():
            if sid != "crime_boss": mig[str(sid)] = max(mig.get(str(sid), 0), _nonneg_int(lv))
        career["id"], career["skills"] = "outlaw", mig

    def _ensure_career_profile(self, user: Dict):
        career = user.get("career")
        if type(career) is not dict: career = user["career"] = self._default_career_profile()
        cid = career.get("id")
        if cid == "mob": self._migrate_legacy_career(career); cid = career.get("id")
        if type(cid) is not str or cid not in _ALL_CAREER_IDS: cid = career["id"] = "unemployed"
        lvl = career.get("level")
        if type(lvl) is not int or lvl < 1: lvl = career["level"] = max(1, _nonneg_int(lvl, 1))
        for k, dft in (("exp", 0), ("skill_points", 1), ("skill_points_spent", 0), ("switch_cd_until", 0)):
            v = career.get(k)
            if type(v) is not int or v < 0: career[k] = _nonneg_int(v, dft) if k in career else dft
        if type(career.get("hidden_titles")) is not list: career["hidden_titles"] = []
        sk = career.get("skills")
        if type(sk) is not dict: career["skills"] = {}
        elif any(type(k) is not str or type(v) is not int or v < 0 for k, v in sk.items()):
            career["skills"] = {str(k): _nonneg_int(v) for k, v in sk.items()}
        res = career.get("resources")
        if type(res) is not dict: res = career["resources"] = {}
        rm = career.get("resource_meta")
        if type(rm) is not dict: rm = career["resource_meta"] = {}
        lg = rm.get("last_gain")
        if type(lg) is not dict: lg = rm["last_gain"] = {}
        for key, cap in _CAREER_RESOURCE_SPEC:
            rv = res.get(key)
            if type(rv) is not int or rv < 0 or rv > cap: res[key] = min(cap, _nonneg_int(rv))
            lv = lg.get(key)
            if type(lv) is not int or lv < 0: lg[key] = _nonneg_int(lv)
        if career.get("title") != (et := self._career_title_for_level(cid, lvl)): career["title"] = et
        today, daily = _today_str(), user.get("career_daily")
        if type(daily) is not dict or daily.get("date") != today: user["career_daily"] = {"date": today, "value": 0}
        elif type(daily.get("value")) is not int or daily["value"] < 0: daily["value"] = _nonneg_int(daily.get("value", 0))

    def _apply_career_resource_decay_inner(self, career: Dict, career_id: str) -> Optional[str]:
        meta = CAREER_RESOURCE_META.get(career_id)
        if not meta: return None
        key, res = meta["key"], career.get("resources")
        cur = int(res.get(key, 0) or 0) if isinstance(res, dict) else 0
        if cur <= 0: return None
        lg = career.setdefault("resource_meta", {}).setdefault("last_gain", {})
        now, anc = int(time.time()), int(lg.get(key, 0) or 0)
        if anc <= 0: lg[key] = now; return None
        dstart, idle = int(meta.get("decay_start_hours", 0) or 0) * 3600, now - anc
        if idle < dstart: return None
        dstep = max(3600, int(meta.get("decay_step_hours", 24) or 24) * 3600)
        after = max(0, cur - (1 + max(0, (idle - dstart) // dstep)) * max(1, int(meta.get("decay_amount", 1) or 1)))
        if after == cur: return None
        career.setdefault("resources", {})[key], lg[key] = after, now; self._mark_dirty()
        return f"📉 {meta['name']} 因长期未经营下降 {cur - after}（{after}/{int(meta.get('cap', 100))}）"

    def _apply_career_resource_decay(self, user_data: Dict, career_id: Optional[str] = None) -> Optional[str]:
        self._ensure_career_profile(user_data); c = user_data["career"]
        return self._apply_career_resource_decay_inner(c, career_id or c.get("id", "unemployed"))

    def _get_career_resource_value_inner(self, career: Dict, career_id: str) -> int:
        meta = CAREER_RESOURCE_META.get(career_id)
        if not meta: return 0
        self._apply_career_resource_decay_inner(career, career_id)
        return int(career.get("resources", {}).get(meta["key"], 0) or 0)

    def _get_career_resource_value(self, user_data: Dict, career_id: Optional[str] = None) -> int:
        self._ensure_career_profile(user_data); c = user_data["career"]
        return self._get_career_resource_value_inner(c, career_id or c.get("id", "unemployed"))

    def _gain_career_resource(self, user_data: Dict, career_id: str, amount: int) -> Optional[str]:
        self._ensure_career_profile(user_data); meta = CAREER_RESOURCE_META.get(career_id)
        if not meta or amount == 0: return None
        c = user_data["career"]; res = c.setdefault("resources", {})
        key, cap = meta["key"], int(meta.get("cap", 100) or 100)
        bf = int(res.get(key, 0) or 0); af = max(0, min(cap, bf + int(amount)))
        res[key] = af; c.setdefault("resource_meta", {}).setdefault("last_gain", {})[key] = int(time.time())
        return None if af == bf else f"📦 {meta['name']} {'+' if af > bf else ''}{af - bf}（{af}/{cap}）"

    def _get_career_resource_status_inner(self, career: Dict, career_id: str) -> str:
        lbls = _CAREER_STATUS_LABELS.get(career_id)
        if not lbls: return "稳态经营"
        v = self._get_career_resource_value_inner(career, career_id)
        return lbls[0] if v >= 85 else lbls[1] if v <= 20 else "稳态经营"

    def _fast_career_profile(self, user: Dict) -> Dict:
        c = user.get("career")
        if type(c) is dict and c.get("id") in _ALL_CAREER_IDS and type(c.get("skills")) is dict:
            res, rm, d = c.get("resources"), c.get("resource_meta"), user.get("career_daily")
            if type(res) is dict and len(res) >= _NUM_CAREER_RESOURCES and type(rm) is dict and type(rm.get("last_gain")) is dict and len(rm["last_gain"]) >= _NUM_CAREER_RESOURCES and type(d) is dict and d.get("date") == _today_str():
                return c
        self._ensure_career_profile(user); return user["career"]

    def _get_career_resource_status(self, user_data: Dict, career_id: Optional[str] = None) -> str:
        c = self._fast_career_profile(user_data)
        return self._get_career_resource_status_inner(c, career_id or c.get("id", "unemployed"))

    def _get_career_status_flavor(self, user_data: Dict, career_id: Optional[str] = None, scene: str = "panel") -> str:
        c = self._fast_career_profile(user_data); career_id = career_id or c.get("id", "unemployed")
        status = self._get_career_resource_status_inner(c, career_id)
        scene_map = CAREER_STATUS_FLAVOR_MAP
        by_career = scene_map.get(career_id, {})
        return by_career.get(scene, {}).get(status, by_career.get("panel", {}).get(status, ""))

    def _get_career_status_event_text(self, user_data: Dict, career_id: Optional[str] = None, scene: str = "work") -> str:
        c = self._fast_career_profile(user_data); career_id = career_id or c.get("id", "unemployed")
        status = self._get_career_resource_status_inner(c, career_id)
        text_map = CAREER_STATUS_EVENT_TEXT_MAP
        options = text_map.get(career_id, {}).get(scene, {}).get(status, [])
        if isinstance(options, str): return options
        return random.choice(options) if options else ""

    def _get_career_status_modifiers(self, user_data: Dict, career_id: Optional[str] = None, scene: str = "work") -> Dict[str, float]:
        global _CAREER_STATUS_MODS_CACHE
        if _CAREER_STATUS_MODS_CACHE is None:
            _CAREER_STATUS_MODS_CACHE = {
                ("merchant", "trade"): ({"cost_mult": 0.96, "rebate_bonus": 0.02}, {"cost_mult": 1.03}, {}), ("merchant", "work"): ({"income_mult": 1.04}, {"income_mult": 0.97}, {}),
                ("doctor", "heal"): ({"cost_mult": 0.96, "refund_bonus": 0.02}, {"cost_mult": 0.98}, {}), ("doctor", "work"): ({"income_mult": 1.04}, {}, {}),
                ("worker", "work"): ({"income_mult": 1.04, "fatigue_mult": 1.08}, {"income_mult": 0.97}, {}), ("worker", "shift"): ({"salary_mult": 1.05, "attendance_mult": 1.08}, {"salary_mult": 0.97}, {}),
                ("smuggler", "smuggle"): ({"reward_mult": 1.06, "risk_mult": 1.08}, {"reward_mult": 0.96}, {}), ("smuggler", "trade"): ({"risk_mult": 1.08, "price_mult": 1.04}, {"price_mult": 0.97}, {}),
                ("broker", "invest"): ({"profit_mult": 1.05, "fee_mult": 0.95}, {"profit_mult": 0.97, "fee_mult": 1.03}, {}), ("broker", "work"): ({"income_mult": 1.04}, {"income_mult": 0.97}, {"income_mult": 1.0}),
                ("collector", "collect"): ({"reward_mult": 1.06, "extra_item_rate": 0.03}, {"reward_mult": 0.96}, {}), ("collector", "work"): ({"income_mult": 1.03}, {"income_mult": 0.97}, {"income_mult": 1.0}),
                ("insurance_agent", "trade"): ({"cost_mult": 0.96, "rebate_bonus": 0.03}, {"cost_mult": 1.02}, {}), ("insurance_agent", "work"): ({"income_mult": 1.04}, {"income_mult": 0.97}, {"income_mult": 1.0}),
                ("tamer", "train"): ({"success_bonus": 0.05, "loss_mult": 0.9}, {"success_bonus": -0.03, "loss_mult": 1.08}, {}), ("tamer", "work"): ({"income_mult": 1.03}, {"income_mult": 0.97}, {"income_mult": 1.0}),
                ("gambler", "gamble"): ({"reward_mult": 1.05}, {"reward_mult": 0.95}, {"reward_mult": 1.0}), ("gambler", "work"): ({"income_mult": 1.02}, {"income_mult": 0.98}, {"income_mult": 1.0}),
                ("wall_street_wolf", "invest"): ({"profit_mult": 1.07, "fee_mult": 0.94}, {"profit_mult": 0.97, "fee_mult": 1.03}, {}), ("wall_street_wolf", "work"): ({"income_mult": 1.05}, {"income_mult": 0.97}, {"income_mult": 1.0}),
                ("phoenix", "work"): ({"income_mult": 1.04, "fatigue_mult": 0.96}, {"income_mult": 0.98}, {}),
                ("beggar_king", "work"): ({"income_mult": 1.05}, {"income_mult": 0.96}, {"income_mult": 1.0}), ("beggar_king", "trade"): ({"rebate_bonus": 0.02}, {"cost_mult": 1.02}, {}),
                ("medical_bankrupt", "heal"): ({"cost_mult": 0.94, "refund_bonus": 0.02}, {"cost_mult": 1.03}, {}), ("medical_bankrupt", "work"): ({"income_mult": 1.04}, {"income_mult": 0.97}, {"income_mult": 1.0}),
                ("medical_bankrupt", "bank"): ({"debt_pay_bonus": 0.08}, {"debt_pay_bonus": -0.05}, {"debt_pay_bonus": 0.0}),
            }
        c = self._fast_career_profile(user_data); career_id = career_id or c.get("id", "unemployed")
        entry = _CAREER_STATUS_MODS_CACHE.get((career_id, scene))
        if not entry: return {}
        lbls, st = _CAREER_STATUS_LABELS.get(career_id), self._get_career_resource_status_inner(c, career_id)
        return dict(entry[0] if lbls and st == lbls[0] else entry[1] if lbls and st == lbls[1] else entry[2])

    def _default_work_profile(self) -> Dict:
        return {"stats": {k: 0 for k in WORK_STAT_DEFS}, "proficiency": {}, "dominant_type": "", "total_jobs": 0, "successful_jobs": 0}

    def _ensure_work_profile(self, user: Dict):
        p = user.get("work_profile")
        if type(p) is not dict: p = user["work_profile"] = self._default_work_profile()
        st = p.get("stats")
        if type(st) is not dict: st = p["stats"] = {}
        for k in WORK_STAT_DEFS: st[k] = _nonneg_int(st.get(k, 0))
        pr = p.get("proficiency")
        p["proficiency"] = {w: min(200, _nonneg_int(v)) for w, v in pr.items() if w in WORK_TYPES} if isinstance(pr, dict) else {}
        p["dominant_type"] = str(p.get("dominant_type", "") or "")
        p["total_jobs"], p["successful_jobs"] = _nonneg_int(p.get("total_jobs", 0)), _nonneg_int(p.get("successful_jobs", 0))

    def _get_work_stats(self, user_data: Dict) -> Dict[str, int]:
        self._ensure_career_profile(user_data); self._ensure_work_profile(user_data)
        c = user_data["career"]; cid, lv = c.get("id", "unemployed"), max(1, int(c.get("level", 1) or 1))
        base = {k: 2 for k in WORK_STAT_DEFS}
        for k, b in (CAREER_WORK_STAT_BONUS.get(cid) or {}).items():
            if k in base: base[k] += int(b)
        g, order = max(0, lv - 1), sorted(base.items(), key=lambda it: (-it[1], it[0]))
        if order: base[order[0][0]] += g // 2
        if len(order) > 1: base[order[1][0]] += g // 3
        ps = user_data["work_profile"].get("stats", {})
        return {k: max(1, min(20, base[k] + int(ps.get(k, 0) or 0))) for k in base}

    def _get_work_proficiency(self, user_data: Dict, work_type_id: str) -> int:
        self._ensure_work_profile(user_data); return int(user_data["work_profile"].get("proficiency", {}).get(work_type_id, 0) or 0)

    def _get_work_type_fit(self, user_data: Dict, work_type_id: str, work_type_cfg: Optional[Dict] = None) -> Dict[str, float]:
        self._ensure_work_profile(user_data)
        w = WORK_TYPE_STAT_WEIGHTS.get(work_type_id, WORK_TYPE_STAT_WEIGHTS["default"])
        st, eff = self._get_work_stats(user_data), self._get_career_effects(user_data)
        rf = max(1.0, min(20.0, sum(st.get(k, 0) * float(v) for k, v in w.items())))
        pr = int(user_data["work_profile"].get("proficiency", {}).get(work_type_id, 0) or 0); pb = min(0.18, pr / 1000.0)
        fat = int(user_data.get("fatigue", 0) or 0)
        fpen = min(0.3, fat / 400.0) + (0.08 if fat >= int(self.config.get("fatigue_overwork_threshold", 85)) else 0.0)
        suit = max(0.7, min(1.35, 0.78 + rf * 0.035 + pb - fpen + eff.get("work_fit_bonus", 0.0)))
        dom = max(w.items(), key=lambda it: it[1])[0]
        return {"suitability": suit, "income_mult": max(0.82, min(1.4, 0.88 + (suit - 1.0) * 0.9)), "success_bonus": max(-0.12, min(0.16, (suit - 1.0) * 0.45)), "fatigue_mult": max(0.85, min(1.2, 1.08 - (suit - 1.0) * 0.55)), "exp_bonus": max(0.0, min(0.2, (rf - 6.0) / 70.0 + pb * 0.5)), "proficiency": pr, "fit_score": rf, "dominant_stat": dom, "dominant_stat_name": WORK_STAT_DEFS.get(dom, {}).get("name", dom), "stats": st}

    def _gain_work_proficiency(self, user_data: Dict, work_type_id: str, success_count: int, fail_count: int = 0):
        self._ensure_work_profile(user_data); p = user_data["work_profile"]; pr = p.setdefault("proficiency", {})
        cur = int(pr.get(work_type_id, 0) or 0); nv = min(200, cur + max(1, int(success_count) * 3 + int(fail_count))); pr[work_type_id] = nv
        if nv // 25 > cur // 25:
            dom = max(WORK_TYPE_STAT_WEIGHTS.get(work_type_id, WORK_TYPE_STAT_WEIGHTS["default"]).items(), key=lambda it: it[1])[0]
            st = p.setdefault("stats", {}); st[dom] = min(8, int(st.get(dom, 0) or 0) + (nv // 25 - cur // 25))
        p["total_jobs"] = int(p.get("total_jobs", 0) or 0) + int(success_count) + int(fail_count)
        p["successful_jobs"] = int(p.get("successful_jobs", 0) or 0) + int(success_count)
        p["dominant_type"] = max(pr.items(), key=lambda it: it[1])[0] if pr else work_type_id

    def _format_work_fit_badge(self, fit: Dict[str, float]) -> str:
        s = float(fit.get("suitability", 1.0))
        lbl = "完美适配" if s >= 1.2 else "非常适合" if s >= 1.08 else "比较合适" if s >= 0.98 else "勉强胜任" if s >= 0.9 else "不太对口"
        return f"{lbl} | 核心:{fit.get('dominant_stat_name', '?')} | 熟练度:{int(fit.get('proficiency', 0))}"

    def _police_informant_capacity(self, officer: Dict) -> int:
        return max(1, 2 + int(self._get_career_effects(officer).get("informant_capacity_bonus", 0) or 0))

    def _inc_career_task_progress(self, user_data: Dict, task_type: str, delta: int = 1):
        prog = user_data.get("career_task_progress")
        if not isinstance(prog, dict): prog = user_data["career_task_progress"] = {}
        try: d = int(delta)
        except (TypeError, ValueError, OverflowError): d = 0
        prev = _nonneg_int(prog.get(task_type, 0))
        cur = prog[task_type] = max(0, prev + d)
        self._ensure_career_profile(user_data)
        c = user_data["career"]
        cid, lv = c.get("id", "unemployed"), int(c.get("level", 1) or 1)
        tcfg = CAREER_PROMOTION_TASKS.get(cid, {}).get(10)
        if lv >= 10 and tcfg and tcfg.get("task_type") == task_type:
            tgt = int(tcfg.get("target", 0) or 0)
            if prev < tgt <= cur and not c.get("promotion_bonus_claimed"):
                c["promotion_bonus_claimed"] = True
                c["skill_points"] = int(c.get("skill_points", 0) or 0) + 1

    def _get_shift_config(self, career_id: str) -> Dict: return CAREER_SHIFT_CONFIG.get(career_id, CAREER_SHIFT_CONFIG["default"])
    def _is_on_shift(self, user_data: Dict) -> bool: return int(user_data.get("shift_start", 0) or 0) > 0
    def _check_shift_block_illegal(self, group_id: str, user_id: str, action: str = "illegal") -> Tuple[bool, str]:
        ud = self._get_user_data(group_id, user_id)
        if not self._is_on_shift(ud):
            return False, ""
        shift_cid = ud.get("shift_career") or (ud.get("career") or {}).get("id", "unemployed")
        if action in CAREER_SHIFT_ALLOWED_ACTIONS.get(shift_cid, ()):
            return False, ""
        return True, SHIFT_BLOCK_MSG

    def _record_shift_career_action(self, user_data: Dict, action: str) -> bool:
        if not isinstance(user_data, dict) or not self._is_on_shift(user_data):
            return False
        shift_cid = user_data.get("shift_career") or (user_data.get("career") or {}).get("id", "unemployed")
        if action not in CAREER_SHIFT_ALLOWED_ACTIONS.get(shift_cid, ()):
            return False
        user_data["shift_work_count"] = int(user_data.get("shift_work_count", 0) or 0) + 1
        return True

    def _try_workplace_accident(self, group_id: str, user_id: str, user_data: Dict) -> Optional[str]:
        if not self._is_on_shift(user_data): return None
        cid = user_data.get("shift_career") or (user_data.get("career") or {}).get("id", "unemployed")
        grp = CAREER_ACCIDENT_GROUP.get(cid, "field")
        pool = WORKPLACE_ACCIDENTS_BY_GROUP.get(grp, WORKPLACE_ACCIDENTS)
        for acc in pool:
            if random.random() >= acc.get("prob", 0): continue
            eff, msg = acc.get("effect", ""), acc.get("msg", "发生了一起职场意外。")
            if eff == "disease" and self._hospital_enabled():
                did, dis = acc.get("disease_id", "cold"), self._ensure_disease_container(user_data)
                if did in DISEASES and did not in dis:
                    now = int(time.time()); dis[did] = {"severity": 1, "since_ts": now}; user_data["last_disease_progress_time"] = now
                    return msg + f" 患上了【{DISEASES[did]['name']}】，请及时治疗。"
            elif eff == "injury":
                res = self._try_injury_event(group_id, user_id, user_data, base_prob=0.6)
                return f"{msg} {res[0]}" if res else msg
            elif eff == "fatigue":
                user_data["fatigue"] = min(int(self.config.get("fatigue_max", 100)), int(user_data.get("fatigue", 0) or 0) + acc.get("fatigue", 15)); return msg
            elif eff == "coins":
                coins = user_data.get("coins", 0); ded = min(coins, random.randint(acc.get("coins_min", 20), acc.get("coins_max", 80)))
                if ded > 0: user_data["coins"] = coins - ded; return msg + f" 扣除 {ded} 金币。"
                return msg
            else: return msg
        return None

    def _resolve_work_type(self, arg: str, user_data: Dict) -> Tuple[str, Dict]:
        cid = (user_data.get("career") or {}).get("id", "unemployed")
        if not arg or not arg.strip():
            wt_id = CAREER_DEFAULT_WORK_TYPE.get(cid, "default")
            return (wt_id, WORK_TYPES[wt_id]) if wt_id in WORK_TYPES else ("default", WORK_TYPES["default"])
        key = arg.strip().lower()
        for wid, cfg in WORK_TYPES.items():
            if wid != "default" and (key == wid or key in (a.lower() for a in cfg.get("aliases", []))):
                return ("default", WORK_TYPES["default"]) if (cfg.get("require_career") and cid != cfg["require_career"]) else (wid, cfg)
        return "default", WORK_TYPES["default"]

    def _ensure_task_bucket(self, user_data: Dict, field: str, period: str, templates: List[Dict], count: int) -> Dict:
        b = user_data.get(field)
        if not isinstance(b, dict): b = user_data[field] = {}
        if b.get("date") != period:
            pool = list(templates); random.shuffle(pool)
            b["date"], b["tasks"], b["progress"] = period, [dict(t, completed=False) for t in pool[:count]], {}
        else:
            ts, pr = b.get("tasks"), b.get("progress")
            b["tasks"] = [t for t in ts if isinstance(t, dict)] if isinstance(ts, list) else []
            b["progress"] = {str(k): _nonneg_int(v) for k, v in pr.items()} if isinstance(pr, dict) else {}
        return b

    def _inc_task_bucket(self, bucket: Dict, progress_type: str, delta: int) -> List[Dict]:
        pr = bucket.get("progress")
        if not isinstance(pr, dict): pr = bucket["progress"] = {}
        try: d = int(delta)
        except (TypeError, ValueError, OverflowError): d = 0
        cur = pr[progress_type] = max(0, _nonneg_int(pr.get(progress_type, 0)) + d)
        done = []
        for t in bucket.get("tasks", []):
            if isinstance(t, dict) and not t.get("completed") and t.get("progress_type") == progress_type and cur >= max(1, _nonneg_int(t.get("target", 0), 1)):
                t["completed"] = True; done.append(t)
        return done

    def _ensure_daily_tasks(self, user_data: Dict) -> Dict:
        return self._ensure_task_bucket(user_data, "daily_tasks", _today_str(), DAILY_TASK_TEMPLATES, 3)

    def _inc_daily_task_progress(self, group_id: str, user_id: str, user_data: Dict, progress_type: str, delta: int = 1) -> List[str]:
        if not self.config.get("daily_task_enabled", True): return []
        rews = []
        for t in self._inc_task_bucket(self._ensure_daily_tasks(user_data), progress_type, delta):
            c, e = _nonneg_int(t.get("reward_coins", 0)), _nonneg_int(t.get("reward_exp", 0))
            if c > 0: user_data["coins"] = user_data.get("coins", 0) + c; rews.append(f"📋 日常任务「{t.get('desc', '')}」完成！获得 {c} 金币")
            if e > 0 and self.config.get("career_enabled", True): self._gain_career_exp(group_id, user_id, user_data, e, "all")
        return rews

    def _calc_net_worth(self, user_data: Dict, group_id: str) -> int:
        psum = sum(int(self._get_user_data(group_id, pid).get("value", 100) or 100) for pid in self._get_user_pets(user_data))
        loan = user_data.get("loan_amount", 0) or user_data.get("loan_principal", 0)
        return user_data.get("coins", 0) + user_data.get("bank", 0) + psum - loan - user_data.get("casino_debt", 0) - user_data.get("medical_debt", 0)

    def _get_net_worth(self, group_id: str, user_id: str, user_data: Dict) -> int:
        insts = self.market_manager.market_data.get("instruments", {})
        return self._calc_net_worth(user_data, group_id) + sum(int((h.get("shares", 0) or 0) * (insts.get(c, {}).get("current_price", 0) or 0)) for c, h in (user_data.get("holdings") or {}).items())

    def _check_value_zero_and_unlock(self, user_data: Dict, group_id: str, user_id: str) -> bool:
        cache = getattr(self, "_value_zero_check_cache", None)
        if cache is None: cache = self._value_zero_check_cache = {}
        key, now = str(user_id), time.time()
        if now - cache.get(key, 0) < 30: return False
        cache[key] = now; st = user_data.setdefault("achievement_stats", {})
        if self._calc_net_worth(user_data, group_id) <= 0:
            if st.get("value_zero_last_positive", True):
                st["value_zero_count"], st["value_zero_last_positive"] = st.get("value_zero_count", 0) + 1, False
                return bool(self._check_hidden_career_unlock(user_data, group_id, user_id))
        else: st["value_zero_last_positive"] = True
        return False

    def _check_hidden_career_unlock(self, user_data: Dict, group_id: str, user_id: str) -> List[str]:
        st, has, out = user_data.setdefault("achievement_stats", {}), set(user_data.get("hidden_careers_unlocked", [])), []
        for cid, meta in HIDDEN_CAREERS.items():
            if cid not in has and st.get(meta.get("unlock_type"), 0) >= meta.get("unlock_value", 0):
                user_data.setdefault("hidden_careers_unlocked", []).append(cid); out.append(cid)
        return out

    def _resolve_career_id(self, text: str, user_data: Optional[Dict] = None) -> Optional[str]:
        if not text: return None
        q = text.strip().lower()
        pools = list(CAREER_DEFINITIONS.items()) + [(c, HIDDEN_CAREERS.get(c, {})) for c in (user_data or {}).get("hidden_careers_unlocked", [])]
        for cid, m in pools:
            if any(a and (a.lower() == q or q in a.lower()) for a in [m.get("name", ""), *m.get("aliases", [])]): return cid
        return None

    def _calc_career_affinity(self, career_id: str, activity_tag: str) -> float:
        am = CAREER_ACTIVITY_AFFINITY.get(career_id, {}); return am.get(activity_tag, am.get("all", 1.0))

    def _career_skill_items(self, career_id: str) -> List[Tuple[str, Dict]]:
        ord_m = {k: i for i, k in enumerate(CAREER_BRANCH_META)}
        return sorted(CAREER_SKILLS.get(career_id, {}).items(), key=lambda it: (ord_m.get(it[1].get("branch", "core"), 99), int(it[1].get("unlock_level", 1)), it[0]))

    def _career_skill_groups(self, career_id: str) -> Dict[str, List[Tuple[str, Dict]]]:
        g: Dict[str, List[Tuple[str, Dict]]] = {k: [] for k in CAREER_BRANCH_META}
        for sid, meta in self._career_skill_items(career_id): g.setdefault(meta.get("branch", "core"), []).append((sid, meta))
        return g

    def _get_career_effects(self, user_data: Dict) -> Dict[str, float]:
        c = self._fast_career_profile(user_data); cid, sk = c.get("id", "unemployed"), c.get("skills", {})
        if not sk: si = ()
        elif len(sk) == 1: k, v = next(iter(sk.items())); si = ((k, v),) if type(v) is int and v > 0 else ()
        else: si = tuple(sorted((k, v) for k, v in sk.items() if type(v) is int and v > 0))
        return dict(_compute_career_effects_cached(cid, si, self._get_career_resource_value_inner(c, cid)))

    def _format_career_effects_summary(self, user_data: Dict) -> str:
        eff = self._get_career_effects(user_data)
        parts = [t for k, l, m in _EFFECT_SUMMARY_SPECS if (t := _fmt_effect_item(eff, k, l, m))]
        return "📊 当前技能加成：" + " | ".join(parts) if parts else ""

    def _format_career_effects_hint(self, user_data: Dict, activity: str) -> str:
        eff = self._get_career_effects(user_data)
        hints = [t for k, l, m in _EFFECT_HINT_SIMPLE.get(activity, ()) if (t := _fmt_effect_item(eff, k, l, m))]
        if grp := _EFFECT_HINT_GROUPED.get(activity):
            title, trigs, specs = grp
            if any((eff.get(k, 1.0) < 1.0 if k.endswith("_mult") else eff.get(k, 0) > 0) for k in trigs):
                hints.append(f"{title}({','.join(t for k, l, m in specs if (t := _fmt_effect_item(eff, k, l, m)))})")
        return f"（技能：{', '.join(hints)}）" if hints else ""

    def _gain_career_exp(self, group_id: str, user_id: str, user_data: Dict, base_exp: int, activity_tag: str) -> Optional[str]:
        if not self.config.get("career_enabled", True): return None
        self._ensure_career_profile(user_data); c = user_data["career"]
        cid, lv, bexp = c.get("id", "unemployed"), int(c.get("level", 1)), max(0, int(base_exp))
        if bexp <= 0: return None
        aff, sk = self._calc_career_affinity(cid, activity_tag), (c.get("skills", {}) if isinstance(c.get("skills"), dict) else {})
        sb = sum(_nonneg_int(sk.get(sid, 0)) * float(m.get("bonus_per_level", 0.0)) for sid, m in CAREER_SKILLS.get(cid, {}).items() if _nonneg_int(sk.get(sid, 0)) > 0 and (not m.get("tag") or m.get("tag") == activity_tag))
        gain = int(bexp * aff * (1.0 + sb))
        if gain <= 0: return None
        dcap, daily = _nonneg_int(self.config.get("career_daily_exp_cap", 0)), user_data["career_daily"]
        if dcap > 0 and daily["value"] >= dcap: return "📚 今日职业经验已达上限"
        if dcap > 0 and daily["value"] + gain > dcap: gain = max(0, dcap - daily["value"])
        daily["value"] += gain; c["exp"] = c.get("exp", 0) + gain
        lmsgs, tblock = [], None
        while lv < 10:
            req = CAREER_LEVEL_REQUIREMENTS.get(lv + 1)
            if req is None or c["exp"] < req: break
            tcfg = CAREER_PROMOTION_TASKS.get(cid, {}).get(lv + 1)
            c["exp"] -= req; lv += 1; c["level"] = lv
            sp = 1 + CAREER_SKILLPOINT_BONUS.get(lv, 0) + (1 if lv == 10 else 0)
            if lv == 10 and tcfg and user_data.get("career_task_progress", {}).get(tcfg["task_type"], 0) >= tcfg["target"]:
                sp += 1; c["promotion_bonus_claimed"] = True; lmsgs.append("🎖️ 晋升挑战已完成，额外技能点 +1")
            c["skill_points"] = c.get("skill_points", 0) + sp; lmsgs.append(f"⬆️ 达到 Lv.{lv}，技能点 +{sp}")
        c["title"] = self._career_title_for_level(cid, lv)
        tip = f"🎯 职业经验 +{gain} ({self._get_career_meta(cid)['name']} ×{aff:.1f})"
        return tip + ("\n" + "\n".join(lmsgs) if lmsgs else "")

    def _check_jailed(self, group_id: str, user_id: str) -> Tuple[bool, int]:
        u, now = self._get_user_data(group_id, user_id).get("jailed_until", 0), int(time.time())
        return (True, u - now) if u > now else (False, 0)

    def _pop_reports(self, user_data: Dict) -> List[str]:
        msgs: List[str] = []
        for k in ("rest_report", "prison_rest_report"):
            if isinstance((r := user_data.get(k)), list) and r: msgs.extend(r); user_data[k] = []
        return msgs

    def _check_resting_block(self, user_data: Dict) -> Tuple[bool, int, str]:
        now = int(time.time())
        for k, kind in (("prison_confinement_until", "prison_confinement"), ("rest_until", "rest"), ("prison_rest_until", "prison_rest")):
            if (u := int(user_data.get(k, 0) or 0)) > now: return True, u - now, kind
        return False, 0, ""

    def _format_prison_action_block(self, left: int, block_type: str) -> str:
        if block_type == "prison_rest": return f"🛌 你正在监狱休息中，剩余 {left//60} 分钟。期间不可使用劳动、越狱、行刺等指令。"
        if block_type == "prison_confinement": return f"🚫 你正被关禁闭，剩余 {left//60} 分钟。期间无法进行监狱高危操作。"
        return f"🛌 你正在休息中，剩余 {left//60} 分钟。"

    def _is_jailed_now(self, user_data: Dict) -> bool: return int(user_data.get("jailed_until", 0) or 0) > int(time.time())
    def _prison_class_rank(self, pc: str) -> int: return {"": 0, "light": 1, "heavy": 2, "death": 3}.get(pc or "", 0)

    def _promote_prison_class(self, user_data: Dict, target_class: str) -> bool:
        if self._prison_class_rank(target_class) > self._prison_class_rank((user_data.get("prison_class") or "").strip()):
            user_data["prison_class"] = target_class; return True
        return False

    def _refresh_prison_class(self, user_data: Dict) -> str:
        if not self._is_jailed_now(user_data): return (user_data.get("prison_class") or "").strip()
        if (user_data.get("prison_class") or "").strip() not in ("light", "heavy", "death"): user_data["prison_class"] = "light"
        rem_h = max(0, int(user_data.get("jailed_until", 0) or 0) - int(time.time())) / 3600.0
        rc, af, ahf, rf = (int(user_data.get(k, 0) or 0) for k in ("prison_rob_count", "prison_assassinate_fail_count", "prison_assassinate_heavy_fail_count", "prison_riot_fail_count"))
        if len(user_data.get("criminal_records", []) or []) >= int(self.config.get("prison_heavy_record_threshold", 6)) or rem_h >= int(self.config.get("prison_heavy_sentence_hours", 72)) or rc >= int(self.config.get("prison_heavy_rob_caught_count", 3)) or af >= int(self.config.get("prison_heavy_assassinate_fail_count", 2)):
            self._promote_prison_class(user_data, "heavy")
        if (user_data.get("prison_class") or "") == "heavy" and (rc + af + rf >= int(self.config.get("prison_death_heavy_fail_threshold", 5)) or ahf >= int(self.config.get("prison_death_assassinate_fail_threshold", 2))):
            self._promote_prison_class(user_data, "death")
        return (user_data.get("prison_class") or "light").strip()

    def _get_assassinate_prep(self, user_data: Dict, target_id: str) -> float:
        prep = user_data.get("prison_assassinate_prep", {}) or {}; info = prep.get(str(target_id), {})
        if int(info.get("expire", 0) or 0) < int(time.time()):
            prep.pop(str(target_id), None); user_data["prison_assassinate_prep"] = prep; return 0.0
        return float(info.get("points", 0.0) or 0.0)

    def _add_assassinate_prep(self, user_data: Dict, target_id: str, points: float, expire_seconds: int = 21600) -> float:
        prep = user_data.setdefault("prison_assassinate_prep", {}); info = prep.get(str(target_id), {})
        cur = min(1.0, float(info.get("points", 0.0) or 0.0) + max(0.0, float(points)))
        prep[str(target_id)] = {"points": cur, "expire": max(int(info.get("expire", 0) or 0), int(time.time()) + expire_seconds)}
        return cur

    def _consume_assassinate_prep(self, user_data: Dict, target_id: str): user_data.setdefault("prison_assassinate_prep", {}).pop(str(target_id), None)

    def _get_prison_danger_tags(self, user_data: Dict) -> List[str]:
        tags, pc, wl = [], (user_data.get("prison_class") or "").strip(), int(user_data.get("prison_wound_level", 0) or 0)
        if pc in ("death", "heavy"): tags.append("死刑犯" if pc == "death" else "重刑犯")
        if int(user_data.get("prison_riot", 0) or 0) >= 60 or int(user_data.get("prison_assassinate_fail_count", 0) or 0) > 0: tags.append("危险犯")
        if wl >= 1: tags.append("重伤" if wl >= 2 else "轻伤")
        if int(user_data.get("prison_confinement_until", 0) or 0) > int(time.time()): tags.append("禁闭")
        return tags

    def _ensure_prison_class(self, user_data: Dict):
        if self._is_jailed_now(user_data): self._refresh_prison_class(user_data)

    def _maybe_trigger_auto_riot(self, user_data: Dict) -> Tuple[bool, str]:
        if not self._is_jailed_now(user_data) or int(user_data.get("prison_riot", 0) or 0) < int(self.config.get("prison_auto_riot_threshold", 100)):
            return False, ""
        if random.random() < float(self.config.get("prison_auto_riot_probability", 0.35)):
            return True, "🚨 牢里气氛彻底失控！暴动值爆表，引发了【自动暴动】！你可发送 /监狱暴动 主动参与，或 /监狱休息 稳住局势。"
        return False, "⚠️ 暴动值已爆表，牢里随时可能发生暴动！"

    def _maybe_start_death_row(self, group_id: str, user_id: str, user_data: Dict) -> bool:
        now = int(time.time())
        if not self._is_jailed_now(user_data) or (user_data.get("prison_class") or "") != "death" or int(user_data.get("death_countdown_until", 0) or 0) > now:
            return False
        user_data["death_countdown_until"] = now + max(1, int(self.config.get("prison_death_countdown_minutes", 60))) * 60
        user_data["death_accept"] = False; self._add_criminal_record(group_id, user_id, "被判处死刑"); self._save_user_data(group_id, user_id, user_data); return True

    def _death_row_reset_account(self, group_id: str, user_id: str, user_data: Dict, forgive_rate: float) -> str:
        fr = max(0.0, min(1.0, forgive_rate)); f = 1.0 - fr
        bd = int(user_data.get("loan_amount", 0) or 0) or int(user_data.get("loan_principal", 0) or 0)
        cd, md = int(user_data.get("casino_debt", 0) or 0), int(user_data.get("medical_debt", 0) or 0)
        nb, nc, nm = int(bd * f), int(cd * f), int(md * f); before, after = bd + cd + md, nb + nc + nm
        self._remove_user_data(group_id, user_id); nu = self._get_user_data(group_id, user_id)
        if nb > 0: nu["loan_amount"] = nu["loan_principal"] = nb
        if nc > 0: nu["casino_debt"] = nc
        if nm > 0: nu["medical_debt"] = nm
        nu["death_countdown_until"], nu["death_accept"] = 0, False; self._save_user_data(group_id, user_id, nu)
        if before <= 0 or fr <= 0: return "⚰️ 死刑执行完毕，你以新的身份重返人间。债务未获减免。"
        return f"⚰️ 死刑执行完毕，你以新的身份重返人间。\n💸 系统为你减免了约 {int(fr*100)}% 的历史债务（≈ {before - after} 金币）。"

    def _accidental_death_reset(self, group_id: str, user_id: str, user_data: Dict, cause: str) -> str:
        now = int(time.time())
        pd = {k: int(user_data.get(k, 0) or 0) for k in ("loan_amount", "loan_principal", "loan_borrowed_at", "casino_debt", "casino_loan_until", "casino_loan_principal", "last_casino_settlement_time", "medical_debt")}
        for k in ("last_loan_interest_time", "last_bank_loan_settlement_time", "last_personal_loan_settlement_time", "last_medical_settlement_time"):
            pd[k] = int(user_data.get(k, now))
        pd.update(loan_interest_frozen=bool(user_data.get("loan_interest_frozen", False)), personal_loans=list(user_data.get("personal_loans", [])), personal_loans_out=list(user_data.get("personal_loans_out", [])))
        tdebt = pd["loan_amount"] + pd["casino_debt"] + pd["medical_debt"] + sum(l.get("remaining", 0) for l in pd["personal_loans"])
        kp = bool(self.config.get("suicide_reset_keep_pet_profile", True))
        pp = {k: user_data.get(k) for k in ("value", "evolution_stage", "evolution_form", "evolution_path", "master", "nickname") if kp and user_data.get(k) is not None}
        user_data.update({"coins": INITIAL_COINS, "bank": 0, "bank_level": 1, "holdings": {}, "investments": [], "next_investment_id": 1, "inventory": {}, "transfer_history": [], "loan_transfers": [], "loan_robberies": [], "cooldowns": {}, "criminal_records": [], "rob_fail_streak": 0, "rob_pending_penalty": None, "insider_risk": 0.0, "leverage_count": 0, "stock_trade_history": [], "analyst_report": {}, "insider_tip": {}, "jailed_until": 0, "prison_escape_cooldown_until": 0, "prison_rob_count": 0, "prison_ban_until": 0, "house_count": 1, "rented_house_expiry": 0, "mansion_id": 0, "mansion_mortgaged": False, "mansion_mortgage_until": 0, "mansions": {}, "career": self._default_career_profile(), "career_daily": {"date": _today_str(), "value": 0}})
        user_data.update(pd); user_data.update(pp); self._save_user_data(group_id, user_id, user_data)
        return f"💀 你因【{cause}】死亡。\n生前资产与房产、信用已清算；债务不灭，已随新身份延续。\n你手中的银行卡上仍写着欠款：合计约 {tdebt} 金币。\n请使用 /查看债务 查看明细，并尽快偿还。"

    def _update_fatigue(self, user_data: Dict):
        now, last = int(time.time()), int(user_data.get("fatigue_last_update", 0) or 0)
        if not last: last = now
        user_data["fatigue_last_update"] = now
        if now <= last: return
        fat = int(user_data.get("fatigue", 0) or 0)
        if fat <= 0: user_data["fatigue"] = 0; return
        if (dec := int(float(self.config.get("fatigue_recover_per_hour", 3)) * ((now - last) / 3600.0))) > 0:
            user_data["fatigue"] = max(0, fat - dec)

    def _hospital_enabled(self) -> bool: return bool(self.config.get("hospital_enabled", True))

    def _ensure_disease_container(self, user_data: Dict) -> Dict:
        dis = user_data.get("diseases")
        if not isinstance(dis, dict): dis = user_data["diseases"] = {}; return dis
        cleaned = {}
        for rid, st in dis.items():
            if not isinstance(st, dict): continue
            st["severity"], st["since_ts"] = max(1, min(4, _nonneg_int(st.get("severity", 1), 1))), _nonneg_int(st.get("since_ts", 0))
            cleaned[str(rid)] = st
        if cleaned.keys() != dis.keys(): user_data["diseases"] = cleaned; return cleaned
        return dis

    def _progress_diseases(self, group_id: str, user_id: str, user_data: Dict) -> List[str]:
        if not self._hospital_enabled() or not (dis := self._ensure_disease_container(user_data)): return []
        now, msgs = int(time.time()), []
        for did, di in list(dis.items()):
            if not (dd := DISEASES.get(did)): continue
            sev = int(di.get("severity", 1) or 1)
            ns = min(4, 1 + int(((now - int(di.get("since_ts", now) or now)) / 3600) / dd.get("progression_hours", 24)))
            if ns > sev: di["severity"] = ns; msgs.append(f"{dd['icon']} {dd['name']} 恶化：{dd['severity_effects'].get(ns, {}).get('desc', '病情加重')}")
        user_data["last_disease_progress_time"] = now; return msgs

    def _check_economy_blocked(self, user_data: Dict) -> Tuple[bool, str]:
        if not self._hospital_enabled(): return False, ""
        for did, di in self._ensure_disease_container(user_data).items():
            if (dd := DISEASES.get(did)) and (eff := dd["severity_effects"].get(di.get("severity", 1), {})).get("block_economy"):
                return True, f"{dd['icon']} 因{dd['name']}（{eff.get('desc', '危重')}）无法进行任何经济行为，请先去医院治疗！"
        return False, ""

    def _get_disease_debuffs(self, user_data: Dict) -> Dict[str, float]:
        keys = ("work_mult", "train_mult", "pk_mult", "immunity_mult", "disease_mult"); out = {k: 1.0 for k in keys}
        if not self._hospital_enabled(): return out
        for did, di in self._ensure_disease_container(user_data).items():
            if dd := DISEASES.get(did):
                eff = dd["severity_effects"].get(di.get("severity", 1), {})
                for k in keys:
                    if k in eff and eff[k] < out[k]: out[k] = eff[k]
        return out

    def _inflict_random_disease(self, user_data: Dict, pool: List[str]) -> Optional[str]:
        if not pool: return None
        did, dis = random.choice(pool), self._ensure_disease_container(user_data)
        if did in dis: return None
        now = int(time.time()); dis[did] = {"severity": 1, "since_ts": now}; user_data["last_disease_progress_time"] = now
        return DISEASES[did]["name"]

    def _try_trigger_disease(self, group_id: str, user_id: str, user_data: Dict, base_rate: float, reason: str = "") -> Optional[str]:
        if not self._hospital_enabled() or base_rate <= 0 or random.random() >= base_rate * self._get_disease_debuffs(user_data).get("disease_mult", 1.0): return None
        return self._inflict_random_disease(user_data, list(DISEASES))

    def _try_trigger_crime_injury(self, group_id: str, user_id: str, user_data: Dict, base_prob: float = 0.15) -> Optional[str]:
        return self._inflict_random_disease(user_data, ["fracture", "bleeding"]) if self._hospital_enabled() and base_prob > 0 and random.random() < base_prob else None

    def _cure_disease(self, user_data: Dict, disease_id: str) -> bool: return self._ensure_disease_container(user_data).pop(disease_id, None) is not None
    def _has_active_insurance(self, user_data: Dict) -> Tuple[bool, str]:
        ins = user_data.get("active_insurance", ""); return (True, ins) if ins and user_data.get("insurance_expiry", 0) > int(time.time()) else (False, "")

    def _try_injury_event(self, group_id: str, user_id: str, user_data: Dict, base_prob: float = 0.01) -> Optional[Tuple[str, int, int]]:
        if random.random() >= base_prob: return None
        bill, copay = int(self.config.get("injury_bill_uninsured", 5000)), int(self.config.get("injury_copay_insured", 200))
        has_ins, ins_type = self._has_active_insurance(user_data); um = self._get_world_news_effects().get("uninsured_medical_mult", 1.0)
        is_ppo = has_ins and ins_type == "ppo"
        cost = 0 if is_ppo else (copay if has_ins else int(bill * um))
        coins, md, eff = user_data.get("coins", 0), user_data.get("medical_debt", 0), self._get_career_effects(user_data)
        medicaid, val = (user_data.get("career") or {}).get("id", "unemployed") == "medical_bankrupt", user_data.get("value", 100)
        cost = 0 if (medicaid and val <= 200) else (max(0, int(cost * (1.0 - eff.get("medical_cost_reduce", 0.0)))) if cost > 0 else cost)
        paid, dadd = min(coins, cost), max(0, cost - min(coins, cost))
        user_data["coins"], user_data["medical_debt"] = max(0, coins - paid), md + dadd
        if dadd > 0 and md + dadd >= 10000:
            st = user_data.setdefault("achievement_stats", {}); st["medical_bankrupt"] = st.get("medical_bankrupt", 0) + 1
        msg = "🏥 意外受伤！" + (" PPO 高级保险生效，本次全额报销免付！" if is_ppo else f" HMO 保险生效，仅需 Copay {copay} 金币。" if has_ins else " 白卡(Medicaid)生效，免费治疗。" if medicaid and val <= 200 else f" 天价账单 {cost} 金币！") + (f" 支付 {paid} 金币。" if paid > 0 else "") + (f" 余额不足，医疗欠债 +{dadd}。" if dadd > 0 else "")
        return (msg, paid, dadd)

    def _add_antibiotic_to_inventory(self, group_id: str, user_id: str, user_data: Dict) -> bool:
        inv = user_data.setdefault("inventory", {})
        if inv.get("303", 0) >= int(self.config.get("antibiotic_max_per_user", 2)) or random.random() >= float(self.config.get("antibiotic_drop_rate", 0.005)): return False
        inv["303"] = inv.get("303", 0) + 1; return True

    def _add_criminal_record(self, group_id: str, user_id: str, reason: str):
        u, ts = self._get_user_data(group_id, user_id), datetime.now().strftime("%Y-%m-%d %H:%M")
        recs = u.get("criminal_records", []); recs.append({"time": ts, "reason": reason}); u["criminal_records"] = recs[-100:]
        self._save_user_data(group_id, user_id, u)
        g = self.pet_data.setdefault(group_id, {}); log = g.setdefault("_crime_log", [])
        log.append({"user_id": user_id, "time": ts, "reason": reason})
        if len(log) > 200: g["_crime_log"] = log[-200:]
        self._mark_dirty()

    def _apply_illegal_penalty(self, group_id: str, user_id: str, user_data: Dict, penalty: Dict, reason: str) -> str:
        jh, fine = int(penalty.get("jail_hours", 0)), int(penalty.get("fine", 0)); self._ensure_career_profile(user_data)
        if user_data["career"].get("id") == "outlaw": jh, fine = (int(jh * 1.2) if jh > 0 else 0), (int(fine * 1.2) if fine > 0 else 0)
        eff = self._get_career_effects(user_data)
        jh, fine = (max(1, int(jh * eff.get("jail_time_mult", 1.0))) if jh > 0 else 0), (max(0, int(fine * eff.get("fine_mult", 1.0))) if fine > 0 else 0)
        if user_data.get("illegal_safe_active"):
            sf = int(user_data.get("coins", 0) * float(user_data.get("illegal_safe_confiscation_rate", 0.3) or 0.3))
            if fine <= 0 or sf < fine: fine = sf
            if random.random() < float(user_data.get("illegal_safe_tracking_rate", 0.2) or 0.2): jh += int(penalty.get("jail_hours", 24) or 24)
            user_data["illegal_safe_active"] = False
        msgs = []
        if fine > 0: user_data["coins"] = max(0, user_data.get("coins", 0) - fine); msgs.append(f"💸 罚款 {fine} 金币。")
        if jh > 0:
            now = int(time.time()); user_data["jailed_until"] = max(user_data.get("jailed_until", 0), now) + jh * 3600
            msgs.append(f"⛓️ 被限制行动 {max(1, (user_data['jailed_until'] - now) // 60)} 分钟。")
        self._add_criminal_record(group_id, user_id, reason)
        return " ".join(msgs) if msgs else "已记录违禁行为。"

    def _is_illegal_item(self, item_id: str) -> bool:
        try: return 110 <= int(item_id) <= 119
        except ValueError: return False

    def _calculate_police_exp_for_item(self, item_id: str) -> int:
        try: return {111: 60, 117: 60, 118: 60, 112: 80, 113: 80, 116: 80, 114: 100, 115: 100, 119: 100}.get(int(item_id), 40)
        except ValueError: return 40

    def _increase_illegal_stat(self, user_data: Dict, key: str, inc: int = 1):
        st = user_data.setdefault("stats_illegal", {}); st[key] = st.get(key, 0) + inc

    def _settle_illegal_software(self, group_id: str, user_id: str, user_data: Dict) -> Optional[str]:
        if not user_data.get("illegal_software_active"): return None
        days = int(user_data.get("illegal_software_days_left", 0))
        if days <= 0: user_data["illegal_software_active"] = False; return None
        today = _today_str()
        if user_data.get("illegal_software_last_date") == today:
            return None
        user_data["illegal_software_last_date"] = today
        inc, tips = int(user_data.get("illegal_software_daily_income", 0)), []
        if inc > 0:
            user_data["coins"] = user_data.get("coins", 0) + inc; tips.append(f"💿 幽灵系统今日为你偷偷挖到了 {inc} 金币。")
            self._increase_illegal_stat(user_data, "ghost_income_days", 1)
        user_data["illegal_software_days_left"] = max(0, days - 1)
        if random.random() < float(user_data.get("illegal_software_crash_rate", 0.25)):
            pen = SHOP_ITEMS.get("117", {}).get("effects", {}).get("penalty", {"fine": 1500})
            tips.append(f"⚠️ 幽灵系统被查封！{self._apply_illegal_penalty(group_id, user_id, user_data, pen, '使用幽灵系统引发系统崩溃被查')}")
            user_data["illegal_software_active"] = False; self._increase_illegal_stat(user_data, "ghost_crash_count", 1)
        return "\n".join(tips) if tips else None

    def _check_cooldown(self, user_data: Dict, cooldown_type: str, cooldown_seconds: int) -> Tuple[bool, int]:
        cds = user_data.get("cooldowns")
        if not isinstance(cds, dict): cds = user_data["cooldowns"] = {}
        diff = int(time.time()) - _nonneg_int(cds.get(cooldown_type, 0))
        return (True, cooldown_seconds - diff) if diff < cooldown_seconds else (False, 0)

    def _set_cooldown(self, user_data: Dict, cooldown_type: str):
        cds = user_data.get("cooldowns")
        if not isinstance(cds, dict): cds = user_data["cooldowns"] = {}
        cds[cooldown_type] = int(time.time())

    def _format_cooldown_reminder(self, remain: int, base_msg: str) -> str:
        return f"{base_msg}下次可操作时间：{datetime.fromtimestamp(int(time.time()) + remain).strftime('%H:%M')}"

    def _get_cooldown_summary(self, user_data: Dict, group_id: str, event) -> List[str]:
        lines, now = [], int(time.time())
        for ct, ck, dft, nm in (("purchase", "purchase_cooldown", 3600, "购买宠物"), ("release", "release_cooldown", 3600, "放生宠物"), ("work", "work_cooldown", 3600, "打工"), ("transfer", "transfer_cooldown", 1800, "转账"), ("pk", "pk_cooldown", 3600, "PK决斗"), ("rob", "rob_cooldown", 3600, "抢劫")):
            ic, rem = self._check_cooldown(user_data, ct, int(self.config.get(ck, dft) or dft))
            if ic: lines.append(f"⏳ {nm}：{rem//60}分{rem%60}秒（下次可操作：{datetime.fromtimestamp(now + rem).strftime('%H:%M')}）")
        for ts, icn, lbl, suf in ((user_data.get("career", {}).get("switch_cd_until", 0), "⏳", "转职", "下次可操作"), (user_data.get("jailed_until", 0), "🔒", "监狱", "释放时间")):
            if ts > now:
                r = ts - now; lines.append(f"{icn} {lbl}：{r//3600}小时{(r%3600)//60}分（{suf}：{datetime.fromtimestamp(now + r).strftime('%H:%M')}）")
        if user_data.get("shift_start", 0) > 0:
            dur = now - user_data["shift_start"]
            lines.append(f"🟢 上班（{self._get_shift_config(user_data.get('shift_career', 'unemployed')).get('name', '值班')}）中：已 {dur//3600}小时{(dur%3600)//60}分钟，/下班 结算")
        return lines

    def _resolve_pet_target(self, event: AstrMessageEvent, user: Dict, pets: List[str], remaining_args: List[str]) -> Optional[str]:
        if len(pets) == 1: return pets[0]
        if (at := self._extract_target(event)) and at in pets: return at
        for a in remaining_args:
            idx = int(a) if a.isdigit() else (int(d) if a.startswith("第") and (d := "".join(c for c in a if c.isdigit())) else None)
            if idx is not None and 1 <= idx <= len(pets): return pets[idx - 1]
        return None

    def _extract_target(self, event: AstrMessageEvent) -> Optional[str]:
        at_targets = [str(c.qq) for c in event.message_obj.message if isinstance(c, At)]
        if at_targets: return at_targets[-1]
        candidates = _RE_QQ_TARGET.findall(event.message_str)
        if not candidates: return None
        return candidates[0]

    def _extract_target_and_amount(self, event: AstrMessageEvent) -> Tuple[Optional[str], Optional[int]]:
        target_id = self._extract_target(event)
        amount = self._extract_amount(event)
        at_targets = []
        for comp in event.message_obj.message:
            if isinstance(comp, At): at_targets.append(str(comp.qq))
        if at_targets: return target_id, amount
        parts = (event.message_str or "").split()
        if len(parts) < 2: return target_id, amount
        plain_target = parts[1].strip()
        if not re.fullmatch(r'\d{5,11}', plain_target): return target_id, amount
        target_id = plain_target
        if len(parts) < 3: return target_id, None
        for token in parts[2:]:
            if not (match := _RE_AMOUNT.search(token)): continue
            try: return target_id, int(match.group(1))
            except ValueError: continue
        return target_id, None

    def _extract_amount(self, event: AstrMessageEvent) -> Optional[int]:
        nums = self._extract_amounts(event); return nums[0] if nums else None

    def _extract_amounts(self, event: AstrMessageEvent) -> List[int]:
        ats = {str(c.qq) for c in event.message_obj.message if isinstance(c, At)}
        return [int(t) for t in _RE_AMOUNT.findall(event.message_str) if t not in ats]

    def _extract_amount_and_count(self, event: AstrMessageEvent, max_count: int = 20) -> Tuple[Optional[int], int]:
        parts = event.message_str.split()
        amount_token = parts[1].strip() if len(parts) >= 2 else ""
        if not re.fullmatch(r'\d{1,8}', amount_token): return None, 1
        amount = int(amount_token)
        count_token = parts[2].strip() if len(parts) >= 3 else ""
        count = int(count_token) if re.fullmatch(r'\d{1,8}', count_token) else 1
        count = max(1, min(count, max_count))
        return amount, count

    def _ensure_mansion_portfolio(self, user_data: Dict) -> Dict[str, Dict]:
        p = user_data.get("mansions")
        if not isinstance(p, dict): p = {}
        lid = int(user_data.get("mansion_id", 0) or 0)
        if lid > 0 and str(lid) not in p:
            p[str(lid)] = {"mortgaged": bool(user_data.get("mansion_mortgaged", False)), "mortgage_until": int(user_data.get("mansion_mortgage_until", 0) or 0)}
        normalized = {}
        for rid, st in p.items():
            try: mid = int(rid)
            except (TypeError, ValueError): continue
            if mid in PET_MANSIONS and mid > 0:
                s = st if isinstance(st, dict) else {}
                normalized[str(mid)] = {"mortgaged": bool(s.get("mortgaged", False)), "mortgage_until": int(s.get("mortgage_until", 0) or 0)}
        user_data["mansions"] = normalized
        hi = max((int(m) for m in normalized), default=0); lst = normalized.get(str(hi), {})
        user_data["mansion_id"], user_data["mansion_mortgaged"], user_data["mansion_mortgage_until"] = hi, bool(lst.get("mortgaged", False)), int(lst.get("mortgage_until", 0) or 0)
        return normalized

    def _active_mansion_ids(self, user_data: Dict) -> List[int]:
        return sorted(int(m) for m, st in self._ensure_mansion_portfolio(user_data).items() if not st.get("mortgaged", False))

    def _format_mansion_portfolio(self, user_data: Dict) -> str:
        p = self._ensure_mansion_portfolio(user_data)
        if not p: return "\n🏰 豪宅：暂无"
        now, lines = int(time.time()), ["", "🏰 豪宅资产："]
        for mid in sorted((int(m) for m in p), reverse=True):
            st, m = p[str(mid)], PET_MANSIONS[mid]
            lines.append(f"- {m['name']}：已抵押（{max(0, (int(st.get('mortgage_until', 0) or 0) - now) // 86400)} 天内可赎回）" if st.get("mortgaged") else f"- {m['name']}：打工+{int(m.get('work_buff', 0)*100)}% | 训练+{int(m.get('train_buff', 0)*100)}% | 容量+{m.get('capacity_bonus', 0)}")
        w, t = self._get_mansion_buffs(user_data); lines.append(f"合计生效：打工+{int(w * 100)}% | 训练+{int(t * 100)}%")
        return "\n".join(lines)

    def _get_mansion_buffs(self, user_data: Dict) -> Tuple[float, float]:
        aids, cap = self._active_mansion_ids(user_data), float(self.config.get("mansion_total_buff_cap", 0.30))
        return min(cap, sum(float(PET_MANSIONS[mid].get("work_buff", 0) or 0) for mid in aids)), min(cap, sum(float(PET_MANSIONS[mid].get("train_buff", 0) or 0) for mid in aids))

    def _get_pet_capacity(self, user_data: Dict) -> int:
        r = 1 if user_data.get("rented_house_expiry", 0) > int(time.time()) else 0
        return (user_data.get("house_count", 1) + r) * self.config.get("pet_per_house", 5) + sum(PET_MANSIONS[m].get("capacity_bonus", 0) for m in self._active_mansion_ids(user_data))

    async def _check_and_release_excess_pets(self, group_id: str, user_id: str, event: AstrMessageEvent):
        ud = self._get_user_data(group_id, user_id); cap, pets = self._get_pet_capacity(ud), self._get_user_pets(ud)
        if len(pets) <= cap: return False, None
        det = sorted(({"id": pid, "value": (p := self._get_user_data(group_id, pid)).get("value", 100), "nickname": p.get("nickname") or f"用户{pid}"} for pid in pets), key=lambda x: x["value"], reverse=True)
        ud["pets"], rel, tot, names = [p["id"] for p in det[:cap]], det[cap:], 0, []
        for p in rel:
            tot += int(p["value"] * 0.5); names.append(f"{p['nickname']}({p['value']})")
            td = self._get_user_data(group_id, p["id"]); td["master"] = ""; self._save_user_data(group_id, p["id"], td)
        ud["coins"] = ud.get("coins", 0) + tot; self._save_user_data(group_id, user_id, ud)
        return True, event.plain_result(f"🚫 警告：你的公寓容量不足（上限{cap}只），已强制放生 {len(rel)} 只低身价宠物！\n🌬️ 离家出走：{', '.join(names)}\n💰 获得返还：{tot} 金币\n💡 提示：请使用 /购买公寓 提升容量上限。")

    def _sync_sender_nickname_from_event(self, event: AstrMessageEvent) -> bool:
        gid = str(getattr(getattr(event, "message_obj", None), "group_id", "") or "")
        uid = str(event.get_sender_id() or "")
        sender = getattr(getattr(event, "message_obj", None), "sender", None)
        if not gid or not uid or sender is None:
            return False
        nick = (getattr(sender, "card", "") or getattr(sender, "nickname", "") or "").strip()
        if not nick or nick.startswith("用户"):
            return False
        gdata = self.pet_data.get(gid)
        if not isinstance(gdata, dict) or not isinstance(gdata.get(uid), dict):
            return False
        ud = self._get_user_data(gid, uid)
        now = int(time.time())
        if ud.get("nickname") != nick:
            ud["nickname"] = nick
            ud["nickname_updated_at"] = now
            self._save_user_data(gid, uid, ud)
            return True
        if not ud.get("nickname_updated_at"):
            ud["nickname_updated_at"] = now
        return False

    async def _sync_group_nicknames(
        self,
        event: AstrMessageEvent,
        group_id: str,
        *,
        ttl_seconds: int = NICKNAME_CACHE_TTL_SECONDS,
        timeout_seconds: float = 2.5,
        force: bool = False,
    ) -> int:
        gid = str(group_id or "")
        if not gid:
            return 0
        cache = getattr(self, "_group_nickname_sync_at", None)
        if cache is None:
            self._group_nickname_sync_at = cache = {}
        now_ts = time.time()
        if not force and (now_ts - float(cache.get(gid, 0.0) or 0.0)) < ttl_seconds:
            return 0
        get_plat = getattr(event, "get_platform_name", None)
        platform = get_plat() if callable(get_plat) else ""
        api = getattr(getattr(event, "bot", None), "api", None)
        call_action = getattr(api, "call_action", None) if api is not None else None
        if platform != "aiocqhttp" or not callable(call_action):
            return 0
        cache[gid] = now_ts
        try:
            members = await asyncio.wait_for(
                call_action("get_group_member_list", group_id=int(gid), no_cache=True),
                timeout=timeout_seconds,
            )
        except Exception as e:
            logger.debug(f"[宠物市场] 批量刷新群名片失败 (group={gid}): {e}")
            return 0
        if not isinstance(members, list):
            return 0
        gdata = self.pet_data.get(gid)
        if not isinstance(gdata, dict):
            return 0
        updated = 0
        now_int = int(time.time())
        for m in members:
            if not isinstance(m, dict):
                continue
            uid = str(m.get("user_id") or "")
            nick = (m.get("card") or m.get("nickname") or "").strip()
            if not uid or not nick or nick.startswith("用户"):
                continue
            if not isinstance(gdata.get(uid), dict):
                continue
            ud = self._get_user_data(gid, uid)
            if ud.get("nickname") != nick:
                ud["nickname"] = nick
                ud["nickname_updated_at"] = now_int
                self._save_user_data(gid, uid, ud)
                updated += 1
            else:
                ud["nickname_updated_at"] = now_int
        return updated

    async def _fetch_nickname(self, event: AstrMessageEvent, user_id: str, *, force_refresh: bool = False) -> str:
        uid = str(user_id)
        try:
            gid = str(getattr(getattr(event, "message_obj", None), "group_id", "") or "")
            if not gid:
                return f"用户{uid[-4:]}"
            ud = self._get_user_data(gid, uid)
            cached = str(ud.get("nickname") or "").strip()
            now = int(time.time())
            if str(event.get_sender_id() or "") == uid:
                sender = getattr(getattr(event, "message_obj", None), "sender", None)
                nick = (getattr(sender, "card", "") or getattr(sender, "nickname", "") or "").strip()
                if nick and not nick.startswith("用户"):
                    if nick != cached:
                        ud["nickname"] = nick
                        ud["nickname_updated_at"] = now
                        self._save_user_data(gid, uid, ud)
                    elif not ud.get("nickname_updated_at"):
                        ud["nickname_updated_at"] = now
                    return nick
            if (
                not force_refresh
                and cached
                and not cached.startswith("用户")
                and (now - int(ud.get("nickname_updated_at", 0) or 0)) < NICKNAME_CACHE_TTL_SECONDS
            ):
                return cached
            get_plat = getattr(event, "get_platform_name", None)
            platform = get_plat() if callable(get_plat) else ""
            if platform == "aiocqhttp":
                api = getattr(getattr(event, "bot", None), "api", None)
                call_action = getattr(api, "call_action", None) if api is not None else None
                if callable(call_action):
                    try:
                        info = await asyncio.wait_for(
                            call_action("get_group_member_info", group_id=int(gid), user_id=int(uid), no_cache=True),
                            timeout=2.0,
                        )
                        if isinstance(info, dict):
                            nick = (info.get("card") or info.get("nickname") or "").strip()
                            if nick and not nick.startswith("用户"):
                                ud["nickname"] = nick
                                ud["nickname_updated_at"] = now
                                self._save_user_data(gid, uid, ud)
                                return nick
                    except Exception as e:
                        logger.debug(f"[宠物市场] API获取昵称失败: {uid}, {e}")
            if cached:
                return cached
            return f"用户{uid[-4:]}"
        except Exception as e:
            logger.error(f"[宠物市场] 获取用户昵称异常: {uid}, {e}")
            return f"用户{uid[-4:]}"

    def _get_bank_limit(self, level: int) -> int: return int(self.config.get("bank_initial_limit", 1000) * (1.35 ** (level - 1)))
    def _get_upgrade_cost(self, level: int) -> int: return int(150 * (1.38 ** (level - 1)))

    @staticmethod
    def _tiered_value_curve(pet_value: int, base: int, r1: float, r2: float, r3: float) -> int:
        v = max(100, int(pet_value or 100))
        return max(8, base + int(min(v, 2000) * r1) + (int(min(v - 2000, 4000) * r2) if v > 2000 else 0) + (int((v - 6000) * r3) if v > 6000 else 0))

    def _calculate_training_increase(self, pet_value: int) -> int: return self._tiered_value_curve(pet_value, random.randint(12, 28), 0.045, 0.015, 0.004)
    def _calculate_work_value_bonus(self, pet_value: int) -> int: return self._tiered_value_curve(pet_value, 8, 0.025, 0.008, 0.002)
    def _calculate_rob_success_rate(self, alv: int, tlv: int) -> float: return max(0.15, min(0.60, 0.3 + alv * 0.03 - tlv * 0.02))
    def _get_evolution_form_config(self, form_id: str) -> Optional[Dict]:
        if not form_id: return None
        entry = PET_EVOLUTION_FORM_INDEX.get(form_id)
        if not entry: return None
        if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[1], dict):
            return {**entry[1], "stage": entry[0]}
        return entry if isinstance(entry, dict) else None

    def _ensure_pet_evolution_profile(self, user_data: Dict):
        st = str(user_data.get("evolution_stage", "普通") or "普通").strip()
        user_data["evolution_stage"] = st if st in EVOLUTION_STAGES else "普通"
        if not isinstance(user_data.get("evolution_path"), list): user_data["evolution_path"] = []
        for k in ("evolution_form", "evolution_pending_stage"):
            if not isinstance(user_data.get(k), str): user_data[k] = ""
        for k in ("evolution_profile_version", "evolution_fail_count", "evolution_fail_streak", "evolution_corruption", "purify_count"):
            user_data.setdefault(k, 0)
        self._repair_legacy_pet_evolution_profile(user_data); self._sync_pet_evolution_state(user_data)

    def _repair_legacy_pet_evolution_profile(self, user_data: Dict) -> bool:
        chg = False
        if user_data.get("evolution_profile_version", 0) < 2: user_data["evolution_profile_version"], chg = 2, True
        st, fm, pd = user_data.get("evolution_stage", "普通"), user_data.get("evolution_form", ""), user_data.get("evolution_pending_stage", "")
        if st in PET_EVOLUTION_FORMS and not fm:
            if pd != st: user_data["evolution_pending_stage"], chg = st, True
        elif pd: user_data["evolution_pending_stage"], chg = "", True
        return chg

    def _sync_pet_evolution_state(self, user_data: Dict):
        st = user_data.get("evolution_stage", "普通")
        if st not in EVOLUTION_STAGES: st = user_data["evolution_stage"] = "普通"
        fc = self._get_evolution_form_config(user_data.get("evolution_form", ""))
        if not fc or fc.get("stage") != st: user_data["evolution_form"] = ""
        pd = user_data.get("evolution_pending_stage", "")
        if pd and pd != st: user_data["evolution_pending_stage"] = ""
        elif st in PET_EVOLUTION_FORMS and not user_data.get("evolution_form"): user_data["evolution_pending_stage"] = st
        fid = user_data.get("evolution_form", "")
        if fid in PET_DARK_FORM_IDS:
            self._unlock_pet_achievement(user_data, "dark_awakening")
            cur_fc = self._get_evolution_form_config(fid)
            if (cur_fc or {}).get("stage") == "传说":
                self._unlock_pet_achievement(user_data, "dark_overlord")
        if int(user_data.get("evolution_corruption", 0) or 0) >= 5:
            self._unlock_pet_achievement(user_data, "corruption_5")

    def _get_pet_progression_modifiers(self, pet_data: Dict) -> Dict[str, float]:
        self._ensure_pet_evolution_profile(pet_data); st = pet_data.get("evolution_stage", "普通"); wb, tb = self._get_evolution_bonuses(st)
        out = {"work_bonus": wb, "train_bonus": tb, "work_mult": 0.0, "train_mult": 0.0, "pk_mult": 0.0, "escape_bonus": 0.0, "social_mult": 0.0, "form_name": "", "form_icon": ""}
        if (fc := self._get_evolution_form_config(pet_data.get("evolution_form", ""))) and fc.get("stage") == st:
            b = fc.get("bonuses", {})
            for k in PET_EVOLUTION_BONUS_KEYS: out[k] = float(b.get(k, 0.0))
            out["form_name"], out["form_icon"] = fc.get("name", ""), fc.get("icon", "")
        return out

    def _get_dark_pk_flavor(self, pet_data: Dict, outcome: str) -> Optional[Dict]:
        fid = pet_data.get("evolution_form", "")
        if fid not in PET_DARK_FORM_IDS: return None
        fl = PET_DARK_PK_FLAVOR.get(fid, {})
        return {"intro": fl.get("intro", ""), "text": fl.get(outcome, ""), "tag": fl.get("tag_win" if outcome == "win" else "tag_lose", ""), "form_name": (self._get_evolution_form_config(fid) or {}).get("name", fid)}

    def _trigger_dark_pk_event(self, winner_pet: Dict, loser_pet: Dict, prize: int) -> Optional[Dict]:
        if winner_pet.get("evolution_form", "") not in PET_DARK_FORM_IDS: return None
        r = random.random()
        if r < 0.35:
            st = max(1, int(prize * 0.5)); winner_pet["value"] += st; loser_pet["value"] = max(100, loser_pet.get("value", 100) - st)
            self._sync_pet_evolution_state(winner_pet); self._sync_pet_evolution_state(loser_pet)
            return {"text": f"🩸 黑暗追击触发！战后余波再次撕开伤口，额外掠夺 {st} 身价。", "winner_tag": "黑暗追猎", "loser_tag": "余波撕裂"}
        if r < 0.6:
            loser_pet["evolution_corruption"] = min(9, int(loser_pet.get("evolution_corruption", 0) or 0) + 1)
            return {"text": f"🌑 暗蚀感染触发！败者黑暗侵蚀 +1（当前 {loser_pet['evolution_corruption']}）。", "winner_tag": "暗蚀扩散", "loser_tag": "被暗蚀污染"}
        if r < 0.8:
            winner_pet["evolution_corruption"] = min(9, int(winner_pet.get("evolution_corruption", 0) or 0) + 1)
            return {"text": f"🔥 失控共鸣触发！胜者也被黑暗回响反冲，侵蚀 +1（当前 {winner_pet['evolution_corruption']}）。", "winner_tag": "失控共鸣", "loser_tag": ""}
        return None

    def _get_dark_action_flavor(self, pet_data: Dict, action_key: str) -> str:
        fid = pet_data.get("evolution_form", ""); return PET_DARK_ACTION_FLAVOR.get(fid, {}).get(action_key, "") if fid in PET_DARK_FORM_IDS else ""

    def _get_pending_manual_stage(self, pet_data: Dict) -> str:
        self._ensure_pet_evolution_profile(pet_data); p = pet_data.get("evolution_pending_stage", "")
        return p if p in PET_EVOLUTION_FORMS and not pet_data.get("evolution_form") else ""

    def _get_pet_stage_display(self, pet_data: Dict) -> str:
        prog = self._get_pet_progression_modifiers(pet_data)
        ft = f"·{prog.get('form_icon', '')}{prog.get('form_name')}" if prog.get("form_name") else ""
        pt = " · 待定型" if self._get_pending_manual_stage(pet_data) else ""
        return f"{pet_data.get('evolution_stage', '普通')}{ft}{pt}"

    def _get_evolution_bonuses(self, stage: str) -> Tuple[float, float]:
        c = EVOLUTION_STAGES.get(stage, EVOLUTION_STAGES["普通"]); return c["work_bonus"], c["train_bonus"]

    def _get_pet_trait_equipment_bonuses(self, group_id: str, master_data: Dict, pet_id: str) -> Dict[str, float]:
        pd = self._get_user_data(group_id, pet_id); tc = PET_TRAITS.get(pd.get("pet_trait") or random.choice(PET_TRAIT_IDS), {})
        out = {k: float(tc.get(k, 0.0)) for k in ("work_mult", "train_mult", "pk_mult", "escape_bonus")}
        for iid in (self._get_user_pet_equipment(master_data).get(str(pet_id)) or {}).values():
            it = SHOP_ITEMS.get(str(iid), {}) if iid else {}
            if it.get("type") == "pet_equipment":
                for ek, v in (it.get("effects") or {}).items():
                    if ek in out: out[ek] += float(v)
        return out

    def _ensure_pet_social_profile(self, user_data: Dict):
        self._ensure_pet_evolution_profile(user_data)
        if user_data.get("pet_mood") not in PET_MOOD_IDS: user_data["pet_mood"] = random.choice(PET_MOOD_IDS)
        if user_data.get("pet_specialty") not in PET_SPECIALTY_IDS: user_data["pet_specialty"] = random.choice(PET_SPECIALTY_IDS)
        if not isinstance(user_data.get("pet_specialty_exp"), dict): user_data["pet_specialty_exp"] = {}
        for k in ("evolution_path", "pet_story_tags", "pet_event_log", "pet_achievements", "contest_history"):
            if not isinstance(user_data.get(k), list): user_data[k] = []

    def _roll_pet_social_state(self, user_data: Dict):
        self._ensure_pet_social_profile(user_data); today = _today_str()
        if user_data.get("pet_social_last_refresh") != today:
            user_data["pet_social_last_refresh"], user_data["pet_mood"] = today, random.choice(PET_MOOD_IDS)

    def _get_bond(self, master_data: Dict, pet_id: str) -> int: return _nonneg_int(self._get_user_bond_map(master_data).get(str(pet_id), 0))

    def _change_bond(self, master_data: Dict, pet_id: str, delta: int) -> int:
        bm = self._get_user_bond_map(master_data); cur = bm[str(pet_id)] = max(0, min(100, _nonneg_int(bm.get(str(pet_id), 0)) + int(delta)))
        if cur >= 80:
            for gid, gdata in (self.pet_data or {}).items():
                if isinstance(gdata, dict) and isinstance(gdata.get(str(pet_id)), dict):
                    self._unlock_pet_achievement(gdata[str(pet_id)], "bond_80")
        return cur

    def _record_pet_story(self, pet_data: Dict, tag: str):
        self._ensure_pet_social_profile(pet_data); tags = pet_data.setdefault("pet_story_tags", [])
        if tag not in tags: tags.append(tag)
        if len(tags) > 12: pet_data["pet_story_tags"] = tags[-12:]
        if len(tags) >= 4: self._unlock_pet_achievement(pet_data, "story_legend")
        self._record_pet_event(pet_data, f"经历 · {tag}", event_type="story")

    def _record_pet_event(self, pet_data: Dict, text: str, date_text: Optional[str] = None, event_type: str = "story"):
        self._ensure_pet_social_profile(pet_data); log = pet_data.setdefault("pet_event_log", [])
        ent = {"date": date_text or _today_str(), "text": str(text), "type": str(event_type or "story")}
        if not log or log[-1] != ent: log.append(ent)
        if len(log) > 40: pet_data["pet_event_log"] = log[-40:]

    def _unlock_pet_achievement(self, pet_data: Dict, achievement_id: str):
        self._ensure_pet_social_profile(pet_data); ach = pet_data.setdefault("pet_achievements", [])
        if achievement_id in PET_ACHIEVEMENT_TEMPLATES and achievement_id not in ach: ach.append(achievement_id)

    def _get_pet_social_modifiers(self, group_id: str, master_data: Dict, pet_id: str) -> Dict[str, float]:
        pet = self._get_user_data(group_id, pet_id); self._roll_pet_social_state(pet)
        m, s = PET_MOODS.get(pet.get("pet_mood"), PET_MOODS[PET_MOOD_IDS[0]]), PET_SPECIALTIES.get(pet.get("pet_specialty"), PET_SPECIALTIES[PET_SPECIALTY_IDS[0]])
        bond = self._get_bond(master_data, pet_id); br = bond / 100.0
        return {"bond": bond, "escape_bonus": max(0.0, 0.12 - br * 0.10), "work_mult": m.get("work_mult", 0.0) + s.get("work_mult", 0.0) + br * 0.10, "train_mult": m.get("train_mult", 0.0) + s.get("train_mult", 0.0) + br * 0.08, "pk_mult": m.get("pk_mult", 0.0) + s.get("pk_mult", 0.0) + br * 0.06, "social_mult": m.get("social_mult", 0.0) + s.get("social_mult", 0.0) + br * 0.12}

    def _grow_pet_specialty(self, pet_data: Dict, specialty_id: str, amount: int = 1) -> Optional[str]:
        self._ensure_pet_social_profile(pet_data)
        if specialty_id not in PET_SPECIALTY_IDS or amount <= 0: return None
        em = pet_data.setdefault("pet_specialty_exp", {})
        for sid in PET_SPECIALTY_IDS: em.setdefault(sid, 0)
        em[specialty_id] = int(em.get(specialty_id, 0) or 0) + int(amount)
        cur = pet_data.get("pet_specialty", PET_SPECIALTY_IDS[0])
        if specialty_id != cur and em[specialty_id] >= 8 and em[specialty_id] >= int(em.get(cur, 0) or 0) + 3:
            pet_data["pet_specialty"] = specialty_id; return PET_SPECIALTIES.get(specialty_id, {}).get("name", specialty_id)
        return None

    def _get_pet_specialty_tendency_text(self, pet_data: Dict) -> str:
        self._ensure_pet_social_profile(pet_data); em = pet_data.get("pet_specialty_exp", {}) or {}
        top = sorted([(s, int(em.get(s, 0) or 0)) for s in PET_SPECIALTY_IDS if int(em.get(s, 0) or 0) > 0], key=lambda x: x[1], reverse=True)[:2]
        return " / ".join(f"{PET_SPECIALTIES.get(s, {}).get('name', s)} {sc}" for s, sc in top) if top else "暂无明显倾向"

    def _pick_focus_pet_id(self, master_data: Dict) -> Optional[str]:
        pets = self._get_user_pets(master_data)
        if not pets: return None
        bm = self._get_user_bond_map(master_data); return max(pets, key=lambda pid: (int(bm.get(str(pid), 0) or 0), pid))

    def _get_specialty_scene_key(self, specialty_id: str) -> str: return _PET_SPECIALTY_SCENE_KEY.get(specialty_id, specialty_id or "work")

    def _get_pet_specialty_scene(self, pet_data: Dict, scene: str, success: bool = True) -> Dict:
        sid = self._get_specialty_scene_key(pet_data.get("pet_specialty", "worker"))
        t, tag = _PET_SPECIALTY_SCENES.get(sid, _PET_SPECIALTY_SCENES["work"])[success].get(scene, ("它今天又多了一段新的经历。", "经历+1"))
        return {"text": t, "tag": tag}

    def _build_pet_biography(self, pet_data: Dict, master_name: str, bond: int) -> str:
        sp = PET_SPECIALTIES.get(pet_data.get("pet_specialty"), PET_SPECIALTIES[PET_SPECIALTY_IDS[0]])
        md = PET_MOODS.get(pet_data.get("pet_mood"), PET_MOODS[PET_MOOD_IDS[0]])
        hist, tags = pet_data.get("contest_history", []), [t for t in pet_data.get("pet_story_tags", []) if t]
        hon = f"最近一次赛事记录是 {hist[0].get('date', '某日')} 的第 {hist[0].get('rank', '?')} 名。" if hist else f"它最常被提起的经历是：{'、'.join(tags[:3])}。" if tags else "它还在积累属于自己的传奇履历。"
        end = f"如果继续培养，这只宠物最可能把“{tags[-1]}”这种故事越写越多。" if tags else "如果继续培养，它很可能很快就能攒出自己的名场面。"
        return f"它现在跟着 {master_name} 混，在群里是偏{sp.get('name', '打工型')}路线的风格。 目前心情偏{md.get('name', '平静')}，和主人的羁绊是 {bond}/100。 {hon} {end}"

    def _get_pet_display_title(self, pet_data: Dict, master_data: Optional[Dict] = None, pet_id: str = "") -> str:
        self._ensure_pet_evolution_profile(pet_data)
        ach, tags = set(pet_data.get("pet_achievements", []) or []), set(pet_data.get("pet_story_tags", []) or [])
        bond = self._get_bond(master_data or {}, pet_id) if master_data and pet_id else 0
        if "contest_champion" in ach or any(int(i.get("rank", 0) or 0) == 1 for i in (pet_data.get("contest_history") or [])): return "群宠顶流"
        if bond >= 80 or "bond_80" in ach: return "黏人精"
        if "story_legend" in ach or len(tags) >= 6: return "传奇群友"
        for req, ttl in ((("强势压制", "稳健作战"), "擂台常客"), (("社交达人", "人气爆棚"), "群聊气氛组"), (("收益最大化", "精算对局"), "理财能手")):
            if any(t in tags for t in req): return ttl
        fc = self._get_evolution_form_config(pet_data.get("evolution_form", ""))
        return fc.get("title", fc.get("name", "普通群友")) if fc else PET_SPECIALTIES.get(pet_data.get("pet_specialty"), {}).get("name", "普通群友")

    def _build_pet_timeline(self, pet_data: Dict) -> List[str]:
        if log := (pet_data.get("pet_event_log", []) or []):
            return [f"{i.get('date', '')} · {_PET_TIMELINE_ICONS.get(i.get('type', 'story'), '📝')} {i.get('text', '')}" for i in log[-6:][::-1]]
        tl = [f"{i.get('date', '')} · 赛事 {i.get('type', '')} · 第{i.get('rank', '?')}名" for i in (pet_data.get("contest_history") or [])[-3:][::-1]] + [f"经历 · {t}" for t in (pet_data.get("pet_story_tags") or [])[-4:][::-1]]
        return tl[:6] or ["经历 · 暂无可回放事件"]

    def _get_group_meta(self, group_id: str, key: str, default):
        gd = self.pet_data.setdefault(group_id, {})
        if not isinstance(gd, dict): gd = self.pet_data[group_id] = {}
        cur = gd.get(key)
        if key not in gd or not isinstance(cur, type(default)):
            gd[key] = fast_clone(default)
        return gd[key]

    def _ensure_daily_commissions(self, user_data: Dict) -> Dict:
        return self._ensure_task_bucket(user_data, "daily_commissions", datetime.now().strftime("%G-W%V"), [t for t in PET_COMMISSION_TEMPLATES if t.get("progress_type") != "pet_social_count"], 3)

    def _inc_pet_commission_progress(self, group_id: str, user_id: str, user_data: Dict, progress_type: str, delta: int = 1) -> List[str]:
        rews = []
        for t in self._inc_task_bucket(self._ensure_daily_commissions(user_data), progress_type, delta):
            c, bg = _nonneg_int(t.get("reward_coins", 0)), _nonneg_int(t.get("reward_bond", 0))
            if c > 0: user_data["coins"] = user_data.get("coins", 0) + c
            if bg > 0 and user_data.get("pets"): self._change_bond(user_data, user_data["pets"][0], bg)
            rews.append(f"📮 宠物委托「{t.get('desc', '')}」完成，获得 {c} 金币")
        return rews

    def _get_pet_contest_state(self, group_id: str) -> Dict:
        today = _today_str(); c = self._get_group_meta(group_id, "_pet_contest", {"date": today, "type": "选美", "entries": {}, "votes": {}})
        if c.get("date") != today: c.clear(); c.update({"date": today, "type": random.choice(list(PET_CONTEST_TYPES)), "entries": {}, "votes": {}})
        if not isinstance(c.get("entries"), dict): c["entries"] = {}
        else:
            bad_e = [k for k, v in c["entries"].items() if not isinstance(v, dict)]
            for k in bad_e: c["entries"].pop(k, None)
        if not isinstance(c.get("votes"), dict): c["votes"] = {}
        return c

    def _settle_pet_contest_if_needed(self, group_id: str) -> Optional[str]:
        today = _today_str(); c = self._get_group_meta(group_id, "_pet_contest", {"date": today, "type": "选美", "entries": {}, "votes": {}})
        if c.get("date") == today: return None
        raw_ents = c.get("entries")
        ents = {k: v for k, v in raw_ents.items() if isinstance(v, dict)} if isinstance(raw_ents, dict) else {}
        ct, od = c.get("type", "选美"), c.get("date", "")
        if not ents:
            c.clear(); c.update({"date": today, "type": random.choice(list(PET_CONTEST_TYPES)), "entries": {}, "votes": {}}); self._mark_dirty()
            return "🎪 昨日宠物比赛无人报名，新一轮比赛已刷新。"
        ranked, rb, pod = sorted(ents.items(), key=lambda x: int(x[1].get("score", 0) or 0), reverse=True), int(PET_CONTEST_TYPES.get(ct, {}).get("reward", 260)), []
        for idx, (pid, ent) in enumerate(ranked[:3], 1):
            oid = ent.get("owner_id", ""); pet, own = self._get_user_data(group_id, pid), (self._get_user_data(group_id, oid) if oid else None)
            rew = max(40, int(rb * (1.0, 0.6, 0.35)[idx - 1])); ttl = ("冠军", "亚军", "季军")[idx - 1]
            if own:
                own["coins"] = int(own.get("coins", 0)) + rew; self._change_bond(own, pid, 7 - idx)
                self._update_club_contrib(group_id, oid, max(2, 6 - idx)); self._save_user_data(group_id, oid, own)
            pet.setdefault("contest_history", []).append({"date": od, "type": ct, "rank": idx}); self._record_pet_story(pet, f"比赛{ttl}")
            if idx == 1: self._unlock_pet_achievement(pet, "contest_champion")
            self._record_pet_event(pet, f"赛事 {ct} · 第{idx}名", od, "contest"); self._save_user_data(group_id, pid, pet)
            dt = self._get_pet_display_title(pet, own, pid) if own else self._get_pet_display_title(pet)
            pod.append(f"{ttl} {pet.get('nickname') or pid}·{dt} +{rew}金币")
        wn = self._get_user_data(group_id, ranked[0][0]).get("nickname") or ranked[0][0]
        hist = self._get_pet_contest_history(group_id); hist.insert(0, {"date": od, "type": ct, "winner_name": wn, "podium": pod[:]}); del hist[10:]
        c.clear(); c.update({"date": today, "type": random.choice(list(PET_CONTEST_TYPES)), "entries": {}, "votes": {}}); self._mark_dirty()
        return f"🏆 {od} 的宠物比赛已结算，冠军是 {wn}。\n" + "\n".join(pod)

    def _calc_pet_contest_score(self, group_id: str, master_data: Dict, pet_id: str, contest_type: str) -> int:
        pet = self._get_user_data(group_id, pet_id); soc, prog = self._get_pet_social_modifiers(group_id, master_data, pet_id), self._get_pet_progression_modifiers(pet)
        eq, cfg = (master_data.get("pet_equipment") or {}).get(pet_id) or {}, PET_CONTEST_TYPES.get(contest_type, PET_CONTEST_TYPES["选美"])
        sw, pw = cfg.get("social_weight", 1.0), cfg.get("pk_weight", 0.3)
        cbonus = int(self._get_club_bonuses(group_id, master_data).get("contest_score_bonus", 0.0))
        return int(pet.get("value", 100) / 20) + int(soc["bond"] * sw) + sum(1 for v in eq.values() if v) * 8 + int((soc["pk_mult"] + prog.get("pk_mult", 0.0)) * 100 * pw) + int(prog.get("social_mult", 0.0) * 100 * sw) + cbonus

    @staticmethod
    def _normalize_club_members(info: Dict) -> Dict[str, Dict]:
        raw = info.get("members")
        if isinstance(raw, dict):
            if all(isinstance(v, dict) for v in raw.values()): return raw
            norm = {str(k): (v if isinstance(v, dict) else {"role": "成员", "contrib": _nonneg_int(v)}) for k, v in raw.items()}
            info["members"] = norm; return norm
        if isinstance(raw, list):
            lid = str(info.get("leader_id", "") or "")
            norm = {}
            for item in raw:
                if isinstance(item, dict) and item.get("user_id"):
                    uid = str(item["user_id"]); norm[uid] = {"role": str(item.get("role") or ("团长" if uid == lid else "成员")), "contrib": _nonneg_int(item.get("contrib", 0))}
                elif isinstance(item, (str, int)) and str(item):
                    uid = str(item); norm[uid] = {"role": "团长" if uid == lid else "成员", "contrib": 0}
            info["members"] = norm; return norm
        info["members"] = {}; return info["members"]

    def _get_clubs(self, group_id: str) -> Dict:
        clubs = self._get_group_meta(group_id, "_clubs", {})
        bad = [k for k, v in list(clubs.items()) if not isinstance(v, dict)]
        if bad:
            for k in bad: clubs.pop(k, None)
            self._mark_dirty()
        for info in clubs.values():
            self._normalize_club_members(info)
        return clubs

    def _get_club_level_info(self, weekly_contrib: int) -> Tuple[int, str, float, float]:
        wc = max(0, int(weekly_contrib or 0))
        for req, lv, name, wm, tm in _CLUB_LEVEL_TIERS:
            if wc >= req: return lv, name, wm, tm
        return 1, "新兴社团", 0.0, 0.0

    def _get_club_bonuses(self, group_id: str, user_data: Dict) -> Dict[str, float]:
        out = {"work_mult": 0.0, "train_mult": 0.0, "idle_mult": 0.0, "pk_mult": 0.0, "crime_bonus": 0.0, "checkin_mult": 0.0, "market_fee_reduce": 0.0, "shop_discount": 0.0, "contest_score_bonus": 0.0}
        cid = (user_data.get("club_id") or "").strip()
        if not cid: return out
        info = self._get_clubs(group_id).get(cid)
        if not isinstance(info, dict): return out
        _, _, wm, tm = self._get_club_level_info(int(info.get("weekly_contrib", 0) or 0))
        out["work_mult"] += wm; out["train_mult"] += tm
        members = self._normalize_club_members(info)
        m_entry = members.get(str(user_data.get("user_id", "")))
        role = (user_data.get("club_role") or (m_entry.get("role") if isinstance(m_entry, dict) else "") or "").strip()
        for k, v in _CLUB_ROLE_BONUSES.get(role, {}).items():
            out[k] = out.get(k, 0.0) + v
        return out

    def _format_club_bonus_summary(self, group_id: str, user_data: Dict) -> str:
        b = self._get_club_bonuses(group_id, user_data)
        parts = []
        for k, lbl, pct in (("work_mult", "打工", True), ("train_mult", "训练", True), ("idle_mult", "挂机", True), ("checkin_mult", "签到", True), ("pk_mult", "PK", True), ("crime_bonus", "抢劫/暗杀", True), ("market_fee_reduce", "交易手续费-", True), ("shop_discount", "商店折扣", True), ("contest_score_bonus", "比赛分", False)):
            if (v := b.get(k, 0.0)) > 0:
                parts.append(f"{lbl}{'' if lbl.endswith('-') else '+'}{int(v * 100)}%" if pct else f"{lbl}+{int(v)}")
        return " | ".join(parts) if parts else "暂无（积累周贡献或任命岗位解锁）"

    def _refresh_club_weekly_state(self, group_id: str) -> Dict:
        wk = datetime.now().strftime("%Y-W%W"); st = self._get_group_meta(group_id, "_club_weekly_state", {"week": wk, "last_rank": []})
        if not isinstance(st.get("last_rank"), list): st["last_rank"] = []
        if st.get("week") == wk: return st
        clubs = self._get_clubs(group_id)
        ranked = sorted(((cid, i) for cid, i in clubs.items() if isinstance(i, dict)), key=lambda x: _nonneg_int(x[1].get("weekly_contrib", 0)), reverse=True)
        top_active = [(cid, i) for cid, i in ranked[:10] if _nonneg_int(i.get("weekly_contrib", 0)) > 0]
        st["last_rank"] = [{"club_id": cid, "name": i.get("name", cid), "weekly_contrib": _nonneg_int(i.get("weekly_contrib", 0))} for cid, i in top_active]
        st["week"] = wk
        for rank_idx, (cid, info) in enumerate(top_active[:3]):
            div = _CLUB_WEEKLY_DIVIDENDS[rank_idx]; cname = info.get("name", cid)
            for muid, m in self._normalize_club_members(info).items():
                if _nonneg_int(m.get("contrib", 0)) > 0:
                    mu = self._get_user_data(group_id, muid)
                    mu["coins"] = int(mu.get("coins", 0) or 0) + div
                    self._save_user_data(group_id, muid, mu)
                    self._pending_notifications.setdefault(self._notification_key(muid), []).append(f"🏆 上周社团周榜第 {rank_idx + 1} 名【{cname}】分红到账 +{div} 金币！")
        for info in clubs.values():
            info["weekly_contrib"] = 0
            for muid, m in self._normalize_club_members(info).items():
                m["contrib"] = 0; mu = self._get_user_data(group_id, muid); mu["club_contrib"] = 0; self._save_user_data(group_id, muid, mu)
        self._mark_dirty(); return st

    def _get_pet_contest_history(self, group_id: str) -> List[Dict]:
        h = self._get_group_meta(group_id, "_pet_contest_history", [])
        if any(not isinstance(it, dict) for it in h):
            h[:] = [it for it in h if isinstance(it, dict)]
        return h

    def _update_club_contrib(self, group_id: str, user_id: str, delta: int):
        if delta <= 0: return
        self._refresh_club_weekly_state(group_id); u = self._get_user_data(group_id, user_id)
        if not isinstance((info := self._get_clubs(group_id).get(u.get("club_id", ""))), dict): return
        info["weekly_contrib"] = _nonneg_int(info.get("weekly_contrib", 0)) + delta
        mi = self._normalize_club_members(info).setdefault(user_id, {"role": u.get("club_role", "成员"), "contrib": 0})
        mi["contrib"] = _nonneg_int(mi.get("contrib", 0)) + delta; u["club_contrib"] = _nonneg_int(u.get("club_contrib", 0)) + delta
        self._save_user_data(group_id, user_id, u); self._mark_dirty()

    def _load_template(self, template_path: str) -> str:
        if os.path.exists(template_path):
            try: return Path(template_path).read_text(encoding="utf-8")
            except Exception as e: logger.error(f"[宠物市场] 模板加载失败: {e}")
        return "<h1>{{title}}</h1><p>模板加载失败</p>"

    def _calculate_compound_interest(self, principal: int, rate: float, hours: int) -> int:
        try: principal, rate, hours = int(principal), float(rate), int(hours)
        except (TypeError, ValueError): return 0
        if principal <= 0 or rate <= 0 or hours <= 0: return 0
        try: final_amount = principal * ((1 + rate) ** hours)
        except (OverflowError, ValueError): return MAX_COMPOUND_INTEREST
        if not math.isfinite(final_amount): return MAX_COMPOUND_INTEREST
        return min(MAX_COMPOUND_INTEREST, max(0, int(final_amount - principal)))

    def _format_amount_change(self, before: int, after: int, label: str = "余额") -> str:
        d = after - before; return f"{label}：{before} -> {after} ({'+' if d >= 0 else ''}{d})"

    def _settle_bank_interest(self, user: Dict) -> int:
        bank, now = user.get("bank", 0), int(time.time()); user.setdefault("last_interest_time", now)
        if bank <= 0: user["last_interest_time"] = now; return 0
        last_interest = min(int(user.get("last_interest_time", now)), now)
        max_hours = int(self.config.get("bank_max_interest_time", 24))
        elapsed_hours = max(0, (now - last_interest) // 3600); hours = min(elapsed_hours, max_hours)
        if hours < 1: return 0
        interest = self._calculate_compound_interest(bank, self.config.get("bank_interest_rate", 0.004), hours)
        if interest > 0: user["coins"] = user.get("coins", 0) + interest
        user["last_interest_time"] = now if elapsed_hours > max_hours else last_interest + hours * 3600
        return interest

    def _update_loan_interest(self, user_data: Dict) -> int:
        self._settle_all_loans(user_data)
        if user_data.get("loan_amount", 0) <= 0: user_data["loan_principal"], user_data["loan_interest_frozen"], user_data["last_loan_interest_time"] = 0, False, int(time.time())
        return 0

    def _settle_all_loans(self, user_data: Dict) -> None:
        now = int(time.time())
        if (cd := user_data.get("casino_debt", 0)) > 0:
            ih, last = max(1, int(self.config.get("loan_settlement_casino_hours", 1))), user_data.get("last_casino_settlement_time", 0) or now
            if (ps := (now - last) // (ih * 3600)) > 0:
                rt = (float(self.config.get("casino_illegal_loan_interest_min", 0.1)) + float(self.config.get("casino_illegal_loan_interest_max", 0.3))) / 2
                for _ in range(ps):
                    cd = int(cd * (1 + rt))
                    if not math.isfinite(cd) or cd < 0: cd = user_data.get("casino_debt", 0); break
                user_data["casino_debt"], user_data["last_casino_settlement_time"] = cd, last + ps * ih * 3600
        lt, pr = user_data.get("loan_amount", 0), user_data.get("loan_principal", 0)
        if lt > 0 and not user_data.get("loan_interest_frozen", False):
            ih, last = max(1, int(self.config.get("loan_settlement_bank_hours", 6))), user_data.get("last_bank_loan_settlement_time", now)
            if (ps := (now - last) // (ih * 3600)) > 0:
                m = (1 + float(self.config.get("loan_interest_rate", 0.05))) ** (ih * ps)
                nl, mm = int(lt * (m if math.isfinite(m) else 1.0)), float(self.config.get("loan_interest_max_multiplier", 1.0))
                if mm > 0 and pr > 0: nl = min(nl, int(pr * (1 + mm)))
                ts = last + ps * ih * 3600; user_data["loan_amount"], user_data["last_bank_loan_settlement_time"], user_data["last_loan_interest_time"] = max(0, nl), ts, ts
        ih, lp = max(1, int(self.config.get("loan_settlement_personal_hours", 6))), user_data.get("last_personal_loan_settlement_time", now)
        if (pp := (now - lp) // (ih * 3600)) > 0:
            for ln in user_data.get("personal_loans", []):
                if "remaining" not in ln or ln.get("remaining", 0) <= 0: ln["remaining"] = int(ln.get("principal", 0) * (1 + ln.get("rate", 0) / 100))
                if (rem := ln.get("remaining", 0)) > 0 and math.isfinite(m := (1 + ln.get("rate", 0) / 100.0) ** pp): ln["remaining"] = int(rem * m)
            user_data["last_personal_loan_settlement_time"] = lp + pp * ih * 3600
        if (med := user_data.get("medical_debt", 0)) > 0:
            ih, lm = max(1, int(self.config.get("loan_settlement_medical_hours", 3))), user_data.get("last_medical_settlement_time", now)
            if (pm := (now - lm) // (ih * 3600)) > 0:
                if math.isfinite(m := (1 + float(self.config.get("medical_debt_interest_rate", 0.02))) ** pm): user_data["medical_debt"] = int(med * m)
                user_data["last_medical_settlement_time"] = lm + pm * ih * 3600

    def _get_total_personal_debt(self, user_data: Dict) -> int:
        return sum(l["remaining"] if ("remaining" in l and l["remaining"] > 0) else int(l.get("principal", 0) * (1 + l.get("rate", 0) / 100)) for l in user_data.get("personal_loans", []))

    def _apply_income_loan_repay(self, group_id: str, user_id: str, user_data: Dict, income: int) -> Tuple[int, List[str]]:
        if income <= 0: return income, []
        self._settle_all_loans(user_data)
        rate = max(0.0, min(1.0, float(self.config.get("income_auto_repay_rate", 0.2))))
        pool = int(income * rate)
        if pool <= 0: return income, []
        net, lines = income - pool, []
        for f, lbl in (("casino_debt", "赌场债务"), ("loan_amount", "银行贷款"), ("medical_debt", "医疗债务")):
            if (debt := user_data.get(f, 0)) > 0 and pool > 0:
                ded = min(pool, debt); user_data[f] = debt - ded; pool -= ded
                if ded > 0: lines.append(f"📋 自动还贷：{lbl} -{ded} 金币")
                if user_data[f] <= 0:
                    if f == "casino_debt": user_data["casino_loan_until"] = user_data["casino_loan_principal"] = 0
                    elif f == "loan_amount": user_data["loan_principal"], user_data["loan_interest_frozen"], user_data["loan_transfers"] = 0, False, []
        if (tp := self._get_total_personal_debt(user_data)) > 0 and pool > 0:
            for ln in user_data.get("personal_loans", []):
                if pool <= 0: break
                rem, lid = ln.get("remaining", int(ln.get("principal", 0) * (1 + ln.get("rate", 0) / 100))), ln.get("lender_id", "")
                if rem <= 0 or not lid or (part := min(pool, rem, int(pool * rem / tp) if tp > 0 else pool)) <= 0: continue
                ln["remaining"] = rem - part; pool -= part; ld = self._get_user_data(group_id, lid); louts = ld.get("personal_loans_out", [])
                for lo in louts:
                    if lo.get("borrower_id") == user_id and lo.get("created_at") == ln.get("created_at"): lo["remaining"] = lo.get("remaining", rem) - part; break
                ld["coins"] = ld.get("coins", 0) + part
                if ln["remaining"] <= 0: ld["personal_loans_out"] = [l for l in louts if not (l.get("borrower_id") == user_id and l.get("created_at") == ln.get("created_at"))]
                self._save_user_data(group_id, lid, ld); lines.append(f"📋 自动还贷：个人借贷（还放贷人） -{part} 金币")
            user_data["personal_loans"] = [ln for ln in user_data["personal_loans"] if ln.get("remaining", 1) > 0]
        return (net, lines) if lines else (income, [])

    def _get_loan_limit(self, level: int) -> int: return level * self.config.get("loan_limit_per_level", 5000)

    async def _check_and_liquidate(self, event: AstrMessageEvent, group_id: str, user_id: str, user_data: Dict) -> bool:
        if user_data.get("loan_interest_frozen", False): return False
        pr, loan, mult = user_data.get("loan_principal", 0), user_data.get("loan_amount", 0), self.config.get("loan_interest_max_multiplier", 1.0)
        if mult <= 0 or loan <= 0 or loan < int(pr * (1 + mult)): return False
        log, tot = ["🛑 【银行强制执行通知】", f"您的欠款 ({loan}) 已达到本金的 {1 + mult} 倍！", "银行依法启动资产强制清算程序..."], 0
        if (c := user_data.get("coins", 0)) > 1000 and (d := min(c - 1000, loan)) > 0:
            user_data["coins"] -= d; tot += d; log.append(f"🔻 强制划扣现金（超限部分）：{d} 金币")
        if (rem := loan - tot) > 0 and (b := user_data.get("bank", 0)) > 0:
            d = min(b, rem); user_data["bank"] -= d; tot += d; log.append(f"🔻 划扣银行存款：{d} 金币")
        if (rem := loan - tot) > 0 and (pets := self._get_user_pets(user_data)):
            sold = inc = 0
            for pid in list(pets):
                if inc >= rem: break
                pet = self._get_user_data(group_id, pid); pet["master"] = ""; inc += int(pet.get("value", 100) * 0.8); sold += 1
                user_data["pets"].remove(pid); user_data.setdefault("pet_acquisition_costs", {}).pop(pid, None); self._save_user_data(group_id, pid, pet)
            tot += inc; log.append(f"🔻 强制拍卖 {sold} 只宠物，获得 {inc} 金币")
        user_data["loan_amount"] = max(0, loan - tot)
        if user_data["loan_amount"] > 0:
            for f, desc, tr in (("loan_transfers", "存续期间的转账记录", "外部资金追回程序，将从收款人账户强制划扣！"), ("loan_robberies", "存续期间被抢劫流出的资金", "向抢劫者启动追回程序，将从其账户强制划扣！")):
                if recs := user_data.get(f, []):
                    for r in recs: self.debt_queue.append({"group_id": group_id, "debtor_id": user_id, "target_id": r["target"], "amount": r["amount"], "target_name": r.get("target_name", r["target"])})
                    user_data[f] = []; log.extend([f"🕵️ 发现 {len(recs)} 笔{desc}。", f"⚖️ 银行已启动{tr}" if f == "loan_transfers" else f"⚖️ 银行已{tr}"])
            user_data["loan_interest_frozen"] = True
            log.extend([f"⚠️ 资产抵扣后仍欠款 {user_data['loan_amount']} 金币。", "❄️ 剩余欠款利息已冻结，不再增加。", "🛡️ 请尽快打工还清剩余债务！"])
        else:
            user_data["loan_principal"], user_data["loan_interest_frozen"] = 0, False
            if (rc := abs(loan - tot)) > 0: user_data["coins"] = user_data.get("coins", 0) + rc; log.append(f"✅ 债务已结清！资产剩余 {rc} 金币退回余额。")
            else: log.append("✅ 债务已结清！")
        if (cc := user_data.get("coins", 0)) < INITIAL_COINS:
            user_data["coins"] = INITIAL_COINS; log.append(f"🎁 【失业救济金】发放低保 {INITIAL_COINS - cc} 金币，助力重新开始。")
        self._save_user_data(group_id, user_id, user_data); await event.send(MessageChain([star.Plain("\n".join(log))])); return True

    def _cfg(self, key: str, default=None): return self.config.get(key, get_config_default(key, default) if default is None else default)
    def _cfg_int(self, key: str, default=None) -> int: return int(self._cfg(key, default))
    def _cfg_float(self, key: str, default=None) -> float: return float(self._cfg(key, default))
    def _cfg_bool(self, key: str, default=None) -> bool: return bool(self._cfg(key, default))

    @staticmethod
    def _event_ctx(event: AstrMessageEvent) -> Tuple[str, str]: return str(event.message_obj.group_id), str(event.get_sender_id())

    @staticmethod
    def _extract_command_args(event: AstrMessageEvent) -> List[str]:
        parts = (event.message_str or "").strip().split()
        if not parts: return []
        return parts[2:] if parts[0] in ("/", "／") else parts[1:]

    @classmethod
    def _extract_command_tail(cls, event: AstrMessageEvent) -> str:
        return " ".join(cls._extract_command_args(event)).strip()

    @asynccontextmanager
    async def _sorted_pair_locks(self, group_id: str, uid1: str, uid2: str):
        a, b = str(uid1), str(uid2)
        if a == b:
            async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{a}"): yield
            return
        u1, u2 = sorted((a, b))
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{u1}"):
            async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{u2}"): yield

    def _guard_free_action(self, group_id: str, user_id: str, user_data: Dict, *, jail: bool = True, rest: bool = True, economy: bool = False, shift_illegal: Union[bool, str] = False, cooldown: Optional[Tuple[str, int]] = None) -> Optional[str]:
        if jail and (j := self._check_jailed(group_id, user_id))[0]: return f"⛓️ 你正在服刑中，剩余 {max(1, j[1] // 60)} 分钟，暂时无法执行此操作。"
        if rest and (rb := self._check_resting_block(user_data))[0]: return self._format_prison_action_block(rb[1], rb[2])
        if economy and (eb := self._check_economy_blocked(user_data))[0]: return eb[1]
        if shift_illegal and self._is_on_shift(user_data):
            if isinstance(shift_illegal, str):
                shift_cid = user_data.get("shift_career") or (user_data.get("career") or {}).get("id", "unemployed")
                if shift_illegal not in CAREER_SHIFT_ALLOWED_ACTIONS.get(shift_cid, ()):
                    return SHIFT_BLOCK_MSG
            else:
                return SHIFT_BLOCK_MSG
        if cooldown and (cd := self._check_cooldown(user_data, cooldown[0], cooldown[1]))[0]:
            m, s = divmod(max(0, int(cd[1])), 60); return self._format_cooldown_reminder(cd[1], f"⏳ 操作冷却中，请等待 {m}分{s}秒。")
        return None

    def _guard_prison_action(self, user_data: Dict, *, allow_confinement: bool = False, check_rest: bool = True, cooldown_field: Optional[str] = None, cooldown_label: str = "操作") -> Optional[str]:
        now = int(time.time())
        if not self._is_jailed_now(user_data): return "❌ 你目前不在监狱中。"
        if check_rest:
            blk, left, bt = self._check_resting_block(user_data)
            if blk and (bt != "prison_confinement" or not allow_confinement): return self._format_prison_action_block(left, bt)
        elif not allow_confinement and int(user_data.get("prison_confinement_until", 0) or 0) > now:
            return self._format_prison_action_block(int(user_data["prison_confinement_until"]) - now, "prison_confinement")
        if cooldown_field and (cu := int(user_data.get(cooldown_field, 0) or 0)) > now:
            m, s = divmod(cu - now, 60); return f"⏳ {cooldown_label}冷却中，还需 {m} 分 {s} 秒。" if m else f"⏳ {cooldown_label}冷却中，还需 {s} 秒。"
        return None

    def _render_chart_png(self, prefix: str, draw_fn, *, dpi: int = 120, pad_inches: Optional[float] = None) -> Optional[Path]:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        _setup_matplotlib_chinese_font()
        out_path = main_attr("_generated_png_path", _generated_png_path)(DATA_DIR, prefix)
        out_path.parent.mkdir(parents=True, exist_ok=True); fig = None
        try:
            fig = draw_fn(plt); kw = {"dpi": dpi, "bbox_inches": "tight"}
            if pad_inches is not None: kw["pad_inches"] = pad_inches
            plt.savefig(out_path, **kw)
        finally: plt.close(fig if fig is not None else "all")
        ttl, keep, grace = self._png_retention(prefix)
        main_attr("_reap_generated_pngs", _reap_generated_pngs)(DATA_DIR, prefix, current_path=out_path, ttl_seconds=ttl, keep_count=keep, grace_seconds=grace)
        return out_path
