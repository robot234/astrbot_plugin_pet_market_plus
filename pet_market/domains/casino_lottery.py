"""Domain commands mixin: casino_lottery."""
import random
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from astrbot.api.event import AstrMessageEvent

from ..constants import *
from ..runtime_bridge import session_lock_manager

_WELFARE_HELP = (
    "🎰 【福利彩票】玩法说明\n------------------\n规则：6个红球(1-33) + 1个蓝球(1-16)\n售价：200 金币/注\n指令：\n"
    "1. 机选：/福利彩票 机选 [注数]\n2. 自选：/福利彩票 1 5 10 15 20 25 8 (最后一位是蓝球)\n------------------\n"
    "🏆 奖级赔率（即买即开）：\n一等奖 (6+1): 10000倍 (200万)\n二等奖 (6+0): 1000倍 (20万)\n"
    "三等奖 (5+1): 300倍 (6万)\n四等奖 (5+0, 4+1): 40倍 (8000)\n五等奖 (4+0, 3+1): 15倍 (3000)\n六等奖 (1+1, 2+1, 0+1): 6倍 (1200)\n"
)
_CASINO_SAVE_ERR = "❌ 赌场结算保存失败，已恢复原状态；请稍后重试。"
_CASINO_META = {
    "blackjack": (2.0, "🃏 21点", "在21点中使用欺诈骰子被抓", 0.0, False, True, True),
    "roulette": (2.0, "🎡 轮盘", "在轮盘中使用欺诈骰子被抓", 2.0, False, True, False),
    "slots": (100.0, "🎰 老虎机", "在老虎机中使用欺诈骰子被抓", 3.0, False, True, False),
    "race": (2.5, "🏇 赛马", "在赛马中使用欺诈骰子被抓", 2.5, True, False, False),
}


def _welfare_prize(hr: int, hb: int) -> Tuple[int, str]:
    if hr == 6:
        return (10000, "一等奖") if hb else (1000, "二等奖")
    if hr == 5 and hb:
        return 300, "三等奖"
    if hr == 5 or (hr == 4 and hb):
        return 40, "四等奖"
    if hr == 4 or (hr == 3 and hb):
        return 15, "五等奖"
    return (6, "六等奖") if hb else (0, "未中奖")


