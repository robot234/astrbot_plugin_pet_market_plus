"""用户数据 schema 迁移与容器快速校验工具（不依赖 AstrBot 运行时）。"""
from copy import deepcopy
from typing import Any, Callable, Dict, Iterable

USER_SCHEMA_VERSION = 3

LIST_FIELDS = {
    "pets", "transfer_history", "criminal_records", "casino_profit_log", "casino_inspect_times",
    "personal_loan_transfers", "stock_trade_history", "prison_rest_report", "rest_report",
    "pet_story_tags", "pet_event_log", "pet_achievements", "contest_history",
    "hidden_careers_unlocked", "personal_loans", "personal_loans_out", "investments",
    "evolution_path", "aml_frozen_inflows",
}
_STR_LIST_FIELDS = ("pets", "hidden_careers_unlocked", "evolution_path")
_PLAIN_LIST_FIELDS = tuple(LIST_FIELDS - set(_STR_LIST_FIELDS))
DICT_FIELDS = {
    "cooldowns", "analyst_report", "insider_tip", "bond_map", "daily_commissions",
    "pet_equipment", "pet_acquisition_costs", "career_task_progress", "achievement_stats",
    "diseases", "prison_assassinate_prep", "debt_terms", "mansions",
    "company_boss_by_group", "career_daily", "daily_tasks",
}
_SPECIAL_DICT_FIELDS = ("bond_map", "pet_equipment", "cooldowns", "company_boss_by_group", "career_daily", "daily_tasks", "daily_commissions", "diseases")
_PLAIN_DICT_FIELDS = tuple(DICT_FIELDS - set(_SPECIAL_DICT_FIELDS))


def _safe_int(val: Any, default: int = 0) -> int:
    if type(val) is int: return val
    try: return int(val or 0)
    except (TypeError, ValueError): return default


def normalize_user_containers(
    user: Dict[str, Any],
    _plain_lists=_PLAIN_LIST_FIELDS, _str_lists=_STR_LIST_FIELDS,
    _plain_dicts=_PLAIN_DICT_FIELDS, _special_dicts=_SPECIAL_DICT_FIELDS,
    _type=type, _list=list, _dict=dict, _str=str, _int=int,
) -> bool:
    """Repair only known user containers and return whether data changed (fast-path when clean)."""
    if _type(user) is not _dict and not isinstance(user, _dict):
        raise TypeError("user must be a dict")
    changed, uget = False, user.get
    for key in _plain_lists:
        if _type(uget(key)) is not _list:
            user[key] = []; changed = True
    for key in _str_lists:
        val = uget(key)
        if _type(val) is not _list:
            user[key] = []; changed = True
        elif val and any(_type(x) is not _str or not x for x in val):
            norm = [_str(item) for item in val if isinstance(item, (_str, _int)) and _str(item)]
            if norm != val:
                user[key], changed = norm, True
    for key in _plain_dicts:
        val = uget(key)
        if _type(val) is not _dict:
            user[key] = {}; changed = True
        elif val and any(_type(k) is not _str for k in val):
            user[key], changed = {_str(k): v for k, v in val.items()}, True
    for key in _special_dicts:
        val = uget(key)
        if _type(val) is not _dict:
            user[key] = {}; changed = True; continue
        if not val:
            continue
        non_str = any(_type(k) is not _str for k in val)
        norm = {_str(k): v for k, v in val.items()} if non_str else val
        if key == "bond_map":
            if non_str or any(_type(v) is not _int or v < 0 or v > 100 for v in norm.values()):
                cleaned = {k: max(0, min(100, _safe_int(v))) for k, v in norm.items()}
                if cleaned != val: user[key], changed = cleaned, True
        elif key == "pet_equipment":
            if non_str or any(_type(s) is not _dict or any(_type(sk) is not _str or _type(iv) is not _str or not iv for sk, iv in s.items()) for s in norm.values()):
                cleaned = {pid: {_str(sk): _str(iv) for sk, iv in slots.items() if isinstance(iv, (_str, _int)) and _str(iv)} for pid, slots in norm.items() if isinstance(slots, _dict)}
                if cleaned != val: user[key], changed = cleaned, True
        elif key == "cooldowns":
            if non_str or any(_type(v) is not _int for v in norm.values()):
                cleaned = {_str(k): _safe_int(v) for k, v in norm.items()}
                if cleaned != val: user[key], changed = cleaned, True
        elif key == "company_boss_by_group":
            if non_str or any(_type(v) is not _str or not v for v in norm.values()):
                cleaned = {_str(gid): _str(bid) for gid, bid in norm.items() if isinstance(bid, (_str, _int)) and _str(bid)}
                if cleaned != val: user[key], changed = cleaned, True
        elif key == "career_daily":
            if not non_str and all(k in ("date", "value") for k in norm) and ("date" not in norm or _type(norm["date"]) is _str) and ("value" not in norm or (_type(norm["value"]) is _int and norm["value"] >= 0)):
                continue
            cleaned = {}
            if isinstance(norm.get("date"), (_str, _int)): cleaned["date"] = _str(norm["date"])
            if "value" in norm: cleaned["value"] = max(0, _safe_int(norm.get("value", 0)))
            if cleaned != val: user[key], changed = cleaned, True
        elif key in ("daily_tasks", "daily_commissions"):
            tasks, prog = norm.get("tasks"), norm.get("progress")
            if non_str or ("tasks" in norm and (_type(tasks) is not _list or any(_type(t) is not _dict for t in tasks))) or ("progress" in norm and _type(prog) is not _dict):
                cleaned = dict(norm)
                if "tasks" in cleaned: cleaned["tasks"] = [t for t in tasks if isinstance(t, _dict)] if isinstance(tasks, _list) else []
                if "progress" in cleaned: cleaned["progress"] = prog if isinstance(prog, _dict) else {}
                if cleaned != val: user[key], changed = cleaned, True
        elif key == "diseases":
            if not non_str and all(_type(d) is _dict and _type(d.get("severity")) is _int and 1 <= d["severity"] <= 4 and _type(d.get("since_ts")) is _int and d["since_ts"] >= 0 for d in norm.values()):
                continue
            cleaned = {}
            for did, d in norm.items():
                if not isinstance(d, _dict): continue
                dc = dict(d)
                dc["severity"] = max(1, min(4, _safe_int(dc.get("severity", 1), 1)))
                dc["since_ts"] = max(0, _safe_int(dc.get("since_ts", 0)))
                cleaned[_str(did)] = dc
            if cleaned != val: user[key], changed = cleaned, True
    return changed


