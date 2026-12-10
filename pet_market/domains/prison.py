"""Domain commands mixin: prison lifecycle, escape, assassination, trading, riots & events."""
import random
import time
from typing import Dict, List, Optional, Tuple

from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At

from ..constants import *
from ..runtime_bridge import session_lock_manager


def _adj(user: Dict, key: str, delta: int, default: int = 0) -> int:
    val = max(0, min(100, int(user.get(key, default) or default) + delta))
    user[key] = val
    return val


def _hm(sec: int) -> str:
    s = max(0, int(sec))
    return f"{s // 3600}小时{(s % 3600) // 60}分"


def _with_rep(reports: List[str], msg: str) -> str:
    return ("【🛌 上次休息结算】\n" + "\n".join(reports[:6]) + "\n\n" + msg) if reports else msg


class PrisonMixin:
    def _p_cd(self, user: Dict, key: str, sec: int, label: str) -> Optional[str]:
        el = int(time.time()) - int((user.get("cooldowns") or {}).get(key, 0) or 0)
        return self._format_cooldown_reminder(sec - el, f"⏳ {label}冷却中，剩余 {(sec - el) // 60} 分钟。") if el < sec else None

    def _p_fail(self, gid: str, uid: str, user: Dict, *, add_h: float = 0, fine: int = 0, alert: int = 0, riot: int = 0, conf: int = 0, reason: Optional[str] = None, ref_cls: bool = False, death: bool = False) -> None:
        now = int(time.time())
        if add_h > 0:
            user["jailed_until"] = max(int(user.get("jailed_until", 0) or 0), now) + int(add_h * 3600)
        if fine > 0: user["coins"] = max(0, int(user.get("coins", 0) or 0) - fine)
        if alert: _adj(user, "prison_alertness", alert, 100)
        if riot: _adj(user, "prison_riot", riot, 0)
        if conf > 0: user["prison_confinement_until"] = max(int(user.get("prison_confinement_until", 0) or 0), now + conf * 60)
        if reason: self._add_criminal_record(gid, uid, reason)
        if ref_cls: self._refresh_prison_class(user)
        if death: self._maybe_start_death_row(gid, uid, user)

    def _death_guard(self, gid: str, uid: str, user: Dict, action: str, forgive_all: bool) -> Tuple[Optional[str], int]:
        self._ensure_prison_class(user)
        if (user.get("prison_class") or "") != "death":
            return f"❌ 只有【死刑犯】才能使用{action}。", 0
        du = int(user.get("death_countdown_until", 0) or 0)
        if du <= int(time.time()):
            rate = self._cfg_float("prison_death_forgive_rate", 0.3) if (forgive_all or user.get("death_accept")) else 0.0
            return self._death_row_reset_account(gid, uid, user, rate), 0
        return None, du

    def _aml_frozen(self, user: Dict) -> int:
        if not self._cfg_bool("aml_enabled", True): return 0
        now = int(time.time())
        act = [r for r in (user.get("aml_frozen_inflows") or []) if not (r.get("expire") and r["expire"] < now)]
        user["aml_frozen_inflows"] = act
        return sum(max(0, int(r.get("amount", 0))) for r in act)

    async def prison_assassinate_scout(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event); tid = self._extract_target(event)
        if not tid or tid == uid: yield event.plain_result("❌ 请使用 /踩点牢房 @目标。"); return
        if not (self._check_jailed(gid, uid)[0] and self._check_jailed(gid, tid)[0]): yield event.plain_result("❌ 只有双方都在监狱中时才能踩点。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            if (err := self._guard_prison_action(user)): yield event.plain_result(err); return
            rate = max(0.1, min(0.9, self._cfg_float("prison_assassinate_scout_success_rate", 0.62) + self._get_career_effects(user).get("prison_assassinate_bonus", 0.0) * 0.4 - int(tgt.get("prison_alertness", 100) or 100) / 500.0))
            tn = tgt.get("nickname") or await self._fetch_nickname(event, tid)
            if random.random() < rate:
                cur = self._add_assassinate_prep(user, tid, self._cfg_float("prison_assassinate_scout_prep_gain", 0.35), self._cfg_int("prison_assassinate_prep_expire_seconds", 21600))
                _adj(user, "prison_alertness", 4, 100); self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🕵️ 你摸清了 {tn} 的作息，行刺准备度提升到 {int(cur * 100)}%。"); return
            _adj(user, "prison_alertness", 9, 100); self._save_user_data(gid, uid, user)
            yield event.plain_result("❌ 踩点失败，你被狱警注意到了，警戒值上升。")

    async def prison_assassinate_bribe_inmate(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        raw = self._extract_amount(event); amt = int(raw) if raw and raw > 0 else 500
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (err := self._guard_prison_action(user)): yield event.plain_result(err); return
            if int(user.get("coins", 0) or 0) < amt: yield event.plain_result(f"❌ 收买狱友至少要拿出 {amt} 金币。"); return
            prep = user.setdefault("prison_assassinate_prep", {})
            if not prep: yield event.plain_result("❌ 先用 /踩点牢房 @目标 锁定对象，再来收买狱友更有效。"); return
            tid = max(prep, key=lambda k: float((prep.get(k) or {}).get("points", 0.0) or 0.0))
            user["coins"] -= amt
            cur = self._add_assassinate_prep(user, tid, (amt / 500.0) * self._cfg_float("prison_assassinate_bribe_prep_per_500", 0.18), self._cfg_int("prison_assassinate_prep_expire_seconds", 21600))
            _adj(user, "prison_riot", 3, 0); self._save_user_data(gid, uid, user)
            yield event.plain_result(f"💸 你在牢里打点了几名狱友，当前目标的行刺准备度来到 {int(cur * 100)}%。")

    async def prison_smuggle_weapon(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (err := self._guard_prison_action(user)): yield event.plain_result(err); return
            if random.random() < self._cfg_float("prison_assassinate_weapon_success_rate", 0.5):
                user["prison_assassinate_weapon_bonus"] = min(0.35, float(user.get("prison_assassinate_weapon_bonus", 0.0) or 0.0) + self._cfg_float("prison_assassinate_weapon_bonus", 0.12))
                _adj(user, "prison_alertness", 8, 100); self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🔪 你成功偷运进一件凶器，下一次监狱行刺额外获得 +{int(user['prison_assassinate_weapon_bonus'] * 100)}% 加成。"); return
            ah = self._cfg_int("prison_assassinate_fail_add_hours", 18)
            self._p_fail(gid, uid, user, add_h=ah, alert=15, conf=self._cfg_int("prison_assassinate_confinement_minutes", 90), reason="监狱内偷运凶器失败")
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"❌ 偷运凶器失败，刑期增加 {ah} 小时，还被关进了禁闭。")

    async def prison_confinement_status(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        left = max(0, int(self._get_user_data(gid, uid).get("prison_confinement_until", 0) or 0) - int(time.time()))
        yield event.plain_result(f"🚷 你仍在禁闭中，剩余 {left // 60} 分钟。" if left > 0 else "✅ 你当前没有被关禁闭。")

    async def prison_wound_status(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event); user = self._get_user_data(gid, uid)
        wl = int(user.get("prison_wound_level", 0) or 0)
        if wl <= 0: yield event.plain_result("✅ 你当前没有监狱伤势。"); return
        rsn = (user.get("prison_wound_reason") or "").strip()
        yield event.plain_result(f"🩹 你当前处于{'重伤' if wl >= 2 else '轻伤'}状态{f'（{rsn}）' if rsn else ''}。")

    async def prison_assassinate(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event); tid = self._extract_target(event)
        if not tid or tid == uid: yield event.plain_result("❌ 请使用 @ 指定行刺目标。"); return
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中，无法发动监狱行刺。"); return
        if not self._check_jailed(gid, tid)[0]: yield event.plain_result("❌ 目标不在监狱中。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            self._ensure_prison_class(user); self._ensure_prison_class(tgt)
            if (err := self._guard_prison_action(user)): yield event.plain_result(err); return
            if (bt := self._check_resting_block(tgt))[0]: yield event.plain_result(f"❌ 目标当前无法接触：{self._format_prison_action_block(bt[1], bt[2])}"); return
            pclass = (user.get("prison_class") or "light").strip()
            if pclass == "light": yield event.plain_result("❌ 轻刑犯还没资格直接发动监狱行刺，先去踩点和收买人手。"); return
            prep, wb = self._get_assassinate_prep(user, tid), float(user.get("prison_assassinate_weapon_bonus", 0.0) or 0.0)
            if prep < self._cfg_float("prison_assassinate_prep_required", 0.35) and wb <= 0: yield event.plain_result("❌ 准备度不足。先用 /踩点牢房、/收买狱友、/偷运凶器 做准备。"); return
            cost = self._cfg_int("prison_assassinate_cost", 8000)
            if int(user.get("coins", 0) or 0) < cost: yield event.plain_result(f"❌ 监狱行刺需 {cost} 金币，当前余额不足。"); return
            eff, tc = self._get_career_effects(user), tgt.get("prison_class") or ""
            rate = max(0.03, min(0.92, self._cfg_float("prison_assassinate_success_rate", 0.25) + (0.08 if pclass == "heavy" else 0.16) - (0.08 if tc == "heavy" else 0.15 if tc == "death" else 0.0) - int(user.get("prison_alertness", 100) or 100) / 220.0 + int(user.get("prison_riot", 0) or 0) / 250.0 + prep * 0.45 + wb + eff.get("prison_assassinate_bonus", 0.0) + eff.get("prison_chaos_bonus", 0.0) * 0.3))
            tn = tgt.get("nickname") or await self._fetch_nickname(event, tid)
            user["coins"] -= cost
            if random.random() < rate:
                fin, cw = prep + wb + int(user.get("prison_riot", 0) or 0) / 100.0, int(tgt.get("prison_wound_level", 0) or 0)
                self._consume_assassinate_prep(user, tid); user["prison_assassinate_weapon_bonus"] = 0.0
                if cw >= 2 or fin >= 1.15:
                    self._save_user_data(gid, uid, user); self._accidental_death_reset(gid, tid, tgt, "监狱内被行刺")
                    yield event.plain_result(f"💀 监狱行刺成功。{tn} 在牢里被彻底做掉了。"); return
                nw = 2 if fin >= 0.7 or cw >= 1 else 1
                tgt.update(prison_wound_level=nw, prison_wound_reason="监狱行刺")
                _adj(tgt, "prison_alertness", 15, 100); _adj(user, "prison_alertness", 12, 100)
                self._save_user_data(gid, tid, tgt); self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🩸 行刺得手，但还没致命。{tn} 被你打成了{'重伤' if nw >= 2 else '轻伤'}。"); return
            fah = self._cfg_int("prison_assassinate_fail_add_hours", 18)
            exp = random.random() < max(0.15, 0.65 - eff.get("prison_assassinate_exposure_reduce", 0.0))
            user["prison_assassinate_fail_count"] = int(user.get("prison_assassinate_fail_count", 0) or 0) + 1
            if pclass in ("heavy", "death"): user["prison_assassinate_heavy_fail_count"] = int(user.get("prison_assassinate_heavy_fail_count", 0) or 0) + 1
            if exp: user["prison_assassinate_weapon_bonus"] = 0.0
            self._p_fail(gid, uid, user, add_h=fah, alert=self._cfg_int("prison_assassinate_alertness_increase", 18), riot=self._cfg_int("prison_assassinate_riot_increase", 10), conf=self._cfg_int("prison_assassinate_confinement_minutes", 90) if exp else 0, reason="监狱行刺失败被查获" if exp else None, ref_cls=True, death=True)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"❌ 行刺失败！{tn} 躲过一劫。你刑期增加 {fah} 小时，警戒和暴动值都上升了{'，还被查了个正着并关进禁闭' if exp else ''}。")

    async def prison_labor(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中，无需劳动。"); return
        cd = self._cfg_int("prison_labor_cooldown_seconds", 3600)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (err := self._guard_prison_action(user)) or (err := self._p_cd(user, "prison_labor", cd, "劳动")):
                yield event.plain_result(err); return
            reps = self._pop_reports(user)
            coins, red = self.prison_manager.labor_reward()
            red = red * (1.0 + self._get_career_effects(user).get("prison_labor_reduce_bonus", 0.0))
            user["coins"] = int(user.get("coins", 0) or 0) + int(coins)
            if (ad := self._cfg_int("prison_labor_alertness_decrease", 5)) > 0: _adj(user, "prison_alertness", -ad, 100)
            if (rd := self._cfg_int("prison_labor_riot_decrease", 3)) > 0: _adj(user, "prison_riot", -rd, 0)
            user.setdefault("cooldowns", {})["prison_labor"] = int(time.time())
            user["jailed_until"] = max(0, user.get("jailed_until", 0) - int(red * 3600))
            ctip = self._gain_career_exp(gid, uid, user, self._cfg_int("career_exp_base_jail", 30) + coins // 10, "jail")
            self._save_user_data(gid, uid, user)
        yield event.plain_result(_with_rep(reps, f"🔨 劳动完成！获得 {coins} 金币，刑期减少 {red:.1f} 小时。{self._format_career_effects_hint(user, 'prison_labor')}" + (f"\n{ctip}" if ctip else "")))

    async def prison_rest(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        raw = self._extract_amount(event); mins = max(5, int(raw) if raw and raw > 0 else self._cfg_int("prison_rest_minutes", 60))
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user, now = self._get_user_data(gid, uid), int(time.time()); self._ensure_prison_class(user)
            if int(user.get("prison_rest_until", 0) or 0) > now:
                yield event.plain_result(f"🛌 你正在监狱休息中，剩余 {(int(user['prison_rest_until']) - now) // 60} 分钟。"); return
            user["prison_rest_until"] = now + mins * 60
            reps = ["你在牢房里躺平，努力让自己恢复点精神……", "狱友动向：" + random.choice(PRISON_REST_EVENTS_FRIENDS), "钱财动向：" + random.choice(PRISON_REST_EVENTS_MONEY), "监狱大事：" + random.choice(PRISON_REST_EVENTS_WORLD)]
            effs: List[str] = []
            la, gmin, gmax = self._cfg_int("prison_rest_lose_coin_amount", 50), self._cfg_int("prison_rest_gain_coin_min", 10), self._cfg_int("prison_rest_gain_coin_max", 80)
            if random.random() < self._cfg_float("prison_rest_lose_coin_prob", 0.25) and la > 0:
                user["coins"] = max(0, int(user.get("coins", 0) or 0) - la); effs.append(f"（效果）💸 你在睡梦中丢了 {la} 金币。")
            elif random.random() < self._cfg_float("prison_rest_gain_coin_prob", 0.15) and gmax >= gmin:
                amt = random.randint(gmin, gmax); user["coins"] = int(user.get("coins", 0) or 0) + amt; effs.append(f"（效果）💰 你意外捞到 {amt} 金币。")
            if (rh := self._cfg_float("prison_rest_reduce_sentence_hours", 1.0)) > 0 and random.random() < self._cfg_float("prison_rest_reduce_sentence_prob", 0.25):
                user["jailed_until"] = max(0, int(user.get("jailed_until", 0) or 0) - int(rh * 3600)); effs.append(f"（效果）⏳ 刑期减少 {rh:.1f} 小时。")
            ad, ar = self._cfg_int("prison_rest_alertness_drop", 15), self._cfg_int("prison_rest_alertness_rise", 10)
            if random.random() < self._cfg_float("prison_rest_alertness_drop_prob", 0.25) and ad > 0: _adj(user, "prison_alertness", -ad, 100); effs.append(f"（效果）🟦 警戒值下降 {ad}%。")
            elif random.random() < self._cfg_float("prison_rest_alertness_rise_prob", 0.15) and ar > 0: _adj(user, "prison_alertness", ar, 100); effs.append(f"（效果）🟥 警戒值上升 {ar}%。")
            if (ri := self._cfg_int("prison_rest_riot_increase", 5)) > 0 and random.random() < self._cfg_float("prison_rest_riot_increase_prob", 0.25):
                _adj(user, "prison_riot", ri, 0); effs.append(f"（效果）🚨 暴动值 +{ri}%。")
            for pk, pd, vk, vd, f, ic, lb in (("prison_rest_scout_bonus_prob", 0.2, "prison_rest_scout_bonus", 0.05, "prison_scout_bonus", "🕵️", "探查"), ("prison_rest_bribe_bonus_prob", 0.1, "prison_rest_bribe_bonus", 0.05, "prison_bribe_bonus", "💵", "买通")):
                if (bv := self._cfg_float(vk, vd)) > 0 and random.random() < self._cfg_float(pk, pd):
                    user[f] = min(0.5, float(user.get(f, 0.0) or 0.0) + bv); effs.append(f"（效果）{ic} {lb}加成 +{int(bv * 100)}%。")
            if effs: reps.extend(["——"] + effs)
            user["prison_rest_report"] = reps
            if (rd := self._cfg_int("prison_rest_base_riot_decrease", 2)) > 0: _adj(user, "prison_riot", -rd, 0)
            self._save_user_data(gid, uid, user)
        yield event.plain_result(f"🛌 监狱休息开始，持续 {mins} 分钟。期间不可操作。休息结束后你下次发言将收到结算。")

    async def prison_list(self, event: AstrMessageEvent, page: int = 1):
        if not event.message_obj.group_id: yield event.plain_result("❌ 此功能仅限群聊使用。"); return
        gid, now = str(event.message_obj.group_id), int(time.time())
        jailed = [(u, d) for u, d in (self._get_pets_in_group(gid) or {}).items() if isinstance(d, dict) and int(d.get("jailed_until", 0) or 0) > now]
        if not jailed: yield event.plain_result("✅ 本群当前无人入狱。"); return
        ps, tp = 15, (len(jailed) + 14) // 15; page = max(1, min(int(page or 1), tp))
        lines = [f"🔒【监狱名单】第 {page}/{tp} 页（共 {len(jailed)} 人）"]
        for u, d in jailed[(page - 1) * ps:page * ps]:
            tags, rsn = self._get_prison_danger_tags(d), d.get("jailed_reason") or ""
            tag_txt = f" | 标记：{'/'.join(tags)}" if tags else ""
            rsn_txt = f" | 原因：{rsn}" if rsn else ""
            lines.append(f"- {d.get('nickname') or await self._fetch_nickname(event, u)} | 剩余 {_hm(int(d.get('jailed_until', 0) or 0) - now)} | 等级：{d.get('prison_class') or '未分类'} | 警戒{int(d.get('prison_alertness', 100) or 100)}% | 暴动{int(d.get('prison_riot', 0) or 0)}%{tag_txt}{rsn_txt}")
        if tp > 1: lines.append(f"\n💡 发送 /监狱名单 {page + 1 if page < tp else 1} 查看其他页")
        yield event.plain_result("\n".join(lines))

    async def prison_status(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event); user = self._get_user_data(gid, uid)
        jailed, rem = self._check_jailed(gid, uid)
        if not jailed: yield event.plain_result("✅ 你当前不在监狱中。"); return
        self._ensure_prison_class(user); self._update_fatigue(user); now = int(time.time())
        pc = user.get("prison_class") or "light"
        pb = max((float(i.get("points", 0.0) or 0.0) for i in (user.get("prison_assassinate_prep") or {}).values() if isinstance(i, dict)), default=0.0)
        lines = [
            "🔒【监狱状态】", f"剩余刑期：{_hm(rem)}", f"犯人等级：{pc}",
            f"警戒值：{int(user.get('prison_alertness', 100) or 100)}%", f"暴动值：{int(user.get('prison_riot', 0) or 0)}%",
            f"越狱连败：{int(user.get('prison_escape_fail_streak', 0) or 0)}", f"行刺准备度：{int(pb * 100)}%",
            f"行刺失败次数：{int(user.get('prison_assassinate_fail_count', 0) or 0)}",
            f"偷运凶器加成：+{int(float(user.get('prison_assassinate_weapon_bonus', 0.0) or 0.0) * 100)}%",
            f"买通加成：+{int(float(user.get('prison_bribe_bonus', 0.0) or 0.0) * 100)}%（下次越狱消耗）",
            f"探查加成：+{int(float(user.get('prison_scout_bonus', 0.0) or 0.0) * 100)}%（用于提升买通成功率）",
        ]
        if (cl := max(0, int(user.get("prison_confinement_until", 0) or 0) - now)) > 0: lines.append(f"🚷 禁闭剩余：{cl // 60} 分钟")
        if (wl := int(user.get("prison_wound_level", 0) or 0)) > 0:
            r = (user.get("prison_wound_reason") or "").strip(); lines.append(f"🩹 当前伤势：{'重伤' if wl >= 2 else '轻伤'}{f'（{r}）' if r else ''}")
        if pc == "death" and (du := int(user.get("death_countdown_until", 0) or 0)) > now:
            lines.append(f"⚰️ 死刑倒计时：{_hm(du - now)}（{'已选择坦然赴死' if user.get('death_accept') else '尚未抉择'}）")
        if (tip := self._maybe_trigger_auto_riot(user)[1]): lines.append(tip)
        self._save_user_data(gid, uid, user); yield event.plain_result("\n".join(lines))

    async def death_desperate_escape(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (err := self._guard_prison_action(user, allow_confinement=True, check_rest=False)):
                yield event.plain_result("❌ 你当前不在监狱中。" if "不在监狱" in err else err); return
            early, du = self._death_guard(gid, uid, user, "孤注一掷越狱", False)
            if early: yield event.plain_result(early); return
            if user.get("death_accept"): yield event.plain_result("⚰️ 你已经选择了坦然赴死，无法再进行孤注一掷越狱。"); return
            rate = max(0.0001, min(0.2, self._cfg_float("prison_death_desperate_escape_success_rate", 0.01)))
            if random.random() < rate:
                user.update(jailed_until=0, death_countdown_until=0, death_accept=False)
                if self._cfg_bool("prison_death_escape_downgrade_to_heavy", True): user["prison_class"] = "heavy"
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🎉 你在绝境中成功越狱！\n🎲 本次成功率仅约 {int(rate * 100)}%，你从死刑之门逃出生天。"); return
            now, acc = int(time.time()), max(1, self._cfg_int("prison_death_desperate_fail_accelerate_minutes", 15))
            user["death_countdown_until"] = max(now, du - acc * 60); self._save_user_data(gid, uid, user)
            yield event.plain_result(f"❌ 孤注一掷越狱失败！你被重重看押，死刑执行时间被提前了 {acc} 分钟。\n⏰ 当前死刑倒计时：{_hm(user['death_countdown_until'] - now)}\n🎲 本次成功率约 {int(rate * 100)}%。")

    async def death_accept_fate(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (err := self._guard_prison_action(user, allow_confinement=True, check_rest=False)):
                yield event.plain_result("❌ 你当前不在监狱中。" if "不在监狱" in err else err); return
            early, du = self._death_guard(gid, uid, user, "坦然赴死", True)
            if early: yield event.plain_result(early); return
            user["death_accept"] = True; self._save_user_data(gid, uid, user)
            yield event.plain_result(f"🕯 你选择了坦然赴死，静候死刑执行。\n⏰ 剩余时间：{_hm(du - int(time.time()))}\n💸 死刑执行后，系统将为你减免约 {int(self._cfg_float('prison_death_forgive_rate', 0.3) * 100)}% 的历史债务，并以新身份重生。")

    async def prison_escape(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        cd = self._cfg_int("prison_escape_cooldown_seconds", 7200)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); self._ensure_prison_class(user)
            if (err := self._guard_prison_action(user, cooldown_field="prison_escape_cooldown_until", cooldown_label="越狱尝试")):
                yield event.plain_result(err); return
            reps = self._pop_reports(user)
            if user.get("prison_ban_until", 0) > int(time.time()): yield event.plain_result("🔒 你因多次违规被禁止操作一段时间。"); return
            cr = {"light": self._cfg_float("prison_escape_rate_light", 0.5), "heavy": self._cfg_float("prison_escape_rate_heavy", 0.1), "death": self._cfg_float("prison_escape_rate_death", 0.01)}
            am = max(0.05, 1.0 - (int(user.get("prison_alertness", 100) or 100) / 100.0) * self._cfg_float("prison_alertness_escape_penalty", 0.8))
            rate = min(0.95, self._cfg_float("prison_escape_success_rate", 0.25) * cr.get(user.get("prison_class") or "light", cr["light"]) * am + float(user.get("prison_bribe_bonus", 0.0) or 0.0) + self._get_career_effects(user).get("prison_escape_bonus", 0.0) + min(0.25, self._get_career_effects(user).get("prison_chaos_bonus", 0.0) * (int(user.get("prison_riot", 0) or 0) / 100.0)))
            user["prison_bribe_bonus"] = 0.0
            if random.random() < rate:
                user.update(jailed_until=0, prison_escape_cooldown_until=0, prison_escape_fail_streak=0)
                ct = self._gain_career_exp(gid, uid, user, self._cfg_int("career_exp_base_jail", 30) + 20, "jail")
                self._save_user_data(gid, uid, user)
                yield event.plain_result(_with_rep(reps, "🚪 越狱成功！你已恢复自由。" + self._format_career_effects_hint(user, "prison_escape") + (f"\n{ct}" if ct else ""))); return
            ah = self._cfg_int("prison_escape_fail_add_hours", 12)
            user["prison_escape_fail_streak"] = int(user.get("prison_escape_fail_streak", 0) or 0) + 1
            user["prison_riot_fail_count"] = int(user.get("prison_riot_fail_count", 0) or 0) + 1
            user["prison_escape_cooldown_until"] = int(time.time()) + cd
            self._p_fail(gid, uid, user, add_h=ah, ref_cls=True, death=True); self._save_user_data(gid, uid, user)
            yield event.plain_result(_with_rep(reps, f"❌ 越狱失败！刑期增加 {ah} 小时，{cd // 3600} 小时后可再次尝试。"))

    async def prison_scout_guard(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        cd = self._cfg_int("prison_scout_cooldown_seconds", 3600)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); self._ensure_prison_class(user)
            if (err := self._guard_prison_action(user)) or (err := self._p_cd(user, "prison_scout", cd, "探查")):
                yield event.plain_result(err); return
            al = int(user.get("prison_alertness", 100) or 100)
            rate = min(0.95, self._cfg_float("prison_scout_success_rate", 0.6) + (1.0 - al / 100.0) * self._cfg_float("prison_scout_alertness_bonus", 0.2) + self._get_career_effects(user).get("prison_escape_bonus", 0.0) * 0.2)
            user.setdefault("cooldowns", {})["prison_scout"] = int(time.time())
            if random.random() < rate:
                user["prison_scout_bonus"] = min(self._cfg_float("prison_scout_bonus_cap", 0.3), float(user.get("prison_scout_bonus", 0.0) or 0.0) + self._cfg_float("prison_scout_bonus_gain", 0.08))
                _adj(user, "prison_alertness", self._cfg_int("prison_scout_alertness_increase", 2), 100); _adj(user, "prison_riot", self._cfg_int("prison_scout_riot_increase", 1), 0)
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🕵️ 探查成功！你摸清了狱警换班与喜好。买通概率提升（累计 +{int(user['prison_scout_bonus'] * 100)}%）。"); return
            _adj(user, "prison_alertness", self._cfg_int("prison_scout_fail_alertness_increase", 6), 100); self._save_user_data(gid, uid, user)
            yield event.plain_result("❌ 探查失败！你被狱警注意到了，警戒值上升。")

    async def prison_bribe_guard(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        raw = self._extract_amount(event); cost = int(raw) if raw and raw > 0 else self._cfg_int("prison_bribe_cost", 500)
        if cost <= 0: yield event.plain_result("❌ 买通金额配置异常。"); return
        cd = self._cfg_int("prison_bribe_cooldown_seconds", 3600)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); self._ensure_prison_class(user)
            if (err := self._guard_prison_action(user)) or (err := self._p_cd(user, "prison_bribe", cd, "买通")):
                yield event.plain_result(err); return
            if int(user.get("coins", 0) or 0) < cost: yield event.plain_result(f"❌ 余额不足，需要 {cost} 金币。"); return
            user.setdefault("cooldowns", {})["prison_bribe"] = int(time.time()); user["coins"] -= cost
            sc, al = float(user.get("prison_scout_bonus", 0.0) or 0.0), int(user.get("prison_alertness", 100) or 100)
            rate = max(0.01, min(0.9, self._cfg_float("prison_bribe_success_rate", 0.35) + sc - (al / 100.0) * self._cfg_float("prison_bribe_alertness_penalty", 0.2)))
            det = f"\n🎲 买通成功率：{int(rate * 100)}%（探查+{int(sc * 100)}%｜警戒{al}%）"
            if random.random() < rate:
                user["prison_bribe_bonus"] = min(self._cfg_float("prison_bribe_escape_bonus_cap", 0.5), float(user.get("prison_bribe_bonus", 0.0) or 0.0) + self._cfg_float("prison_bribe_escape_bonus_gain", 0.12))
                _adj(user, "prison_alertness", -self._cfg_int("prison_bribe_success_alertness_decrease", 3), 100); self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🤝 买通成功！下次越狱成功率提升（累计 +{int(user['prison_bribe_bonus'] * 100)}%）。{det}"); return
            _adj(user, "prison_alertness", self._cfg_int("prison_bribe_fail_alertness_increase", 12), 100); _adj(user, "prison_riot", self._cfg_int("prison_bribe_fail_riot_increase", 6), 0)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"❌ 买通失败！钱被吞了，你还被盯上了（警戒上升）。{det}")

    async def pay_prison_late_fee(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event); jailed, rem = self._check_jailed(gid, uid)
        if not jailed: yield event.plain_result("❌ 你不在监狱中。"); return
        amt, cph = self._extract_amount(event), self._cfg_int("prison_late_fee_per_hour", 500)
        if not amt or amt <= 0:
            yield event.plain_result(f"⏰ 缴纳滞纳金可减少刑期。\n当前剩余：{rem // 3600} 小时\n每减少 1 小时需支付 {cph} 金币\n💡 用法：/交滞纳金 [金额]，如 /交滞纳金 1000 减少 2 小时"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你已不在监狱中。"); return
            if (coins := user.get("coins", 0)) < amt: yield event.plain_result(f"❌ 余额不足，需要 {amt} 金币。"); return
            hrs = amt // cph
            if hrs <= 0: yield event.plain_result(f"❌ 至少需 {cph} 金币才能减少 1 小时刑期。"); return
            pay = hrs * cph; user["coins"] = coins - pay; user["jailed_until"] = max(0, user.get("jailed_until", 0) - hrs * 3600)
            self._save_user_data(gid, uid, user)
            nr = user["jailed_until"] - int(time.time())
            yield event.plain_result(f"✅ 缴纳 {pay} 金币，刑期已清，你自由了！" if nr <= 0 else f"✅ 缴纳 {pay} 金币，刑期减少 {hrs} 小时！\n剩余刑期：{_hm(nr)}")

    async def frame_someone(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event); tid = self._extract_target(event)
        if not tid: yield event.plain_result("❌ 用法：/陷害 @目标"); return
        if tid == uid: yield event.plain_result("❌ 不能陷害自己。"); return
        if (sb := self._check_shift_block_illegal(gid, uid, "crime"))[0]: yield event.plain_result(sb[1]); return
        if self._check_jailed(gid, uid)[0]: yield event.plain_result("🔒 监狱中无法陷害他人。"); return
        fc, fr, ff, fjh = self._cfg_int("frame_cost", 3000), self._cfg_float("frame_success_rate", 0.28), self._cfg_int("frame_fail_fine", 3500), self._cfg_int("frame_fail_jail_hours", 8)
        async with self._sorted_pair_locks(gid, uid, tid):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            if user.get("coins", 0) < fc: yield event.plain_result(f"❌ 陷害需要 {fc} 金币。"); return
            user["coins"] -= fc; now = int(time.time())
            if random.random() < fr:
                jh = self._cfg_int("frame_target_jail_hours", 24)
                tgt["jailed_until"], tgt["jailed_reason"] = max(tgt.get("jailed_until", 0), now) + jh * 3600, "被人陷害"
                self._add_criminal_record(gid, tid, "被人陷害入狱"); self._refresh_prison_class(tgt); self._save_user_data(gid, tid, tgt); self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🎭 陷害成功！{tgt.get('nickname') or await self._fetch_nickname(event, tid)} 被栽赃入狱 {jh} 小时！"); return
            user["coins"], user["jailed_until"], user["jailed_reason"] = max(0, user.get("coins", 0) - ff), max(user.get("jailed_until", 0), now) + fjh * 3600, "陷害他人失败反被抓"
            self._add_criminal_record(gid, uid, "陷害他人失败"); self._refresh_prison_class(user); self._save_user_data(gid, uid, user)
            yield event.plain_result(f"❌ 陷害失败！证据不足反被查！\n💸 罚款 {ff} 金币，⛓️ 监禁 {fjh} 小时。")

    async def prison_riot(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中，无法发动暴动。"); return
        cd, ep = self._cfg_int("prison_riot_cooldown_seconds", 21600), self._cfg_float("prison_riot_escape_probability", 0.18)
        dp = self._cfg_float("prison_riot_death_probability", 0.01)
        rmin, rmax = self._cfg_int("prison_riot_reward_coins_min", 200), self._cfg_int("prison_riot_reward_coins_max", 800)
        fah = self._cfg_int("prison_riot_fail_add_hours", 12)
        fmin, fmax = self._cfg_int("prison_riot_fail_fine_min", 50), self._cfg_int("prison_riot_fail_fine_max", 300)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (err := self._guard_prison_action(user, cooldown_field="prison_riot_cooldown_until", cooldown_label="暴动")):
                yield event.plain_result(err); return
            reps = self._pop_reports(user); user["prison_riot_cooldown_until"] = int(time.time()) + cd
            chaos = float(self._get_career_effects(user).get("prison_chaos_bonus", 0.0) or 0.0)
            eff_ep = min(0.85, ep + min(0.25, chaos * (int(user.get("prison_riot", 0) or 0) / 100.0)))
            eff_dp = max(0.0, dp - min(dp, chaos * 0.1))
            roll, msgs, jexp = random.random(), ["【🚨 监狱暴动】"], self._cfg_int("career_exp_base_jail", 30)
            if roll < eff_dp:
                msgs.extend(["💥 你冲在最前线，混乱中被流弹击中，当场死亡……", self._accidental_death_reset(gid, uid, user, "监狱暴动中遇难")])
            elif roll < eff_dp + eff_ep:
                rew = random.randint(rmin, rmax); user["coins"] = user.get("coins", 0) + rew; user.update(jailed_until=0, prison_escape_cooldown_until=0)
                ct = self._gain_career_exp(gid, uid, user, jexp + 60, "jail"); self._save_user_data(gid, uid, user)
                msgs.extend([f"🚪 暴动中你趁乱冲出牢门，成功出狱！并在混乱中顺走 {rew} 金币。"] + ([ct] if ct else []))
            else:
                fine = random.randint(fmin, fmax) if fmax >= fmin else fmin
                user["prison_riot_fail_count"] = int(user.get("prison_riot_fail_count", 0) or 0) + 1
                self._p_fail(gid, uid, user, add_h=fah, fine=fine, reason="监狱暴动失败", ref_cls=True, death=True)
                ct = self._gain_career_exp(gid, uid, user, max(1, jexp // 2), "jail"); self._save_user_data(gid, uid, user)
                msgs.extend([f"❌ 暴动失败！你被狱警镇压，刑期增加 {fah} 小时，并被扣走 {fine} 金币。"] + ([ct] if ct else []))
            yield event.plain_result(_with_rep(reps, "\n".join(msgs)))

    async def prison_trade(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets: yield event.plain_result("❌ 用法：/监狱交易 @对方 金额"); return
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        target_id = self._extract_target(event); amount = self._extract_amount(event)
        if not target_id or not amount or amount <= 0: yield event.plain_result("❌ 用法：/监狱交易 @对方 金额"); return
        if not self._check_jailed(gid, target_id)[0]: yield event.plain_result("❌ 对方不在监狱中。"); return
        async with self._sorted_pair_locks(gid, uid, target_id):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, target_id)
            self._ensure_prison_class(user); self._ensure_prison_class(tgt)
            if (err := self._guard_prison_action(user)): yield event.plain_result(err); return
            frz = self._aml_frozen(user); av = user.get("coins", 0) - frz
            if av < amount:
                yield event.plain_result(f"❌ 你在监狱中的部分资金处于监管冻结状态，暂时无法全部转出。\n本次交易需要：{amount} 金币，可自由支配：{max(0, av)} 金币。" if frz > 0 and self._cfg_bool("aml_enabled", True) else "❌ 余额不足。"); return
            user["coins"], tgt["coins"] = int(user.get("coins", 0) or 0) - amount, int(tgt.get("coins", 0) or 0) + amount
            self._save_user_data(gid, uid, user); self._save_user_data(gid, target_id, tgt)
        yield event.plain_result(f"✅ 监狱内交易成功，已向对方转账 {amount} 金币。")

    async def prison_external_transfer(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets: yield event.plain_result("❌ 用法：/监狱汇款 @狱中玩家 金额"); return
        if self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你已在监狱中，请使用 /监狱交易。"); return
        target_id = self._extract_target(event); amount = self._extract_amount(event)
        if not target_id or not amount or amount <= 0: yield event.plain_result("❌ 用法：/监狱汇款 @狱中玩家 金额"); return
        if not self._check_jailed(gid, target_id)[0]: yield event.plain_result("❌ 对方当前不在监狱中，无法进行监狱汇款。"); return
        async with self._sorted_pair_locks(gid, uid, target_id):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, target_id)
            if (bt := self._check_resting_block(user))[0]: yield event.plain_result(self._format_prison_action_block(bt[1], bt[2])); return
            if (coins := int(user.get("coins", 0) or 0)) < amount: yield event.plain_result(f"❌ 余额不足，本次监狱汇款需要 {amount} 金币。"); return
            user["coins"] = coins - amount
            ps, pt, r, msgs = self._cfg_float("prison_external_seal_probability", 0.2), self._cfg_float("prison_external_trace_probability", 0.15), random.random(), ["【监狱外汇款】"]
            if r < pt:
                jh = self._cfg_int("prison_external_trace_jail_hours", 12)
                user["jailed_until"], user["jailed_reason"] = max(user.get("jailed_until", 0), int(time.time())) + jh * 3600, "向监狱输送非法资金被查"
                self._add_criminal_record(gid, uid, "监狱内外交易被查入狱")
                msgs.extend(["🚨 狱警顺藤摸瓜查到了你这笔汇款！", f"💸 这笔 {amount} 金币被认定为可疑资金并予以没收。", f"⛓️ 你被关进监狱 {jh} 小时。"])
            elif r < pt + ps:
                msgs.extend(["🚓 你的汇款在安检中被狱警拦下。", f"💸 这笔 {amount} 金币被暂时查封，未能送达监狱。"])
            else:
                tgt["coins"] = int(tgt.get("coins", 0) or 0) + amount
                msgs.extend([f"✅ 成功向狱中玩家 {tgt.get('nickname') or await self._fetch_nickname(event, target_id)} 汇入 {amount} 金币。", "💡 监狱内可通过 /监狱交易、/监狱抢劫 等方式继续流通这笔资金。"])
            self._save_user_data(gid, uid, user); self._save_user_data(gid, target_id, tgt)
            yield event.plain_result("\n".join(msgs))

    async def prison_rob(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中。"); return
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 用法：/监狱抢劫 @对方"); return
        if not self._check_jailed(gid, tid)[0]: yield event.plain_result("❌ 对方不在监狱中。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            self._ensure_prison_class(user); self._ensure_prison_class(tgt)
            if (err := self._guard_prison_action(user)): yield event.plain_result(err); return
            if user.get("prison_ban_until", 0) > int(time.time()): yield event.plain_result("🔒 你因多次违规被禁止操作。"); return
            if tgt.get("coins", 0) <= 0: yield event.plain_result("❌ 对方没有金币可抢。"); return
            avail_coins = max(0, int(tgt.get("coins", 0) or 0) - self._aml_frozen(tgt))
            if avail_coins <= 0: yield event.plain_result("❌ 对方可用金币不足（资金受监管冻结保护）。"); return
            if self.prison_manager.prison_rob_caught_roll():
                ah, fine = self._cfg_int("prison_rob_jail_add_hours", 24), int(user.get("value", 100) * self._cfg_float("prison_rob_fine_rate", 0.5))
                user["prison_rob_count"] = user.get("prison_rob_count", 0) + 1
                if user["prison_rob_count"] >= self._cfg_int("prison_rob_ban_after_count", 3):
                    user["prison_ban_until"] = int(time.time()) + self._cfg_int("prison_rob_ban_seconds", 86400)
                self._p_fail(gid, uid, user, add_h=ah, fine=fine, alert=max(0, self._cfg_int("prison_rob_caught_alertness_increase", 10)), riot=max(0, self._cfg_int("prison_rob_caught_riot_increase", 8)), reason="监狱内抢劫被发现", ref_cls=True)
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🚨 监狱抢劫被发现！刑期增加 {ah} 小时，罚款 {fine} 金币。"); return
            amt = int(avail_coins * random.uniform(0.1, 0.3))
            tgt["coins"], user["coins"] = int(tgt.get("coins", 0) or 0) - amt, int(user.get("coins", 0) or 0) + amt
            _adj(user, "prison_alertness", max(0, self._cfg_int("prison_rob_success_alertness_increase", 5)), 100)
            _adj(user, "prison_riot", max(0, self._cfg_int("prison_rob_success_riot_increase", 6)), 0)
            self._save_user_data(gid, uid, user); self._save_user_data(gid, tid, tgt)
            yield event.plain_result(f"💰 监狱内抢劫成功，抢得 {amt} 金币。")

    async def prison_random_event(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._check_jailed(gid, uid)[0]: yield event.plain_result("❌ 你不在监狱中，无法触发监狱事件。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); self._ensure_prison_class(user)
            if (err := self._guard_prison_action(user, cooldown_field="prison_event_cooldown_until", cooldown_label="监狱事件")):
                yield event.plain_result(err); return
            now = int(time.time())
            pr, pa, pg = self._cfg_float("prison_event_prob_reduce", 0.25), self._cfg_float("prison_event_prob_add", 0.25), self._cfg_float("prison_event_prob_gain", 0.25)
            tp = max(0.0001, pr + pa + pg); pr, pa, pg = pr / tp, pa / tp, pg / tp
            roll, msgs = random.random(), ["【监狱奇遇】"]
            if roll < pr:
                rh = self._cfg_float("prison_event_reduce_hours", 1.0)
                user["jailed_until"] = max(now, user.get("jailed_until", now) - int(max(0.0, rh) * 3600))
                msgs.append(f"🕊 你在监狱里帮忙打杂、表现良好，狱警给你减刑 {rh:.1f} 小时！")
            elif roll < pr + pa:
                ah = self._cfg_float("prison_event_add_hours", 1.0)
                user["jailed_until"] = user.get("jailed_until", now) + int(max(0.0, ah) * 3600)
                if self._cfg_bool("prison_event_add_record_on_add", True): self._add_criminal_record(gid, uid, "监狱斗殴")
                msgs.append(f"⚠️ 你在牢里闹事被发现，刑期增加 {ah:.1f} 小时。")
            elif roll < pr + pa + pg:
                gmin, gmax = self._cfg_int("prison_event_gain_coin_min", 10), self._cfg_int("prison_event_gain_coin_max", 40)
                g = random.randint(gmin, max(gmin, gmax)); user["coins"] = int(user.get("coins", 0) or 0) + g
                msgs.append(f"💰 你在监狱里帮人跑腿，悄悄收到 {g} 金币辛苦费。")
            else:
                cap = min(int(user.get("coins", 0) or 0), max(0, self._cfg_int("prison_event_loss_coin_max_cap", 50)))
                if cap <= 0:
                    msgs.append("😰 狱友本想向你收保护费，但你已经身无分文，对方只好作罢。")
                else:
                    lo = min(max(0, self._cfg_int("prison_event_loss_coin_min", 5)), cap)
                    loss = random.randint(lo, cap) if cap >= lo else lo
                    user["coins"] = max(0, int(user.get("coins", 0) or 0) - loss); msgs.append(f"😰 狱友向你“收保护费”，被迫交出 {loss} 金币。")
            if (ad := self._cfg_int("prison_event_alertness_delta", 0)): _adj(user, "prison_alertness", ad, 100)
            if (rd := self._cfg_int("prison_event_riot_delta", 0)): _adj(user, "prison_riot", rd, 0)
            user["prison_event_cooldown_until"] = now + self._cfg_int("prison_random_event_cooldown_seconds", 7200)
            self._save_user_data(gid, uid, user); yield event.plain_result("\n".join(msgs))
