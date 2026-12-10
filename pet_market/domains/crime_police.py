"""Domain commands mixin: crime, black market, smuggling, police enforcement & informants."""
from datetime import datetime, timedelta
import random
import time
from typing import Dict, List, Optional, Tuple

from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At

from ..constants import *
from ..runtime_bridge import session_lock_manager

_INF_TIERS = {
    "street": {"name": "街头混混", "intel_level": 1, "maintain_gold": 100, "upgrade_loyalty": 0.6},
    "black_market": {"name": "黑市常客", "intel_level": 2, "maintain_gold": 300, "upgrade_loyalty": 0.75},
    "core": {"name": "核心内鬼", "intel_level": 3, "maintain_gold": 600, "upgrade_loyalty": 0.9},
}
_INF_UPGRADES = {"street": (0.6, "black_market"), "black_market": (0.8, "core")}
_SMUGGLE_DIFF = {"低级": "low", "低": "low", "中级": "medium", "中": "medium", "高级": "high", "高": "high"}
_SMUGGLE_NAMES = {"low": "低级", "medium": "中级", "high": "高级"}


class CrimePoliceMixin:
    def _illegal_disabled_msg(self) -> Optional[str]:
        return None if self._cfg_bool("illegal_system_enabled", True) else "🚫 当前群未开启违禁品系统。"

    def _informant_tier_info(self, tier: str) -> Dict:
        return _INF_TIERS.get(tier, _INF_TIERS["street"])

    def _get_police_suppressed_text(self, ud: Dict) -> Optional[str]:
        until, now = int(ud.get("police_suppressed_until", 0) or 0), int(time.time())
        return f"🚨 你刚被黑道袭扰，执法网络还在收缩中，需等待 {max(1, (until - now) // 60)} 分钟。" if until > now else None

    def _require_police(self, officer: Dict, action: str, *, check_suppressed: bool = True) -> Optional[str]:
        self._ensure_career_profile(officer)
        if officer["career"].get("id") != "police":
            return f"❌ 只有警察职业才能{action}。"
        return self._get_police_suppressed_text(officer) if check_suppressed else None

    async def _dname(self, event: AstrMessageEvent, data: Dict, uid: str) -> str:
        return data.get("nickname") or await self._fetch_nickname(event, uid)

    def _find_informant_officer(self, gid: str, tid: str, *, require_police: bool = False) -> Optional[str]:
        for uid, ud in self.pet_data.get(gid, {}).items():
            if str(uid).startswith("_") or not isinstance(ud, dict):
                continue
            if require_police:
                self._ensure_career_profile(ud)
                if ud.get("career", {}).get("id") != "police":
                    continue
            if tid in self._get_group_informants(ud, gid):
                return uid
        return None

    def _add_informant(self, gid: str, uid: str, officer: Dict, tid: str, loyalty: float, dup_msg: str) -> Optional[str]:
        infs, cap = self._get_group_informants(officer, gid, ensure=True), self._police_informant_capacity(officer)
        if len(infs) >= cap:
            return f"❌ 你的线人网络已满（上限 {cap} 人）。请先清理或提升技能树。"
        if tid in infs:
            return dup_msg
        now = int(time.time())
        infs[tid] = {"since": now, "last_contact": now, "last_update": now, "loyalty": loyalty, "tier": "street"}
        officer["informants_by_group"][gid] = infs
        self._save_user_data(gid, uid, officer)
        return None

    def _smuggle_risk(self, base: float, cid: str, eff: Dict, *, sm_mult: float = 0.9, apply_eff: bool = True) -> float:
        r = base * (sm_mult if cid == "smuggler" else 1.0)
        return r * (1.0 - eff.get("smuggle_trade_detection_reduce", 0.0)) * (1.0 + eff.get("smuggle_pressure_risk", 0.0)) if apply_eff else r

    def _wanted_state(self, gid: str, *, prune: bool = False) -> Tuple[Dict, Dict]:
        g = self.pet_data.setdefault(gid, {})
        if not isinstance(g, dict): g = self.pet_data[gid] = {}
        w = g.get("_wanted")
        if not isinstance(w, dict): w = g["_wanted"] = {}
        now = int(time.time())
        if prune or any(not isinstance(v, dict) for v in w.values()):
            w = g["_wanted"] = {k: v for k, v in w.items() if isinstance(v, dict) and (not prune or int(v.get("until", 0) or 0) > now)}
        return g, w

    def _check_illegal_weapon_discovery(self, gid: str, uid: str, ud: Dict, wdisc: bool) -> Optional[str]:
        if wdisc and ud.get("illegal_weapon_active"):
            pen = SHOP_ITEMS.get("116", {}).get("effects", {}).get("penalty", {})
            f = int(pen.get("fine", 4000))
            ud.update(
                jailed_until=max(int(ud.get("jailed_until", 0) or 0), int(time.time())) + int(pen.get("jail_hours", 5)) * 3600,
                coins=max(0, ud.get("coins", 0) - f),
                illegal_weapon_active=False,
                illegal_weapon_bonus=0.0,
                illegal_weapon_discovery_rate=0.0,
            )
            self._refresh_prison_class(ud)
            return "🚓 你的影子武器在行动中被警方发现，已被没收并送入监狱！"
        return None

    async def rob(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        tid = self._extract_target(event)
        if not tid:
            yield event.plain_result("❌ 请使用@或QQ号指定抢劫目标。"); return
        if tid == uid:
            yield event.plain_result("❌ 不能抢劫自己。"); return
        jailed, rem = self._check_jailed(gid, uid)
        if jailed:
            yield event.plain_result(f"🔒 你还在监狱中，剩余 {rem//3600}小时{(rem%3600)//60}分钟。"); return
        if (sb := self._check_shift_block_illegal(gid, uid, "rob"))[0]:
            yield event.plain_result(sb[1]); return
        if self._hospital_enabled() and (eb := self._check_economy_blocked(self._get_user_data(gid, uid)))[0]:
            yield event.plain_result(f"🏥 {eb[1]}"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            ud, td = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            in_cd, rem = self._check_cooldown(ud, "rob", self._cfg("rob_cooldown", 3600))
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ 抢劫冷却中，剩余 {rem // 60} 分钟。")); return
            tinv = td.get("inventory", {})
            if tinv.get("102", 0) > 0:
                tinv["102"] -= 1
                if tinv["102"] <= 0:
                    del tinv["102"]
                self._save_user_data(gid, tid, td)
                self._set_cooldown(ud, "rob")
                yield event.plain_result(f"🛡️ 糟糕！{await self._dname(event, td, tid)} 佩戴了护身符，你的行动被抵挡了！"); return
            if (pp := ud.get("rob_pending_penalty")):
                if int(time.time()) - pp.get("time", 0) > 3600:
                    jh = max(1, int(self._cfg("rob_jail_hours", 24) * self._get_career_effects(ud).get("jail_time_mult", 1.0)))
                    ud.update(jailed_until=int(time.time()) + jh * 3600, rob_pending_penalty=None, rob_fail_streak=0)
                    self._refresh_prison_class(ud)
                    self._save_user_data(gid, uid, ud)
                    yield event.plain_result(f"⏰ 你因超过1小时未处理抢劫案件，已被系统强制送入监狱 {jh} 小时！"); return
                yield event.plain_result("🔒 你还有未处理的抢劫案件！请先选择 /交罚款 或 /坐牢。"); return
            if td.get("coins", 0) <= 0:
                yield event.plain_result("❌ 目标余额不足，无法抢劫。"); return
            self._set_cooldown(ud, "rob")
            self._record_shift_career_action(ud, "rob")
            eff, wbon = self._get_career_effects(ud), float(ud.get("illegal_weapon_bonus", 0.0))
            cbon = self._get_club_bonuses(gid, ud).get("crime_bonus", 0.0)
            rate = min(0.98, min(0.98, self._calculate_rob_success_rate(ud.get("bank_level", 1), td.get("bank_level", 1)) + wbon) + eff.get("rob_success_bonus", 0.0) + cbon)
            un, tn = await self._dname(event, ud, uid), await self._dname(event, td, tid)
            iprob = self._cfg_float("crime_injury_probability", 0.15)
            wdisc = wbon > 0 and random.random() < float(ud.get("illegal_weapon_discovery_rate", 0.2))
            if random.random() < rate:
                self._inc_career_task_progress(ud, "rob_success")
                drew = self._inc_daily_task_progress(gid, uid, ud, "daily_rob_success", 1)
                ub, tb = ud.get("coins", 0), td.get("coins", 0)
                amt = int(tb * (random.randint(5, 20) / 100))
                td["coins"], ud["coins"], ud["rob_fail_streak"] = tb - amt, ub + amt, 0
                if td.get("loan_amount", 0) > 0 and amt > 0:
                    td.setdefault("loan_robberies", []).append({"target": uid, "amount": amt, "time": int(time.time()), "target_name": ud.get("nickname") or uid})
                ctip = self._gain_career_exp(gid, uid, ud, self._cfg_int("career_exp_base_rob", 40) + max(1, amt // 200), "rob")
                wmsg = self._check_illegal_weapon_discovery(gid, uid, ud, wdisc)
                self._save_user_data(gid, uid, ud); self._save_user_data(gid, tid, td)
                inj = self._try_trigger_crime_injury(gid, uid, ud, iprob)
                lines = [f"💰 抢劫成功！{un} 从 {tn} 手中抢走 {amt} 金币。", f"🎲 成功率：{int(rate*100)}%{self._format_career_effects_hint(ud, 'rob')}", self._format_amount_change(ub, ud["coins"], "💵 你的余额"), self._format_amount_change(tb, td["coins"], "💵 对方余额")]
                if inj: lines.append(f"🩸 抢劫过程中发生意外！你不幸{inj}，请及时治疗。")
                if ctip: lines.append(ctip)
                lines.extend(drew)
                if td.get("loan_amount", 0) > 0: lines.append("⚠️ 对方有银行欠款！若其逾期未还，银行有权从你账户追回此笔资金。")
                if wmsg: lines.append(wmsg)
                yield event.plain_result("\n".join(lines)); return
            inj, streak = self._try_trigger_crime_injury(gid, uid, ud, iprob), ud.get("rob_fail_streak", 0)
            mult = 1.5 + streak * 0.5
            fine = int(ud.get("value", 100) * mult)
            ctip = self._gain_career_exp(gid, uid, ud, self._cfg_int("career_exp_base_rob_fail", 10), "rob")
            ud["rob_pending_penalty"] = {"amount": fine, "time": int(time.time())}
            wmsg = self._check_illegal_weapon_discovery(gid, uid, ud, wdisc)
            self._save_user_data(gid, uid, ud)
            jh = self._cfg("rob_jail_hours", 24)
            tail = (f"\n{wmsg}" if wmsg else "") + f"\n⚠️ 请在以下选项中二选一：\n1. 发送 /交罚款 (扣除金币，保留自由)\n2. 发送 /坐牢 (无需罚款，监禁{jh}小时)"
            yield event.plain_result(f"🚨 抢劫失败！{un} 被当场抓获！{f'{chr(10)}🩸 被抓时发生意外！你不幸{inj}，请及时治疗。' if inj else ''}\n⚖️ 当前连败次数：{streak} (罚款倍率 {mult}x)\n💸 罚款金额：{fine} 金币 (按身价计算)\n{(ctip + chr(10)) if ctip else ''}{tail}")

    async def pay_rob_fine(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            ud = self._get_user_data(gid, uid)
            rp, kp = ud.get("rob_pending_penalty"), ud.get("kidnap_pending_penalty")
            if not rp and not kp:
                yield event.plain_result("❓ 你当前没有待处理的案件。"); return
            fine, cb = (rp or kp)["amount"], ud.get("coins", 0)
            if cb < fine:
                yield event.plain_result(f"❌ 余额不足！需要 {fine} 金币。请充值或选择 /坐牢。"); return
            ud["coins"] = cb - fine
            if rp:
                ud["rob_pending_penalty"], ud["rob_fail_streak"], tip = None, ud["rob_fail_streak"] + 1, "下次抢劫失败罚款倍率将提升。"
            else:
                ud["kidnap_pending_penalty"], tip = None, "本次诱拐案件已结清，请谨慎作案。"
            self._save_user_data(gid, uid, ud)
            yield event.plain_result(f"💸 罚款缴纳成功！扣除 {fine} 金币。{tip}\n{self._format_amount_change(cb, ud['coins'], '💵 余额')}")

    async def go_to_jail(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            ud = self._get_user_data(gid, uid)
            rp, kp = ud.get("rob_pending_penalty"), ud.get("kidnap_pending_penalty")
            if not rp and not kp:
                yield event.plain_result("❓ 你当前没有待处理的案件。"); return
            jh = self._cfg_int("rob_jail_hours", 24) if rp else self._cfg_int("kidnap_jail_hours", 1)
            jh = int(jh * (self._cfg_float("criminal_record_jail_multiplier", 1.2) ** min(len(ud.get("criminal_records", [])), 10)))
            jh, now = max(1, int(jh * self._get_career_effects(ud).get("jail_time_mult", 1.0))), int(time.time())
            ud["jailed_until"] = max(int(ud.get("jailed_until", 0) or 0), now) + jh * 3600
            if rp:
                ud["rob_pending_penalty"], ud["rob_fail_streak"] = None, 0
                self._add_criminal_record(gid, uid, "抢劫失败入狱")
            if kp:
                ud["kidnap_pending_penalty"] = None
                self._add_criminal_record(gid, uid, "诱拐宠物失败入狱")
            self._refresh_prison_class(ud)
            self._maybe_start_death_row(gid, uid, ud)
            self._save_user_data(gid, uid, ud)
            yield event.plain_result(f"⛓️ 你选择了服刑，本次入狱 {jh} 小时。{self._format_career_effects_hint(ud, 'jail')}")

    async def suicide_reset(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱内禁止跳楼，请刑满释放后再试。"); return
        user = self._get_user_data(gid, uid)
        tdebt = (user.get("loan_amount", 0) or user.get("loan_principal", 0)) + user.get("casino_debt", 0) + user.get("medical_debt", 0)
        if tdebt > 0:
            st, today, yest = user.setdefault("achievement_stats", {}), datetime.now().strftime("%Y-%m-%d"), (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            streak = st.get("suicide_fail_streak", 0)
            if st.get("suicide_fail_last_date", "") != today:
                streak = (streak + 1) if st.get("suicide_fail_last_date") == yest else 1
                st["suicide_fail_last_date"], st["suicide_fail_streak"] = today, streak
            bmsg = f"❌ 债主们正堵在天台门口呢！\n你还欠着 {tdebt} 金币，想死？先把钱还了再说！"
            unlocked = streak >= 7 and self._check_hidden_career_unlock(user, gid, uid)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"{bmsg}\n\n🔥 连续 {streak} 天被债主拦下，你领悟了涅槃真谛！隐藏职业「不死鸟」已解锁！" if unlocked else bmsg); return
        cd_h, dlim = self._cfg_int("suicide_cooldown_hours", 24), self._cfg_int("suicide_daily_limit", 5)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user, today, now = self._get_user_data(gid, uid), datetime.now().strftime("%Y-%m-%d"), int(time.time())
            if user.get("suicide_daily_date") != today:
                user["suicide_daily_date"], user["suicide_daily_count"] = today, 0
            if (el := now - user.get("last_suicide_time", 0)) < cd_h * 3600:
                left = cd_h * 3600 - el
                yield event.plain_result(f"跳楼的人太多了，请先排队。剩余冷却 {left // 3600} 小时 {(left % 3600) // 60} 分钟。"); return
            if user.get("suicide_daily_count", 0) >= dlim:
                yield event.plain_result("阎王爷名字写不下了，请明天再来。"); return
            pres = {k: user.get(k) for k in ("value", "evolution_stage", "evolution_form", "evolution_path", "master", "nickname") if user.get(k) is not None} if self._cfg_bool("suicide_reset_keep_pet_profile", True) else {}
            user.update(coins=INITIAL_COINS, holdings={}, investments=[], next_investment_id=1, last_suicide_time=now, bank=0, loan_amount=0, loan_principal=0, loan_interest_frozen=False, last_loan_interest_time=now, loan_transfers=[], loan_robberies=[], personal_loans=[], personal_loans_out=[], casino_debt=0, casino_loan_until=0, casino_loan_principal=0, medical_debt=0, casino_win_streak=0, casino_lose_streak=0, insider_risk=0.0, leverage_count=0, stock_trade_history=[], analyst_report={}, insider_tip={}, criminal_records=[], jailed_until=0, rob_fail_streak=0, rob_pending_penalty=None)
            user.pop("jailed_reason", None)
            if self._cfg_bool("suicide_reset_clear_houses", True): user.update(house_count=1, rented_house_expiry=0, mansion_id=0, mansion_mortgaged=False, mansion_mortgage_until=0, mansions={})
            if self._cfg_bool("suicide_reset_clear_credit", True): user.update(bank_level=1, last_interest_time=now)
            if self._cfg_bool("suicide_reset_clear_career", True): user.update(career=self._default_career_profile(), career_daily={"date": today, "value": 0})
            if not self._cfg_bool("suicide_reset_keep_pet_list", False): user["pets"] = []
            st = user.setdefault("achievement_stats", {}); st["suicide_fail_streak"] = 0; st.pop("suicide_fail_last_date", None)
            user["suicide_daily_count"] = user.get("suicide_daily_count", 0) + 1
            user.update(pres)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"天台风好大，我好冷。\n🏢 跳楼重开成功！金币已重置为 {INITIAL_COINS}，冷却 {cd_h} 小时后可再次跳楼。今天已使用 {user['suicide_daily_count']}/{dlim} 次。")

    async def illegal_market(self, event: AstrMessageEvent):
        if (err := self._illegal_disabled_msg()):
            yield event.plain_result(err); return
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            self._ensure_career_profile(user)
            nl, nc = self._cfg_int("illegal_market_unlock_level", 5), self._cfg_int("illegal_market_unlock_crimes", 3)
            if int(user["career"].get("level", 1)) < nl and len(user.get("criminal_records", [])) <= nc:
                yield event.plain_result(f"❌ 你还无法进入黑市。\n🔓 需要满足：职业等级 ≥{nl} 或 犯罪记录 >{nc} 条。"); return
            disc = self._get_career_effects(user).get("smuggle_black_market_discount", 0.0)
            env = {"demand": self._cfg_float("illegal_market_demand", 1.0), "police_pressure": self._cfg_float("illegal_market_police_pressure", 1.0)}
            lines = ["🕳️ 【违禁品黑市】", "高风险高回报，谨慎参与！", "-" * 20]
            for pid in sorted(SHOP_ITEMS, key=int):
                if not self._is_illegal_item(pid):
                    continue
                it = SHOP_ITEMS[pid]
                eff = it.get("effects", {})
                risk = eff.get("detection_rate") or eff.get("alarm_rate") or eff.get("seizure_rate") or eff.get("daily_seizure_rate")
                lines.extend([f"{it['icon']} [{pid}] {it['name']}", f"   💰 黑市价格：{max(1, int(calculate_black_market_price(pid, env, self.config) * (1.0 - disc)))} 金币 (基础价 {it['price']})", f"   📝 {it['desc']}"])
                if risk is not None: lines.append(f"   ⚠️ 风险概率：{int(float(risk) * 100)}% 以上")
                lines.append("")
            lines.extend(["💡 指令：/购买道具 [ID] 在黑市购买（价格已自动按黑市计算）", "💡 指令：/使用违禁品 [ID] 使用高风险道具", "💡 指令：/销毁违禁品 [ID] 将其销毁，换取少量补偿，避免被搜查"])
            yield event.plain_result("\n".join(lines))

    def _apply_illegal_item_effect(self, gid: str, uid: str, user: Dict, iid: str, item: Dict, cid: str, ceff: Dict) -> Tuple[List[str], bool]:
        eff, pen, lines, consumed = item.get("effects", {}), item.get("effects", {}).get("penalty", {}), [], True
        if iid == "110":
            if not (pets := user.get("pets", [])):
                lines.append("❌ 你还没有宠物，违禁品浪费了。")
            else:
                pet = self._get_user_data(gid, pets[0])
                lo, hi = eff.get("value_increase", (50, 100))
                old, inc = pet.get("value", 100), random.randint(int(lo), int(hi))
                pet["value"] = old + inc; self._sync_pet_evolution_state(pet); self._save_user_data(gid, pets[0], pet)
                lines.append(f"💎 {pet.get('nickname') or f'宠物{pets[0]}'} 的身价提升了 {inc}！（{old} -> {pet['value']}）")
            if random.random() < self._smuggle_risk(float(eff.get("detection_rate", 0.3)), cid, ceff):
                iname = item["name"]
                lines.append(f"🚨 警察闻讯而来！{self._apply_illegal_penalty(gid, uid, user, pen, f'使用违禁品【{iname}】被抓')}")
        elif iid in ("111", "113"):
            lo, hi = eff.get("reward_range", (300, 800) if iid == "111" else (1000, 3000))
            mult = 1.1 if (iid == "111" and cid in ("outlaw", "smuggler")) else (1.15 if (iid == "113" and cid == "outlaw") else 1.0)
            gain = int(random.randint(int(lo), int(hi)) * mult)
            user["coins"] = user.get("coins", 0) + gain
            if iid == "111":
                lines.append(f"💴 你成功花出了一批幻影货币，获利 {gain} 金币。")
                if random.random() < self._smuggle_risk(float(eff.get("detection_rate", 0.5)), cid, ceff):
                    lines.append(f"🚔 收银员报警了！{self._apply_illegal_penalty(gid, uid, user, pen, '使用幻影货币被查出伪造')}")
            else:
                user["insider_risk"] = min(1.0, float(user.get("insider_risk", 0.0)) + 0.15)
                lines.append(f"👻 数字幽灵入侵成功，你盗取了 {gain} 金币。")
                if random.random() < self._smuggle_risk(float(eff.get("alarm_rate", 0.35)), cid, ceff, sm_mult=0.95, apply_eff=False):
                    lines.append(f"🚨 银行报警系统触发！{self._apply_illegal_penalty(gid, uid, user, pen, '使用黑客工具入侵银行被追踪')}")
        elif iid == "112":
            recs = user.get("criminal_records", [])
            lines.append(f"🧪 你抹除了最近一次犯罪记录：{recs.pop().get('reason', '未知')}。" if recs else "🧪 你干喝了一瓶记忆消融剂，但你其实没有犯罪记录。")
            user["criminal_records"] = recs
            if random.random() < float(eff.get("side_effect_rate", 0.4)):
                pets = user.get("pets", [])
                pid = random.choice(pets) if pets else None
                tgt = self._get_user_data(gid, pid) if pid else user
                old = tgt.get("value", 100); loss = max(1, int(old * 0.1)); tgt["value"] = max(1, old - loss)
                self._sync_pet_evolution_state(tgt)
                if pid: self._save_user_data(gid, pid, tgt)
                who = f"{tgt.get('nickname') or f'宠物{pid}'} 的身价下降 {loss}" if pid else f"你作为宠物的身价下降了 {loss}"
                lines.append(f"⚠️ 副作用！{who}。({old} -> {tgt['value']})")
        elif iid == "114":
            lo, hi = eff.get("resale_value", (4000, 6000))
            if random.random() < self._smuggle_risk(float(eff.get("seizure_rate", 0.55)), cid, ceff, sm_mult=0.85, apply_eff=False):
                lines.append(f"🚓 蓝色妖精在交易途中被警方查获！{self._apply_illegal_penalty(gid, uid, user, pen, '贩卖高风险商品被查获')}")
            else:
                sale = int(random.randint(int(lo), int(hi)) * (1.15 if cid in ("outlaw", "smuggler") else 1.0))
                user["coins"] = user.get("coins", 0) + sale
                lines.append(f"🧚 你成功转手蓝色妖精，获利 {sale} 金币。")
        elif iid == "115":
            hs, now = user.get("illegal_art_hold_start", 0), int(time.time())
            if not hs:
                user["illegal_art_hold_start"], consumed = now, False
                lines.append("🖼 你悄悄藏起了月光画卷，等待时机出手...")
            else:
                days, need = (now - hs) // 86400, int(eff.get("hold_days", 7))
                if days < need:
                    lines.append(f"⌛ 你已持有 {days} 天，还需 {need - days} 天才能安全出手。")
                    consumed = False
                else:
                    dr = float(eff.get("daily_seizure_rate", 0.1)) * max(0.5, 1.0 - user.get("house_count", 1) * 0.05)
                    if any(random.random() < dr for _ in range(max(1, min(days, need)))):
                        lines.append(f"🚨 月光画卷在流通过程中被警方收缴！{self._apply_illegal_penalty(gid, uid, user, pen, '走私艺术品被警方收缴')}。")
                    else:
                        fv = int(eff.get("final_value", 15000))
                        user["coins"] = user.get("coins", 0) + fv
                        lines.append(f"🖼 你成功出手月光画卷，获得 {fv} 金币！")
                    user["illegal_art_hold_start"] = 0
                    consumed = True
        elif iid == "116":
            b, d = float(eff.get("rob_success_bonus", 0.15)), float(eff.get("discovery_rate", 0.2))
            user.update(illegal_weapon_active=True, illegal_weapon_bonus=b, illegal_weapon_discovery_rate=d)
            lines.extend([f"🗡 你装备了影子武器，未来抢劫成功率 +{int(b*100)}%。", f"⚠️ 每次抢劫有 {int(d*100)}% 概率被警察发现武器。"])
        elif iid == "117":
            dur = int(eff.get("duration", 7))
            user.update(illegal_software_active=True, illegal_software_days_left=dur, illegal_software_crash_rate=float(eff.get("crash_rate", 0.25)), illegal_software_daily_income=int(eff.get("daily_income", 300)))
            lines.append(f"💿 你安装了幽灵系统，接下来 {dur} 天每天会自动获得收入。")
        elif iid == "118":
            user.update(illegal_cheat_dice_charges=int(eff.get("guaranteed_wins", 3)), illegal_cheat_dice_discovery_rate=float(eff.get("discovery_rate", 0.15)))
            lines.append("🎲 欺诈骰子已就绪，你接下来几次赌博将几乎必赢，但风险巨大。")
        elif iid == "119":
            user.update(illegal_safe_confiscation_rate=float(eff.get("confiscation_rate", 0.3)), illegal_safe_tracking_rate=float(eff.get("tracking_rate", 0.2)), illegal_safe_active=True)
            lines.append("📦 你将非法所得转移进末日保险箱，被捕时只会没收部分资产，但一旦被警方定位后果严重。")
        return lines, consumed

    async def use_illegal_item_cmd(self, event: AstrMessageEvent):
        if (err := self._illegal_disabled_msg()):
            yield event.plain_result(err); return
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法：/使用违禁品 [道具ID]"); return
        iid = args[0]
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            inv = user.get("inventory", {})
            if inv.get(iid, 0) <= 0: yield event.plain_result("❌ 你没有该违禁品。"); return
            if not self._is_illegal_item(iid): yield event.plain_result("❌ 该道具不是违禁品，请使用 /使用道具。"); return
            if not (item := SHOP_ITEMS.get(iid)): yield event.plain_result("❌ 道具配置错误。"); return
            if self._check_jailed(gid, uid)[0]: yield event.plain_result("🔒 监狱内禁止使用违禁品。"); return
            self._ensure_career_profile(user)
            elines, consumed = self._apply_illegal_item_effect(gid, uid, user, iid, item, user["career"].get("id", "unemployed"), self._get_career_effects(user))
            if consumed:
                inv[iid] = inv.get(iid, 0) - 1
                if inv[iid] <= 0: del inv[iid]
                user["inventory"] = inv
            ctip = self._gain_career_exp(gid, uid, user, self._cfg_int("career_exp_base_jail", 30), "illegal")
            self._save_user_data(gid, uid, user)
            yield event.plain_result("\n".join([f"☠️ 你偷偷使用了违禁品【{item['name']}】..."] + elines + ([ctip] if ctip else [])))

    async def smuggle_grid(self, event: AstrMessageEvent):
        if (err := self._illegal_disabled_msg()):
            yield event.plain_result(err); return
        gid, uid = self._event_ctx(event)
        args = event.message_str.split()
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (g := self._guard_free_action(gid, uid, user, jail=True, rest=False, economy=self._hospital_enabled(), shift_illegal="smuggle")):
                yield event.plain_result("🔒 监狱中无法走私。" if g.startswith("⛓️") else (f"🏥 {g}" if self._hospital_enabled() and not g.startswith("💼") and g != SHIFT_BLOCK_MSG else g)); return
            diff_in = next((_SMUGGLE_DIFF[a] for a in args if a in _SMUGGLE_DIFF), None)
            col = row = None
            for i, a in enumerate(args):
                if a in ("走私", "走") and i + 2 < len(args) and args[i + 1].isdigit() and args[i + 2].isdigit():
                    col, row = int(args[i + 1]), int(args[i + 2]); break
                if a.isdigit() and i + 1 < len(args) and args[i + 1].isdigit():
                    col, row = int(a), int(args[i + 1]); break
            state = user.get("smuggle_state", {})
            if diff_in is None and (col is None or row is None):
                d = state.get("difficulty")
                tail = f"\n📊 当前进度：{d} 难度，已通过 {state.get('safe_count', 0)}/{SMUGGLE_DIFFICULTY[d]['need_safe']} 个安全格子" if d in SMUGGLE_DIFFICULTY else f"\n入场费：低级/中级 {self._cfg_int('smuggle_entry_cost', 500)} 金币，高级 {self._cfg_int('smuggle_high_entry_cost', 2000)} 金币"
                yield event.plain_result("📦 【走私玩法】三档难度\n· 低级：3×6 格子，连过 3 格（单格 68%），奖励 3000–6000 + 普通违禁品。\n· 中级：4×6 格子，连过 3 格（单格 60%），奖励 5500–10500 + 普通违禁品。\n· 高级：6×6 格子，连过 4 格（单格 52%，仅走私贩子，技能最高+18%），高额金币 + 概率高级道具。\n\n💡 开始：/走私 低级 或 /走私 中级 或 /走私 高级\n💡 选格：/走私 列 行  例：/走私 2 3" + tail); return
            if diff_in is not None and col is None and row is None:
                if diff_in == "high" and user.get("career", {}).get("id") != "smuggler":
                    yield event.plain_result("❌ 高级走私仅限【走私贩子】职业。请先选择低级或中级，或更换职业。"); return
                user["smuggle_state"] = {"difficulty": diff_in, "safe_count": 0, "paid": False}
                self._save_user_data(gid, uid, user)
                c = SMUGGLE_DIFFICULTY[diff_in]
                yield event.plain_result(f"📦 已选择【{_SMUGGLE_NAMES[diff_in]}】走私：{c['cols']}×{c['rows']} 格子，需连续 {c['need_safe']} 格安全。\n请发送 /走私 列 行 选择格子。"); return
            diff = state.get("difficulty")
            if diff not in SMUGGLE_DIFFICULTY:
                yield event.plain_result("❌ 请先选择难度：/走私 低级 或 /走私 中级 或 /走私 高级"); return
            dcfg = SMUGGLE_DIFFICULTY[diff]
            cols, rows, need = dcfg["cols"], dcfg["rows"], dcfg["need_safe"]
            if col is None or row is None or not (1 <= col <= cols and 1 <= row <= rows):
                yield event.plain_result(f"❌ 格子范围：列 1-{cols}，行 1-{rows}。例：/走私 1 1"); return
            sc = state.get("safe_count", 0)
            ecost = self._cfg_int("smuggle_entry_cost", 500) if diff in ("low", "medium") else self._cfg_int("smuggle_high_entry_cost", 2000)
            if sc == 0 and not state.get("paid"):
                if user.get("coins", 0) < ecost: yield event.plain_result(f"❌ 入场费需要 {ecost} 金币。"); return
                user["coins"] -= ecost; state["paid"] = True
            eff, bsafe = self._get_career_effects(user), dcfg["base_safe_rate"]
            if dcfg.get("career_bonus_cap", 0) > 0:
                bsafe = max(0.05, min(0.95, bsafe + min(dcfg["career_bonus_cap"], eff.get("smuggle_success_bonus", 0.0)) - eff.get("smuggle_pressure_risk", 0.0) * 0.25))
            if random.random() < bsafe:
                sc += 1; state["safe_count"] = sc; user["smuggle_state"] = state
                if sc < need:
                    self._save_user_data(gid, uid, user)
                    yield event.plain_result(f"✅ 格子 ({col},{row}) 安全！进度 {sc}/{need}，继续选择下一格。"); return
                if diff == "low":
                    rmin, rmax, pool = self._cfg_int("smuggle_reward_min", 3000), self._cfg_int("smuggle_reward_max", 6000), SMUGGLE_NORMAL_ITEM_IDS
                elif diff == "medium":
                    rmin, rmax, pool = int(self._cfg_int("smuggle_reward_min", 3000) * 1.8), int(self._cfg_int("smuggle_reward_max", 6000) * 1.75), SMUGGLE_NORMAL_ITEM_IDS
                else:
                    rmin, rmax, pool = self._cfg_int("smuggle_high_reward_min", 15000), self._cfg_int("smuggle_high_reward_max", 40000), (SMUGGLE_ADVANCED_ITEM_IDS if random.random() < self._cfg_float("smuggle_high_advanced_item_prob", 0.35) else SMUGGLE_NORMAL_ITEM_IDS)
                rew = max(1, int(int(random.randint(rmin, rmax) * (1.0 + eff.get("smuggle_profit_bonus", 0.0))) * self._get_career_status_modifiers(user, "smuggler", "smuggle").get("reward_mult", 1.0)))
                iid = random.choice(pool); it = SHOP_ITEMS.get(iid, {}); inv = user.setdefault("inventory", {}); inv[iid] = inv.get(iid, 0) + 1
                user["coins"], user["smuggle_state"] = user.get("coins", 0) + rew, {}
                self._inc_career_task_progress(user, "smuggle_success")
                self._record_shift_career_action(user, "smuggle")
                ctip, rtip = self._gain_career_exp(gid, uid, user, 60, "smuggle"), self._gain_career_resource(user, "smuggler", 6)
                self._save_user_data(gid, uid, user)
                item_txt = f"，获得道具【{it.get('name', iid)}】" if it else ""
                parts = [f"✅ 格子 ({col},{row}) 安全！连续 {need} 格通过！", f"💰 走私成功，获得 {rew} 金币{item_txt}！{self._format_career_effects_hint(user, 'smuggle')}", ctip or ""]
                for x in (rtip, self._get_career_status_event_text(user, "smuggler", "smuggle"), (f"💬 {fl}" if (fl := self._get_career_status_flavor(user, "smuggler", "smuggle")) else "")):
                    if x: parts.append(x)
                yield event.plain_result("\n".join(parts)); return
            user["smuggle_state"] = {}
            fc = self._cfg("smuggle_fail_type", "random")
            ftype = fc if fc in ("fine_only", "fine_jail") else random.choice(["fine_only", "fine_jail"])
            fine, jh = max(0, int(self._cfg_int("smuggle_fail_fine", 1500) * eff.get("fine_mult", 1.0))), max(1, int(self._cfg_int("smuggle_fail_jail_hours", 6) * eff.get("jail_time_mult", 1.0)))
            user["coins"] = max(0, user.get("coins", 0) - fine)
            msgs = [f"🚨 格子 ({col},{row}) 被查！走私失败！", f"💸 罚款 {fine} 金币。"]
            if ftype == "fine_jail":
                user["jailed_until"], user["jailed_reason"] = max(user.get("jailed_until", 0), int(time.time())) + jh * 3600, "走私被抓"
                self._add_criminal_record(gid, uid, "走私被抓"); msgs.append(f"⛓️ 监禁 {jh} 小时。")
            if (inj := self._try_trigger_crime_injury(gid, uid, user, self._cfg_float("crime_injury_probability", 0.15))): msgs.append(f"🩸 逃跑时发生意外！你不幸{inj}，请及时治疗。")
            self._record_shift_career_action(user, "smuggle")
            if (ctip := self._gain_career_exp(gid, uid, user, 15, "smuggle")): msgs.append(ctip)
            self._save_user_data(gid, uid, user)
            yield event.plain_result("\n".join(msgs))

    async def destroy_illegal_item(self, event: AstrMessageEvent):
        if (err := self._illegal_disabled_msg()):
            yield event.plain_result(err); return
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        if not args: yield event.plain_result("❌ 用法：/销毁违禁品 [道具ID]"); return
        iid = args[0]
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); inv = user.get("inventory", {})
            if inv.get(iid, 0) <= 0 or not self._is_illegal_item(iid): yield event.plain_result("❌ 你没有该违禁品。"); return
            if not (item := SHOP_ITEMS.get(iid)): yield event.plain_result("❌ 道具配置错误。"); return
            cnt = inv.pop(iid, 0); user["inventory"] = inv
            comp, before = int(item["price"] * self._cfg_float("illegal_destroy_compensation_rate", 0.3) * cnt), user.get("coins", 0)
            user["coins"] = before + comp; self._save_user_data(gid, uid, user)
            yield event.plain_result(f"🔥 你销毁了所有【{item['name']}】x{cnt}，避免了被警察搜查的风险。\n💰 获得处理补偿：{comp} 金币。\n{self._format_amount_change(before, user['coins'], '💵 余额')}")

    async def smuggle_trade(self, event: AstrMessageEvent):
        if (err := self._illegal_disabled_msg()):
            yield event.plain_result(err); return
        gid, uid = self._event_ctx(event)
        args = event.message_str.split()
        if len(args) < 4: yield event.plain_result("❌ 用法：/走私交易 @对象 [道具ID] [价格]"); return
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定交易对象。"); return
        iid = args[-2]
        try: price = int(args[-1])
        except ValueError: yield event.plain_result("❌ 价格需要是数字。"); return
        if price <= 0: yield event.plain_result("❌ 价格必须大于 0。"); return
        if not self._is_illegal_item(iid): yield event.plain_result("❌ 只能通过走私交易转移违禁品。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            seller, buyer = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            self._ensure_career_profile(seller); self._ensure_career_profile(buyer)
            sinv = seller.get("inventory", {})
            if sinv.get(iid, 0) <= 0: yield event.plain_result("❌ 你没有该违禁品。"); return
            if buyer.get("coins", 0) < price: yield event.plain_result("❌ 对方余额不足，无法完成走私交易。"); return
            if not (item := SHOP_ITEMS.get(iid)): yield event.plain_result("❌ 道具配置错误。"); return
            tmods = self._get_career_status_modifiers(seller, "smuggler", "trade")
            bb, sb = buyer.get("coins", 0), seller.get("coins", 0)
            price = max(1, int(price * tmods.get("price_mult", 1.0)))
            self._record_shift_career_action(seller, "smuggle")
            buyer["coins"], seller["coins"] = bb - price, sb + price
            sinv[iid] -= 1
            if sinv[iid] <= 0: del sinv[iid]
            seller["inventory"] = sinv
            binv = buyer.setdefault("inventory", {}); binv[iid] = binv.get(iid, 0) + 1
            det = random.random() < self._smuggle_risk(self._cfg_float("smuggle_trade_detection_rate", 0.15), seller["career"].get("id", ""), self._get_career_effects(seller), sm_mult=0.8) * tmods.get("risk_mult", 1.0)
            lines = [f"🤝 走私交易完成：{await self._dname(event, seller, uid)} -> {await self._dname(event, buyer, tid)}", f"📦 物品：{item['icon']} {item['name']} (ID:{iid})", f"💰 成交价：{price} 金币", self._format_amount_change(sb, seller["coins"], "💵 你的余额"), self._format_amount_change(bb, buyer["coins"], "💵 对方余额")]
            for x in (self._gain_career_resource(seller, "smuggler", max(1, price // 1000)), self._get_career_status_event_text(seller, "smuggler", "trade"), (f"💬 {fl}" if (fl := self._get_career_status_flavor(seller, "smuggler", "trade")) else "")):
                if x: lines.append(x)
            if det:
                pen, rsn = item.get("effects", {}).get("penalty", {"jail_hours": 4, "fine": price}), f"参与走私交易【{item['name']}】"
                lines.extend(["🚨 本次交易被警方监控！", f"👮 卖家处罚：{self._apply_illegal_penalty(gid, uid, seller, pen, rsn)}", f"👮 买家处罚：{self._apply_illegal_penalty(gid, tid, buyer, pen, rsn)}"])
            self._save_user_data(gid, uid, seller); self._save_user_data(gid, tid, buyer)
            yield event.plain_result("\n".join(lines))

    async def smuggler_counterintel(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]: yield event.plain_result("🔒 监狱中无法布置反侦查。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); self._ensure_career_profile(user)
            if user["career"].get("id") != "smuggler": yield event.plain_result("❌ 只有走私贩职业才能使用反侦查。"); return
            in_cd, rem = self._check_cooldown(user, "counterintel", self._cfg_int("smuggler_counterintel_cooldown", 7200))
            if in_cd: yield event.plain_result(self._format_cooldown_reminder(rem, f"🕶️ 反侦查冷却中，剩余 {max(1, rem // 60)} 分钟。")); return
            now = int(time.time())
            if (bu := int(user.get("counterintel_block_until", 0) or 0)) > now:
                yield event.plain_result(f"🚨 你刚被警方扫黑，反侦查网还没缓过来，需等待 {max(1, (bu - now) // 60)} 分钟。"); return
            cost, dur = max(200, int(800 * (1.0 - self._get_career_effects(user).get("smuggle_black_market_discount", 0.0)))), 3600
            st = self._get_career_resource_status(user, "smuggler")
            if st == "路线过热": dur, cost = int(dur * 1.4), int(cost * 1.1)
            elif st == "线路生疏": dur = int(dur * 0.85)
            cb = user.get("coins", 0)
            if cb < cost: yield event.plain_result(f"❌ 布置反侦查需要 {cost} 金币，当前余额不足。"); return
            user["coins"], user["intel_block_until"], user["search_evasion_until"] = cb - cost, now + dur, now + dur
            self._set_cooldown(user, "counterintel")
            rtip = self._gain_career_resource(user, "smuggler", 4)
            self._save_user_data(gid, uid, user)
            flv = self._get_career_status_flavor(user, "smuggler", "smuggle")
            yield event.plain_result(f"🕶️ 你布下了一层反侦查网，接下来 {dur // 60} 分钟内更难被线人和搜查锁定。\n💸 花费：{cost} 金币\n{self._format_amount_change(cb, user['coins'], '💵 余额')}" + (f"\n{rtip}" if rtip else "") + (f"\n🎴 {flv}" if flv else ""))

    async def outlaw_ambush_police(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        tid = self._extract_target(event)
        if not tid: yield event.plain_result("❌ 请使用 @ 指定要偷袭的警察。"); return
        if tid == uid: yield event.plain_result("❌ 不能偷袭自己。"); return
        if self._check_jailed(gid, uid)[0]: yield event.plain_result("🔒 监狱中无法偷袭。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            self._ensure_career_profile(user); self._ensure_career_profile(tgt)
            if user["career"].get("id") != "outlaw": yield event.plain_result("❌ 只有法外之徒职业才能偷袭。"); return
            if tgt["career"].get("id") != "police": yield event.plain_result("❌ 目标不是警察，没必要专门偷袭。"); return
            in_cd, rem = self._check_cooldown(user, "ambush_police", 10800)
            if in_cd: yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ 偷袭冷却中，剩余 {max(1, rem // 60)} 分钟。")); return
            eff, peff = self._get_career_effects(user), self._get_career_effects(tgt)
            rate = max(0.15, min(0.8, 0.38 + eff.get("rob_success_bonus", 0.0) + eff.get("prison_assassinate_bonus", 0.0) * 0.35 - peff.get("search_success_bonus", 0.0) * 0.4 - (0.04 if tgt.get("pets") else 0.0)))
            self._set_cooldown(user, "ambush_police")
            un, tn, now = await self._dname(event, user, uid), await self._dname(event, tgt, tid), int(time.time())
            if random.random() < rate:
                tgt["police_suppressed_until"] = max(int(tgt.get("police_suppressed_until", 0) or 0), now + 1800)
                steal = min(tgt.get("coins", 0), max(200, int(tgt.get("coins", 0) * 0.08)))
                if steal > 0: tgt["coins"] -= steal; user["coins"] = user.get("coins", 0) + steal
                infs, lmsg = self._get_group_informants(tgt, gid, ensure=True), ""
                if infs:
                    hit = infs[random.choice(list(infs))]; hit["loyalty"] = max(0.1, float(hit.get("loyalty", 0.5)) - 0.15)
                    tgt["informants_by_group"][gid] = infs; lmsg = "📉 对方线网被震了一下，线人忠诚有所下滑。"
                ctip = self._gain_career_exp(gid, uid, user, 80, "crime")
                self._save_user_data(gid, uid, user); self._save_user_data(gid, tid, tgt)
                lines = [f"💥 {un} 趁夜袭扰了 {tn} 的执法网！", "🚔 对方接下来 30 分钟内无法正常搜查、打探和发令。"] + ([f"💰 顺手卷走 {steal} 金币。"] if steal > 0 else []) + ([lmsg] if lmsg else []) + ([ctip] if ctip else [])
                yield event.plain_result("\n".join(lines)); return
            user["coins"], user["jailed_until"] = max(0, user.get("coins", 0) - 1500), max(int(user.get("jailed_until", 0) or 0), now) + 8 * 3600
            self._add_criminal_record(gid, uid, "偷袭失败被捕"); self._save_user_data(gid, uid, user)
            yield event.plain_result(f"🚨 {un} 偷袭失败，被 {tn} 当场反制！\n💸 罚款 1500 金币，入狱 8 小时。")

    async def police_search(self, event: AstrMessageEvent):
        if (err := self._illegal_disabled_msg()): yield event.plain_result(err); return
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定搜查对象。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            if (err := self._require_police(self._get_user_data(gid, uid), "使用【搜查】指令")): yield event.plain_result(err); return
        async with self._sorted_pair_locks(gid, uid, tid):
            off, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid); self._ensure_career_profile(off)
            lv, eff, now = int(off["career"].get("level", 1)), self._get_career_effects(off), int(time.time())
            rate = self._cfg_float("police_search_base_rate", 0.4) + self._cfg_float("police_search_per_level", 0.05) * (lv - 1) + (0.05 if off.get("pets") else 0.0)
            rate = min(0.95, min(0.95, rate + eff.get("search_success_bonus", 0.0)) * self._get_world_news_effects().get("search_success_mult", 1.0))
            if int((off.get("police_watchlist") or {}).get(tid, 0) or 0) > now: rate = min(0.98, rate + 0.12)
            inv = tgt.get("inventory", {})
            ills = [p for p, c in inv.items() if c > 0 and self._is_illegal_item(p)]
            tcid = (tgt.get("career") or {}).get("id", "unemployed") if isinstance(tgt.get("career"), dict) else "unemployed"
            if tcid == "smuggler":
                st = self._get_career_resource_status(tgt, "smuggler")
                rate = min(0.98, rate + 0.1) if st == "路线过热" else (max(0.05, rate - 0.06) if st == "线路生疏" else rate)
                if int(tgt.get("search_evasion_until", 0) or 0) > now: rate = max(0.05, rate - 0.1)
            elif tcid == "outlaw":
                rate = max(0.05, rate - min(0.08, self._get_career_effects(tgt).get("rob_success_bonus", 0.0) * 0.8))
            on, tn = await self._dname(event, off, uid), await self._dname(event, tgt, tid)
            if not ills: yield event.plain_result(f"👮 {on} 对 {tn} 进行了搜查，但什么也没发现。"); return
            if random.random() >= rate: yield event.plain_result(f"👮 {on} 对 {tn} 进行了搜查，但线索不足，未能发现违禁品。\n🎲 本次侦查成功率：{int(rate*100)}%。"); return
            conf, pens = [], []
            for p in list(ills):
                cnt, it = inv.get(p, 0), SHOP_ITEMS.get(p)
                if cnt > 0 and it:
                    iname = it["name"]
                    conf.append(f"{it['icon']} {iname} x{cnt}"); inv.pop(p, None)
                    pens.append(f"【{iname}】：{self._apply_illegal_penalty(gid, tid, tgt, it.get('effects', {}).get('penalty', {}), f'被警察搜查发现违禁品【{iname}】')}")
            tgt["inventory"] = inv
            self._inc_career_task_progress(off, "search_success", len(ills))
            texp = self._gain_career_exp(gid, uid, off, self._calculate_police_exp_for_item(ills[0]), "search") or ""
            srew = int(50 * len(ills) * (1.0 + eff.get("search_reward_bonus", 0.0)))
            if srew > 0: off["coins"] = off.get("coins", 0) + srew
            self._save_user_data(gid, uid, off); self._save_user_data(gid, tid, tgt)
            self._last_arrest_by_officer[gid] = (uid, tid, time.time())
            lines = [f"🚓 {on} 对 {tn} 进行了突击搜查！", "✅ 发现并没收了以下违禁品："] + ([f"💰 搜查奖金 +{srew} 金币"] if srew > 0 else []) + ([f"   - {c}" for c in conf] or ["   (无)"]) + (["⚖️ 处罚详情："] + [f"   - {m}" for m in pens] if pens else []) + ["💡 可在 5 分钟内使用 /收为线人 @对方 将其发展为线人。"] + ([texp] if texp else []) + ([h] if (h := self._format_career_effects_hint(off, "search")) else [])
            yield event.plain_result("\n".join(lines))

    async def police_stakeout(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定布控对象。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "布控")): yield event.plain_result(err); return
            in_cd, rem = self._check_cooldown(off, "police_stakeout", 7200)
            if in_cd: yield event.plain_result(self._format_cooldown_reminder(rem, f"🚓 布控冷却中，剩余 {max(1, rem // 60)} 分钟。")); return
            cost = max(300, 900 - int(self._get_career_effects(off).get("informant_maintain_discount", 0.0) * 2000))
            if off.get("coins", 0) < cost: yield event.plain_result(f"❌ 布控需要 {cost} 金币，当前余额不足。"); return
            off["coins"] -= cost; off.setdefault("police_watchlist", {})[tid] = int(time.time()) + 5400
            self._set_cooldown(off, "police_stakeout"); self._save_user_data(gid, uid, off)
            yield event.plain_result(f"🚓 你已对 {await self._fetch_nickname(event, tid)} 完成布控，接下来 90 分钟内对其搜查和调查更容易命中。\n💸 花费：{cost} 金币")

    async def police_crackdown(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定扫黑对象。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            off, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            if (err := self._require_police(off, "扫黑")): yield event.plain_result(err); return
            self._ensure_career_profile(tgt)
            if tgt["career"].get("id", "unemployed") not in ("outlaw", "smuggler"): yield event.plain_result("❌ 扫黑更适合针对法外之徒或走私贩。"); return
            in_cd, rem = self._check_cooldown(off, "police_crackdown", 14400)
            if in_cd: yield event.plain_result(self._format_cooldown_reminder(rem, f"🚨 扫黑冷却中，剩余 {max(1, rem // 60)} 分钟。")); return
            now = int(time.time())
            base = 0.3 + min(0.18, len(tgt.get("criminal_records", []) or []) * 0.02) + (0.16 if int((off.get("police_watchlist") or {}).get(tid, 0) or 0) > now else 0.0) - (0.08 if int(tgt.get("search_evasion_until", 0) or 0) > now else 0.0)
            rate = max(0.15, min(0.88, base + self._get_career_effects(off).get("search_success_bonus", 0.0) - self._get_career_effects(tgt).get("rob_success_bonus", 0.0) * 0.25))
            self._set_cooldown(off, "police_crackdown")
            on, tn = await self._dname(event, off, uid), await self._dname(event, tgt, tid)
            if random.random() < rate:
                tgt.update(counterintel_block_until=now + 2700, search_evasion_until=0, intel_block_until=0)
                seize = min(tgt.get("coins", 0), max(300, int(tgt.get("coins", 0) * 0.1)))
                if seize > 0: tgt["coins"] -= seize; off["coins"] = off.get("coins", 0) + seize // 2
                self._add_criminal_record(gid, tid, "遭遇警方扫黑")
                self._save_user_data(gid, uid, off); self._save_user_data(gid, tid, tgt)
                yield event.plain_result(f"🚨 {on} 对 {tn} 发起了一轮集中扫黑！\n🧯 对方接下来 45 分钟内无法有效反侦查或维持黑线。" + (f"\n💰 当场查扣 {seize} 金币。" if seize > 0 else "")); return
            off["police_suppressed_until"] = max(int(off.get("police_suppressed_until", 0) or 0), now + 900)
            self._save_user_data(gid, uid, off)
            yield event.plain_result(f"⚠️ {tn} 提前闻到风声并反向扰乱了布控，扫黑行动落空。\n🚓 你接下来 15 分钟内的执法节奏会被拖慢。")

    async def _recruit_or_set_informant(self, event: AstrMessageEvent, require_arrest: bool):
        gid, uid = self._event_ctx(event)
        tid = self._extract_target(event)
        if not tid: yield event.plain_result("❌ 请使用 @ 指定要发展为线人的目标。"); return
        if tid == uid: yield event.plain_result("❌ 不能把自己设置为线人。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "收为线人" if require_arrest else "设置线人", check_suppressed=False)):
                yield event.plain_result(err); return
            if require_arrest:
                arr = self._last_arrest_by_officer.get(gid)
                if not arr or arr[0] != uid or arr[1] != tid:
                    yield event.plain_result("❌ 只能对刚刚由你搜查并逮捕的对象使用收为线人。请先使用 /搜查 @对方 成功发现违禁品后再试。"); return
                if time.time() - arr[2] > 300:
                    self._last_arrest_by_officer.pop(gid, None); yield event.plain_result("❌ 收为线人的时机已过（需在搜查成功后 5 分钟内）。"); return
                self._last_arrest_by_officer.pop(gid, None)
            if (err := self._add_informant(gid, uid, off, tid, 0.5 if require_arrest else 0.3, "❌ 该人已是你的线人，无需重复发展。" if require_arrest else "❌ 该人已是你的线人。")):
                yield event.plain_result(err); return
            tn = await self._fetch_nickname(event, tid)
            yield event.plain_result(
                f"🕵️ 你通过威逼利诱将 {tn} 发展为【{self._informant_tier_info('street')['name']}】线人。\n📡 使用 /线人列表 查看、/维持线人 @对方 维持忠诚、/打探情报 @对方 获取情报。"
                if require_arrest else
                f"🕵️ 你悄悄将 {tn} 发展为【街头混混】线人（未经历逮捕，忠诚度较低）。\n建议通过 /维持线人 @对方 提升忠诚，或通过搜查后 /收为线人 获得更高忠诚。"
            )

    async def recruit_informant(self, event: AstrMessageEvent):
        async for r in self._recruit_or_set_informant(event, True): yield r

    async def set_informant(self, event: AstrMessageEvent):
        async for r in self._recruit_or_set_informant(event, False): yield r

    async def informant_list(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        off = self._get_user_data(gid, uid)
        if (err := self._require_police(off, "查看线人列表", check_suppressed=False)): yield event.plain_result(err); return
        infs = self._get_group_informants(off, gid)
        if not infs: yield event.plain_result("📋 你当前没有线人。通过 /搜查 逮捕后使用 /收为线人 @对方，或 /设置线人 @对方 发展。"); return
        dh, now = self._cfg_float("informant_loyalty_decay_hours", 72), time.time()
        lines = [f"📋 【线人列表】{len(infs)}/{self._police_informant_capacity(off)}"]
        for iuid, info in list(infs.items()):
            tc, lc = self._informant_tier_info(info.get("tier", "street")), int(info.get("last_contact", 0) or 0)
            st = "⚠️ 忠诚下降" if ((now - lc) / 3600 if lc else 999) > dh else "✅"
            lines.append(f"  {st} {(await self._fetch_nickname(event, iuid)) if iuid else iuid} | {tc['name']} | 忠诚 {float(info.get('loyalty', 0.5)):.0%} | 维持费 {tc['maintain_gold']}金/次")
        lines.append(f"\n💡 超过 {dh:.0f} 小时未联系会掉忠诚；使用 /维持线人 @对方 支付维持费，/打探情报 @线人 获取情报。")
        yield event.plain_result("\n".join(lines))

    async def maintain_informant(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定要维持的线人。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "维持线人", check_suppressed=False)): yield event.plain_result(err); return
            infs = self._get_group_informants(off, gid)
            if tid not in infs: yield event.plain_result("❌ 该人不是你的线人。"); return
            info = infs[tid]; tier = info.get("tier", "street")
            cost = max(20, int(self._informant_tier_info(tier).get("maintain_gold", 100) * (1.0 - self._get_career_effects(off).get("informant_maintain_discount", 0.0))))
            if (coins := off.get("coins", 0)) < cost: yield event.plain_result(f"❌ 维持线人需 {cost} 金币，当前余额 {coins}。"); return
            off["coins"], now = coins - cost, int(time.time())
            loy = round(min(1.0, float(info.get("loyalty", 0.5)) + 0.08), 2)
            info.update(last_contact=now, last_update=now, loyalty=loy)
            upg, prom = _INF_UPGRADES.get(tier), None
            if upg and loy >= upg[0]: info["tier"], prom = upg[1], self._informant_tier_info(upg[1])["name"]
            self._save_user_data(gid, uid, off)
            tn = await self._fetch_nickname(event, tid)
            yield event.plain_result(f"✅ 已支付 {cost} 金币维持 {tn}，忠诚度提升。\n🎉 线人晋升为【{prom}】！" if prom else f"✅ 已支付 {cost} 金币维持 {tn}，忠诚度 +8%。当前忠诚 {loy:.0%}。")

    async def police_investigate(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        t_inf = self._extract_target(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "打探情报")): yield event.plain_result(err); return
            eff = self._get_career_effects(off)
            cost = max(50, int(self._cfg_int("informant_investigate_cost", 200) * (1.0 - eff.get("informant_maintain_discount", 0.0) * 0.5)))
            infs = self._get_group_informants(off, gid)
            if not infs: yield event.plain_result("❌ 你当前没有线人。先通过 /收为线人 或 /设置线人 发展线人。"); return
            if t_inf and t_inf not in infs: yield event.plain_result("❌ 指定对象不是你的线人。"); return
            if off.get("coins", 0) < cost: yield event.plain_result(f"❌ 打探情报需消耗 {cost} 金币，当前余额不足。"); return
            iid = t_inf or random.choice(list(infs)); info = infs[iid]
            off["coins"] = off.get("coins", 0) - cost
            acc = max(0.35, min(0.98, 0.5 + float(info.get("loyalty", 0.5)) * 0.5 + eff.get("informant_intel_bonus", 0.0)))
            fake = f'📡 线人 {await self._fetch_nickname(event, iid)} 回报："风声很紧，暂时没打听到靠谱的。"（情报有误或无效）'
            if random.random() > acc:
                self._save_user_data(gid, uid, off); yield event.plain_result(fake); return
            cands = [u for u, ud in self.pet_data.get(gid, {}).items() if not u.startswith("_") and u not in (uid, iid) and isinstance(ud, dict)]
            if not cands:
                self._save_user_data(gid, uid, off); yield event.plain_result("📡 线人回报：当前没有可打探的目标。"); return
            tuid = random.choice(cands); td = self._get_user_data(gid, tuid); tn = await self._fetch_nickname(event, tuid)
            if int(info.get("bribed_until", 0) or 0) > time.time():
                info["bribed_until"] = 0; self._save_user_data(gid, uid, off); yield event.plain_result(fake); return
            if td.get("intel_block_until", 0) > time.time():
                self._save_user_data(gid, uid, off); yield event.plain_result(f"📡 线人回报：关于 {tn} 的情报受到干扰，无法核实。（对方可能使用了屏蔽器）"); return
            ilv, coins = self._informant_tier_info(info.get("tier", "street")).get("intel_level", 1), td.get("coins", 0)
            if ilv >= 3:
                msg = f"📡 【核心内鬼】线人回报：{tn} 当前总资产约 {self._get_net_worth(gid, tuid, td)} 金币（现金 {coins}，银行 {td.get('bank', 0)}）。"
            elif ilv >= 2:
                inv = td.get("inventory", {})
                msg = f"📡 【黑市常客】线人回报：{tn} 手头现金约 {coins} 金币，疑似持有违禁品 {sum(inv.get(p, 0) for p in inv if self._is_illegal_item(p))} 件。"
            else:
                msg = f"📡 【街头混混】线人回报：听说 {tn} 最近手头挺宽裕，身上大概有 {coins} 金币。"
            self._save_user_data(gid, uid, off); yield event.plain_result(msg)

    async def police_search_warrant(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定要调查的对象。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "申请搜查令")): yield event.plain_result(err); return
            ecost = max(120, int(self._cfg_int("search_warrant_exp_cost", 500) * (1.0 - self._get_career_effects(off).get("search_warrant_cost_reduce", 0.0))))
            exp = off["career"].get("exp", 0)
            if exp < ecost: yield event.plain_result(f"❌ 申请搜查令需消耗 {ecost} 职业经验，当前仅 {exp}。"); return
            tgt, tn = self._get_user_data(gid, tid), await self._fetch_nickname(event, tid)
            off["career"]["exp"] = max(0, exp - ecost); self._save_user_data(gid, uid, off)
            hs, insts = tgt.get("holdings", {}), self.market_manager.market_data.get("instruments", {})
            lines = [f"📋 【搜查令】{tn} 的持仓明细（已强制调取）"] + ([f"  · {insts.get(c, {}).get('name', c)}({c})：{(h.get('shares') or 0):.2f} 份，市值约 {int((h.get('shares') or 0) * (insts.get(c, {}).get('current_price', 0) or 0))} 金币，成本 {(h.get('total_cost', 0) or 0):.0f}" for c, h in hs.items()] or ["  （无持仓）"]) + [f"\n💸 已消耗 {ecost} 职业经验。"]
            yield event.plain_result("\n".join(lines))

    async def police_anti_corruption(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定调查对象。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "发起反贪调查")): yield event.plain_result(err); return
            thresh = max(0.15, self._cfg_float("anti_corruption_growth_threshold", 0.5) - float(self._get_career_effects(off).get("anti_corruption_threshold_reduce", 0.0) or 0.0))
            tgt, now = self._get_user_data(gid, tid), int(time.time()); self._ensure_career_profile(tgt)
            snap, cw, tn = tgt.get("net_worth_snapshot") or {}, self._get_net_worth(gid, tid, tgt), await self._fetch_nickname(event, tid)
            sv, st = int(snap.get("value", 0) or 0), int(snap.get("time", 0) or 0)
            if st <= 0 or now - st < 3600:
                tgt["net_worth_snapshot"] = {"value": cw, "time": now}; self._save_user_data(gid, tid, tgt)
                yield event.plain_result(f"📋 已记录 {tn} 的资产基准（{cw} 金币），请至少 1 小时后再发起反贪调查。"); return
            gr = (cw - sv) / sv if sv > 0 else 0
            resist = max(0.0, min(0.6, float(self._get_career_effects(tgt).get("anti_corruption_resist", 0.0) or 0.0)))
            if int(tgt.get("bookkeeping_until", 0) or 0) > now:
                bpow = max(1.0, float(tgt.get("bookkeeping_power", 1.0) or 1.0))
                gr, thresh = max(0.0, gr - 0.2 * bpow - resist * 0.5), min(0.95, thresh + 0.12 * bpow + resist)
            elif resist > 0:
                gr, thresh = max(0.0, gr - resist * 0.5), min(0.95, thresh + resist)
            if gr < thresh:
                yield event.plain_result(f"📋 反贪调查：{tn} 近期的资产增幅为 {gr:.1%}，未达异常线（{thresh:.0%}）。\n基准 {sv} → 当前 {cw} 金币。"); return
            tgt["net_worth_snapshot"] = {"value": cw, "time": now}; self._save_user_data(gid, tid, tgt)
            hs, insts = tgt.get("holdings", {}), self.market_manager.market_data.get("instruments", {})
            mv = sum(int((h.get("shares") or 0) * (insts.get(c, {}).get("current_price", 0) or 0)) for c, h in hs.items())
            yield event.plain_result(f"🚨 【反贪调查】{tn} 资产异常增长！\n基准（{datetime.fromtimestamp(st).strftime('%m/%d %H:%M')}）：{sv} 金币\n当前：{cw} 金币（增幅 {gr:.1%}）\n📊 持仓种类：{len(hs)} 种，持仓市值约 {mv} 金币。\n💡 建议结合 /搜查令 或 /线索追踪 进一步核查。")

    async def police_bounty(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets:
            yield event.plain_result("❌ 请使用 @ 指定通缉对象。"); return
        target_id = self._extract_target(event)
        amount = self._extract_amount(event)
        if not target_id: yield event.plain_result("❌ 请使用 @ 指定通缉对象。"); return
        if amount is None or amount < 100: yield event.plain_result("❌ 请指定赏金金额，例如 /悬赏令 @某人 1000（最低 100 金币）。"); return
        amount = min(amount, self._cfg_int("bounty_max_per_wanted", 50000))
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            off = self._get_user_data(gid, uid)
            if (err := self._require_police(off, "发布悬赏令")): yield event.plain_result(err); return
            if off.get("coins", 0) < amount: yield event.plain_result(f"❌ 赏金需从你的余额扣除，当前余额 {off.get('coins', 0)} 金币。"); return
            off["coins"] -= amount; self._save_user_data(gid, uid, off)
            g, w = self._wanted_state(gid)
            pool = g.get("_wanted_bounty_pool", 0) - (w[target_id].get("bounty", 0) if target_id in w else 0)
            w[target_id] = {"bounty": amount, "set_by": uid, "until": int(time.time()) + self._cfg_int("bounty_duration_hours", 168) * 3600}
            g["_wanted_bounty_pool"] = pool + amount; self._mark_dirty()
            tn = await self._fetch_nickname(event, target_id)
            yield event.plain_result(f"📢 已发布悬赏令：通缉 {tn}，赏金 {amount} 金币。\n全服玩家可使用 /提供线索 @{tn} 提供线索，核实后获得赏金。")

    async def police_bounty_cancel(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not (tid := self._extract_target(event)): yield event.plain_result("❌ 请使用 @ 指定要取消悬赏的对象。"); return
        if (err := self._require_police(self._get_user_data(gid, uid), "取消悬赏", check_suppressed=False)): yield event.plain_result(err); return
        g, w = self._wanted_state(gid)
        if tid not in w: yield event.plain_result("❌ 该人不在通缉名单中。"); return
        g["_wanted_bounty_pool"] = max(0, g.get("_wanted_bounty_pool", 0) - w.pop(tid).get("bounty", 0))
        self._mark_dirty()
        yield event.plain_result(f"✅ 已取消对 {await self._fetch_nickname(event, tid)} 的悬赏（已扣赏金不退还）。")

    async def wanted_list(self, event: AstrMessageEvent):
        gid, _ = self._event_ctx(event)
        _, w = self._wanted_state(gid, prune=True)
        if not w: yield event.plain_result("📋 当前无通缉犯。"); return
        lines = ["📋 【通缉名单】"] + [f"  · {self._get_user_data(gid, u).get('nickname') or u} 赏金 {i.get('bounty', 0)} 金币（截止 {datetime.fromtimestamp(i.get('until', 0)).strftime('%m/%d %H:%M')}）" for u, i in w.items()] + ["\n使用 /提供线索 @某人 提供线索，核实后可获赏金。"]
        yield event.plain_result("\n".join(lines))

    async def tip_off(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets:
            yield event.plain_result("❌ 请使用 @ 指定你提供线索的对象。"); return
        target_id = self._extract_target(event)
        if not target_id or target_id == uid: yield event.plain_result("❌ 请使用 @ 指定你提供线索的对象。"); return
        g, w = self._wanted_state(gid)
        if target_id not in w or w[target_id].get("until", 0) <= int(time.time()): yield event.plain_result("❌ 该人不在有效通缉名单中。"); return
        tgt = self._get_user_data(gid, target_id)
        rate = self._cfg_float("tip_off_success_rate", 0.4) + (0.3 if any(self._is_illegal_item(p) for p, c in (tgt.get("inventory") or {}).items() if c > 0) else 0.0)
        if random.random() > min(0.95, rate): yield event.plain_result("📋 线索未被采纳或核实未通过，赏金未发放。"); return
        pool = g.get("_wanted_bounty_pool", 0); pay = min(w[target_id].get("bounty", 0), max(0, pool))
        if pay <= 0: yield event.plain_result("❌ 赏金池不足，无法发放。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            ts = self._get_user_data(gid, uid); ts["coins"] = ts.get("coins", 0) + pay; self._save_user_data(gid, uid, ts)
        del w[target_id]; g["_wanted_bounty_pool"] = max(0, pool - pay); self._mark_dirty()
        yield event.plain_result(f"✅ 线索核实有效！你获得赏金 {pay} 金币（通缉犯：{await self._fetch_nickname(event, target_id)}）。")

    async def bribe_informant(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets:
            yield event.plain_result("❌ 请使用 @ 指定要贿赂的线人（某警察名下的线人）。"); return
        target_id = self._extract_target(event)
        amount = self._extract_amount(event)
        if not target_id or target_id == uid: yield event.plain_result("❌ 请使用 @ 指定要贿赂的线人（某警察名下的线人）。"); return
        cost = self._cfg_int("bribe_informant_cost", 800)
        if amount is not None and amount < cost: cost = amount
        amount = cost if amount is None else amount
        if not (ouid := self._find_informant_officer(gid, target_id, require_police=True)):
            yield event.plain_result("❌ 该人不是任何警察的线人，或不存在。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if user.get("career", {}).get("id") == "police": yield event.plain_result("❌ 警察不能贿赂线人。"); return
            if user.get("coins", 0) < amount: yield event.plain_result(f"❌ 贿赂线人需至少 {cost} 金币，当前余额 {user.get('coins', 0)}。"); return
            user["coins"] -= amount; self._save_user_data(gid, uid, user)
            off = self._get_user_data(gid, ouid); infs = self._get_group_informants(off, gid, ensure=True)
            infs[target_id]["bribed_until"] = int(time.time()) + 3600; off["informants_by_group"][gid] = infs
            self._save_user_data(gid, ouid, off)
            yield event.plain_result(f"🕶️ 你已向 {await self._fetch_nickname(event, target_id)} 行贿 {amount} 金币，其下次向警察汇报时将提供假情报。")

    def _claim_wanted_bounty_on_kill(self, gid: str, user: Dict, tid: str) -> int:
        g, w = self._wanted_state(gid, prune=True)
        if tid not in w:
            return 0
        pool = int(g.get("_wanted_bounty_pool", 0) or 0)
        pay = min(int(w.pop(tid).get("bounty", 0) or 0), max(0, pool))
        g["_wanted_bounty_pool"] = max(0, pool - pay)
        if pay > 0:
            user["coins"] = int(user.get("coins", 0) or 0) + pay
        self._mark_dirty()
        return pay

    async def assassinate(self, event: AstrMessageEvent):
        """统一暗杀入口：狱中自动转监狱行刺；外界支持自由暗杀/线人清除/悬赏猎杀。"""
        gid, uid = self._event_ctx(event)
        tid = self._extract_target(event)
        if not tid or tid == uid:
            yield event.plain_result("❌ 请使用 @ 指定暗杀目标。用法：/暗杀 @目标"); return
        if self._check_jailed(gid, uid)[0]:
            if self._check_jailed(gid, tid)[0]:
                ud_j = self._get_user_data(gid, uid)
                self._ensure_prison_class(ud_j)
                if (ud_j.get("prison_class") or "light") in ("", "light"):
                    yield event.plain_result("🔒 你目前是轻刑犯，无法在狱中直接发动行刺。请先通过违规升级为重刑犯/死刑犯，或出狱后再发动 /暗杀 @目标。"); return
                async for r in self.prison_assassinate(event):
                    yield r
                return
            yield event.plain_result("🔒 你正在监狱服刑，只能对同在狱中的目标发动暗杀（请先 /踩点牢房 @目标 再 /暗杀 @目标）。"); return
        if (sb := self._check_shift_block_illegal(gid, uid, "assassinate"))[0]:
            yield event.plain_result(sb[1]); return
        if self._hospital_enabled() and (eb := self._check_economy_blocked(self._get_user_data(gid, uid)))[0]:
            yield event.plain_result(f"🏥 {eb[1]}"); return
        if self._check_jailed(gid, tid)[0]:
            yield event.plain_result("🔒 目标正在监狱服刑，外界无法直接下手（需在狱中发动 /监狱行刺）。"); return
        async with self._sorted_pair_locks(gid, uid, tid):
            user, tgt = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            if (rb := self._check_resting_block(user))[0]:
                yield event.plain_result(self._format_prison_action_block(rb[1], rb[2])); return
            cd_sec = self._cfg_int("assassinate_cooldown", 7200)
            in_cd, rem = self._check_cooldown(user, "assassinate", cd_sec)
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"⏳ 暗杀冷却中，剩余 {max(1, rem // 60)} 分钟。")); return
            cost = self._cfg_int("assassinate_cost", 5000)
            cb = int(user.get("coins", 0) or 0)
            if cb < cost:
                yield event.plain_result(f"❌ 发动暗杀需准备 {cost} 金币行动经费，当前余额 {cb} 金币。"); return
            user["coins"] = cb - cost
            self._set_cooldown(user, "assassinate")
            self._record_shift_career_action(user, "assassinate")
            tn = await self._dname(event, tgt, tid)
            tinv = tgt.get("inventory", {})
            if tinv.get("102", 0) > 0:
                tinv["102"] -= 1
                if tinv["102"] <= 0:
                    del tinv["102"]
                self._add_criminal_record(gid, uid, "暗杀未遂（被护身符挡下）")
                self._save_user_data(gid, tid, tgt); self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🛡️ 暗杀失手！{tn} 随身佩戴的护身符替其挡下致命一击！\n💸 行动经费 {cost} 金币打了水漂。\n{self._format_amount_change(cb, user['coins'], '💵 余额')}"); return
            ouid = self._find_informant_officer(gid, tid)
            _, wanted_map = self._wanted_state(gid, prune=True)
            is_wanted = tid in wanted_map
            eff, cbon = self._get_career_effects(user), self._get_club_bonuses(gid, user).get("crime_bonus", 0.0)
            rate = max(0.05, min(0.75, self._cfg_float("assassinate_success_rate", 0.30) + eff.get("prison_assassinate_bonus", 0.0) + cbon + (0.05 if ouid else 0.0) + (0.05 if is_wanted else 0.0)))
            if random.random() < rate:
                if ouid:
                    off = self._get_user_data(gid, ouid)
                    infs = self._get_group_informants(off, gid, ensure=True)
                    infs.pop(tid, None); off["informants_by_group"][gid] = infs
                    self._save_user_data(gid, ouid, off)
                self._accidental_death_reset(gid, tid, tgt, "遭人暗杀")
                bounty_pay = self._claim_wanted_bounty_on_kill(gid, user, tid)
                self._add_criminal_record(gid, uid, "实施暗杀")
                ctip = self._gain_career_exp(gid, uid, user, 90, "crime")
                self._save_user_data(gid, uid, user)
                self._update_club_contrib(gid, uid, 3)
                lines = [f"🗡️ 暗杀得手！{tn} 倒在了暗巷之中，已触发死亡重置（债务延续）。", f"🎲 本次成功率：{int(rate * 100)}%"]
                if ouid: lines.append("🕵️ 目标的警方线人身份也随之被彻底抹除。")
                if bounty_pay > 0: lines.append(f"💰 悬赏猎杀达成！自动领取通缉赏金 +{bounty_pay} 金币！")
                lines.append(self._format_amount_change(cb, user["coins"], "💵 余额"))
                if ctip: lines.append(ctip)
                yield event.plain_result("\n".join(lines)); return
            self._add_criminal_record(gid, uid, "暗杀未遂")
            ctip = self._gain_career_exp(gid, uid, user, 20, "crime")
            caught = random.random() < 0.5
            lines = [f"❌ 暗杀失败！{tn} 察觉异动逃过一劫，你的 {cost} 金币行动经费打了水漂。"]
            if caught:
                fine = self._cfg_int("assassinate_fail_fine", 2000)
                jh = max(1, int(self._cfg_int("assassinate_fail_jail_hours", 6) * eff.get("jail_time_mult", 1.0)))
                user["coins"] = max(0, int(user.get("coins", 0) or 0) - fine)
                user["jailed_until"] = max(int(user.get("jailed_until", 0) or 0), int(time.time())) + jh * 3600
                user["jailed_reason"] = "暗杀未遂被捕"
                self._refresh_prison_class(user); self._maybe_start_death_row(gid, uid, user)
                lines.append(f"🚨 警方循线追捕将你当场拿下！额外罚款 {fine} 金币，入狱 {jh} 小时。")
            lines.append(self._format_amount_change(cb, user["coins"], "💵 余额"))
            if ctip: lines.append(ctip)
            self._save_user_data(gid, uid, user)
            yield event.plain_result("\n".join(lines))

    async def assassinate_informant(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        tid = self._extract_target(event)
        if not tid or tid == uid: yield event.plain_result("❌ 请使用 @ 指定要行刺的对象（须为某警察的线人）。"); return
        if not (ouid := self._find_informant_officer(gid, tid)): yield event.plain_result("❌ 该人不是任何警察的线人，无法作为行刺目标。"); return
        cost = self._cfg_int("assassinate_informant_cost", 5000)
        async with self._sorted_pair_locks(gid, uid, tid):
            user = self._get_user_data(gid, uid)
            if user.get("coins", 0) < cost: yield event.plain_result(f"❌ 行刺线人需 {cost} 金币，当前余额不足。"); return
            tgt, tn = self._get_user_data(gid, tid), await self._fetch_nickname(event, tid)
            srate = min(0.85, self._cfg_float("assassinate_informant_success_rate", 0.35) + self._get_club_bonuses(gid, user).get("crime_bonus", 0.0))
            if random.random() > srate:
                user["coins"] -= cost // 2; self._save_user_data(gid, uid, user)
                yield event.plain_result(f"❌ 行刺失败！{tn} 躲过一劫。你损失了 {cost // 2} 金币。"); return
            user["coins"] -= cost
            bounty_pay = self._claim_wanted_bounty_on_kill(gid, user, tid)
            self._save_user_data(gid, uid, user)
            off = self._get_user_data(gid, ouid); infs = self._get_group_informants(off, gid, ensure=True)
            infs.pop(tid, None); off["informants_by_group"][gid] = infs; self._save_user_data(gid, ouid, off)
            dmsg = self._accidental_death_reset(gid, tid, tgt, "线人身份暴露被行刺")
            extra = f"\n💰 目标同时在通缉名单上，你顺带领取赏金 +{bounty_pay} 金币！" if bounty_pay > 0 else ""
            yield event.plain_result(f"💀 行刺成功。{tn} 因线人身份暴露被清除。{extra}\n（对方已触发意外死亡：{dmsg[:50]}…）")

    async def criminal_record(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        recs = self._get_user_data(gid, uid).get("criminal_records", [])
        if not recs: yield event.plain_result("📋 你的犯罪记录为空。"); return
        yield event.plain_result("\n".join(["📋 【犯罪记录】"] + [f"  {r.get('time', '')} - {r.get('reason', '未知')}" for r in recs[-20:]] + [f"共 {len(recs)} 条。多次前科会加重刑期。"]))

    async def police_crime_log(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if (err := self._require_police(self._get_user_data(gid, uid), "查看犯罪日志", check_suppressed=False)): yield event.plain_result(err); return
        tid = self._extract_target(event)
        raw_log = (self.pet_data.get(gid) or {}).get("_crime_log", []) if isinstance(self.pet_data.get(gid), dict) else []
        log = [e for e in raw_log if isinstance(e, dict)] if isinstance(raw_log, list) else []
        if not log: yield event.plain_result("📋 当前群暂无犯罪日志记录。"); return
        if tid:
            log = [e for e in log if e.get("user_id") == tid]
            if not log: yield event.plain_result(f"📋 未找到 {await self._fetch_nickname(event, tid)} 的犯罪记录。"); return
        lines = ["📋 【犯罪日志】"] + [f"  {e.get('time', '')} | {(self._get_user_data(gid, u).get('nickname') or u) if (u := e.get('user_id', '')) else ''}({u}) | {e.get('reason', '未知')}" for e in log[-30:]] + [f"\n共 {len(log)} 条（仅显示该目标）。" if tid else "\n共最近 30 条。可 /线索追踪 @某人 只看某人。"]
        yield event.plain_result("\n".join(lines))