def migrate_user_data_schema(
    user: Dict[str, Any], *, now_ts: int, initial_coins: int,
    default_work_profile: Callable[[], Dict[str, Any]],
    random_choice: Callable[[Iterable[str]], str],
    pet_trait_ids: Iterable[str], pet_mood_ids: Iterable[str], pet_specialty_ids: Iterable[str],
) -> Dict[str, Any]:
    """幂等补齐用户数据 schema，保留已有业务值。"""
    if not isinstance(user, dict):
        raise TypeError("user must be a dict")
    for k in LIST_FIELDS:
        if not isinstance(user.get(k), list): user[k] = []
    for k in ("cooldowns", "analyst_report", "insider_tip", "bond_map", "daily_commissions", "pet_equipment", "pet_acquisition_costs", "career_task_progress", "achievement_stats", "diseases", "prison_assassinate_prep", "debt_terms", "mansions", "company_boss_by_group", "pet_specialty_exp"):
        if not isinstance(user.get(k), dict): user[k] = {}
    if not isinstance(user.get("net_worth_snapshot"), dict): user["net_worth_snapshot"] = {"value": 0, "time": 0}
    if not isinstance(user.get("work_profile"), dict): user["work_profile"] = deepcopy(default_work_profile())

    scalar_defaults = {
        "coins": initial_coins, "value": 100, "master": "", "nickname": "", "company_boss_id": None,
        "initialized": True, "last_active": now_ts, "for_sale": False, "for_sale_price": 0,
        "kidnap_pending_penalty": None, "bank": 0, "bank_level": 1, "loan_amount": 0,
        "loan_principal": user.get("loan_amount", 0), "loan_interest_frozen": False,
        "last_interest_time": now_ts, "last_loan_interest_time": now_ts,
        "last_bank_loan_settlement_time": user.get("last_loan_interest_time", now_ts),
        "last_personal_loan_settlement_time": now_ts, "last_medical_settlement_time": now_ts,
        "jailed_until": 0, "rob_fail_streak": 0, "rob_pending_penalty": None,
        "casino_win_streak": 0, "casino_lose_streak": 0, "casino_recent_wins": 0, "casino_recent_rounds": 0,
        "casino_last_bet_for_inspect": 0, "casino_last_bet_time": 0, "casino_last_round_dealer_controlled": False,
        "casino_fracture_until": 0, "casino_ban_revenge_until": 0, "casino_debt": 0,
        "casino_loan_until": 0, "casino_loan_principal": 0, "last_casino_settlement_time": 0,
        "insider_risk": 0.0, "leverage_count": 0, "prison_escape_cooldown_until": 0,
        "prison_rob_count": 0, "prison_ban_until": 0, "prison_event_cooldown_until": 0,
        "prison_alertness": 100, "prison_riot": 0, "prison_class": "", "prison_escape_fail_streak": 0,
        "prison_bribe_bonus": 0.0, "prison_scout_bonus": 0.0, "prison_rest_until": 0,
        "prison_assassinate_fail_count": 0, "prison_assassinate_heavy_fail_count": 0,
        "prison_assassinate_weapon_bonus": 0.0, "prison_confinement_until": 0,
        "prison_wound_level": 0, "prison_wound_reason": "", "prison_riot_fail_count": 0,
        "death_countdown_until": 0, "death_accept": False, "suicide_daily_count": 0, "suicide_daily_date": "",
        "club_id": "", "club_contrib": 0, "club_role": "", "pet_social_last_refresh": "",
        "mansion_id": 0, "mansion_mortgaged": False, "mansion_mortgage_until": 0, "medical_debt": 0,
        "active_insurance": "", "insurance_expiry": 0, "fatigue": 0, "fatigue_last_update": now_ts,
        "rest_until": 0, "next_investment_id": 1, "last_suicide_time": 0, "evolution_stage": "普通",
        "evolution_form": "", "evolution_fail_count": 0, "evolution_fail_streak": 0,
        "evolution_corruption": 0, "purify_count": 0, "last_disease_progress_time": 0,
        "last_idle_settlement": 0, "idle_streak": 0, "idle_summary": "",
        "relaxed_migration_version": 0, "debt_last_daily_settlement": now_ts, "career_switch_count": 0,
    }
    for k, v in scalar_defaults.items():
        if k not in user: user[k] = v
    for k, pool in (("pet_trait", pet_trait_ids), ("pet_mood", pet_mood_ids), ("pet_specialty", pet_specialty_ids)):
        choices = list(pool)
        if choices and user.get(k) not in choices: user[k] = random_choice(choices)
    normalize_user_containers(user)
    user["schema_version"] = USER_SCHEMA_VERSION
    return user