class CasinoLotteryMixin:
    def _casino_check_can_bet(self, group_id: str, amount: int, max_multiplier: float) -> Optional[str]:
        """下注前检查：资金池为空或超出安全限额返回提示语，否则返回 None。"""
        bankroll = self.casino_manager.get_house_bankroll(group_id)
        if bankroll <= 0:
            return "庄家跑路了，正在筹集资金，1小时后再开。"
        safety = self._cfg_float("casino_max_bet_safety_factor", 2)
        max_bet = max(1, int(bankroll / (max_multiplier * (safety if safety > 0 else 2.0))))
        return f"庄家现在底裤都快亏没了，本局最高下注限额为 {max_bet} 金币。" if amount > max_bet else None

    async def _check_casino_access(self, group_id: str, user_id: str, *, jail_msg: str = "🔒 监狱中无法进入赌场。", check_ban: bool = True) -> Optional[str]:
        if self._check_jailed(group_id, user_id)[0]:
            return jail_msg
        blocked, shift_msg = self._check_shift_block_illegal(group_id, user_id, "casino")
        if blocked:
            return shift_msg
        if check_ban:
            async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
                u, now = self._get_user_data(group_id, user_id), int(time.time())
                if u.get("casino_banned_until", 0) > now:
                    return "⛔ 你因作弊被赌场列入黑名单，暂时无法参与赌场游戏。"
                if u.get("casino_ban_revenge_until", 0) > now:
                    return f"⛔ 庄家报复中：你被禁止进入赌场，剩余 {(u['casino_ban_revenge_until'] - now) // 60} 分钟。"
        return None

    def _casino_career_footer(self, user: Dict, scene: str, *tips: Optional[str], daily: Optional[List[str]] = None) -> str:
        cid = (user.get("career") or {}).get("id", "unemployed")
        ev, flv = self._get_career_status_event_text(user, cid, scene), self._get_career_status_flavor(user, cid, scene)
        parts = [p for p in (*tips, ev, f"🎴 {flv}" if flv else None) if p] + list(daily or ())
        return ("\n" + "\n".join(parts)) if parts else ""

    def _casino_commit(self, group_id: str, user_id: str, user: Dict, tx, ok_msg: str, fail_msg: str = _CASINO_SAVE_ERR) -> str:
        self._save_user_data(group_id, user_id, user)
        return ok_msg if self._commit_casino_transaction(tx) else fail_msg

    def _casino_raid_or_heist(self, group_id: str, user_id: str, user: Dict, tx, att: bool, header: str) -> Optional[str]:
        if self.casino_manager.raid_roll_with_attention(group_id, att):
            rate, coins = self._cfg_float("casino_raid_player_confiscate_rate", 0.1), user.get("coins", 0)
            conf = int(coins * rate)
            user["coins"] = max(0, coins - conf)
            jail_p = self._cfg_float("casino_raid_jail_probability", 1.0) * max(0.0, 1.0 - self._get_career_effects(user).get("casino_raid_jail_reduce", 0.0))
            jailed_hit = random.random() < jail_p
            jail_h = self._cfg_int("casino_raid_jail_hours", 12)
            if jailed_hit:
                user["jailed_until"] = max(int(user.get("jailed_until", 0) or 0), int(time.time())) + jail_h * 3600
                self._add_criminal_record(group_id, user_id, "赌场突袭入狱")
                self._refresh_prison_class(user)
            tail = f"，并被关进监狱 {jail_h} 小时！" if jailed_hit else f"（{int(rate * 100)}%）。"
            return self._casino_commit(group_id, user_id, user, tx, f"{header}\n🚨 警察突袭！你被没收 {conf} 金币{tail}")
        if self.casino_manager.heist_roll_with_attention(group_id, att):
            rate, coins = self._cfg_float("casino_heist_loss_rate", 0.2), user.get("coins", 0)
            lost = int(coins * rate)
            user["coins"] = max(0, coins - lost)
            got_div = random.random() < self._cfg_float("casino_heist_dividend_probability", 0.1)
            if got_div:
                user["coins"] += int(lost * 2)
            return self._casino_commit(group_id, user_id, user, tx, f"{header}\n💀 黑吃黑！赌场被抢，你损失 {lost} 金币{f'后分到赃款 {int(lost * 2)} 金币。' if got_div else '。'}")
        return None

    def _casino_play_round(self, game_type: str, group_id: str, user: Dict, amount: int, st: Dict, opt: Dict) -> Tuple[int, float, bool, Any, bool, bool]:
        cp = self._casino_prison
        if game_type == "blackjack":
            att = self.casino_manager.is_dealer_attention(group_id, self.casino_manager.get_house_bankroll(group_id), st["w"] / max(1, st["n"]))
            ctrl = self.casino_manager.dealer_control_roll(group_id, att)
            pc, dc = cp.blackjack_deal(), cp.blackjack_deal()
            ps, ds = cp.blackjack_score(pc), cp.blackjack_score(dc)
            while ds < 17:
                dc.append(cp.blackjack_hit())
                ds = cp.blackjack_score(dc)
            cheat = user.get("illegal_cheat_dice_charges", 0) > 0
            if cheat:
                user["illegal_cheat_dice_charges"] -= 1
                win = 1
            else:
                win = -1 if (ps > 21 or ctrl) else (1 if (ds > 21 or ps > ds) else (-1 if ps < ds else 0))
            return win, (2.0 if win == 1 else (1.0 if win == 0 else 0.0)), cheat, (pc, ps, dc, ds), att, ctrl
        cheat = user.get("illegal_cheat_dice_charges", 0) > 0
        if game_type == "roulette":
            if cheat:
                user["illegal_cheat_dice_charges"] -= 1
                mult = float(opt.get("max_mult", 2.0) or 2.0)
                return 1, mult, True, opt.get("bet_value") if opt.get("bet_value") is not None else "红", False, False
            res = cp.roulette_spin()
            mult = cp.roulette_payout(opt["bet_type"], opt["bet_value"], res)
            return (1 if mult > 0 else -1), mult, False, res, False, False
        if game_type == "slots":
            if cheat:
                user["illegal_cheat_dice_charges"] -= 1
                mult = float(_CASINO_META["slots"][0])
                return 1, mult, True, ("7", "7", "7", "欺诈骰子大奖"), False, False
            a, b, c = cp.slot_spin()
            mult, desc = cp.slot_payout(a, b, c)
            return (1 if mult > 0 else -1), mult, False, (a, b, c, desc), False, False
        pet_list = opt["pet_list"]
        user_pets = set(user.get("pets", []) or ())
        total_w = sum(max(1, v) for _, v in pet_list)
        owned_w = sum(max(1, v) for pid, v in pet_list if pid in user_pets)
        win_prob = owned_w / max(1, total_w)
        race_mult = round(min(5.0, max(1.05, 0.92 / max(0.05, win_prob))), 2) if owned_w > 0 else 0.0
        if cheat:
            user["illegal_cheat_dice_charges"] -= 1
            return 1, (race_mult if race_mult > 0 else float(_CASINO_META["race"][0])), True, (race_mult if race_mult > 0 else float(_CASINO_META["race"][0])), False, False
        is_mine = pet_list[cp.pet_race_run([v for _, v in pet_list])[0]][0] in user_pets
        return (1 if is_mine else -1), (race_mult if is_mine else 0.0), False, race_mult, False, False

    def _casino_round_header(self, game_type: str, idx: int, payout: int, out: int, amount: int, detail: Any, opt: Dict) -> str:
        if game_type == "blackjack":
            pc, ps, dc, ds = detail
            return f"🃏 21点 x{idx + 1}\n你的牌：{pc}={ps} 庄家：{dc}={ds}\n{'✅ 赢 ' + str(payout) + ' 金币' if out == 1 else '平局' if out == 0 else '❌ 输'}"
        if game_type == "roulette":
            return f"🎡 轮盘 x{idx + 1} 开奖：{detail}\n下注：{opt['label']}\n{'✅ 赢 ' + str(payout) + ' 金币' if payout > 0 else '❌ 输'}"
        if game_type == "slots":
            a, b, c, desc = detail
            return f"🎰 老虎机 x{idx + 1} [{a}][{b}][{c}] {desc}\n{'✅ 赢 ' + str(payout) + ' 金币' if payout > 0 else '❌ 输'}"
        return f"🏇 赛马 x{idx + 1}：你的宠物夺冠（动态赔率 {detail}x）！获得 {payout} 金币"

    async def _run_casino_game(self, game_type: str, group_id: str, user_id: str, amount: int, count: int, opt: Optional[Dict] = None) -> str:
        opt = opt or {}
        base_mult, title, cheat_reason, cheat_mult, per_round, odds_bonus, track_daily = _CASINO_META[game_type]
        max_mult = opt.get("max_mult", base_mult)
        if (err := self._casino_check_can_bet(group_id, amount, max_mult)):
            return err
        total_bet, daily = amount * count, []
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            tx = self._begin_casino_transaction()
            if tx is None:
                return "❌ 数据存储当前不可用，本次赌场游戏已取消，请检查存储后重试。"
            user = self._get_user_data(group_id, user_id)
            if user.get("coins", 0) < total_bet:
                return "❌ 余额不足。"
            if game_type == "race":
                pets = self._get_pets_in_group(group_id)
                if len(pets) < 2:
                    return "❌ 群内至少需要 2 只宠物才能赛马。"
                opt["pet_list"] = [(uid, d.get("value", 100)) for uid, d in list(pets.items())[:8]]
            if not per_round:
                user["coins"] -= total_bet

            wins = losses = draws = total_payout = 0
            last_detail: Any = None
            st = {"w": int(user.get("casino_recent_wins", 0) or 0), "n": int(user.get("casino_recent_rounds", 0) or 0), "log": list(user.get("casino_profit_log") or [])}
            for r in range(count):
                if per_round:
                    user["coins"] -= amount
                out, mult, cheat, detail, att, ctrl = self._casino_play_round(game_type, group_id, user, amount, st, opt)
                if cheat_mult > 0 and mult <= 0 and user.get("illegal_cheat_dice_charges", 0) > 0:
                    user["illegal_cheat_dice_charges"] -= 1
                    cheat, out, mult = True, 1, cheat_mult
                payout = int(amount * mult)
                if out == 1 and payout > 0:
                    if odds_bonus and payout > amount:
                        ob = min(0.05, max(0.0, float(self._get_career_effects(user).get("casino_odds_bonus", 0.0) or 0.0)))
                        payout = amount + int((payout - amount) * (1.0 + ob))
                    cid = (user.get("career") or {}).get("id", "unemployed")
                    rm = float(self._get_career_status_modifiers(user, cid, "gamble").get("reward_mult", 1.0) or 1.0)
                    if payout > amount:
                        payout = amount + int((payout - amount) * min(1.05, rm))
                payout = min(payout, self.casino_manager.get_house_bankroll(group_id))
                if payout > 0:
                    if out == 1:
                        self.casino_manager.add_house_bankroll(group_id, -payout)
                    user["coins"] += payout
                total_payout += payout
                if out == 1:
                    wins += 1
                    self._inc_career_task_progress(user, "casino_win")
                    user["casino_win_streak"], user["casino_lose_streak"] = user.get("casino_win_streak", 0) + 1, 0
                elif out == -1:
                    losses += 1
                    user["casino_lose_streak"], user["casino_win_streak"] = user.get("casino_lose_streak", 0) + 1, 0
                else:
                    draws += 1
                now_ts = int(time.time())
                user.update(casino_last_bet_for_inspect=amount, casino_last_bet_time=now_ts, casino_last_game_type=game_type)
                last_detail = detail
                if game_type == "blackjack":
                    plog = st["log"]
                    plog.append({"t": now_ts, "profit": payout - amount})
                    while plog and plog[0]["t"] < now_ts - 600:
                        plog.pop(0)
                    st["n"], st["w"] = st["n"] + 1, st["w"] + int(out == 1)
                    if st["n"] >= 50:
                        st["n"] = st["w"] = 0
                    user.update(casino_profit_log=plog[-100:], casino_recent_wins=st["w"], casino_recent_rounds=st["n"], casino_last_round_dealer_controlled=ctrl)
                header = self._casino_round_header(game_type, r, payout, out, amount, detail, opt)
                if cheat and random.random() < float(user.get("illegal_cheat_dice_discovery_rate", 0.15) or 0.15):
                    pen = SHOP_ITEMS.get("118", {}).get("effects", {}).get("penalty", {"jail_hours": 6, "fine": 5000})
                    tip = self._apply_illegal_penalty(group_id, user_id, user, pen, cheat_reason)
                    ban_h = self._cfg_int("casino_cheat_ban_hours", 24)
                    user["casino_banned_until"] = int(time.time()) + ban_h * 3600
                    self._increase_illegal_stat(user, "cheat_dice_caught", 1)
                    return self._casino_commit(group_id, user_id, user, tx, f"{header}\n🚨 你使用欺诈骰子被赌场与警方联手抓获！{tip}\n⛔ 你在未来 {ban_h} 小时内被禁止进入赌场。")
                self._save_user_data(group_id, user_id, user)
                if game_type == "blackjack" and (ev_msg := self._casino_raid_or_heist(group_id, user_id, user, tx, att, header)):
                    return ev_msg

            ctip = self._gain_career_exp(group_id, user_id, user, self._cfg_int("career_exp_base_gamble", 35) * count + max(1, total_bet // 200), "gamble")
            rtip = self._gain_career_resource(user, "gambler", max(1, wins + count // 2))
            self._record_shift_career_action(user, "casino")
            if track_daily and wins > 0:
                daily = self._inc_daily_task_progress(group_id, user_id, user, "daily_casino_win", wins) + self._inc_daily_task_progress(group_id, user_id, user, "daily_leisure_count", 1)
            self._save_user_data(group_id, user_id, user)
            if not self._commit_casino_transaction(tx):
                return _CASINO_SAVE_ERR

        hint = self._format_career_effects_hint(user, "casino") if ((total_payout > total_bet) if game_type == "blackjack" else (total_payout > 0)) else ""
        if count > 1:
            stat = f"赢{wins} 输{losses} 平{draws}" if game_type == "blackjack" else f"赢{wins}局"
            body = f"{title} x{count}（{stat}）\n净收益：{total_payout - total_bet:+d} 金币（总获得 {total_payout}）{hint}"
        elif game_type == "blackjack":
            pc, ps, dc, ds = last_detail
            tail = f"✅ 赢！获得 {total_payout} 金币{hint}" if wins else ("平局，退还本金" if draws else "❌ 输，庄家收走下注")
            body = f"🃏 21点\n你的牌：{pc} = {ps}\n庄家：{dc} = {ds}\n{tail}"
        elif game_type == "roulette":
            body = f"🎡 轮盘开奖：{last_detail}\n下注：{opt['label']}\n{'✅ 赢 ' + str(total_payout) + ' 金币' + hint if total_payout > 0 else '❌ 输'}"
        elif game_type == "slots":
            a, b, c, desc = last_detail
            body = f"🎰 老虎机 [{a}][{b}][{c}] {desc}\n{'✅ 赢 ' + str(total_payout) + ' 金币' + hint if total_payout > 0 else '❌ 输'}"
        else:
            body = f"🏇 赛马结果：{'你的宠物夺冠！获得 ' + str(total_payout) + ' 金币' + hint if wins else '冠军是其他玩家的宠物，你输了 ' + str(amount) + ' 金币'}"
        return body + self._casino_career_footer(user, "gamble", ctip, rtip, daily=daily)

    async def _settle_lottery(self, group_id: str, user_id: str, cost: int, draw_fn: Callable[[], Tuple[int, Any]], low_msg: str):
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            before = user.get("coins", 0)
            if before < cost:
                return low_msg, before, before, None
            user["coins"] = before - cost
            prize, payload = draw_fn()
            user["coins"] += prize
            self._save_user_data(group_id, user_id, user)
            return None, before, user["coins"], (prize, payload)

    async def welfare_lottery(self, event: AstrMessageEvent):
        """双色球彩票：红球1-33选6，蓝球1-16选1"""
        group_id, user_id = self._event_ctx(event)
        args = event.message_str.split()
        if len(args) < 2:
            yield event.plain_result(_WELFARE_HELP)
            return
        mode, numbers, count = "manual", [], 1
        if args[1] == "机选":
            mode = "auto"
            if len(args) > 2 and args[2].isdigit():
                count = int(args[2])
                if not 1 <= count <= 50:
                    yield event.plain_result("❌ 单次机选最多 50 注。")
                    return
        else:
            nums = [int(x) for x in args[1:] if x.isdigit()]
            if len(nums) != 7:
                yield event.plain_result("❌ 自选号码必须是 7 个数字（6红+1蓝）。")
                return
            reds, blue = nums[:6], nums[6]
            if len(set(reds)) != 6:
                yield event.plain_result("❌ 红球号码不能重复。")
                return
            if any(not 1 <= r <= 33 for r in reds) or not 1 <= blue <= 16:
                yield event.plain_result("❌ 号码范围错误：红球1-33，蓝球1-16。")
                return
            numbers = [sorted(reds), blue]
        price, total_cost = 200, 200 * count

        def draw():
            wr, wb = sorted(random.sample(range(1, 34), 6)), random.randint(1, 16)
            bets = [(sorted(random.sample(range(1, 34), 6)), random.randint(1, 16)) for _ in range(count)] if mode == "auto" else [(numbers[0], numbers[1])]
            detail, total = {}, 0
            for ur, ub in bets:
                m, rk = _welfare_prize(len(set(ur) & set(wr)), int(ub == wb))
                if m > 0:
                    total += price * m
                    detail[rk] = detail.get(rk, 0) + 1
            return total, (wr, wb, bets, detail)

        err, before, after, res = await self._settle_lottery(group_id, user_id, total_cost, draw, f"❌ 余额不足！需要 {total_cost} 金币。")
        if err:
            yield event.plain_result(err)
            return
        total_prize, (wr, wb, bets, detail) = res
        msg = [f"🎰 【福利彩票开奖】 (花费 {total_cost})", f"🔴 本期红球：{wr}", f"🔵 本期蓝球：{wb}", "-" * 20]
        if count == 1:
            msg.extend([f"你的号码：{bets[0][0]} + {bets[0][1]}", f"🎉 恭喜中奖！获得 {total_prize} 金币！" if total_prize > 0 else "💔 很遗憾，未能中奖。"])
        else:
            msg.append(f"📊 投注 {count} 注，共中奖 {sum(detail.values())} 注")
            msg.extend(([f"   - {k}: {v} 注" for k, v in detail.items()] + [f"💰 总计奖金：{total_prize} 金币"]) if total_prize > 0 else ["💔 全军覆没，本次未中奖。"])
        msg.append(self._format_amount_change(before, after, "💵 余额"))
        yield event.plain_result("\n".join(msg))

    async def casino_hall(self, event: AstrMessageEvent):
        """赌场大厅：查看游戏与庄家资金池"""
        group_id, user_id = self._event_ctx(event)
        blocked, shift_msg = self._check_shift_block_illegal(group_id, user_id, "casino")
        if blocked:
            yield event.plain_result(shift_msg)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            if self._settle_illegal_software(group_id, user_id, user):
                self._save_user_data(group_id, user_id, user)
        yield event.plain_result("\n".join([
            "🎰 【赌场大厅】", f"庄家资金池：{self.casino_manager.get_house_bankroll(group_id)} 金币（大额下注可能无法支付）",
            "幸运日：赔率翻倍，但警察突袭概率提高" if self.casino_manager.is_lucky_day(group_id) else "今日非幸运日", "",
            "游戏：/21点 金额 [次数] | /轮盘 红/黑/单/双/大/小/数字 金额 [次数] | /老虎机 金额 [次数]",
            "/赛马 金额 [次数] | /赌石 [次数] | /验牌 [金额]（质疑庄家作弊，限任意赌场游戏后5分钟内）",
            "/赌场借贷 金额 | /赌场还债 金额", "地下赌局：/开赌局 金额 | /参与赌局 [局号]",
        ]))

    async def casino_blackjack(self, event: AstrMessageEvent):
        """21点：/21点 金额 [次数]（庄家17点停牌，支持多次如 /21点 1000 10）"""
        group_id, user_id = self._event_ctx(event)
        if (denied := await self._check_casino_access(group_id, user_id)):
            yield event.plain_result(denied)
            return
        max_batch = self._cfg_int("casino_batch_max", 20)
        amount, count = self._extract_amount_and_count(event, max_batch)
        if not amount or amount < 50:
            yield event.plain_result("❌ 用法：/21点 金额 [次数]（最低 50 金币，如 /21点 1000 10）")
            return
        yield event.plain_result(await self._run_casino_game("blackjack", group_id, user_id, amount, count))

    async def casino_inspect_cards(self, event: AstrMessageEvent):
        """验牌：对上一局赌场游戏提出质疑，验中获双倍赌注，验错扣双倍赌注。用法：/验牌 [金额]"""
        group_id, user_id = self._event_ctx(event)
        if (denied := await self._check_casino_access(group_id, user_id, jail_msg="🔒 监狱中无法使用验牌。", check_ban=False)):
            yield event.plain_result(denied)
            return
        bet = self._extract_amount(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            tx = self._begin_casino_transaction()
            if tx is None:
                yield event.plain_result("❌ 数据存储当前不可用，验牌已取消，请检查存储后重试。")
                return
            user, now_ts = self._get_user_data(group_id, user_id), int(time.time())
            use_bet = min(bet, int(user.get("casino_last_bet_for_inspect", 0) or 0)) if (bet and bet > 0) else int(user.get("casino_last_bet_for_inspect", 0) or 0)
            double_bet = use_bet * 2
            err = (
                "⛔ 你被赌场列入黑名单，无法验牌。" if user.get("casino_banned_until", 0) > now_ts else
                "⛔ 庄家报复期间无法验牌。" if user.get("casino_ban_revenge_until", 0) > now_ts else
                "❌ 验牌仅限刚玩完赌场游戏后 5 分钟内使用，且需有上局下注记录。" if now_ts - int(user.get("casino_last_bet_time", 0) or 0) > self._cfg_int("casino_inspect_max_age_seconds", 300) else
                "❌ 没有可验牌的上局下注记录，请先玩一局赌场游戏。" if use_bet <= 0 else
                f"❌ 验牌失败时需扣除 {double_bet} 金币，当前余额不足。" if user.get("coins", 0) < double_bet else None
            )
            if err:
                yield event.plain_result(err)
                return
            ctrl = (user.get("casino_last_game_type") or "blackjack") == "blackjack" and bool(user.get("casino_last_round_dealer_controlled", False))
            eff = self._get_career_effects(user)
            prob = max(0.1, min(0.9, self._cfg_float("casino_inspect_success_prob", 0.4) + (self._cfg_float("casino_inspect_success_bonus_if_cheat", 0.25) if ctrl else 0.0) + eff.get("casino_inspect_success_bonus", 0.0)))
            times = [t for t in (user.get("casino_inspect_times") or []) if t >= now_ts - 3600] + [now_ts]
            user["casino_inspect_times"] = times
            if random.random() < prob:
                actual = min(double_bet, self.casino_manager.get_house_bankroll(group_id))
                user["coins"] += actual
                self.casino_manager.add_house_bankroll(group_id, -actual)
                msg = f"🃏 验牌成功！庄家作弊被逮个正着，你获得 {actual} 金币（双倍赌注）。"
            else:
                user["coins"] -= double_bet
                if len(times) >= self._cfg_int("casino_inspect_frequent_threshold", 3):
                    ban_min = self._cfg_int("casino_inspect_revenge_ban_minutes", 30)
                    user["casino_ban_revenge_until"] = now_ts + ban_min * 60
                    recover = sum(e["profit"] for e in (user.get("casino_profit_log") or []) if e.get("t", 0) >= now_ts - 600 and e.get("profit", 0) > 0)
                    user["coins"] = max(0, user.get("coins", 0) - recover)
                    parts = ([f"回收你 10 分钟内收益 {recover} 金币"] if recover > 0 else []) + [f"禁止进入赌场 {ban_min} 分钟"]
                    if random.random() < self._cfg_float("casino_inspect_revenge_fracture_prob", 0.35) * max(0.0, 1.0 - eff.get("casino_dealer_revenge_fracture_reduce", 0.0)):
                        fh = self._cfg_int("casino_inspect_revenge_fracture_hours", 2)
                        user["casino_fracture_until"] = now_ts + fh * 3600
                        parts.append(f"且你被打骨折，{fh} 小时内打工/训练效率降低")
                    msg = f"⚠️ 庄家报复！{'，'.join(parts)}。"
                else:
                    msg = f"🃏 验牌失败！未发现异常，扣除 {double_bet} 金币（双倍赌注）。"
            yield event.plain_result(self._casino_commit(group_id, user_id, user, tx, msg, "❌ 验牌结算保存失败，已恢复原状态；请稍后重试。"))

    async def casino_roulette(self, event: AstrMessageEvent):
        """轮盘：/轮盘 红|黑|单|双|大|小|数字 金额 [次数]（支持多次如 /轮盘 红 1000 10）"""
        group_id, user_id = self._event_ctx(event)
        if (denied := await self._check_casino_access(group_id, user_id)):
            yield event.plain_result(denied)
            return
        parts = event.message_str.split()
        if len(parts) < 3:
            yield event.plain_result("❌ 用法：/轮盘 红|黑|单|双|大|小|数字 金额 [次数]。数字下注：/轮盘 数字 0-36 金额 [次数]")
            return
        bet_type = parts[1].strip()
        if bet_type not in ("红", "黑", "单", "双", "大", "小", "数字"):
            yield event.plain_result("❌ 下注类型：红/黑/单/双/大/小/数字")
            return
        is_num = bet_type == "数字" and len(parts) >= 4
        try:
            bet_value = int(parts[2]) if is_num else None
            if is_num and not 0 <= bet_value <= 36:
                raise ValueError()
            idx = 3 if is_num else 2
            amount, count = int(parts[idx]), int(parts[idx + 1]) if len(parts) > idx + 1 else 1
        except (ValueError, IndexError):
            yield event.plain_result("❌ 数字下注格式：/轮盘 数字 0-36 金额 [次数]" if is_num else "❌ 用法：/轮盘 红|黑|单|双|大|小 金额 [次数]")
            return
        count = max(1, min(count, self._cfg_int("casino_batch_max", 20)))
        if amount < 50:
            yield event.plain_result("❌ 最低下注 50 金币。")
            return
        label = f"{bet_type}{f' {bet_value}' if bet_value is not None else ''}"
        yield event.plain_result(await self._run_casino_game(
            "roulette", group_id, user_id, amount, count, {"bet_type": bet_type, "bet_value": bet_value, "label": label, "max_mult": 36.0 if bet_type == "数字" else 2.0}
        ))

    async def casino_slots(self, event: AstrMessageEvent):
        """老虎机：/老虎机 金额 [次数]（支持多次如 /老虎机 1000 10）"""
        group_id, user_id = self._event_ctx(event)
        if (denied := await self._check_casino_access(group_id, user_id)):
            yield event.plain_result(denied)
            return
        max_batch = self._cfg_int("casino_batch_max", 20)
        amount, count = self._extract_amount_and_count(event, max_batch)
        if not amount or amount < 20:
            yield event.plain_result("❌ 用法：/老虎机 金额 [次数]（最低 20 金币，如 /老虎机 1000 10）")
            return
        yield event.plain_result(await self._run_casino_game("slots", group_id, user_id, amount, count))

    async def casino_pet_race(self, event: AstrMessageEvent):
        """赛马：用宠物赛跑下注。/赛马 金额 [次数]（支持多次如 /赛马 1000 10）"""
        group_id, user_id = self._event_ctx(event)
        if (denied := await self._check_casino_access(group_id, user_id)):
            yield event.plain_result(denied)
            return
        max_batch = self._cfg_int("casino_batch_max", 20)
        amount, count = self._extract_amount_and_count(event, max_batch)
        if not amount or amount < 30:
            yield event.plain_result("❌ 用法：/赛马 金额 [次数]（最低 30 金币，如 /赛马 1000 10）")
            return
        yield event.plain_result(await self._run_casino_game("race", group_id, user_id, amount, count))

    async def gem_stone(self, event: AstrMessageEvent):
        """赌石：购买未鉴定原石，打开随机获得宝石或金币。支持多次：/赌石 10"""
        group_id, user_id = self._event_ctx(event)
        if (denied := await self._check_casino_access(group_id, user_id, jail_msg="🔒 监狱中无法参与赌石。", check_ban=False)):
            yield event.plain_result(denied)
            return
        args = event.message_str.split()
        count = 1
        if len(args) >= 2 and args[1].isdigit():
            max_batch = int(self.config.get("gem_stone_batch_max", 100))
            count = max(1, min(int(args[1]), max_batch))
        price = self._cfg_int("gem_stone_price", 500)
        total_cost = price * count
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            if user.get("coins", 0) < total_cost:
                yield event.plain_result(f"❌ 余额不足，{count} 块原石需要 {total_cost} 金币（单价 {price}）。")
                return
            user["coins"] -= total_cost
            eff, smods = self._get_career_effects(user), self._get_career_status_modifiers(user, (user.get("career") or {}).get("id", "unemployed"), "collect")
            inv, total_gold, summary, gained = user.setdefault("inventory", {}), 0, {}, {}
            for _ in range(count):
                self._inc_career_task_progress(user, "gem_stone_count")
                res = self._casino_prison.gem_stone_open()
                total_gold += int(int(res["gold"] * (1.0 + eff.get("gem_stone_gold_bonus", 0.0))) * smods.get("reward_mult", 1.0))
                summary[res["name"]] = summary.get(res["name"], 0) + 1
                if (iname := res.get("item")):
                    qty = 1 + int(random.random() < eff.get("gem_stone_item_bonus", 0.0)) + int(random.random() < smods.get("extra_item_rate", 0.0))
                    inv[iname], gained[iname] = inv.get(iname, 0) + qty, gained.get(iname, 0) + qty
            user["coins"] += total_gold
            daily = self._inc_daily_task_progress(group_id, user_id, user, "daily_gem_stone_count", count) + self._inc_daily_task_progress(group_id, user_id, user, "daily_leisure_count", 1)
            rtip = self._gain_career_resource(user, "collector", max(1, count + total_gold // 1000))
            self._save_user_data(group_id, user_id, user)
        hint = self._format_career_effects_hint(user, "gem_stone")
        msg = (
            f"💎 赌石结果：{max(summary.items(), key=lambda x: x[1])[0] if summary else '碎石'}！获得 {total_gold} 金币{hint}" if count == 1 else
            f"💎 赌石 x{count}：{', '.join(f'{k}x{v}' for k, v in sorted(summary.items(), key=lambda x: -x[1]))}\n净收益：{total_gold - total_cost:+d} 金币（总获得 {total_gold}）{hint}"
        )
        if gained:
            msg += f"\n道具：{', '.join(f'{k} x{v}' for k, v in gained.items())}"
        yield event.plain_result(msg + self._casino_career_footer(user, "collect", rtip, daily=daily))

    async def lottery_3d(self, event: AstrMessageEvent):
        """3D彩票：选3个数字(0-9)，顺序一致中奖。/3D彩票 1 2 3 或 机选 [注数]"""
        group_id, user_id = self._event_ctx(event)
        args, price = event.message_str.split(), self._cfg_int("lottery_3d_price", 100)
        if len(args) < 2:
            yield event.plain_result(f"🎲 3D彩票：三位数 0-9，顺序一致中奖。售价 {price} 金币/注。\n用法：/3D彩票 1 2 3 或 /3D彩票 机选 [注数]")
            return
        if args[1] == "机选":
            count = max(1, min(int(args[2]) if len(args) > 2 and args[2].isdigit() else 1, 10))
            numbers = [tuple(random.randint(0, 9) for _ in range(3)) for _ in range(count)]
        else:
            nums = [int(x) for x in args[1:4] if x.isdigit()]
            if len(nums) != 3 or any(not 0 <= n <= 9 for n in nums):
                yield event.plain_result("❌ 请提供 3 个 0-9 的数字，或 机选 [注数]。")
                return
            numbers, count = [tuple(nums)], 1
        err, _, _, res = await self._settle_lottery(
            group_id, user_id, price * count,
            lambda: ((d := self._casino_prison.lottery_3d_draw()), sum(price * self._casino_prison.lottery_3d_match(n, d) for n in numbers))[::-1],
            f"❌ 余额不足，需要 {price * count} 金币。",
        )
        yield event.plain_result(err or f"🎲 3D开奖：{res[1][0]}{res[1][1]}{res[1][2]}\n你的号码：{numbers}\n{'🎉 中奖 ' + str(res[0]) + ' 金币' if res[0] > 0 else '未中奖'}")

    async def lottery_mark_six(self, event: AstrMessageEvent):
        """六合彩：1-49选6个正选+1个特别号。/六合彩 机选 或 /六合彩 1 5 10 20 30 40 7（最后为特别号）"""
        group_id, user_id = self._event_ctx(event)
        args, price = event.message_str.split(), self._cfg_int("lottery_mark_six_price", 300)
        if len(args) < 2:
            yield event.plain_result(f"🎱 六合彩：1-49 选 6 个正选 + 1 个特别号。售价 {price} 金币/注。\n/六合彩 机选 或 /六合彩 1 5 10 20 30 40 7")
            return
        if args[1] == "机选":
            pick = random.sample(range(1, 50), 7)
            user_main, user_special = sorted(pick[:6]), pick[6]
        else:
            nums = [int(x) for x in args[1:8] if x.isdigit()]
            if len(nums) != 7 or len(set(nums[:6])) != 6 or any(not 1 <= n <= 49 for n in nums):
                yield event.plain_result("❌ 请提供 6 个正选 + 1 个特别号（1-49），或 机选。")
                return
            user_main, user_special = sorted(nums[:6]), nums[6]
        err, _, _, res = await self._settle_lottery(
            group_id, user_id, price,
            lambda: ((d := self._casino_prison.lottery_mark_six_draw()), (mr := self._casino_prison.lottery_mark_six_match(user_main, user_special, d)), (price * mr[0], (d, mr[1])))[2],
            f"❌ 余额不足，需要 {price} 金币。",
        )
        if err:
            yield event.plain_result(err)
            return
        prize, (d, rank) = res
        head = f"🎱 六合彩开奖：正选 {d[:6]} 特别号 {d[6]}"
        yield event.plain_result(f"{head}\n你的：{user_main} + {user_special}\n{rank}：{prize} 金币" if prize > 0 else f"{head}\n未中奖")

    async def casino_loan(self, event: AstrMessageEvent):
        """赌场内高息贷款：/赌场借贷 金额"""
        group_id, user_id = self._event_ctx(event)
        if self._check_jailed(group_id, user_id)[0]:
            yield event.plain_result("🔒 监狱中无法借贷。")
            return
        amount = self._extract_amount(event)
        max_loan = self._cfg("casino_illegal_loan_max_amount", 1000000)
        if not amount or amount < 100:
            yield event.plain_result("❌ 用法：/赌场借贷 金额（最低 100）")
            return
        if max_loan and amount > max_loan:
            yield event.plain_result(f"❌ 赌场单笔借贷金额不能超过 {max_loan} 金币。")
            return
        r_min, r_max = self._cfg_float("casino_illegal_loan_interest_min", 0.1), self._cfg_float("casino_illegal_loan_interest_max", 0.3)
        rate = random.uniform(r_min, r_max)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            if user.get("casino_debt", 0) > 0:
                yield event.plain_result("❌ 请先还清赌场债务后再借。")
                return
            now, debt_val = int(time.time()), int(amount * (1 + rate))
            user["coins"] += amount
            user.update(casino_debt=debt_val, casino_loan_until=now + 3600, casino_loan_principal=amount, last_casino_settlement_time=now)
            self._save_user_data(group_id, user_id, user)
        yield event.plain_result(f"💰 赌场借贷到账 {amount} 金币。1 小时后需还 {debt_val} 金币（利率约 {rate * 100:.0f}%/小时）。逾期可能被追债或入狱。")

    async def casino_repay(self, event: AstrMessageEvent):
        """偿还赌场债务：/赌场还债 [金额]，不填则还清"""
        group_id, user_id = self._event_ctx(event)
        if self._get_user_data(group_id, user_id).get("casino_debt", 0) <= 0:
            yield event.plain_result("❌ 你当前没有赌场债务。")
            return
        amount = self._extract_amount(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            self._settle_all_loans(user)
            debt = user.get("casino_debt", 0)
            if debt <= 0:
                self._save_user_data(group_id, user_id, user)
                yield event.plain_result("❌ 你当前没有赌场债务。")
                return
            pay = min(debt if not amount or amount <= 0 else amount, debt)
            if user.get("coins", 0) < pay:
                yield event.plain_result(f"❌ 余额不足，需还 {pay} 金币。")
                return
            user["coins"], user["casino_debt"] = user["coins"] - pay, debt - pay
            if user["casino_debt"] <= 0:
                user["casino_loan_until"] = user["casino_loan_principal"] = 0
            remaining = user["casino_debt"]
            self._save_user_data(group_id, user_id, user)
        yield event.plain_result(f"✅ 已还赌场债务 {pay} 金币。剩余债务：{remaining}")

    def _find_open_ug_game(self, group_id: str, game_id: str) -> Optional[Dict]:
        return next((g for g in self._casino_data.get(f"ug_{group_id}", []) if g.get("id") == game_id and g.get("status") == "open"), None)

    async def _run_ug_tx(self, group_id: str, lock_uid: str, action: str, jail_msg: Optional[str], fn: Callable[[], Tuple[bool, Any]]) -> Tuple[Optional[str], Any]:
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{lock_uid}"):
            if jail_msg is not None:
                if self._check_jailed(group_id, lock_uid)[0]:
                    return jail_msg, None
                blocked, smsg = self._check_shift_block_illegal(group_id, lock_uid, "casino")
                if blocked:
                    return smsg, None
            tx = self._begin_casino_transaction({"group_ids": [group_id], "user_ids": [(group_id, lock_uid)]})
            if tx is None:
                return f"❌ 数据存储当前不可用，{action}已取消，请检查存储后重试。", None
            ok, payload = fn()
            if not ok:
                return payload, None
            return (None, payload) if self._commit_casino_transaction(tx) else ("❌ 地下赌局保存失败，已恢复原状态；请稍后重试。", None)

    async def underground_create(self, event: AstrMessageEvent):
        """私下开设赌局：/开赌局 金额（赌注金币，其他人参与赌局后开奖）"""
        group_id, user_id = self._event_ctx(event)
        amount = self._extract_amount(event)
        if not amount or amount < 100:
            yield event.plain_result("❌ 用法：/开赌局 金额（最低 100 金币）")
            return

        def mutate():
            user = self._get_user_data(group_id, user_id)
            if user.get("coins", 0) < amount:
                return False, "❌ 余额不足。"
            user["coins"] -= amount
            self._save_user_data(group_id, user_id, user)
            gid = str(int(time.time() * 1000))[-8:]
            self._casino_data.setdefault(f"ug_{group_id}", []).append({"id": gid, "creator": user_id, "amount": amount, "participants": [user_id], "pool": amount, "status": "open", "created_at": int(time.time())})
            return True, f"🎲 地下赌局已开设！局号：{gid}，赌注 {amount} 金币。其他人发送 /参与赌局 {gid} 参与，满 2 人后发送 /开奖赌局 {gid} 开奖。"

        err, msg = await self._run_ug_tx(group_id, user_id, "开赌局", "🔒 监狱中无法开设赌局。", mutate)
        yield event.plain_result(err or msg)

    async def underground_join(self, event: AstrMessageEvent):
        """参与赌局：/参与赌局 局号"""
        group_id, user_id = self._event_ctx(event)
        parts = event.message_str.split()
        game_id = parts[1] if len(parts) >= 2 else None
        if not game_id:
            open_games = [g for g in self._casino_data.get(f"ug_{group_id}", []) if g.get("status") == "open"]
            yield event.plain_result("当前赌局：\n" + "\n".join(f"局号 {g['id']} 赌注 {g['amount']} 金币" for g in open_games[:10]) if open_games else "❌ 当前没有进行中的赌局。用法：/参与赌局 局号")
            return

        def mutate():
            game = self._find_open_ug_game(group_id, game_id)
            if not game:
                return False, "❌ 局号不存在或已结束。"
            if user_id in game.get("participants", []):
                return False, "❌ 你已参与该赌局。"
            amount, user = game["amount"], self._get_user_data(group_id, user_id)
            if user.get("coins", 0) < amount:
                return False, f"❌ 余额不足，需 {amount} 金币。"
            user["coins"] -= amount
            self._save_user_data(group_id, user_id, user)
            game["participants"].append(user_id)
            game["pool"] = game.get("pool", 0) + amount
            return True, f"✅ 已参与赌局 {game_id}，扣除 {amount} 金币。当前奖池 {game['pool']} 金币，共 {len(game['participants'])} 人。发送 /开奖赌局 {game_id} 开奖。"

        err, msg = await self._run_ug_tx(group_id, user_id, "参与赌局", "🔒 监狱中无法参与赌局。", mutate)
        yield event.plain_result(err or msg)

    async def underground_settle(self, event: AstrMessageEvent):
        """开奖赌局：/开奖赌局 局号（随机一名参与者赢得奖池）"""
        group_id, uid = self._event_ctx(event)
        parts = event.message_str.split()
        game_id = parts[1] if len(parts) >= 2 else None
        if not game_id:
            yield event.plain_result("❌ 用法：/开奖赌局 局号")
            return
        game = self._find_open_ug_game(group_id, game_id)
        if not game:
            yield event.plain_result("❌ 局号不存在或已结束。")
            return
        creator = str(game.get("creator") or "")
        participants = [str(p) for p in (game.get("participants") or [])]
        age_sec = max(0, int(time.time()) - int(game.get("created_at", 0) or 0))
        if str(uid) != creator and not (str(uid) in participants and age_sec > 300):
            yield event.plain_result("❌ 仅庄家可开奖（开局满 5 分钟后局内参与者也可代为开奖）。")
            return
        if len(participants) < 2:
            yield event.plain_result("❌ 至少 2 人参与才能开奖。")
            return
        winner_id = random.choice(participants)

        def mutate():
            g = self._find_open_ug_game(group_id, game_id)
            if not g:
                return False, "❌ 局号不存在或已结束。"
            if len(g.get("participants", [])) < 2 or winner_id not in g.get("participants", []):
                return False, "❌ 至少 2 人参与才能开奖。"
            pool = g.get("pool", 0)
            g["status"], g["winner"] = "closed", winner_id
            w = self._get_user_data(group_id, winner_id)
            w["coins"] = w.get("coins", 0) + pool
            self._save_user_data(group_id, winner_id, w)
            return True, pool

        err, pool = await self._run_ug_tx(group_id, winner_id, "开奖", None, mutate)
        yield event.plain_result(err or f"🎲 赌局 {game_id} 开奖！赢家：{await self._fetch_nickname(event, winner_id)}，获得 {pool} 金币。")
