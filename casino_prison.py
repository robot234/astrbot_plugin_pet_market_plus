# -*- coding: utf-8 -*-
"""赌场与监狱系统核心逻辑模块（不依赖 astrbot）。"""
import random
import time
from typing import Any, Dict, List, Tuple

ROULETTE_NUMBERS = list(range(0, 37))
_ROULETTE_REDS = frozenset((1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36))
SLOT_SYMBOLS = ["🍒", "🍋", "🍊", "🔔", "⭐", "7️⃣"]
_SLOT_WEIGHTS = (0.25, 0.22, 0.20, 0.15, 0.12, 0.06)
_SLOT_TRIPLE_PAYOUT = {"7️⃣": (100.0, "777 头奖！"), "⭐": (20.0, "三星大奖！"), "🔔": (10.0, "三铃！")}
GEM_OUTCOMES = [
    {"name": "碎石", "prob": 0.45, "gold": (0, 60), "item": None},
    {"name": "普通玉", "prob": 0.27, "gold": (80, 220), "item": None},
    {"name": "翡翠", "prob": 0.16, "gold": (250, 750), "item": None},
    {"name": "宝石", "prob": 0.08, "gold": (700, 1500), "item": "105"},
    {"name": "钻石", "prob": 0.03, "gold": (1800, 3600), "item": "104"},
    {"name": "传说宝石", "prob": 0.01, "gold": (4500, 9500), "item": "102"},
]
_MARK_SIX_TIERS = {
    (6, 1): (10000, "头奖"), (6, 0): (2000, "二奖"), (5, 1): (1000, "三奖"),
    (5, 0): (300, "四奖"), (4, 1): (120, "五奖"), (4, 0): (50, "六奖"),
    (3, 1): (25, "七奖"), (3, 0): (8, "八奖"), (2, 1): (6, "安慰奖"),
}


def blackjack_deal() -> List[int]:
    return [min(random.randint(1, 13), 10), min(random.randint(1, 13), 10)]


def blackjack_hit() -> int:
    return min(random.randint(1, 13), 10)


def blackjack_score(cards: List[int]) -> int:
    s = sum(11 if c == 1 else c for c in cards)
    aces = sum(1 for c in cards if c == 1)
    while s > 21 and aces:
        s -= 10
        aces -= 1
    return s


def roulette_spin() -> int:
    return random.choice(ROULETTE_NUMBERS)


def roulette_payout(bet_type: str, bet_value: Any, result: int) -> float:
    if bet_type == "数字":
        return 36.0 if bet_value == result else 0.0
    if result == 0:
        return 0.0
    checks = {
        "红": result in _ROULETTE_REDS, "黑": result not in _ROULETTE_REDS,
        "单": result % 2 == 1, "双": result % 2 == 0,
        "大": 19 <= result <= 36, "小": 1 <= result <= 18,
    }
    return 2.0 if checks.get(bet_type) else 0.0


def slot_spin() -> Tuple[str, str, str]:
    return tuple(random.choices(SLOT_SYMBOLS, weights=_SLOT_WEIGHTS, k=3))


def slot_payout(a: str, b: str, c: str) -> Tuple[float, str]:
    if a == b == c:
        return _SLOT_TRIPLE_PAYOUT.get(a, (5.0, "三连相同！"))
    return (1.5, "两连相同") if (a == b or b == c or a == c) else (0.0, "未中奖")


def pet_race_run(contestant_values: List[int]) -> List[int]:
    weights = [max(1, v) for v in contestant_values]
    order = list(range(len(weights)))
    order.sort(key=lambda i: random.random() ** (1.0 / weights[i]), reverse=True)
    return order


def pet_race_payout(rank: int, bet_amount: int, total_pool: int, n_contestants: int) -> int:
    return int(bet_amount * 2.5) if rank == 0 else 0


def gem_stone_open() -> Dict:
    r, cum = random.random(), 0.0
    for o in GEM_OUTCOMES:
        cum += o["prob"]
        if r < cum:
            lo, hi = o["gold"]
            return {"name": o["name"], "gold": random.randint(lo, hi) if hi > lo else lo, "item": o.get("item")}
    return GEM_OUTCOMES[-1]


def lottery_3d_draw() -> Tuple[int, int, int]:
    return (random.randint(0, 9), random.randint(0, 9), random.randint(0, 9))


