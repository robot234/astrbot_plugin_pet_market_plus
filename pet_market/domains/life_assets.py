"""Domain commands mixin: life_assets."""
import random
import time
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from astrbot.api.event import AstrMessageEvent

from ..constants import *
from ..runtime_bridge import session_lock_manager

_DISEASE_ALIASES = {"感冒": "cold", "发烧": "fever", "骨折": "fracture", "成瘾": "addiction", "药物成瘾": "addiction", "流血": "bleeding"}
_CLUB_ROLES = frozenset({"门面", "打手", "吉祥物", "经纪宠"})


class LifeAssetsMixin:
    @staticmethod
    def _mansion_buff_text(m: dict, sep: str = " ") -> str:
        parts = [f"打工+{int(m.get('work_buff', 0) * 100)}%", f"训练+{int(m.get('train_buff', 0) * 100)}%"]
        if (cap := m.get("capacity_bonus", 0)) > 0:
            parts.append(f"容量+{cap}")
        return sep.join(parts)

    @staticmethod
    def _parse_item_count(raw_args: List[str]) -> Tuple[Optional[str], int, List[str]]:
        count, idx = 1, -1
        for i, arg in enumerate(raw_args):
            if arg.startswith("*") and arg[1:].isdigit():
                count, idx = int(arg[1:]), i; break
            if arg.isdigit() and i > 0:
                count, idx = int(arg), i; break
        rest = (raw_args[:idx] + raw_args[idx + 1:]) if idx != -1 else raw_args
        return (rest[0] if rest else None), count, rest[1:]

    @staticmethod
    def _format_disease_lines(diseases: dict, *, show_block: bool = False) -> List[str]:
        out = []
        for did, dinfo in diseases.items():
            ddef, sev = DISEASES.get(did, {}), dinfo.get("severity", 1)
            seff = ddef.get("severity_effects", {}).get(sev, {})
            blk = " ⛔ 禁止经济行为" if show_block and seff.get("block_economy") else ""
            out.append(f"  {ddef.get('icon', '?')} {ddef.get('name', '?')} - {seff.get('desc', '')} (严重度{sev}/4){blk}")
        return out

    @staticmethod
    def _calc_disease_cost(did: str, dinfo: dict) -> int:
        ddef, svc = DISEASES.get(did, {}), HOSPITAL_SERVICES.get(did, {})
        return int(svc.get("base_cost", ddef.get("hospital_cost_base", 500)) * (svc.get("severity_mult", 1.5) ** (dinfo.get("severity", 1) - 1)))

    @staticmethod
    def _clear_club_member(u: dict) -> None:
        u["club_id"], u["club_role"], u["club_contrib"] = "", "", 0

    def _append_career_status_tail(self, lines: List[str], user: dict, scene: str, *, icon: str = "💬") -> None:
        cid = (user.get("career") or {}).get("id", "unemployed")
        if st_ev := self._get_career_status_event_text(user, cid, scene):
            lines.append(st_ev)
        if st_fl := self._get_career_status_flavor(user, cid, scene):
            lines.append(f"{icon} {st_fl}")

    def _finish_career_lines(self, lines: List[str], user: dict, scene: str, *tips: Optional[str]) -> str:
        lines.extend(t for t in tips if t)
        self._append_career_status_tail(lines, user, scene)
        return "\n".join(lines)

    async def _ranking_page(
        self, event: AstrMessageEvent, page: int, *, title: str, cmd: str,
        key_fn: Callable[[Tuple[str, dict]], int], row_fn: Callable[[str, str, dict], str],
    ) -> str:
        gid = str(getattr(getattr(event, "message_obj", None), "group_id", "") or "")
        if gid:
            await self._sync_group_nicknames(event, gid)
        pets = self._get_pets_in_group(gid)
        if not pets:
            return "本群暂无宠物数据。"
        valid = [(uid, d) for uid, d in pets.items() if isinstance(d, dict)]
        if not valid:
            return "本群暂无有效宠物数据。"
        ranked = sorted(valid, key=key_fn, reverse=True)
        tp = (len(ranked) + 9) // 10
        page = max(1, min(page, tp))
        start = (page - 1) * 10
        lines = [f"{title}第 {page}/{tp} 页"]
        for i, (uid, data) in enumerate(ranked[start:start + 10], start + 1):
            name = data.get("nickname") or await self._fetch_nickname(event, uid)
            lines.append(row_fn(("🥇", "🥈", "🥉")[i - 1] if i <= 3 else f"{i}.", name, data))
        if tp > 1:
            lines.append(f"\n💡 发送 /{cmd} {page + 1 if page < tp else 1} 查看其他页")
        return "\n".join(lines)

    async def value_ranking(self, event: AstrMessageEvent, page: int = 1):
        """查看宠物身价排行榜（支持分页）"""
        yield event.plain_result(await self._ranking_page(
            event, page, title="【💎 宠物身价排行榜】", cmd="宠物身价排行榜",
            key_fn=lambda x: x[1].get("value", 100),
            row_fn=lambda m, n, d: f"{m} [{self._get_pet_stage_display(d)}] {n} - {d.get('value', 100)} 金币{' | 待定型' if self._get_pending_manual_stage(d) else ''}",
        ))

    async def coin_ranking(self, event: AstrMessageEvent, page: int = 1):
        """查看宠物资金排行榜（支持分页）"""
        yield event.plain_result(await self._ranking_page(
            event, page, title="【💰 宠物资金排行榜】", cmd="宠物资金排行榜",
            key_fn=lambda x: x[1].get("coins", 0),
            row_fn=lambda m, n, d: f"{m} {n} - {d.get('coins', 0)} 金币",
        ))

    async def total_rich_ranking(self, event: AstrMessageEvent, page: int = 1):
        """查看总资产排行榜（支持分页）"""
        yield event.plain_result(await self._ranking_page(
            event, page, title="【👑 群内十大首富】", cmd="群内十大首富",
            key_fn=lambda x: x[1].get("coins", 0) + x[1].get("bank", 0),
            row_fn=lambda m, n, d: f"{m} {n} - {d.get('coins', 0) + d.get('bank', 0)} 金币（余额{d.get('coins', 0)}+存款{d.get('bank', 0)}）",
        ))

    async def buy_house(self, event: AstrMessageEvent):
        """购买公寓扩充宠物上限"""
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱里无法进行房产交易。"); return
        price = self._cfg("house_price", 20000)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            cb = user.get("coins", 0)
            if cb < price:
                yield event.plain_result(f"❌ 金币不足！购买一间公寓需要 {price} 金币。"); return
            user["coins"] -= price
            user["house_count"] = user.get("house_count", 1) + 1
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"🎉 购房成功！恭喜你成为新的房产主！\n🏠 当前房产：{user['house_count']} 套\n🐾 容纳上限：{self._get_pet_capacity(user)} 只宠物\n{self._format_amount_change(cb, user['coins'], '💵 余额')}")

    async def rent_house(self, event: AstrMessageEvent):
        """租借临时公寓（7天，增加1间容量）"""
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱里无法租房。"); return
        price = self._cfg("house_rent_price", 2000)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            cb = user.get("coins", 0)
            if cb < price:
                yield event.plain_result(f"❌ 金币不足！租借公寓(7天)需要 {price} 金币。"); return
            now, cur_exp = int(time.time()), user.get("rented_house_expiry", 0)
            is_renew = cur_exp > now
            new_exp = (cur_exp if is_renew else now) + 7 * 86400
            user["coins"] -= price
            user["rented_house_expiry"] = new_exp
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"🎉 {'续租' if is_renew else '租房'}成功！\n📅 到期时间：{(new_exp - now) // 86400}天后\n🐾 临时扩容：+5 容量 (总上限: {self._get_pet_capacity(user)})\n{self._format_amount_change(cb, user['coins'], '💵 余额')}")

    async def mansion_list(self, event: AstrMessageEvent):
        """查看可购买的豪宅类型"""
        lines = ["🏰 【宠物豪宅一览】", *(f"{k}. {v['name']} - {v['price']} 金币 | {self._mansion_buff_text(v)}" for k, v in PET_MANSIONS.items() if k != 0), "\n💡 每种豪宅可各持有一套，Buff 与容量可叠加。", "💡 /购买豪宅 [1-3] | /抵押豪宅 [编号] | /赎回豪宅 [编号]"]
        yield event.plain_result("\n".join(lines))

    async def buy_mansion(self, event: AstrMessageEvent):
        """Purchase an additional mansion tier; owned mansion tiers coexist."""
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        tier = int(args[0]) if args and args[0].isdigit() else 1
        if tier not in PET_MANSIONS or tier <= 0:
            opts = [f"{k}:{v['name']}({v['price']})" for k, v in PET_MANSIONS.items() if k > 0]
            yield event.plain_result(f"❌ 无效豪宅等级。可选：{', '.join(opts)}"); return
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱里无法进行房产交易。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            portfolio = self._ensure_mansion_portfolio(user)
            m, price = PET_MANSIONS[tier], PET_MANSIONS[tier]["price"]
            if str(tier) in portfolio:
                yield event.plain_result(f"❌ 你已拥有 {m['name']}。每种豪宅只能购买一套。"); return
            cb = user.get("coins", 0)
            if cb < price:
                yield event.plain_result(f"❌ 金币不足！{m['name']} 需要 {price} 金币。"); return
            user["coins"] -= price
            portfolio[str(tier)] = {"mortgaged": False, "mortgage_until": 0}
            self._ensure_mansion_portfolio(user)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"🏰 成功购入 {m['name']}！\n📊 本套 Buff：{self._mansion_buff_text(m, ' | ')}\n🏘️ 当前持有：{len(portfolio)} 套，生效档位：{self._active_mansion_ids(user)}\n{self._format_amount_change(cb, user['coins'], '💵 余额')}")

    async def mortgage_mansion(self, event: AstrMessageEvent):
        """Mortgage one selected mansion without affecting the others."""
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱里无法进行房产交易。"); return
        args = self._extract_command_args(event)
        requested_tier = int(args[0]) if args and args[0].isdigit() else None
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            portfolio = self._ensure_mansion_portfolio(user)
            mid = requested_tier if requested_tier is not None else max((int(k) for k, st in portfolio.items() if not st.get("mortgaged", False)), default=0)
            if mid <= 0 or str(mid) not in portfolio:
                yield event.plain_result("❌ 你还没有豪宅。使用 /购买豪宅 购买。"); return
            if portfolio[str(mid)].get("mortgaged", False):
                yield event.plain_result("❌ 该豪宅已处于抵押状态，请先赎回。"); return
            m = PET_MANSIONS.get(mid, PET_MANSIONS[0])
            cash = int(m["price"] * 0.5)
            user["coins"] += cash
            portfolio[str(mid)] = {"mortgaged": True, "mortgage_until": int(time.time()) + 7 * 86400}
            self._ensure_mansion_portfolio(user)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"📋 已抵押 {m['name']}，获得 {cash} 金币。其他豪宅不受影响。使用 /赎回豪宅 {mid} 赎回。")

    async def redeem_mansion(self, event: AstrMessageEvent):
        """Redeem one selected mortgaged mansion."""
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱里无法进行房产交易。"); return
        args = self._extract_command_args(event)
        requested_tier = int(args[0]) if args and args[0].isdigit() else None
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            portfolio = self._ensure_mansion_portfolio(user)
            mid = requested_tier if requested_tier is not None else max((int(k) for k, st in portfolio.items() if st.get("mortgaged", False)), default=0)
            if mid <= 0 or str(mid) not in portfolio or not portfolio[str(mid)].get("mortgaged", False):
                yield event.plain_result("❌ 当前没有抵押中的豪宅。"); return
            m = PET_MANSIONS.get(mid, PET_MANSIONS[0])
            repay, cb = int(m["price"] * 0.55), user.get("coins", 0)
            if cb < repay:
                yield event.plain_result(f"❌ 金币不足！赎回需要 {repay} 金币。"); return
            user["coins"] -= repay
            portfolio[str(mid)] = {"mortgaged": False, "mortgage_until": 0}
            self._ensure_mansion_portfolio(user)
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"✅ 已赎回 {m['name']}，该套 Buff 已恢复。{self._format_amount_change(cb, user['coins'], '💵 余额')}")

    async def my_house(self, event: AstrMessageEvent):
        """查看公寓及入住宠物"""
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        cleaned = args[0].replace("公寓", "") if args else ""
        house_idx = int(cleaned) if cleaned.isdigit() else None
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            released, msg = await self._check_and_release_excess_pets(gid, uid, event)
            if released and msg:
                yield msg
            user = self._get_user_data(gid, uid)
            hc, pets, per = user.get("house_count", 1), user.get("pets", []), self._cfg("pet_per_house", 5)
            rexp = user.get("rented_house_expiry", 0)
            has_rent = rexp > int(time.time())
            total = hc + (1 if has_rent else 0)
            if house_idx is not None:
                if not (1 <= house_idx <= total):
                    yield event.plain_result(f"❌ 你只有 {total} 间公寓。"); return
                hpets = pets[(house_idx - 1) * per:house_idx * per]
                hname = f"公寓#{house_idx}" + (" (租赁)" if has_rent and house_idx == total else "")
                lines = [f"🏠 【{hname}】入住名单"]
                if not hpets:
                    lines.append("  (空置中...)")
                else:
                    for pid in hpets:
                        p = self._get_user_data(gid, pid)
                        lines.append(f"  🐶 {p.get('nickname') or await self._fetch_nickname(event, pid)} (身价: {p.get('value', 100)})")
                lines.append(f"\n入住率: {len(hpets)}/{per}")
                yield event.plain_result("\n".join(lines)); return
            lines = ["🏘️ 【我的不动产中心】", f"我的公寓：{hc} 套 (永久)"]
            if has_rent:
                lines.append(f"租赁公寓：1 套 (剩余 {(rexp - int(time.time())) // 86400} 天)")
            if minfo := self._format_mansion_portfolio(user):
                lines.append(minfo)
            lines.extend([f"总计容量：{self._get_pet_capacity(user)} 只 (当前: {len(pets)})", "-" * 20])
            for i in range(1, total + 1):
                st = (i - 1) * per
                cnt = min(len(pets) - st, per) if st < len(pets) else 0
                lines.append(f"公寓 #{i} [{'租赁' if has_rent and i == total else '自有'}]: {'█' * cnt}{'░' * (per - cnt)} {cnt}/{per}")
            lines.extend(["\n💡 指令：/我的公寓 [编号] 查看详情", "💡 指令：/购买公寓 (20000金币) | /租房 (2000金币/7天)", "💡 指令：/公寓休息 [分钟] 在家休息快速恢复疲劳"])
            yield event.plain_result("\n".join(lines))

    async def house_rest(self, event: AstrMessageEvent):
        """公寓休息：/公寓休息 [分钟]"""
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 你当前在监狱中，请使用 /监狱休息。"); return
        mins = self._extract_amount(event)
        mins = max(5, int(self._cfg_int("house_rest_minutes", 60) if (mins is None or mins <= 0) else mins))
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            now = int(time.time())
            blk, left, rtype = self._check_resting_block(user)
            if blk and rtype in ("rest", "prison_rest"):
                yield event.plain_result(f"🛌 你正在公寓休息中，剩余 {left // 60} 分钟。" if rtype == "rest" else "🔒 你当前标记为监狱休息状态，请先等待监狱休息结束。"); return
            if user.get("house_count", 1) <= 0 and int(user.get("rented_house_expiry", 0) or 0) <= now:
                yield event.plain_result("❌ 你还没有任何公寓，无法在家休息。请先 /购买公寓 或 /租房。"); return
            user["rest_until"] = now + mins * 60
            base_rec = self._cfg_float("house_rest_fatigue_recover_per_hour", 25.0) * (mins / 60.0)
            rec_self, rec_pet = int(max(0.0, base_rec)), int(max(0.0, base_rec * 0.7))
            self._update_fatigue(user)
            bself = int(user.get("fatigue", 0) or 0)
            if rec_self > 0:
                user["fatigue"] = max(0, bself - rec_self)
            aself, pchanges = int(user.get("fatigue", 0) or 0), []
            for pid in (user.get("pets", []) or []):
                pet = self._get_user_data(gid, pid)
                self._update_fatigue(pet)
                bf = int(pet.get("fatigue", 0) or 0)
                if rec_pet > 0:
                    pet["fatigue"] = max(0, bf - rec_pet)
                if (af := int(pet.get("fatigue", 0) or 0)) != bf:
                    pchanges.append((pet.get("nickname") or f"宠物{pid}", bf, af))
                self._save_user_data(gid, pid, pet)
            reps = ["你关上房门，在公寓里好好躺了一会儿……"]
            if HOUSE_REST_EVENTS:
                reps.extend(random.sample(HOUSE_REST_EVENTS, k=min(2, len(HOUSE_REST_EVENTS))))
            reps.append(f"（效果）你自己的疲劳从 {bself} 降到 {aself}。")
            reps.extend(f"（效果）{n} 的疲劳从 {bf} 降到 {af}。" for n, bf, af in pchanges[:5])
            user["rest_report"] = reps
            self._save_user_data(gid, uid, user)
        yield event.plain_result(f"🛌 公寓休息开始，持续 {mins} 分钟。期间部分行动将暂时不可用。\n💤 休息结束后，你下次打工或行动时会收到详细结算。")

    async def shop_view(self, event: AstrMessageEvent):
        """查看道具商店"""
        show_ill = self._cfg("illegal_items_show_in_normal_shop", False)
        lines = ["🛒 【宠物百货商店】", "消耗金币购买道具，增强你的游戏体验！", "-" * 20]
        for pid, it in SHOP_ITEMS.items():
            if not (self._is_illegal_item(pid) and not show_ill):
                lines.extend([f"{it['icon']} [{pid}] {it['name']}", f"   💰 {it['price']} 金币", f"   📝 {it['desc']}", ""])
        lines.extend(["💡 指令：/购买道具 [ID] (例如: /购买道具 101)", "💡 指令：/我的背包 查看已拥有道具", "💡 提示：ID 110-119 为高风险违禁品，只能在【/违禁品市场】中查看与购买。"])
        yield event.plain_result("\n".join(lines))

    async def buy_item(self, event: AstrMessageEvent):
        """购买商店道具，支持批量：/购买道具 [ID] *数量"""
        gid, uid = self._event_ctx(event)
        if self._hospital_enabled():
            blk, rsn = self._check_economy_blocked(self._get_user_data(gid, uid))
            if blk:
                yield event.plain_result(f"🏥 {rsn}"); return
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法: /购买道具 [道具ID] [*数量]"); return
        iid, cnt, _ = self._parse_item_count(args)
        if not iid or iid not in SHOP_ITEMS:
            yield event.plain_result("❌ 商品不存在，请检查ID。"); return
        if cnt <= 0 or cnt > 100:
            yield event.plain_result("❌ 购买数量必须大于0。" if cnt <= 0 else "❌ 单次购买上限 100 个。"); return
        item, price = SHOP_ITEMS[iid], SHOP_ITEMS[iid]["price"]
        if iid == "101" and (rm := self._get_world_news_effects().get("recovery_item_price_mult", 1.0)) != 1.0:
            price = int(price * rm)
        total = price * cnt
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            eff = self._get_career_effects(user)
            cid = (user.get("career") or {}).get("id", "unemployed")
            smods = self._get_career_status_modifiers(user, cid, "trade")
            if self._is_illegal_item(iid):
                env = {"demand": self._cfg_float("illegal_market_demand", 1.0), "police_pressure": self._cfg_float("illegal_market_police_pressure", 1.0)}
                total = max(1, int(calculate_black_market_price(iid, env, self.config) * cnt * (1.0 - eff.get("smuggle_black_market_discount", 0.0))))
            else:
                club_disc = self._get_club_bonuses(gid, user).get("shop_discount", 0.0)
                disc = min(0.5, (eff.get("insurance_sale_discount", 0.0) if iid in ("120", "121") else eff.get("trade_purchase_discount", 0.0)) + club_disc)
                total = max(1, int(total * (1.0 - disc)))
            total = max(1, int(total * smods.get("cost_mult", 1.0)))
            if iid == "303":
                max_ab, cur = self._cfg_int("antibiotic_max_per_user", 2), user.get("inventory", {}).get("303", 0)
                if cur + cnt > max_ab:
                    yield event.plain_result(f"❌ 抗生素为管制药品，每人最多持有 {max_ab} 个，你已有 {cur} 个。"); return
            if iid == "102":
                max_am, cur = self._cfg_int("amulet_max_per_user", 3), user.get("inventory", {}).get("102", 0)
                if cur + cnt > max_am:
                    yield event.plain_result(f"❌ 护身符每人最多持有 {max_am} 个，你已有 {cur} 个。"); return
            cb = user.get("coins", 0)
            if cb < total:
                yield event.plain_result(f"❌ 余额不足！购买 {cnt} 个 {item['name']} 需要 {total} 金币。"); return
            user["coins"] -= total
            if iid in ("120", "121"):
                days = item.get("duration_days", 30)
                user["active_insurance"], user["insurance_expiry"] = ("hmo" if iid == "120" else "ppo"), int(time.time()) + days * 86400
                if (reb := int(total * eff.get("insurance_sale_rebate", 0.0))) > 0:
                    user["coins"] += reb
                self._inc_career_task_progress(user, "insurance_sold")
                ctip = self._gain_career_exp(gid, uid, user, int(self._cfg("career_exp_base_trade", 60) * 0.5), "insurance")
                rtip = self._gain_career_resource(user, "insurance_agent", max(2, cnt)) if cid == "insurance_agent" else self._gain_career_resource(user, "merchant", 1)
                self._save_user_data(gid, uid, user)
                if iid in ("120", "121") and cid != "insurance_agent":
                    best_ouid, best_ud, best_rate = None, None, 0.0
                    for ouid, oud in (self.pet_data.get(gid) or {}).items():
                        if str(ouid) == str(uid) or str(ouid).startswith("_") or not isinstance(oud, dict):
                            continue
                        if (oud.get("career") or {}).get("id") == "insurance_agent":
                            crate = float(self._get_career_effects(oud).get("insurance_commission_rate", 0.0) or 0.0)
                            if crate > best_rate:
                                best_rate, best_ouid, best_ud = crate, str(ouid), oud
                    if best_ouid and best_ud and best_rate > 0:
                        comm = int(total * min(0.5, best_rate))
                        if comm > 0:
                            best_ud["coins"] = int(best_ud.get("coins", 0) or 0) + comm
                            self._inc_career_task_progress(best_ud, "insurance_sold")
                            self._gain_career_resource(best_ud, "policy_network", max(2, cnt))
                            self._save_user_data(gid, best_ouid, best_ud)
                            self._pending_notifications.setdefault(self._notification_key(best_ouid), []).append(
                                f"💼 玩家 {uid} 购买了【{item['name']}】，你获得保险佣金 +{comm} 金币！"
                            )
                lines = [f"🏥 购买成功！{item['name']} 已激活，有效期 {days} 天。", f"💸 花费：{total} 金币", self._format_amount_change(cb, user["coins"], "💵 余额")]
                yield event.plain_result(self._finish_career_lines(lines, user, "trade", ctip, rtip)); return
            inv = user.setdefault("inventory", {})
            inv[iid] = inv.get(iid, 0) + cnt
            reb = int(total * (eff.get("merchant_trade_rebate", 0.0) + smods.get("rebate_bonus", 0.0)))
            if reb > 0:
                user["coins"] += reb
            rtip = self._gain_career_resource(user, "smuggler", max(1, cnt)) if self._is_illegal_item(iid) else self._gain_career_resource(user, "merchant", max(1, min(4, cnt)))
            self._save_user_data(gid, uid, user)
            lines = ["🎉 购买成功！", f"获得：{item['icon']} {item['name']} x{cnt}", f"花费：{total} 金币" + (f"（返利 {reb}）" if reb > 0 else ""), self._format_amount_change(cb, user["coins"], "💵 余额")]
            yield event.plain_result(self._finish_career_lines(lines, user, "trade", rtip))

    async def my_inventory(self, event: AstrMessageEvent):
        """查看拥有道具"""
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            self._ensure_career_profile(user)
            inv = user.get("inventory", {})
            if not inv:
                yield event.plain_result("🎒 你的背包空空如也。"); return
            lines = ["🎒 【我的背包】"]
            for pid, cnt in inv.items():
                if cnt > 0:
                    it = SHOP_ITEMS.get(pid, {"name": "未知物品", "icon": "❓"})
                    lines.append(f"{it['icon']} {it['name']} x{cnt} (ID: {pid})")
            lines.extend(["-" * 20, "💡 指令：/使用道具 [ID]"])
            yield event.plain_result("\n".join(lines))

    def _apply_item_use_cost(self, gid: str, uid: str, user: dict, item: dict, count: int) -> Optional[str]:
        cost = int(item.get("use_cost_coins", 0)) * max(1, count)
        if cost <= 0:
            return None
        coins = user.get("coins", 0)
        if coins >= cost:
            user["coins"] = coins - cost; return None
        bank, tot = user.get("bank", 0), coins + user.get("bank", 0)
        if tot <= 0:
            return f"❌ 使用 {item['name']} 需要 {cost} 金币，但你已经身无分文，无法使用。"
        pen = int(tot * random.uniform(0.1, 0.3))
        fc = min(coins, pen)
        user["coins"], user["bank"] = coins - fc, max(0, bank - max(0, pen - fc))
        self._save_user_data(gid, uid, user)
        return f"❌ 使用 {item['name']} 需要 {cost} 金币，但余额不足。\n💣 因为乱刷道具，你被系统随机没收了 {pen} 金币资产（含现金与存款）。"

    def _use_item_effect(self, event, gid: str, uid: str, user: dict, iid: str, item: dict, cnt: int, rem: List[str]):
        if item.get("type") == "scratch_card":
            awards, win, det = item.get("awards", []), 0, {}
            for _ in range(cnt):
                r, cum, pr, pn = random.random(), 0.0, 0, "谢谢惠顾"
                for a in awards:
                    cum += a["prob"]
                    if r < cum:
                        pr, pn = a["amount"], a["name"]; break
                win += pr; det[pn] = det.get(pn, 0) + 1
            user["coins"] += win
            amap = {a["name"]: a["amount"] for a in awards}
            lines = [f"🎰 连续刮开了 {cnt} 张 {item['name']} ...", f"💰 总计获得：{win} 金币", "📊 获奖统计："] + [f"   - {n}({amap.get(n, 0)}): {c}次" for n, c in sorted(det.items(), key=lambda x: amap.get(x[0], 0), reverse=True)]
            return "\n".join(lines) + "\n", True, None
        if iid == "101":
            if cnt > 1: return "❌ 此道具一次只能使用 1 个。", False, None
            today = datetime.now().strftime("%Y-%m-%d")
            dlim = max(1, self._cfg_int("energy_potion_daily_limit", 2))
            pstat = user.get("potion_101_daily")
            used_today = int(pstat.get("count", 0) or 0) if isinstance(pstat, dict) and pstat.get("date") == today else 0
            if used_today >= dlim:
                return f"❌ 精力药水今日已达使用上限（{used_today}/{dlim} 次），请明天再用。", False, None
            user["potion_101_daily"] = {"date": today, "count": used_today + 1}
            cds = user.get("cooldowns")
            if isinstance(cds, dict):
                for k in ("work", "train", "purchase", "release", "pk", "transfer", "escape", "market_trade"):
                    cds.pop(k, None)
            for pid in user.get("pets", []):
                pd = self._get_user_data(gid, pid)
                pcds = pd.get("cooldowns")
                if isinstance(pcds, dict): pcds.pop("train", None)
                self._save_user_data(gid, pid, pd)
            return f"🧪 精力焕发！常规冷却（打工/训练/买卖/PK/转账/股市）已重置（今日 {used_today + 1}/{dlim} 次，高危犯罪/暗杀冷却不受影响）！", True, None
        if iid == "102":
            return f"🧿 护身符无需主动使用，放在背包自动生效。(当前库存: {user.get('inventory', {}).get(iid)} 个)", False, None
        if iid == "122":
            if cnt > 1: return "❌ 屏蔽器一次只能使用 1 个。", False, None
            h = int(SHOP_ITEMS.get(iid, {}).get("effects", {}).get("block_hours", 24))
            user["intel_block_until"] = int(time.time()) + h * 3600
            return f"📡 屏蔽器已启动，接下来 {h} 小时内线人打探你的情报将失效或失真。", True, None
        if iid in ("105", "107"):
            pets = user.get("pets", [])
            if not pets: return ("❌ 你没有宠物可以喂食。" if iid == "105" else "❌ 你没有宠物可以改造。"), False, None
            if iid == "105":
                tpid = self._resolve_pet_target(event, user, pets, rem)
                if not tpid:
                    plist = "\n".join(f"  {i + 1}. {self._get_user_data(gid, pid).get('nickname', f'宠物{pid}')}" for i, pid in enumerate(pets))
                    return f"❌ 请指定要喂食的宠物。\n用法：/使用道具 105 @宠物 或 /使用道具 105 序号\n你的宠物：\n{plist}", False, None
                pd = self._get_user_data(gid, tpid)
                inc = sum(random.randint(20, 50) for _ in range(cnt))
                pd["value"] += inc; self._save_user_data(gid, tpid, pd)
                return f"🦴 给 {pd.get('nickname') or f'宠物{tpid}'} 喂了 {cnt} 份零食，身价共增加 {inc}！", True, None
            pid = pets[0]; pd = self._get_user_data(gid, pid); old = val = pd.get("value", 100); ok = fail = 0
            for _ in range(cnt):
                if random.random() < 0.3: val += int(val * 1.0); ok += 1
                else: val -= int(val * 0.5); fail += 1
            val = max(1, val); pd["value"] = val; self._sync_pet_evolution_state(pd); self._save_user_data(gid, pid, pd)
            chg = val - old
            return f"💉 对 {pd.get('nickname') or f'宠物{pid}'} 进行了 {cnt} 次基因改造...\n✅ 成功翻倍: {ok} 次\n❌ 失败变异: {fail} 次\n{'📈' if chg >= 0 else '📉'} 身价变化: {old} -> {val} ({chg:+})", True, None
        if iid == "108":
            logs, fchg = [], 0
            for _ in range(cnt):
                r = random.random()
                if r < 0.08: user["coins"] += 20000; fchg += 20000; eff = "🎆 触发传说级宝藏！获得 20,000 金币 (10倍)！"
                elif r < 0.30: user["coins"] += 4000; fchg += 4000; eff = "🎉 运气不错！获得 4,000 金币！"
                elif r < 0.60:
                    user["jailed_until"] = max(user.get("jailed_until", 0), int(time.time())) + 4 * 3600
                    user["jailed_reason"] = "打开潘多拉魔盒释放了恶魔"
                    self._refresh_prison_class(user)
                    eff = "👮 盒子释放出恶魔，抓你坐牢 4 小时！"
                elif r < 0.80:
                    loss = int(user["coins"] * 0.3)
                    user["coins"] -= loss; fchg -= loss
                    eff = f"💸 盒子是个黑洞，吸走了你 30% 资金 (-{loss}币)！"
                else:
                    eff = "💨 盒子里什么都没有，只有一阵嘲笑声..."
                logs.append(eff)
            tip = self._gain_career_exp(gid, uid, user, self._cfg_int("career_exp_base_gamble", 35) + cnt * 5, "gamble")
            self._save_user_data(gid, uid, user)
            msg = f"📦 打开潘多拉魔盒...\n{logs[0]}" if cnt == 1 else (f"📦 连续打开 {cnt} 个魔盒...\n" + "\n".join(f"{i + 1}. {l}" for i, l in enumerate(logs)) + f"\n💰 总资金变动: {fchg:+}")
            return msg, True, tip
        if iid in MEDICAL_ITEMS:
            mi = MEDICAL_ITEMS[iid]; itype = mi.get("type", "")
            if itype in ("medicine", "antibiotic") and "cures" in mi:
                msg = ""
                for did in mi.get("cures", []):
                    if self._cure_disease(user, did):
                        dn = DISEASES.get(did, {}).get("name", did)
                        msg = f"💉 使用了强效抗生素，{dn}已治愈！" if itype == "antibiotic" else f"💊 使用了{mi['name']}，{dn}已治愈！"
                return msg or ("💉 使用了抗生素，但你并没有对应疾病。稀有药品浪费了..." if itype == "antibiotic" else f"💊 使用了{mi['name']}，但你并没有对应疾病，浪费了。"), True, None
            if itype == "addictive_drug":
                self._update_fatigue(user)
                fat_drop = {"306": 35, "307": 25, "308": 20}.get(iid, 15)
                bfat = int(user.get("fatigue", 0) or 0)
                user["fatigue"] = max(0, bfat - fat_drop)
                actual_drop = bfat - user["fatigue"]
                dis = self._ensure_disease_container(user)
                relieved = []
                for did in mi.get("pain_relief", []):
                    if did in dis and int(dis[did].get("severity", 1) or 1) > 1:
                        dis[did]["severity"] = int(dis[did].get("severity", 1) or 1) - 1
                        relieved.append(f"{DISEASES.get(did, {}).get('name', did)}严重度降至 Lv.{dis[did]['severity']}")
                parts = [f"💊 使用了{mi['name']}。"]
                if actual_drop > 0:
                    parts.append(f"😮‍💨 疲劳降低 {actual_drop}（当前 {user['fatigue']}）。")
                if relieved:
                    parts.append(f"🩹 缓解症状：{', '.join(relieved)}。")
                msg = "".join(parts)
                if random.random() < mi.get("addiction_chance", 0.1):
                    user.setdefault("diseases", {})["addiction"] = {"severity": 1, "since_ts": int(time.time())}
                    msg += "\n⚠️ 警告：出现药物依赖！你患上了【药物成瘾】，请尽快去医院戒毒！"
                return msg, True, None
            return f"💊 使用了{mi['name']}。", True, None
        return "❌ 该道具无法主动使用。", False, None

    async def use_item(self, event: AstrMessageEvent):
        """使用背包中的道具，支持批量：/使用道具 [ID] *数量"""
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法: /使用道具 [道具ID] [*数量]"); return
        iid, cnt, rem = self._parse_item_count(args)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            inv, cb = user.get("inventory", {}), user.get("coins", 0)
            self._ensure_career_profile(user)
            if inv.get(iid, 0) < cnt:
                yield event.plain_result(f"❌ 数量不足！你只有 {inv.get(iid, 0)} 个。"); return
            item = SHOP_ITEMS.get(iid)
            if not item:
                yield event.plain_result("❌ 道具数据错误。"); return
            if err := self._apply_item_use_cost(gid, uid, user, item, cnt):
                yield event.plain_result(err); return
            if self._is_illegal_item(iid):
                yield event.plain_result("⚠️ 违禁品需要使用专用指令：/使用违禁品 [ID]\n📌 提示：违禁品具有高风险，请谨慎操作。"); return
            msg, consumed, ctip = self._use_item_effect(event, gid, uid, user, iid, item, cnt, rem)
            if consumed:
                inv[iid] -= cnt
                if inv[iid] <= 0:
                    del inv[iid]
                rate = ITEM_DISEASE_RISK_ITEMS.get(iid, 0) * self._cfg_float("hospital_item_disease_mult", 1.0)
                if rate > 0 and (dn := self._try_trigger_disease(gid, uid, user, rate, f"use_item_{iid}")):
                    msg = msg.rstrip() + f"\n🤒 使用道具后身体不适，患上了{dn}！请及时就医。"
                self._save_user_data(gid, uid, user)
            if (ca := user.get("coins", 0)) != cb:
                msg = msg.rstrip() + f"\n{self._format_amount_change(cb, ca, '💵 余额')}"
            if ctip:
                msg = msg.rstrip() + f"\n{ctip}"
            yield event.plain_result(msg)

    async def hospital(self, event: AstrMessageEvent):
        """查看医院信息或进行治疗"""
        if not self._hospital_enabled():
            yield event.plain_result("🏥 医院系统未开启。"); return
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        tid = self._extract_target(event)
        if tid and tid != uid:
            async with self._sorted_pair_locks(gid, uid, tid):
                healer, patient = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
                self._ensure_career_profile(healer)
                pdiseases = patient.get("diseases", {})
                d_tokens = [a.lower() for a in args if a.lower() not in ("治疗", "挂号", "看病") and not a.isdigit()]
                did = None
                if d_tokens:
                    darg = d_tokens[0]
                    did = _DISEASE_ALIASES.get(darg) or (darg if darg in DISEASES else None)
                    if not did or did not in DISEASES:
                        yield event.plain_result("❌ 未知疾病，可选：感冒、发烧、骨折、成瘾、流血"); return
                tn = patient.get("nickname") or await self._fetch_nickname(event, tid)
                if not pdiseases:
                    yield event.plain_result(f"✅ {tn} 很健康，无需治疗。"); return
                if did and did not in pdiseases:
                    yield event.plain_result(f"✅ {tn} 没有{DISEASES[did]['name']}，无需治疗。"); return
                if not did:
                    did = next(iter(pdiseases))
                cost = self._calc_disease_cost(did, pdiseases[did])
                heff, cid = self._get_career_effects(healer), (healer.get("career") or {}).get("id", "unemployed")
                has_ins, ins_type = self._has_active_insurance(patient)
                ins_mult = 0.4 if (has_ins and ins_type == "ppo") else (0.7 if (has_ins and ins_type == "hmo") else 1.0)
                if cost > 0:
                    cost = max(0, int(int(cost * ins_mult) * (1.0 - heff.get("doctor_treat_discount", 0.0))))
                pcb = int(patient.get("coins", 0) or 0)
                paid = min(pcb, cost)
                patient["coins"] = max(0, pcb - paid)
                self._cure_disease(patient, did)
                hcb = int(healer.get("coins", 0) or 0)
                share = 0
                if cid == "doctor" and float(heff.get("heal_fee_share", 0.0) or 0.0) > 0 and cost > 0:
                    share = int(cost * float(heff.get("heal_fee_share", 0.0) or 0.0))
                    if share > 0:
                        healer["coins"] = hcb + share
                rtip = None
                if cid == "doctor":
                    self._inc_career_task_progress(healer, "heal_count")
                    rtip = self._gain_career_resource(healer, "doctor", 4)
                ctip = self._gain_career_exp(gid, uid, healer, 30, "heal")
                self._save_user_data(gid, tid, patient)
                self._save_user_data(gid, uid, healer)
                lines = [f"✅ 已为 {tn} 完成{DISEASES[did]['name']}治疗！", f"💸 诊费：{cost} 金币（实扣 {paid}）"]
                if share > 0:
                    lines.append(f"🩺 账单大师医疗费分成 +{share} 金币！")
                self._finish_career_lines(lines, healer, "heal", ctip, rtip)
                yield event.plain_result("\n".join(lines))
                return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            diseases = user.get("diseases", {})
            if not args:
                lines = ["🏥 【美式医疗中心】", "挂号费高昂，请准备好钱包。", "-" * 20]
                lines.extend(["📋 你的病情：", *self._format_disease_lines(diseases), "-" * 20, "💡 用法：/医院 治疗 [疾病名] 或 /医院 感冒/发烧/骨折/成瘾"] if diseases else ["✅ 你目前很健康！"])
                lines.extend(["-" * 20, "可治疗疾病：感冒、发烧、骨折、成瘾、流血"])
                yield event.plain_result("\n".join(lines)); return
            cmd = args[0].lower()
            if cmd in ("治疗", "挂号", "看病"):
                if len(args) < 2:
                    yield event.plain_result("❌ 用法：/医院 治疗 [感冒/发烧/骨折/成瘾]"); return
                darg = args[1]
            else:
                darg = cmd
            did = _DISEASE_ALIASES.get(darg) or (darg if darg in DISEASES else None)
            if not did or did not in DISEASES:
                yield event.plain_result("❌ 未知疾病，可选：感冒、发烧、骨折、成瘾、流血"); return
            if did not in diseases:
                yield event.plain_result(f"✅ 你没有{DISEASES[did]['name']}，无需治疗。"); return
            cost = self._calc_disease_cost(did, diseases[did])
            eff, cid = self._get_career_effects(user), (user.get("career") or {}).get("id", "unemployed")
            smods = self._get_career_status_modifiers(user, cid, "heal")
            has_ins, ins_type = self._has_active_insurance(user)
            ins_mult = 0.4 if (has_ins and ins_type == "ppo") else (0.7 if (has_ins and ins_type == "hmo") else 1.0)
            if cost > 0:
                cost = max(0, int(int(int(int(cost * ins_mult) * (1.0 - eff.get("medical_cost_reduce", 0.0))) * (1.0 - eff.get("doctor_treat_discount", 0.0))) * smods.get("cost_mult", 1.0)))
            cb = user.get("coins", 0)
            if cb < cost and cost > 0:
                debt_add = cost - cb
                user["coins"] = 0
                user["medical_debt"] = int(user.get("medical_debt", 0) or 0) + debt_add
                self._cure_disease(user, did)
                self._inc_career_task_progress(user, "heal_count")
                drew = self._inc_daily_task_progress(gid, uid, user, "daily_heal_count", 1)
                ctip = self._gain_career_exp(gid, uid, user, 30, "heal")
                rtip = self._gain_career_resource(user, "medical_bankrupt" if cid == "medical_bankrupt" else "doctor", 4)
                unlocked = []
                if user["coins"] == 0 and user["medical_debt"] >= 10000:
                    st = user.setdefault("achievement_stats", {})
                    st["medical_bankrupt"] = int(st.get("medical_bankrupt", 0) or 0) + 1
                    unlocked = self._check_hidden_career_unlock(user, gid, uid)
                self._save_user_data(gid, uid, user)
                lines = [
                    f"✅ 已在医院完成{DISEASES[did]['name']}治疗！",
                    f"💸 医疗费：{cost} 金币（余额不足，新增医疗欠债 +{debt_add}，当前欠债 {user['medical_debt']}）",
                    self._format_amount_change(cb, user["coins"], "💵 余额"),
                ]
                if unlocked:
                    lines.append(f"🔓 隐藏职业已解锁：{', '.join(HIDDEN_CAREERS.get(x, {}).get('name', x) for x in unlocked)}")
                self._finish_career_lines(lines, user, "heal", ctip, rtip)
                lines.extend(drew)
                yield event.plain_result("\n".join(lines)); return
            user["coins"] -= cost
            if (reb := int(cost * eff.get("doctor_treat_refund", 0.0)) + int(cost * smods.get("refund_bonus", 0.0))) > 0:
                user["coins"] += reb
            self._cure_disease(user, did); self._inc_career_task_progress(user, "heal_count")
            drew = self._inc_daily_task_progress(gid, uid, user, "daily_heal_count", 1)
            ctip = self._gain_career_exp(gid, uid, user, 30, "heal")
            rtip = self._gain_career_resource(user, "medical_bankrupt" if cid == "medical_bankrupt" else "doctor", 4)
            self._save_user_data(gid, uid, user)
            lines = [f"✅ 已在医院完成{DISEASES[did]['name']}治疗！", f"💸 医疗费：{cost} 金币", self._format_amount_change(cb, user["coins"], "💵 余额")]
            self._finish_career_lines(lines, user, "heal", ctip, rtip)
            lines.extend(drew)
            yield event.plain_result("\n".join(lines))

    async def my_health(self, event: AstrMessageEvent):
        """查看自己或宠物的病情"""
        if not self._hospital_enabled():
            yield event.plain_result("🏥 医院系统未开启。"); return
        gid, uid = self._event_ctx(event); tid = self._extract_target(event)
        if tid and tid != uid:
            if tid not in self._get_user_data(gid, uid).get("pets", []):
                yield event.plain_result("❌ 该宠物不在你的列表中。"); return
            td = self._get_user_data(gid, tid); tn = td.get("nickname") or await self._fetch_nickname(event, tid)
        else:
            td = self._get_user_data(gid, uid); tn = td.get("nickname") or "你"
        dis = td.get("diseases", {})
        yield event.plain_result(f"✅ {tn} 很健康！" if not dis else "\n".join([f"📋 【{tn} 的病情】", *self._format_disease_lines(dis, show_block=True), "-" * 20, "💡 使用 /医院 治疗 [疾病] 前往医院治疗"]))

    async def treat_pet(self, event: AstrMessageEvent):
        """带宠物去医院治疗"""
        if not self._hospital_enabled():
            yield event.plain_result("🏥 医院系统未开启。"); return
        gid, uid = self._event_ctx(event); tid = self._extract_target(event)
        if not tid:
            yield event.plain_result("❌ 请 @宠物 指定要治疗的宠物。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if tid not in user.get("pets", []):
                yield event.plain_result("❌ 该宠物不在你的列表中。"); return
            td = self._get_user_data(gid, tid); tn = td.get("nickname") or await self._fetch_nickname(event, tid)
            pdis = td.get("diseases", {})
            fid = td.get("evolution_form", "")
            is_dark = fid in PET_DARK_FORM_IDS
            corr = int(td.get("evolution_corruption", 0) or 0)
            if not pdis and not is_dark and corr <= 0:
                yield event.plain_result(f"✅ {tn} 很健康，无需治疗。"); return
            cost = sum(self._calc_disease_cost(d, info) for d, info in pdis.items()) if pdis else 0
            eff = self._get_career_effects(user)
            smods = self._get_career_status_modifiers(user, (user.get("career") or {}).get("id", "unemployed"), "heal")
            has_ins, ins_type = self._has_active_insurance(user)
            pet_ins_mult = 0.4 if (has_ins and ins_type == "ppo") else 1.0
            if cost > 0:
                cost = max(0, int(int(int(cost * pet_ins_mult) * (1.0 - eff.get("doctor_pet_treat_discount", 0.0))) * smods.get("cost_mult", 1.0)))
            purify_cost = 0
            if is_dark or corr > 0:
                purify_cost = int(2000 * pet_ins_mult)
            total_cost = cost + purify_cost
            cb = user.get("coins", 0)
            if cb < total_cost:
                yield event.plain_result(f"❌ 治疗 {tn} 需要 {total_cost} 金币，余额不足。"); return
            cured = [DISEASES.get(d, {}).get("name", d) for d in list(pdis) if self._cure_disease(td, d) or True]
            user["coins"] -= total_cost
            if (reb := int(total_cost * eff.get("doctor_treat_refund", 0.0)) + int(total_cost * smods.get("refund_bonus", 0.0))) > 0:
                user["coins"] += reb
            purify_notes = []
            if is_dark or corr > 0:
                td["evolution_corruption"] = 0
                td["evolution_fail_streak"] = 0
                td["evolution_fail_count"] = 0
                if is_dark:
                    fc = self._get_evolution_form_config(fid)
                    stage = (fc[0] if isinstance(fc, tuple) and fc else (fc.get("stage") if isinstance(fc, dict) else None)) or td.get("evolution_stage", "普通")
                    norm_forms = [f["id"] for f in PET_EVOLUTION_FORMS.get(stage, []) if f["id"] not in PET_DARK_FORM_IDS]
                    td["evolution_form"] = norm_forms[0] if norm_forms else ""
                    self._sync_pet_evolution_state(td)
                    self._unlock_pet_achievement(td, "light_return")
                td["purify_count"] = int(td.get("purify_count", 0) or 0) + 1
                self._unlock_pet_achievement(td, "purify_once")
                if td["purify_count"] >= 3:
                    self._unlock_pet_achievement(td, "purify_master")
                purify_notes.append("✨ 已完成心理净化疗程（侵蚀清零" + ("，回归正常进化路线" if is_dark else "") + "）")
            ctip = self._gain_career_exp(gid, uid, user, 24 + len(cured) * 8 + (16 if purify_notes else 0), "heal")
            rtip = self._gain_career_resource(user, "doctor", max(4, len(cured) * 2 + (3 if purify_notes else 0)))
            self._save_user_data(gid, uid, user); self._save_user_data(gid, tid, td)
            head_txt = f"✅ 已带 {tn} 完成治疗！" + (f"治愈：{', '.join(cured)}" if cured else "") + (f"{'；' if cured else ''}{'；'.join(purify_notes)}" if purify_notes else "")
            lines = [head_txt, f"💸 医疗费：{total_cost} 金币" + (f"（返现 {reb}）" if reb > 0 else ""), self._format_amount_change(cb, user["coins"], "💵 余额")]
            yield event.plain_result(self._finish_career_lines(lines, user, "heal", ctip, rtip))

    async def medical_repay(self, event: AstrMessageEvent):
        """偿还医疗债务：/还医疗债 [金额]，不填则还清"""
        gid, uid = self._event_ctx(event)
        if self._get_user_data(gid, uid).get("medical_debt", 0) <= 0:
            yield event.plain_result("✅ 你当前没有医疗债务。"); return
        amt = self._extract_amount(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); self._settle_all_loans(user)
            debt = user.get("medical_debt", 0)
            if debt <= 0:
                self._save_user_data(gid, uid, user); yield event.plain_result("✅ 你当前没有医疗债务。"); return
            amt = min(debt if (amt is None or amt <= 0) else amt, debt)
            if user.get("coins", 0) < amt:
                yield event.plain_result(f"❌ 余额不足，需还 {amt} 金币。"); return
            cid = (user.get("career") or {}).get("id", "unemployed")
            extra = max(0, int(amt * self._get_career_status_modifiers(user, cid, "bank").get("debt_pay_bonus", 0.0)))
            user["coins"] -= amt; user["medical_debt"] = max(0, debt - amt - extra); rem = user["medical_debt"]
            rtip = self._gain_career_resource(user, "medical_bankrupt", max(1, amt // 200))
            self._save_user_data(gid, uid, user)
        lines = [f"✅ 已还医疗债务 {amt} 金币。剩余债务：{rem}"]
        if extra > 0: lines.append(f"📉 生存余裕额外抵扣 {extra} 金币债务。")
        if rtip: lines.append(rtip)
        if fl := self._get_career_status_flavor(user, cid, "bank"): lines.append(f"🎴 {fl}")
        yield event.plain_result("\n".join(lines))

    async def daily_tasks_view(self, event: AstrMessageEvent):
        """查看当日日常任务及进度"""
        gid, uid = self._event_ctx(event)
        if not self._cfg("daily_task_enabled", True):
            yield event.plain_result("📅 日常任务功能未开启。"); return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            dt = self._ensure_daily_tasks(self._get_user_data(gid, uid))
        tasks, prog = dt.get("tasks", []), dt.get("progress", {})
        lines = [f"【📋 日常任务】{dt.get('date', '')}", ""]
        if not tasks:
            lines.append("今日暂无任务，明天再来吧！")
        else:
            for i, t in enumerate(tasks, 1):
                cur, tgt = prog.get(t.get("progress_type", ""), 0), t.get("target", 0)
                lines.append(f"{'✅' if (t.get('completed') or cur >= tgt) else '🔄'} {i}. {t.get('desc', '')} ({cur}/{tgt}) — 奖励 {t.get('reward_coins', 0)} 金币")
        lines.extend(["", "💡 完成任意任务即可领取奖励，次日自动刷新。"])
        yield event.plain_result("\n".join(lines))

    async def daily_checkin(self, event: AstrMessageEvent):
        """每日签到领取奖励"""
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); cb = user.get("coins", 0)
            ic, ilines = self._settle_idle_rewards(gid, uid, user)
            now = int(time.time())
            if datetime.fromtimestamp(user.get("last_checkin", 0)).date() == datetime.fromtimestamp(now).date():
                if ic:
                    self._save_user_data(gid, uid, user)
                    yield event.plain_result("📅 今天已签到；已为你补充挂机结算。\n" + "\n".join(ilines))
                else:
                    yield event.plain_result("📅 今天已经签到过了，明天再来吧！\n" + "\n".join(ilines))
                return
            cmult = self._get_club_bonuses(gid, user).get("checkin_mult", 0.0)
            raw = int(random.randint(200, 500) * (1.0 + cmult))
            coins, rlines = self._apply_income_loan_repay(gid, uid, user, raw)
            user["coins"] += coins; user["last_checkin"] = now
            crews = self._inc_daily_task_progress(gid, uid, user, "daily_checkin_count", 1)
            ctag = f"（含社团加成 +{int(cmult * 100)}%）" if cmult > 0 else ""
            lines = [f"✅ 签到成功！\n💰 获得金币：{coins}{ctag}" + (f"（其中 {raw - coins} 已自动还贷）" if coins < raw else "")]
            if ic: lines.extend(["", *ilines])
            lines.extend(rlines); lines.extend(crews)
            if random.random() < 0.2:
                iid = random.choice(CHECKIN_SAFE_DROP_ITEM_IDS); it = SHOP_ITEMS[iid]
                inv = user.setdefault("inventory", {}); inv[iid] = inv.get(iid, 0) + 1
                lines.append(f"🎁 幸运爆棚！额外获得：{it['icon']} {it['name']} x1")
            if gtip := self._settle_illegal_software(gid, uid, user):
                lines.append(gtip)
            if (user.get("career") or {}).get("id") == "beggar_king":
                if rtip := self._gain_career_resource(user, "beggar_king", max(2, raw // 150)): lines.append(rtip)
                if fl := self._get_career_status_flavor(user, "beggar_king", "work"): lines.append(f"🎴 {fl}")
            if user.get("pets"):
                lp = random.choice(user.get("pets", [])); bond = self._change_bond(user, lp, 1)
                pet = self._get_user_data(gid, lp); pet["pet_mood"] = random.choice(["excited", "chill", "showoff"])
                self._record_pet_event(pet, f"签到日贴贴，羁绊来到 {bond}/100", event_type="daily")
                self._save_user_data(gid, lp, pet)
                lines.extend(self._inc_pet_commission_progress(gid, uid, user, "pet_social_count", 1))
                lines.append(f"🐾 今天有宠物来贴贴，羁绊小涨到 {bond}/100")
            lines.append(self._format_amount_change(cb, user["coins"], "💵 余额"))
            self._save_user_data(gid, uid, user)
            self._update_club_contrib(gid, uid, 1)
            yield event.plain_result("\n".join(lines))

    async def pet_commissions_view(self, event: AstrMessageEvent):
        """查看每日宠物委托。"""
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            dc = self._ensure_daily_commissions(self._get_user_data(gid, uid))
            prog = dc.get("progress", {})
            lines = [f"📮【宠物委托】{dc.get('date', '')}", ""] + [
                f"{'✅' if t.get('completed') else '📝'} {i}. {t.get('desc', '')} ({prog.get(t.get('progress_type', ''), 0)}/{t.get('target', 0)}) 奖励 {t.get('reward_coins', 0)} 金币"
                for i, t in enumerate(dc.get("tasks", []), 1)
            ]
            yield event.plain_result("\n".join(lines))

    async def pet_contest(self, event: AstrMessageEvent):
        """报名、查看、投票宠物比赛。"""
        gid, uid = self._event_ctx(event)
        args = self._extract_command_args(event)
        sub, tid = (args[0] if args else "查看"), self._extract_target(event)
        smsg, contest = self._settle_pet_contest_if_needed(gid), self._get_pet_contest_state(gid)
        ctype = contest.get("type", "选美")
        if sub in ("战报", "历史"):
            hist = self._get_pet_contest_history(gid)
            lines = ["📰【宠物比赛战报】", ""] + ([smsg, ""] if smsg else [])
            if not hist:
                lines.append("暂无历史战报，等今天比赛结算后再来看吧。")
            else:
                for i, it in enumerate(hist[:5], 1):
                    lines.extend([f"{i}. {it.get('date', '')} | {it.get('type', '')} | 冠军 {it.get('winner_name', '')}", *(f"   - {p}" for p in it.get("podium", [])[:3]), ""])
            yield event.plain_result("\n".join(lines).rstrip()); return
        if sub in ("查看", "状态"):
            lines = [f"🎪【今日宠物比赛】{PET_CONTEST_TYPES.get(ctype, {}).get('name', ctype)}", f"📅 日期：{contest.get('date', '')}", ""] + ([smsg, ""] if smsg else [])
            entries = contest.get("entries", {})
            if not entries:
                lines.append("暂无报名。使用 /宠物比赛 报名 @宠物")
            else:
                for i, (pid, info) in enumerate(sorted(entries.items(), key=lambda x: x[1].get("score", 0), reverse=True)[:10], 1):
                    pet = self._get_user_data(gid, pid)
                    own = self._get_user_data(gid, info["owner_id"]) if info.get("owner_id") else None
                    title = self._get_pet_display_title(pet, own, pid) if own else self._get_pet_display_title(pet)
                    lines.append(f"{i}. {pet.get('nickname') or pid} [{title}] 分数 {info.get('score', 0)} | 票数 {info.get('votes', 0)}")
            yield event.plain_result("\n".join(lines)); return
        if sub == "报名":
            if not tid: yield event.plain_result("❌ 用法：/宠物比赛 报名 @宠物"); return
            async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
                user = self._get_user_data(gid, uid)
                if tid not in user.get("pets", []): yield event.plain_result("❌ 只能让自己的宠物报名。"); return
                if tid in contest.setdefault("entries", {}):
                    yield event.plain_result("❌ 该宠物今天已经报名参赛，无需重复报名。"); return
                score = self._calc_pet_contest_score(gid, user, tid, ctype)
                contest.setdefault("entries", {})[tid] = {"owner_id": uid, "score": score, "votes": 0}
                rews = self._inc_pet_commission_progress(gid, uid, user, "pet_contest_count", 1)
                self._update_club_contrib(gid, uid, 4)
                pet = self._get_user_data(gid, tid)
                shifted = self._grow_pet_specialty(pet, "collector", 2)
                self._record_pet_story(pet, "登上舞台")
                self._record_pet_event(pet, f"报名参加 {ctype} 比赛，初始分 {score}", event_type="contest")
                self._save_user_data(gid, tid, pet); self._save_user_data(gid, uid, user); self._mark_dirty()
                extra = ("\n" + "\n".join(rews) if rews else "") + (f"\n🎯 专精偏移：它逐渐转向了【{shifted}】" if shifted else "")
                yield event.plain_result(f"🎟️ 报名成功！当前比赛：{ctype}\n初始分数：{score}{extra}")
            return
        if sub == "投票":
            if not tid: yield event.plain_result("❌ 用法：/宠物比赛 投票 @宠物"); return
            votes, tkey = contest.setdefault("votes", {}), f"{contest.get('date', '')}:{uid}"
            if votes.get(tkey): yield event.plain_result("❌ 你今天已经投过票了。"); return
            entries = contest.setdefault("entries", {})
            if tid not in entries: yield event.plain_result("❌ 该宠物今天没有参赛。"); return
            entries[tid]["votes"] = int(entries[tid].get("votes", 0)) + 1
            entries[tid]["score"] = int(entries[tid].get("score", 0)) + 6
            votes[tkey] = True; self._mark_dirty()
            yield event.plain_result("🗳️ 投票成功，已为TA增加人气。"); return
        yield event.plain_result("❌ 用法：/宠物比赛 [查看|战报|报名 @宠物|投票 @宠物]")

    async def pet_club(self, event: AstrMessageEvent):
        """社团系统：等级加成、岗位效果与周榜分红。"""
        gid, uid = self._event_ctx(event); args = self._extract_command_args(event)
        sub = args[0] if args else "查看"
        clubs, weekly = self._get_clubs(gid), self._refresh_club_weekly_state(gid)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if sub in ("创建", "加入"):
                if len(args) < 2: yield event.plain_result(f"❌ 用法：/社团 {sub} 名称"); return
                if user.get("club_id"): yield event.plain_result("❌ 你已经在社团里了。"); return
                cname = " ".join(args[1:]).strip()
                if sub == "创建":
                    cname, cid = cname[:16], f"club_{uid}"
                    clubs[cid] = {"name": cname, "leader_id": uid, "weekly_contrib": 0, "members": {uid: {"role": "团长", "contrib": 0}}}
                    user["club_id"], user["club_role"], reply = cid, "团长", f"🎉 社团 {cname} 创建成功！作为团长，你已获得挂机 +5% 与打工 +3% 社团加成。"
                else:
                    match = next(((k, v) for k, v in clubs.items() if v.get("name") == cname), None)
                    if not match: yield event.plain_result("❌ 没找到这个社团。"); return
                    cid, info = match
                    info.setdefault("members", {})[uid] = {"role": "成员", "contrib": 0}
                    user["club_id"], user["club_role"], reply = cid, "成员", f"🤝 已加入社团 {info.get('name', cid)}！积累周贡献提升社团等级，或请团长用 /社团管理 任命 岗位。"
                self._save_user_data(gid, uid, user); self._mark_dirty()
                yield event.plain_result(reply); return
            if sub in ("查看", "列表"):
                ltop = next((x for x in (weekly.get("last_rank") or []) if isinstance(x, dict)), None)
                if user.get("club_id") and user["club_id"] in clubs:
                    info = clubs[user["club_id"]]
                    wc = int(info.get("weekly_contrib", 0) or 0)
                    clv, clv_name, _, _ = self._get_club_level_info(wc)
                    lines = [
                        f"🏷️【我的社团】{info.get('name', '')}（Lv.{clv} {clv_name}）",
                        f"👑 身份：{user.get('club_role', '成员')} | 个人周贡献：{user.get('club_contrib', 0)} | 社团周贡献：{wc}",
                        f"✨ 生效加成：{self._format_club_bonus_summary(gid, user)}",
                        f"🗓️ 赛季周：{weekly.get('week', '')}（周榜前3活跃成员分红：1500/800/400 金币）",
                        "",
                    ]
                    if ltop: lines.extend([f"🏆 上周冠军社团：{ltop.get('name', '')} ({ltop.get('weekly_contrib', 0)})", ""])
                    ranked = sorted(((u, m) for u, m in self._normalize_club_members(info).items() if isinstance(m, dict)), key=lambda x: int(x[1].get("contrib", 0) or 0), reverse=True)
                    lines.extend(f"{i}. {u[-4:]} | {m.get('role', '成员')} | 贡献 {m.get('contrib', 0)}" for i, (u, m) in enumerate(ranked[:8], 1))
                    yield event.plain_result("\n".join(lines)); return
                if not clubs: yield event.plain_result("📭 本群还没有社团。使用 /社团 创建 名称"); return
                lines = ["🏟️【社团列表】", f"🗓️ 当前周：{weekly.get('week', '')}（周榜前3活跃成员分红：1500/800/400 金币）"] + ([f"🏆 上周冠军：{ltop.get('name', '')} | 周贡献 {ltop.get('weekly_contrib', 0)}"] if ltop else []) + [""]
                ranked = sorted((v for v in clubs.values() if isinstance(v, dict)), key=lambda x: int(x.get("weekly_contrib", 0) or 0), reverse=True)
                lines.extend(f"{i}. {v.get('name', '')} (Lv.{self._get_club_level_info(int(v.get('weekly_contrib', 0) or 0))[0]}) | 成员 {len(v.get('members', {}))} | 周贡献 {v.get('weekly_contrib', 0)}" for i, v in enumerate(ranked[:10], 1))
                yield event.plain_result("\n".join(lines)); return
        yield event.plain_result("❌ 用法：/社团 [查看|列表|创建 名称|加入 名称]")

    async def pet_club_manage(self, event: AstrMessageEvent):
        """管理社团：退出、踢人、任命岗位、移交团长、解散。"""
        gid, uid = self._event_ctx(event); args = self._extract_command_args(event)
        sub, clubs = (args[0] if args else ""), self._get_clubs(gid)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid); cid = user.get("club_id", "")
            if not cid or cid not in clubs: yield event.plain_result("❌ 你当前不在社团里。"); return
            info = clubs[cid]; is_leader, members = info.get("leader_id") == uid, info.get("members", {})
            if sub == "退出":
                if is_leader: yield event.plain_result("❌ 团长不能直接退出，请先解散或移交。"); return
                members.pop(uid, None); self._clear_club_member(user); self._save_user_data(gid, uid, user); self._mark_dirty()
                yield event.plain_result(f"👋 已退出社团 {info.get('name', cid)}"); return
            if sub == "解散":
                if not is_leader: yield event.plain_result("❌ 只有团长可以解散社团。"); return
                cname = info.get("name", cid)
                for mu_id in list(members):
                    mu = self._get_user_data(gid, mu_id); self._clear_club_member(mu); self._save_user_data(gid, mu_id, mu)
                clubs.pop(cid, None); self._mark_dirty()
                yield event.plain_result(f"🫥 社团 {cname} 已解散。"); return
            if sub in ("移交", "踢人", "任命"):
                if not is_leader:
                    lbl = {"移交": "移交社团", "踢人": "踢人", "任命": "任命岗位"}[sub]
                    yield event.plain_result(f"❌ 只有团长可以{lbl}。"); return
                tuid = self._extract_target(event)
                if sub == "任命":
                    role = args[-1].strip() if len(args) >= 2 else ""
                    if role not in _CLUB_ROLES: yield event.plain_result("❌ 用法：/社团管理 任命 @成员 [门面|打手|吉祥物|经纪宠]"); return
                    if not tuid or tuid not in members: yield event.plain_result("❌ 对方不在你的社团里。"); return
                    members[tuid]["role"] = role; tu = self._get_user_data(gid, tuid); tu["club_role"] = role
                    self._save_user_data(gid, tuid, tu); self._mark_dirty()
                    yield event.plain_result(f"🎖️ 已任命 {tuid[-4:]} 为 {role}（{self._format_club_bonus_summary(gid, tu)}）"); return
                if not tuid or tuid not in members: yield event.plain_result(f"❌ 用法：/社团管理 {sub} @成员"); return
                if tuid == uid: yield event.plain_result("❌ 你已经是团长了。" if sub == "移交" else "❌ 不能把自己踢出去。"); return
                tu = self._get_user_data(gid, tuid)
                if sub == "移交":
                    info["leader_id"] = tuid; members[uid]["role"], members[tuid]["role"] = "成员", "团长"
                    user["club_role"], tu["club_role"] = "成员", "团长"
                    self._save_user_data(gid, uid, user); self._save_user_data(gid, tuid, tu); self._mark_dirty()
                    yield event.plain_result(f"👑 已将团长移交给 {tuid[-4:]}"); return
                members.pop(tuid, None); self._clear_club_member(tu); self._save_user_data(gid, tuid, tu); self._mark_dirty()
                yield event.plain_result("✅ 已将目标移出社团。"); return
        yield event.plain_result("❌ 用法：/社团管理 [退出|踢人 @成员|任命 @成员 岗位|移交 @成员|解散]")
