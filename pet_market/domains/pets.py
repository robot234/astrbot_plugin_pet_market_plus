"""Domain commands mixin: pets."""
import random
import time

from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At

from ..constants import *
from ..runtime_bridge import bounded_additive_multiplier, bounded_probability, calculate_release_refund, session_lock_manager

_LOG_ICONS = {"story": "📚", "trade": "💱", "contest": "🎪", "bond": "💞", "work": "💼", "train": "🏋️", "combat": "⚔️", "freedom": "🕊️", "daily": "📅"}


class PetsMixin:
    @staticmethod
    def _add(lines: list, *items) -> None:
        lines.extend(x for x in items if x)

    def _pet_precheck(self, group_id: str, user_id: str, *, economy: bool = False, jail_msg: str = ""):
        jailed, rem = self._check_jailed(group_id, user_id)
        if jailed:
            return jail_msg or f"🔒 你还在监狱中，剩余 {rem // 3600}小时{(rem % 3600) // 60}分钟。"
        if economy and self._hospital_enabled():
            blocked, reason = self._check_economy_blocked(self._get_user_data(group_id, user_id))
            if blocked:
                return f"🏥 {reason}"
        return None

    async def _display_name(self, event: AstrMessageEvent, data: dict, uid: str) -> str:
        return data.get("nickname") or await self._fetch_nickname(event, uid)

    @staticmethod
    def _check_owned_pet(user_data: dict, target_data: dict, target_id: str, user_id: str, own_msg: str, master_msg: str):
        if target_id not in user_data.get("pets", []):
            return own_msg
        if target_data.get("master", "") != user_id:
            return master_msg
        return None

    def _pet_social_ctx(self, group_id: str, target_id: str, pet: dict):
        self._roll_pet_social_state(pet)
        mood = PET_MOODS.get(pet.get("pet_mood"), PET_MOODS[PET_MOOD_IDS[0]])
        spec = PET_SPECIALTIES.get(pet.get("pet_specialty"), PET_SPECIALTIES[PET_SPECIALTY_IDS[0]])
        master_id = pet.get("master", "")
        master_data = self._get_user_data(group_id, master_id) if master_id else None
        bond = self._get_bond(master_data, target_id) if master_data else 0
        return mood, spec, master_id, master_data, bond, self._get_pet_display_title(pet, master_data, target_id)

    def _grant_pet_freedom(self, group_id: str, user_id: str, user_data: dict, master_id: str, master_data: dict, story: str, event_text: str) -> int:
        user_data["master"] = ""
        master_data.get("bond_map", {}).pop(user_id, None)
        if user_id in master_data.get("pets", []):
            master_data["pets"].remove(user_id)
        self._record_pet_story(user_data, story)
        self._record_pet_event(user_data, event_text, event_type="freedom")
        hours = self._cfg("ransom_protection_hours", 24)
        user_data["protection_until"] = int(time.time()) + hours * 3600
        self._save_user_data(group_id, master_id, master_data)
        self._save_user_data(group_id, user_id, user_data)
        return hours

    def _release_pet_equipment(self, master_data: dict, pet_id: str) -> None:
        eq_map = self._get_user_pet_equipment(master_data)
        slots = eq_map.pop(str(pet_id), None)
        if isinstance(slots, dict):
            inv = master_data.setdefault("inventory", {})
            for iid in slots.values():
                if iid:
                    sid = str(iid)
                    inv[sid] = int(inv.get(sid, 0) or 0) + 1

    def _transfer_pet_ownership(self, group_id: str, user_id: str, target_id: str, user_data: dict, target_data: dict, *, sale_price: int, val_inc: int, bond_delta: int, story: str, event_text: str):
        self._inc_career_task_progress(user_data, "trade_count")
        daily = self._inc_daily_task_progress(group_id, user_id, user_data, "daily_trade_count", 1)
        old_master, old_data = target_data.get("master", ""), None
        if old_master:
            old_data = self._get_user_data(group_id, old_master)
            self._release_pet_equipment(old_data, target_id)
            if sale_price > 0:
                old_data["coins"] = old_data.get("coins", 0) + sale_price
            if target_id in old_data.get("pets", []):
                old_data["pets"].remove(target_id)
            old_data.setdefault("pet_acquisition_costs", {}).pop(target_id, None)
            self._save_user_data(group_id, old_master, old_data)
        if sale_price > 0:
            user_data["coins"] = user_data.get("coins", 0) - sale_price
        user_data.setdefault("pets", []).append(target_id)
        user_data.setdefault("pet_acquisition_costs", {})[target_id] = sale_price
        target_data["value"] = target_data.get("value", 100) + val_inc
        target_data["master"], target_data["for_sale"], target_data["for_sale_price"] = user_id, False, 0
        self._change_bond(user_data, target_id, bond_delta)
        self._record_pet_story(target_data, story)
        self._record_pet_event(target_data, event_text, event_type="trade")
        self._sync_pet_evolution_state(target_data)
        tip = self._gain_career_exp(group_id, user_id, user_data, self._cfg_int("career_exp_base_trade", 60), "trade")
        self._save_user_data(group_id, user_id, user_data)
        self._save_user_data(group_id, target_id, target_data)
        extra = (f"\n{tip}" if tip else "") + ("\n" + "\n".join(daily) if daily else "")
        return old_data, extra

    def _train_single_pet(self, group_id: str, user_data: dict, pet_id: str, pet: dict, *, effects: dict, train_mods: dict, train_buff: float, tamer_bonus: float):
        prog = self._get_pet_progression_modifiers(pet)
        mult = bounded_additive_multiplier(
            (self._get_pet_trait_equipment_bonuses(group_id, user_data, pet_id).get("train_mult", 0.0),
             self._get_pet_social_modifiers(group_id, user_data, pet_id).get("train_mult", 0.0),
             prog.get("train_mult", 0.0),
             self._get_club_bonuses(group_id, user_data).get("train_mult", 0.0)),
            positive_cap=self._cfg_float("max_pet_train_bonus", 0.75),
        )
        rate = bounded_probability(self._cfg_float("train_success_rate", 0.7) + prog.get("train_bonus", 0.0) + (mult - 1.0) + tamer_bonus, minimum=0.05, maximum=0.95)
        rate = bounded_probability(rate + train_mods.get("success_bonus", 0.0), minimum=0.05, maximum=0.98)
        if random.random() < rate:
            inc = int(int(int(self._calculate_training_increase(pet["value"]) * mult) * (1.0 + train_buff)) * self._get_disease_debuffs(pet).get("train_mult", 1.0))
            if user_data.get("casino_fracture_until", 0) > int(time.time()):
                inc = int(inc * self._cfg_float("casino_fracture_train_mult", 0.5))
            pet["value"] += inc
            self._sync_pet_evolution_state(pet)
            self._set_cooldown(pet, "train")
            self._change_bond(user_data, pet_id, 3)
            self._record_pet_event(pet, f"训练成功，身价提升 {inc}", event_type="train")
            return True, inc
        dec = max(1, int(int(random.randint(10, 25) * (1.0 - effects.get("train_loss_reduce", 0.0))) * train_mods.get("loss_mult", 1.0)))
        pet["value"] = max(100, pet["value"] - dec)
        self._sync_pet_evolution_state(pet)
        self._set_cooldown(pet, "train")
        self._change_bond(user_data, pet_id, -1)
        self._record_pet_event(pet, f"训练失利，身价下降 {dec}", event_type="train")
        return False, dec

    async def pet_list(self, event: AstrMessageEvent, page: int = 1):
        """查看群内宠物列表（支持分页）"""
        if not event.message_obj.group_id:
            yield event.plain_result("❌ 此功能仅限群聊使用。")
            return
        group_id = str(event.message_obj.group_id)
        await self._sync_group_nicknames(event, group_id)
        pets = [(u, d) for u, d in (self._get_pets_in_group(group_id) or {}).items() if isinstance(d, dict)]
        if not pets:
            yield event.plain_result("本群暂无宠物数据。")
            return
        total_pages = (len(pets) + 19) // 20
        page = max(1, min(page, total_pages))
        lines = [f"【🐾 宠物市场】第 {page}/{total_pages} 页"]
        for uid, data in pets[(page - 1) * 20:page * 20]:
            name, master = await self._display_name(event, data, uid), data.get("master", "")
            status = "🆓 自由" if not master else f"👤 属于{await self._fetch_nickname(event, master)}"
            if data.get("for_sale"):
                status += f" | 🏷 待售：{data.get('for_sale_price', data.get('value', 100))} 金币"
            if self._get_pending_manual_stage(data):
                status += " | 🧩 待定型"
            lines.append(f"[{self._get_pet_stage_display(data)}] {name} | 💰{data.get('value', 100)} | {status}")
        if total_pages > 1:
            lines.append(f"\n💡 发送 /宠物市场 {page + 1 if page < total_pages else 1} 查看其他页")
        yield event.plain_result("\n".join(lines))

    async def _purchase_pet_locked(self, event: AstrMessageEvent, group_id: str, user_id: str, target_id: str) -> str:
        user_data, target_data = self._get_user_data(group_id, user_id), self._get_user_data(group_id, target_id)
        if user_data.get("master", "") == target_id:
            return "❌ 你不能购买自己的主人！"
        if int(time.time()) < (prot := target_data.get("protection_until", 0)):
            rem = prot - int(time.time())
            return f"❌ {await self._display_name(event, target_data, target_id)} 正处于保护期，{rem // 3600}小时{(rem % 3600) // 60}分钟后才能被带走。"
        in_cd, rem = self._check_cooldown(user_data, "purchase", self._cfg("purchase_cooldown", 3600))
        if in_cd:
            return self._format_cooldown_reminder(rem, f"⏰ 行动冷却中，剩余 {rem // 60}分{rem % 60}秒。")
        cap, cur = self._get_pet_capacity(user_data), len(user_data.get("pets", []))
        if cur >= cap:
            return f"❌ 你的公寓已满（{cur}/{cap}）！请先购买更多公寓。"
        current_master = target_data.get("master", "")
        if target_id in user_data.get("pets", []) or current_master == user_id:
            return "❌ 该宠物已经是你的了。"

        effects, coins_before = self._get_career_effects(user_data), user_data.get("coins", 0)
        target_name = await self._display_name(event, target_data, target_id)
        user_name = await self._display_name(event, user_data, user_id)
        if target_data.get("for_sale") and current_master:
            sale_price = int(target_data.get("for_sale_price") or target_data.get("value", 100))
            if coins_before < sale_price:
                return f"❌ 金币不足，需要 {sale_price} 金币。"
            self._set_cooldown(user_data, "purchase")
            val_inc = random.randint(10, 30)
            if random.random() < effects.get("trade_value_crit_bonus", 0.0):
                val_inc = int(val_inc * 1.5) + 5
            old_data, extra = self._transfer_pet_ownership(
                group_id, user_id, target_id, user_data, target_data,
                sale_price=sale_price, val_inc=val_inc, bond_delta=18,
                story="挂牌成交", event_text=f"被 {user_data.get('nickname') or user_id} 以 {sale_price} 金币购入",
            )
            old_name = await self._display_name(event, old_data or {}, current_master)
            if self._cfg("notify_pet_sold", True):
                msg = f"📢 你的宠物 {target_name} 被 {user_name} 以 {sale_price} 金币购买！（挂牌成交）"
                self._track_background_task(self._send_private_notify(event, current_master, msg), f"pet-sold-notify:{current_master}")
            return (
                f"✅ 成功从 {old_name} 手中购买挂牌宠物 {target_name}，消耗 {sale_price} 金币。\n"
                f"💵 原主人获得 {sale_price} 金币，宠物身价上涨 {val_inc}。{self._format_career_effects_hint(user_data, 'trade')}\n"
                f"⭐ 当前阶段：{target_data['evolution_stage']}\n{self._format_amount_change(coins_before, user_data['coins'], '💵 余额')}{extra}"
            )

        kidnap_rate = min(0.95, max(0.01, self._cfg_float("kidnap_success_rate", 0.3) + effects.get("kidnap_success_bonus", 0.0)))
        self._set_cooldown(user_data, "purchase")
        if random.random() >= kidnap_rate:
            fine = max(
                self._cfg_int("kidnap_fail_min_fine", 200), int(target_data.get("value", 100) * self._cfg_float("kidnap_fail_fine_rate", 0.5))
            )
            user_data["kidnap_pending_penalty"] = {"amount": fine, "time": int(time.time()), "target": target_id, "target_name": target_name}
            self._save_user_data(group_id, user_id, user_data)
            jh = self._cfg_int("kidnap_jail_hours", 1)
            return (
                f"🚨 诱拐失败！{user_name} 在试图诱拐 {target_name} 时被当场抓获！\n💸 预计罚款金额：{fine} 金币（按目标身价计算）\n"
                f"⛓️ 若选择坐牢，则将在监狱中度过 {jh} 小时。\n⚠️ 请在以下选项中二选一：\n"
                "1. 发送 /交罚款 （扣除金币，保留自由）\n2. 发送 /坐牢 （无需罚款，直接入狱）"
            )
        val_inc = random.randint(5, 20)
        _, extra = self._transfer_pet_ownership(
            group_id, user_id, target_id, user_data, target_data,
            sale_price=0, val_inc=val_inc, bond_delta=12, story="被人带走", event_text=f"被 {user_name} 带走，开始新归属",
        )
        return (
            f"🕵️ 诱拐成功！你悄无声息地把 {target_name} 带回了家。\n💰 宠物身价小幅上涨 {val_inc}。{self._format_career_effects_hint(user_data, 'trade')}\n"
            f"⭐ 当前阶段：{target_data['evolution_stage']}\n{self._format_amount_change(coins_before, user_data['coins'], '💵 余额')}{extra}"
        )

    async def purchase_pet(self, event: AstrMessageEvent):
        """购买/诱拐宠物（挂牌按价购入；未挂牌视为诱拐）"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定要购买的宠物。")
            return
        if target_id == user_id:
            yield event.plain_result("❌ 不能购买自己。")
            return
        if err := self._pet_precheck(group_id, user_id, economy=True):
            yield event.plain_result(err)
            return
        async with self._sorted_pair_locks(group_id, user_id, target_id):
            yield event.plain_result(await self._purchase_pet_locked(event, group_id, user_id, target_id))

    async def list_pet_for_sale(self, event: AstrMessageEvent):
        """将自己的宠物挂牌到市场待售：/挂牌 @宠物 [价格]"""
        group_id, user_id = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets:
            yield event.plain_result("❌ 用法：/挂牌 @宠物 [价格]")
            return
        target_id = self._extract_target(event)
        price = self._extract_amount(event)
        if not target_id:
            yield event.plain_result("❌ 用法：/挂牌 @宠物 [价格]")
            return
        if err := self._pet_precheck(group_id, user_id, economy=True):
            yield event.plain_result(err)
            return
        async with self._sorted_pair_locks(group_id, user_id, target_id):
            user_data, target_data = self._get_user_data(group_id, user_id), self._get_user_data(group_id, target_id)
            blocked, left, rtype = self._check_resting_block(user_data)
            if blocked:
                yield event.plain_result(self._format_prison_action_block(left, rtype))
                return
            if err := self._check_owned_pet(user_data, target_data, target_id, user_id, "❌ 只能挂牌自己拥有的宠物。", "❌ 宠物归属异常，无法挂牌。"):
                yield event.plain_result(err)
                return
            price = int(target_data.get("value", 100)) if (price is None or price <= 0) else int(price)
            if price < (min_p := self._cfg_int("pet_sale_min_price", 1)):
                yield event.plain_result(f"❌ 挂牌价格过低，至少 {min_p} 金币。")
                return
            target_data["for_sale"], target_data["for_sale_price"] = True, price
            self._save_user_data(group_id, target_id, target_data)
            yield event.plain_result(f"🏷 已挂牌：{await self._display_name(event, target_data, target_id)}（价格 {price} 金币）。其他人可用 /购买宠物 @TA 购买。")

    async def unlist_pet_for_sale(self, event: AstrMessageEvent):
        """取消宠物挂牌：/取消挂牌 @宠物"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 用法：/取消挂牌 @宠物")
            return
        if err := self._pet_precheck(group_id, user_id):
            yield event.plain_result(err)
            return
        async with self._sorted_pair_locks(group_id, user_id, target_id):
            user_data, target_data = self._get_user_data(group_id, user_id), self._get_user_data(group_id, target_id)
            if err := self._check_owned_pet(user_data, target_data, target_id, user_id, "❌ 只能取消自己宠物的挂牌。", "❌ 宠物归属异常，无法取消挂牌。"):
                yield event.plain_result(err)
                return
            if not target_data.get("for_sale"):
                yield event.plain_result("❓ 这只宠物当前未挂牌。")
                return
            target_data["for_sale"], target_data["for_sale_price"] = False, 0
            self._save_user_data(group_id, target_id, target_data)
            yield event.plain_result(f"✅ 已取消挂牌：{await self._display_name(event, target_data, target_id)}。")

    async def release_pet(self, event: AstrMessageEvent):
        """放生宠物"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定要放生的宠物。")
            return
        if target_id == user_id:
            yield event.plain_result("❌ 不能放生自己。")
            return
        if err := self._pet_precheck(group_id, user_id):
            yield event.plain_result(err)
            return
        lock_ids = sorted([user_id, target_id])
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{lock_ids[0]}"):
            async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{lock_ids[1]}"):
                user_data = self._get_user_data(group_id, user_id)
                if target_id not in user_data.get("pets", []):
                    yield event.plain_result("❌ 该宠物不在你的列表中。")
                    return
                in_cd, rem = self._check_cooldown(user_data, "release", self._cfg("release_cooldown", 3600))
                if in_cd:
                    yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ 放生冷却中，剩余 {rem // 60} 分钟。"))
                    return
                target_data = self._get_user_data(group_id, target_id)
                if target_data.get("master", "") != user_id:
                    yield event.plain_result("❌ 宠物归属异常，无法放生。")
                    return
                target_name, pet_value, coins_before = await self._display_name(event, target_data, target_id), target_data.get("value", 100), user_data.get("coins", 0)
                acquisition_costs = user_data.setdefault("pet_acquisition_costs", {})
                if target_id in acquisition_costs:
                    refund_basis = max(0, int(acquisition_costs.pop(target_id, 0) or 0))
                    basis_note = f"购入成本 {refund_basis}"
                elif self._cfg("release_legacy_value_fallback", True):
                    refund_basis, basis_note = max(0, int(pet_value)), "旧存档兼容身价"
                else:
                    refund_basis, basis_note = 0, "无可退购入成本"
                refund_rate = max(0.0, min(1.0, self._cfg_float("release_refund_rate", 0.3)))
                refund = calculate_release_refund(pet_value, refund_basis, refund_rate)
                self._release_pet_equipment(user_data, target_id)
                user_data["coins"] = user_data.get("coins", 0) + refund
                user_data["pets"].remove(target_id)
                target_data["master"] = ""
                user_data.get("bond_map", {}).pop(target_id, None)
                self._record_pet_story(target_data, "被放生")
                self._record_pet_event(target_data, f"被放生，返还主人 {refund} 金币", event_type="freedom")
                self._set_cooldown(user_data, "release")
                self._save_user_data(group_id, user_id, user_data)
                self._save_user_data(group_id, target_id, target_data)
                yield event.plain_result(
                    f"🕊️ 成功放生宠物 {target_name}！\n💰 返还 {refund} 金币（按{basis_note}的 {int(refund_rate * 100)}%）\n"
                    f"{self._format_amount_change(coins_before, user_data['coins'], '💵 余额')}"
                )

    async def escape(self, event: AstrMessageEvent):
        """宠物尝试逃跑"""
        group_id, user_id = self._event_ctx(event)
        if err := self._pet_precheck(group_id, user_id, jail_msg="🔒 你还在监狱中，没法越狱。"):
            yield event.plain_result(err)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user_data = self._get_user_data(group_id, user_id)
            master_id = user_data.get("master", "")
            if not master_id:
                yield event.plain_result("❌ 你是自由之身，无需逃跑。")
                return
            in_cd, rem = self._check_cooldown(user_data, "escape", 300)
            if in_cd:
                yield event.plain_result(f"🏃 刚跑累了，休息 {rem} 秒后再试。")
                return
            self._set_cooldown(user_data, "escape")
            master_data = self._get_user_data(group_id, master_id)
            rate = min(0.95, self._cfg_float("escape_success_rate", 0.3) * (1.0 + self._get_career_effects(user_data).get("pet_escape_bonus", 0.0)))
            rate = min(0.95, rate + self._get_pet_trait_equipment_bonuses(group_id, master_data, user_id).get("escape_bonus", 0.0)
                       + self._get_pet_social_modifiers(group_id, master_data, user_id).get("escape_bonus", 0.0)
                       + self._get_pet_progression_modifiers(user_data).get("escape_bonus", 0.0))
            if random.random() < rate:
                hours = self._grant_pet_freedom(group_id, user_id, user_data, master_id, master_data, "成功逃跑", "成功逃跑，重新恢复自由身")
                yield event.plain_result(f"🎉 逃跑成功！你重获自由，并获得 {hours} 小时保护期！{self._format_career_effects_hint(user_data, 'pet_escape')}")
                return
            cur_loan = user_data.get("loan_amount", 0)
            penalty = cur_loan if cur_loan > 0 else user_data.get("value", 100)
            user_data["loan_amount"] = (cur_loan + penalty) if cur_loan > 0 else penalty
            user_data["loan_principal"] = (user_data.get("loan_principal", 0) + penalty) if cur_loan > 0 else penalty
            self._save_user_data(group_id, user_id, user_data)
            yield event.plain_result(f"💔 逃跑失败！被抓回来了...\n📉 惩罚：负债增加 {penalty} 金币！\n💸 当前欠款：{user_data['loan_amount']}")

    async def pet_info(self, event: AstrMessageEvent):
        """查看自己或@宠物的当前称号、成长阶段与装备。"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event) or user_id
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            target = self._get_user_data(group_id, target_id)
            mood, spec, master_id, master_data, bond, title = self._pet_social_ctx(group_id, target_id, target)
            trait_id = target.get("pet_trait") or random.choice(PET_TRAIT_IDS)
            tcfg = PET_TRAITS.get(trait_id, {})
            lines = [
                f"🐾 【宠物信息】{await self._display_name(event, target, target_id)}", f"🏷️ 当前称号：{title}",
                f"⭐ 阶段：{self._get_pet_stage_display(target)} | 身价：{target.get('value', 100)} 金币",
                f"🎭 特性：{tcfg.get('icon', '')} {tcfg.get('name', trait_id)} — {tcfg.get('desc', '')}",
                f"{mood.get('icon', '')} 心情：{mood.get('name', '未知')} | {spec.get('icon', '')} 专精：{spec.get('name', '未知')}",
            ]
            if master_id and master_data is not None:
                eq_lines = [f"   {SHOP_ITEMS.get(str(i), {}).get('icon', '')} {SHOP_ITEMS.get(str(i), {}).get('name', i)}" for i in ((master_data.get("pet_equipment") or {}).get(target_id) or {}).values() if i]
                lines.extend([f"💞 羁绊：{bond}/100", *(["🔧 装备：", *eq_lines] if eq_lines else ["🔧 装备：无"])])
            else:
                lines.append("🔧 装备：无（仅在被拥有时可装备）")
            lines.extend(["🕰️ 近期时间线：", *(f"   - {i}" for i in self._build_pet_timeline(target))])
            yield event.plain_result("\n".join(lines))

    async def pet_profile(self, event: AstrMessageEvent):
        """查看宠物档案：羁绊、心情、专精、故事与成就。"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 用法：/宠物档案 @群友")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            pet = self._get_user_data(group_id, target_id)
            mood, spec, master_id, master, bond, title = self._pet_social_ctx(group_id, target_id, pet)
            master_name = await self._display_name(event, master, master_id) if master_id and master else "自由身"
            club_frame = f"{self._get_clubs(group_id).get(master['club_id'], {}).get('name', '无名社团')} · {master.get('club_role', '成员')}" if (master_id and master and master.get("club_id")) else "自由活动"
            tags = pet.get("pet_story_tags", []) or ["暂无传奇经历"]
            achs = [PET_ACHIEVEMENT_TEMPLATES.get(a, {}).get("name", a) for a in pet.get("pet_achievements", [])[:5]] or ["暂无"]
            yield event.plain_result("\n".join([
                f"📒【宠物档案】{await self._display_name(event, pet, target_id)}", f"🏷️ 当前称号：{title}", f"👤 当前归属：{master_name}",
                f"🖼️ 社团展示框：{club_frame}", f"⭐ 进化阶段：{self._get_pet_stage_display(pet)}", f"💞 羁绊：{bond}/100",
                f"{mood.get('icon', '')} 心情：{mood.get('name', '未知')}", f"{spec.get('icon', '')} 专精：{spec.get('name', '未知')}",
                f"📈 专精倾向：{self._get_pet_specialty_tendency_text(pet)}", f"📚 故事：{' / '.join(tags[:4])}", f"🏅 成就：{' / '.join(achs)}",
                "", f"📝 传记摘要：{self._build_pet_biography(pet, master_name, bond)}", "🕰️ 近期时间线：", *(f"   - {i}" for i in self._build_pet_timeline(pet)),
            ]))

    async def pet_log(self, event: AstrMessageEvent):
        """分页查看宠物事件日志。"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 用法：/宠物日志 @群友 [页码]")
            return
        page = next((max(1, int(a)) for a in reversed(self._extract_command_args(event)) if a.isdigit()), 1)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            pet = self._get_user_data(group_id, target_id)
            name, logs = await self._display_name(event, pet, target_id), pet.get("pet_event_log", []) or []
            if not logs:
                yield event.plain_result(f"📭 {name} 暂无可查看的事件日志。")
                return
            ordered = list(reversed(logs))
            total_pages = max(1, (len(ordered) + 9) // 10)
            page = min(page, total_pages)
            start = (page - 1) * 10
            lines = [f"📜【宠物日志】{name} ({page}/{total_pages})", ""] + [
                f"{idx}. {it.get('date', '')} {_LOG_ICONS.get(it.get('type', 'story'), '📝')} {it.get('text', '')}"
                for idx, it in enumerate(ordered[start:start + 10], 1 + start)
            ]
            if total_pages > 1:
                lines.extend(["", f"💡 发送 /宠物日志 @{name} {page + 1 if page < total_pages else 1} 查看其他页"])
            yield event.plain_result("\n".join(lines))

    async def pet_equip(self, event: AstrMessageEvent):
        """主人给宠物装备道具：/宠物装备 @宠物 道具ID（如 201）。卸下：/宠物装备 @宠物 卸下 项圈/玩具"""
        group_id, user_id = self._event_ctx(event)
        args, target_id = self._extract_command_args(event), self._extract_target(event)
        if not target_id or not args:
            yield event.plain_result("❌ 用法：/宠物装备 @宠物 道具ID（如 201）\n卸下：/宠物装备 @宠物 卸下 项圈 或 卸下 玩具")
            return
        item_arg, is_unequip = args[-1].strip(), len(args) >= 2 and args[-2] == "卸下"
        if is_unequip:
            slot = {"项圈": "collar", "玩具": "toy"}.get(item_arg, item_arg)
            if slot not in PET_EQUIPMENT_SLOTS:
                yield event.plain_result("❌ 请指定 项圈 或 玩具。")
                return
            item_id, item = None, {}
        else:
            item_id, item = str(item_arg), SHOP_ITEMS.get(str(item_arg), {})
            if item.get("type") != "pet_equipment":
                yield event.plain_result("❌ 该道具不是宠物装备，或道具ID错误。宠物装备ID：201-205。")
                return
            slot = item.get("slot")
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user_data = self._get_user_data(group_id, user_id)
            if target_id not in user_data.get("pets", []):
                yield event.plain_result("❌ 只能给自己的宠物卸下装备。" if is_unequip else "❌ 只能给自己的宠物装备。")
                return
            inv = user_data.setdefault("inventory", {})
            eq = dict((user_data.get("pet_equipment") or {}).get(target_id) or {})
            if not is_unequip and inv.get(item_id, 0) < 1:
                yield event.plain_result(f"❌ 背包中没有【{item.get('name', item_id)}】。请先购买道具。")
                return
            if old_id := (eq.pop(slot, None) if is_unequip else eq.get(slot)):
                inv[str(old_id)] = inv.get(str(old_id), 0) + 1
            if is_unequip:
                user_data.setdefault("pet_equipment", {})[target_id] = {k: v for k, v in eq.items() if v}
                self._save_user_data(group_id, user_id, user_data)
                yield event.plain_result(f"✅ 已卸下 {slot} 槽位装备。")
                return
            eq[slot] = item_id
            user_data.setdefault("pet_equipment", {})[target_id] = eq
            inv[item_id] = inv.get(item_id, 0) - 1
            if inv[item_id] <= 0:
                del inv[item_id]
            self._save_user_data(group_id, user_id, user_data)
            yield event.plain_result(f"✅ 已为 {await self._display_name(event, self._get_user_data(group_id, target_id), target_id)} 装备【{item.get('name')}】。")

    async def train_pet(self, event: AstrMessageEvent):
        """训练宠物"""
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定要训练的宠物。")
            return
        if err := self._pet_precheck(group_id, user_id, economy=True):
            yield event.plain_result(err)
            return
        async with self._sorted_pair_locks(group_id, user_id, target_id):
            user_data = self._get_user_data(group_id, user_id)
            if target_id not in user_data.get("pets", []):
                yield event.plain_result("❌ 该宠物不在你的列表中。")
                return
            pet = self._get_user_data(group_id, target_id)
            in_cd, rem = self._check_cooldown(pet, "train", self._cfg("train_cooldown", 86400))
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ 宠物训练冷却中，剩余 {rem // 3600}小时{(rem % 3600) // 60}分钟。"))
                return
            coins_before, cost = user_data.get("coins", 0), int(pet["value"] * self._cfg("train_cost_rate", 0.1))
            if coins_before < cost:
                yield event.plain_result(f"❌ 金币不足，训练需要 {cost} 金币。")
                return
            user_data["coins"] -= cost
            cid = (user_data.get("career") or {}).get("id", "unemployed")
            ok, delta = self._train_single_pet(
                group_id, user_data, target_id, pet,
                effects=self._get_career_effects(user_data), train_mods=self._get_career_status_modifiers(user_data, cid, "train"),
                train_buff=self._get_mansion_buffs(user_data)[1], tamer_bonus=0.05 if cid == "tamer" else 0.0,
            )
            scene = self._get_pet_specialty_scene(pet, "train", ok)
            base_exp = self._cfg_int("career_exp_base_train", 45)
            daily_rewards = self._inc_daily_task_progress(group_id, user_id, user_data, "daily_train_success", 1) if ok else []
            daily_rewards.extend(self._inc_daily_task_progress(group_id, user_id, user_data, "daily_leisure_count", 1))
            if ok:
                self._inc_career_task_progress(user_data, "train_success")
            career_tip = self._gain_career_exp(group_id, user_id, user_data, (base_exp + delta // 10) if ok else max(1, base_exp // 2), "train")
            rtip = self._gain_career_resource(user_data, "tamer", max(2, delta // 60) if ok else 1)
            self._save_user_data(group_id, user_id, user_data)
            self._save_user_data(group_id, target_id, pet)
            if ok:
                if enc := self._try_encounter(user_data, group_id, user_id, "train", event, {"pet_id": target_id}):
                    career_tip = (career_tip or "") + enc
                if pd := self._try_trigger_disease(group_id, target_id, pet, self._cfg_float("hospital_disease_base_rate", 0.01) * 0.5, "train"):
                    career_tip = (career_tip or "") + f"\n🤒 训练中宠物不幸患病（{pd}），请带它去医院！"
            name = await self._display_name(event, pet, target_id)
            tpls = self.train_copywriting.get("success" if ok else "failure", ["{name} 训练成功，身价提升 {increase}，当前 {value} 金币。"] if ok else ["{name} 训练失败，身价下降 {decrease}，当前 {value} 金币。"])
            msg = random.choice(tpls).format(name=name, increase=delta, decrease=delta, value=pet["value"])
            shifted = self._grow_pet_specialty(pet, "fighter", 2 if ok else 1)
            self._record_pet_story(pet, scene.get("tag", ""))
            self._save_user_data(group_id, target_id, pet)
            dark = self._get_dark_action_flavor(pet, "train_success" if ok else "train_fail")
            st_fl = self._get_career_status_flavor(user_data, cid, "train")
            extras = []
            self._add(extras, career_tip, f"📖 {scene.get('text', '')}", f"🎯 专精偏移：它逐渐转向了【{shifted}】" if (ok and shifted) else "",
                      f"{'🖤' if ok else '🌑'} {dark}" if dark else "", rtip,
                      self._get_career_status_event_text(user_data, cid, "train"), f"🎴 {st_fl}" if st_fl else "", *daily_rewards)
            if ok:
                extras.extend(self._inc_pet_commission_progress(group_id, user_id, user_data, "pet_train_success", 1))
                self._save_user_data(group_id, user_id, user_data)
                self._update_club_contrib(group_id, user_id, 3)
            yield event.plain_result(
                f"{'✅' if ok else '❌'} {msg}\n⭐ 当前阶段：{pet['evolution_stage']}\n"
                f"{self._format_amount_change(coins_before, user_data['coins'], '💵 余额')}" + ("\n" + "\n".join(extras) if extras else "")
            )

    async def ransom(self, event: AstrMessageEvent):
        """宠物赎身"""
        group_id, user_id = self._event_ctx(event)
        if err := self._pet_precheck(group_id, user_id):
            yield event.plain_result(err)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user_data = self._get_user_data(group_id, user_id)
            master_id = user_data.get("master", "")
            if not master_id:
                yield event.plain_result("❌ 你是自由之身，无需赎身。")
                return
            pet_value, coins_before = user_data.get("value", 100), user_data.get("coins", 0)
            if coins_before < pet_value:
                yield event.plain_result(f"❌ 金币不足，赎身需要 {pet_value} 金币（你的身价）。")
                return
            user_data["coins"] -= pet_value
            master_data = self._get_user_data(group_id, master_id)
            master_data["coins"] = master_data.get("coins", 0) + pet_value
            hours = self._grant_pet_freedom(group_id, user_id, user_data, master_id, master_data, "赎身自由", f"赎身成功，支付 {pet_value} 金币重获自由")
            yield event.plain_result(
                f"🎉 赎身成功！{await self._display_name(event, user_data, user_id)} 重获自由！\n"
                f"💰 支付 {pet_value} 金币给 {await self._display_name(event, master_data, master_id)}\n"
                f"🛡️ 获得 {hours} 小时保护期\n{self._format_amount_change(coins_before, user_data['coins'], '💵 余额')}"
            )

    async def batch_train(self, event: AstrMessageEvent):
        """一键训练所有宠物"""
        group_id, user_id = self._event_ctx(event)
        if err := self._pet_precheck(group_id, user_id, economy=True):
            yield event.plain_result(err)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user_data = self._get_user_data(group_id, user_id)
            coins_before, pets = user_data.get("coins", 0), self._get_user_pets(user_data)
            if not pets:
                yield event.plain_result("❌ 你还没有宠物，无法训练。")
                return
            total_cost = ok_cnt = fail_cnt = cd_cnt = 0
            results, cid = [], (user_data.get("career") or {}).get("id", "unemployed")
            effects, tmods = self._get_career_effects(user_data), self._get_career_status_modifiers(user_data, cid, "train")
            train_buff, tamer_bonus = self._get_mansion_buffs(user_data)[1], 0.05 if cid == "tamer" else 0.0
            cd_sec, cost_rate = self._cfg("train_cooldown", 86400), self._cfg("train_cost_rate", 0.1)
            for pid in pets:
                pet = self._get_user_data(group_id, pid)
                if self._check_cooldown(pet, "train", cd_sec)[0]:
                    cd_cnt += 1
                    continue
                cost = int(pet["value"] * cost_rate)
                if user_data.get("coins", 0) < cost:
                    break
                user_data["coins"] -= cost
                total_cost += cost
                ok, delta = self._train_single_pet(group_id, user_data, pid, pet, effects=effects, train_mods=tmods, train_buff=train_buff, tamer_bonus=tamer_bonus)
                self._save_user_data(group_id, pid, pet)
                ok_cnt, fail_cnt = ok_cnt + int(ok), fail_cnt + int(not ok)
                results.append(f"{'✅' if ok else '❌'} {await self._display_name(event, pet, pid)}: {'+' if ok else '-'}{delta} ({pet['value']})")

            lines = ["【📚 批量训练报告】", f"成功：{ok_cnt} | 失败：{fail_cnt} | 冷却：{cd_cnt}", f"💰 总消耗：{total_cost} 金币", self._format_amount_change(coins_before, user_data["coins"], "💵 余额")]
            if (attempts := ok_cnt + fail_cnt) > 0:
                self._add(lines, self._gain_career_exp(group_id, user_id, user_data, self._cfg_int("career_exp_base_train", 45) + attempts * 5, "train"),
                          self._gain_career_resource(user_data, "tamer", max(1, ok_cnt * 2 + fail_cnt)))
                if ok_cnt > 0:
                    lines.extend(self._inc_daily_task_progress(group_id, user_id, user_data, "daily_train_success", ok_cnt))
                    lines.extend(self._inc_pet_commission_progress(group_id, user_id, user_data, "pet_train_success", ok_cnt))
                    self._save_user_data(group_id, user_id, user_data)
                    self._update_club_contrib(group_id, user_id, ok_cnt * 3)
            self._save_user_data(group_id, user_id, user_data)
            st_fl = self._get_career_status_flavor(user_data, cid, "train")
            self._add(lines, self._get_career_status_event_text(user_data, cid, "train"), f"🎴 {st_fl}" if st_fl else "")
            lines.extend(["", *results[:10]])
            if len(results) > 10:
                lines.append(f"... 还有 {len(results) - 10} 只宠物")
            yield event.plain_result("\n".join(lines))

    async def my_pets(self, event: AstrMessageEvent):
        group_id, user_id = self._event_ctx(event)
        if group_id:
            await self._sync_group_nicknames(event, group_id)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            released, msg = await self._check_and_release_excess_pets(group_id, user_id, event)
            if released and msg:
                yield msg
            user = self._get_user_data(group_id, user_id)
            self._update_loan_interest(user)
            if await self._check_and_liquidate(event, group_id, user_id, user):
                return
            self._save_user_data(group_id, user_id, user)
            pets = user.get("pets", [])
            lines = [f"【🐾 我的宠物】({len(pets)}/{self._get_pet_capacity(user)})"]
            if not pets:
                lines.append("你还没有宠物。")
            else:
                for pid in pets:
                    pet = self._get_user_data(group_id, pid)
                    self._roll_pet_social_state(pet)
                    mood = PET_MOODS.get(pet.get("pet_mood", "chill"), PET_MOODS[PET_MOOD_IDS[0]])
                    spec = PET_SPECIALTIES.get(pet.get("pet_specialty", "work"), PET_SPECIALTIES[PET_SPECIALTY_IDS[0]])
                    lines.append(
                        f"[{self._get_pet_stage_display(pet)}] {await self._display_name(event, pet, pid)} | 💰 身价：{pet.get('value', 100)} | "
                        f"💞 羁绊 {self._get_bond(user, pid)}/100 | {mood.get('icon', '😺')} {mood.get('name', '平静')} | {spec.get('name', '打工型')}"
                        + (" | 🧩 待选分支" if self._get_pending_manual_stage(pet) else "")
                    )
                lines.extend(["", f"💞 高羁绊宠物：{sum(1 for p in pets if self._get_bond(user, p) >= 60)}"])
                if user.get("club_id"):
                    lines.append(f"🏛️ 当前社团身份：{user.get('club_role', '成员')} | 本周贡献 {user.get('club_contrib', 0)}")
            coins, bank, loan = user.get("coins", 0), user.get("bank", 0), user.get("loan_amount", 0)
            lines.extend([
                f"\n🏠 我的房产：{user.get('house_count', 1)} 套公寓",
                f"💵 当前余额：{coins} 金币",
                f"🏦 银行存款：{bank} 金币 (Lv.{user.get('bank_level', 1)})",
                f"🌙 最近挂机：{user.get('idle_summary') or '尚未结算，可用 /挂机结算'}",
            ])
            if loan > 0:
                self._add(lines, f"💸 银行欠款：{loan} 金币", "❄️ (利息已冻结)" if user.get("loan_interest_frozen", False) else "")
            lines.append(f"💎 总资产：{coins + bank - loan} 金币")
            yield event.plain_result("\n".join(lines))

    async def pk_battle(self, event: AstrMessageEvent):
        """宠物决斗"""
        if not event.message_obj.group_id:
            yield event.plain_result("❌ 此功能仅限群聊使用。")
            return
        group_id, user_id = self._event_ctx(event)
        target_id = self._extract_target(event)
        if not target_id or target_id == user_id:
            yield event.plain_result("❌ 不能和自己决斗。" if target_id else "❌ 请使用@或QQ号指定要挑战的对手。")
            return
        if err := self._pet_precheck(group_id, user_id):
            yield event.plain_result(err)
            return
        async with self._sorted_pair_locks(group_id, user_id, target_id):
            user_data, target_data = self._get_user_data(group_id, user_id), self._get_user_data(group_id, target_id)
            user_pets, target_pets = user_data.get("pets", []), target_data.get("pets", [])
            if not user_pets:
                yield event.plain_result("❌ 你还没有宠物，无法参与决斗。")
                return
            if not target_pets:
                yield event.plain_result(f"❌ {await self._display_name(event, target_data, target_id)} 还没有宠物，无法挑战。")
                return
            in_cd, rem = self._check_cooldown(user_data, "pk", self._cfg("pk_cooldown", 3600))
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ PK 冷却中，剩余 {rem // 60} 分钟。"))
                return

            u_pid = max(user_pets, key=lambda p: self._get_user_data(group_id, p).get("value", 100))
            t_pid = max(target_pets, key=lambda p: self._get_user_data(group_id, p).get("value", 100))
            u_pet, t_pet = self._get_user_data(group_id, u_pid), self._get_user_data(group_id, t_pid)
            u_name, t_name = await self._display_name(event, u_pet, u_pid), await self._display_name(event, t_pet, t_pid)
            u_val, t_val, pk_cap = u_pet.get("value", 100), t_pet.get("value", 100), self._cfg_float("max_pet_pk_bonus", 0.75)
            u_stage, t_stage = u_pet.get("evolution_stage", "普通"), t_pet.get("evolution_stage", "普通")
            def _pwr(owner, pid, pet, val):
                return val * random.uniform(0.8, 1.2) * bounded_additive_multiplier(
                    (self._get_pet_trait_equipment_bonuses(group_id, owner, pid).get("pk_mult", 0.0),
                     self._get_pet_social_modifiers(group_id, owner, pid).get("pk_mult", 0.0),
                     self._get_pet_progression_modifiers(pet).get("pk_mult", 0.0),
                     self._get_club_bonuses(group_id, owner).get("pk_mult", 0.0)), positive_cap=pk_cap)
            u_pwr, t_pwr = _pwr(user_data, u_pid, u_pet, u_val), _pwr(target_data, t_pid, t_pet, t_val)
            self._set_cooldown(user_data, "pk")
            self._set_cooldown(target_data, "pk")
            self._inc_pet_commission_progress(group_id, user_id, user_data, "pet_pk_count", 1)
            self._save_user_data(group_id, user_id, user_data)
            self._update_club_contrib(group_id, user_id, 3)

            won = u_pwr > t_pwr
            w_pet, l_pet = (u_pet, t_pet) if won else (t_pet, u_pet)
            delta = int((t_val if won else u_val) * 0.1)
            w_pet["value"], l_pet["value"] = w_pet["value"] + delta, max(100, l_pet["value"] - delta)
            self._sync_pet_evolution_state(u_pet)
            self._sync_pet_evolution_state(t_pet)
            self._change_bond(user_data, u_pid, 2 if won else -1)
            self._change_bond(target_data, t_pid, -1 if won else 1)
            u_sc, t_sc = self._get_pet_specialty_scene(u_pet, "pk", won), self._get_pet_specialty_scene(t_pet, "pk", not won)
            u_dk, t_dk = self._get_dark_pk_flavor(u_pet, "win" if won else "lose"), self._get_dark_pk_flavor(t_pet, "lose" if won else "win")
            for p_obj, tag in ((u_pet, u_sc.get("tag")), (t_pet, t_sc.get("tag")), (u_pet, u_dk and u_dk.get("tag")), (t_pet, t_dk and t_dk.get("tag"))):
                if tag:
                    self._record_pet_story(p_obj, tag)
            self._record_pet_event(w_pet, f"PK 胜利，身价提升 {delta}", event_type="combat")
            self._record_pet_event(l_pet, f"PK 落败，身价下降 {delta}", event_type="combat")
            dark_ev = self._trigger_dark_pk_event(w_pet, l_pet, delta)
            if dark_ev:
                for p_obj, k in ((w_pet, "winner_tag"), (l_pet, "loser_tag")):
                    if dark_ev.get(k):
                        self._record_pet_story(p_obj, dark_ev[k])
                    self._record_pet_event(p_obj, dark_ev.get("text", "黑暗事件触发"), event_type="combat")
            self._save_user_data(group_id, u_pid, u_pet)
            self._save_user_data(group_id, t_pid, t_pet)

            lines = [
                f"⚔️ 【PK 决斗】\n你的 [{u_stage}]{u_name}（{u_val}）发起挑战！\n对方 [{t_stage}]{t_name}（{t_val}）迎战！",
                f"\n⚡ 战斗过程：{u_name if won else t_name} 爆发出 {int(u_pwr if won else t_pwr)} 点战力，{'压制了对手！' if won else '完胜！'}",
                f"\n{'🏆 **你赢了！**' if won else '💔 **你输了...**'}\n{'📈' if won else '📉'} 你的宠物身价 {'+' if won else '-'}{delta}（当前 {u_pet['value']}）\n{'📉' if won else '📈'} 对方宠物身价 {'-' if won else '+'}{delta}（当前 {t_pet['value']}）",
            ]
            w_dk, intro_lbl = (u_dk, "🖤 ") if won else (t_dk, "🖤 对方黑暗登场：")
            self._add(lines, f"{intro_lbl}{w_dk['intro']}" if w_dk and w_dk.get("intro") else "", f"📖 {u_sc.get('text', '')}",
                      f"🩸 {u_dk['text']}" if won and u_dk and u_dk.get("text") else (f"🌑 你的黑暗反应：{u_dk['text']}" if not won and u_dk and u_dk.get("text") else ""),
                      f"🌑 对方黑暗反应：{t_dk['text']}" if won and t_dk and t_dk.get("text") else (f"🩸 对方黑暗压制：{t_dk['text']}" if not won and t_dk and t_dk.get("text") else ""),
                      dark_ev.get("text", "") if dark_ev else "")
            for uid, udata, pfx in ((user_id, user_data, ""), (target_id, target_data, "（对方）")):
                if inj := self._try_injury_event(group_id, uid, udata, 0.01):
                    lines.append(f"\n{pfx}{inj[0]}")
                    self._check_hidden_career_unlock(udata, group_id, uid)
            self._save_user_data(group_id, user_id, user_data)
            self._save_user_data(group_id, target_id, target_data)
            yield event.plain_result("\n".join(lines))