def lottery_3d_match(user: Tuple[int, int, int], draw: Tuple[int, int, int]) -> int:
    return 1000 if user == draw else 0


def lottery_mark_six_draw() -> List[int]:
    return sorted(random.sample(range(1, 50), 7))


def lottery_mark_six_match(user_main: List[int], user_special: int, draw: List[int]) -> Tuple[int, str]:
    return _MARK_SIX_TIERS.get((len(set(user_main) & set(draw[:6])), int(user_special == draw[6])), (0, "未中奖"))


class CasinoManager:
    def __init__(self, data: Dict, config: Dict):
        self.data = data
        self.config = config or {}

    def get_house_bankroll(self, group_id: str) -> int:
        return self.data.get(f"bankroll_{group_id}", int(self.config.get("casino_house_bankroll", 500000)))

    def set_house_bankroll(self, group_id: str, value: int):
        self.data[f"bankroll_{group_id}"] = max(0, value)

    def add_house_bankroll(self, group_id: str, delta: int) -> int:
        v = self.get_house_bankroll(group_id) + delta
        self.set_house_bankroll(group_id, v)
        return v

    def get_last_replenish_amount(self, group_id: str) -> int:
        k = f"last_replenish_{group_id}"
        return int(self.data[k]) if k in self.data else int(self.config.get("casino_bankroll_replenish_per_hour", 1000))

    def set_last_replenish_amount(self, group_id: str, amount: int):
        self.data[f"last_replenish_{group_id}"] = amount

    def is_dealer_attention(self, group_id: str, bankroll: int, user_win_rate: float) -> bool:
        return bankroll < self.get_last_replenish_amount(group_id) / 2.0 or user_win_rate >= float(self.config.get("casino_dealer_attention_win_rate_threshold", 0.55))

    def dealer_control_roll(self, group_id: str, attention: bool) -> bool:
        base = float(self.config.get("casino_dealer_control_base_prob", 0.08))
        if attention:
            base = min(0.6, base * float(self.config.get("casino_dealer_control_attention_mult", 2.5)))
        return random.random() < base

    def raid_roll_with_attention(self, group_id: str, attention: bool) -> bool:
        p = float(self.config.get("casino_raid_probability", 0.02))
        if self.is_lucky_day(group_id):
            p *= float(self.config.get("casino_lucky_day_raid_multiplier", 2))
        if attention:
            p *= float(self.config.get("casino_abnormal_event_attention_mult", 1.5))
        return random.random() < p

    def heist_roll_with_attention(self, group_id: str, attention: bool) -> bool:
        p = float(self.config.get("casino_heist_probability", 0.015))
        return random.random() < (p * float(self.config.get("casino_abnormal_event_attention_mult", 1.5)) if attention else p)

    def get_hot_choice(self, group_id: str, game: str, choice_key: str) -> int:
        return self.data.get(f"hot_{group_id}_{game}_{choice_key}", 0)

    def inc_hot_choice(self, group_id: str, game: str, choice_key: str):
        k = f"hot_{group_id}_{game}_{choice_key}"
        self.data[k] = self.data.get(k, 0) + 1

    def is_lucky_day(self, group_id: str) -> bool:
        return time.localtime().tm_wday in (5, 6)

    def raid_roll(self, group_id: str) -> bool:
        return self.raid_roll_with_attention(group_id, False)

    def heist_roll(self, group_id: str) -> bool:
        return self.heist_roll_with_attention(group_id, False)

    def gambler_god_roll(self, group_id: str) -> bool:
        return random.random() < 0.02

    def odds_multiplier_win_streak(self, streak: int) -> float:
        return max(0.5, 1.0 - streak * float(self.config.get("casino_win_streak_odds_reduce", 0.05)))

    def odds_multiplier_lose_streak(self, streak: int) -> float:
        return 1.0 + streak * float(self.config.get("casino_lose_streak_odds_raise", 0.05))


class PrisonManager:
    def __init__(self, config: Dict):
        self.config = config or {}

    def labor_reward(self) -> Tuple[int, float]:
        return random.randint(int(self.config.get("prison_labor_coins_min", 10)), int(self.config.get("prison_labor_coins_max", 50))), float(self.config.get("prison_labor_reduce_hours", 0.5))

    def escape_roll(self) -> bool:
        return random.random() < float(self.config.get("prison_escape_success_rate", 0.25))

    def prison_rob_caught_roll(self) -> bool:
        return random.random() < 0.5
