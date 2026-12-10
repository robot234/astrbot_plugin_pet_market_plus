"""Domain commands mixin: banking, loans, personal lending, debt view, and transfers."""
from datetime import datetime
import re
import time
from typing import Dict, Optional

from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At

from ..runtime_bridge import session_lock_manager

_RE_RATE = re.compile(r"\b(\d+(?:\.\d+)?)\b")


class BankingMixin:
    def _jailed_msg(self, gid: str, uid: str, custom: str = "") -> Optional[str]:
        jailed, rem = self._check_jailed(gid, uid)
        if not jailed:
            return None
        return custom or f"🔒 你还在监狱中，剩余 {rem//3600}小时{(rem%3600)//60}分钟。"

    async def bank_info(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            self._update_loan_interest(user)
            if await self._check_and_liquidate(event, gid, uid, user):
                return
            self._save_user_data(gid, uid, user)
            bank, level, coins, loan = user.get("bank", 0), user.get("bank_level", 1), user.get("coins", 0), user.get("loan_amount", 0)
            limit, next_cost = self._get_bank_limit(level), self._get_upgrade_cost(level)
            rate = self.config.get("bank_interest_rate", 0.004)
            now = int(time.time())
            max_h = int(self.config.get("bank_max_interest_time", 24))
            hours = min(max(0, (now - min(int(user.get("last_interest_time", now)), now)) // 3600), max_h)
            pot = self._calculate_compound_interest(bank, rate, hours) if bank > 0 else 0
            lines = [
                f"【🏦 银行信息】\n💵 当前现金：{coins} 金币\n💰 当前存款：{bank} 金币\n⭐ 信用等级：Lv.{level}\n📦 存储上限：{limit} 金币\n"
                f"📈 每小时利息：{rate * 100}%（复利）\n"
                f"💵 可领利息：{pot} 金币\n⬆️ 下次升级费用：{next_cost} 金币"
            ]
            if loan > 0:
                lrate = self.config.get("loan_interest_rate", 0.05)
                lines.append(f"\n----------------------\n【💸 贷款详情】\n当前欠款：{loan} / {self._get_loan_limit(level)} 金币\n  (其中本金: {user.get('loan_principal', 0)})")
                if user.get("loan_interest_frozen", False):
                    lines.append("❄️ 状态：坏账，利息已冻结")
                else:
                    lines.append(f"📉 贷款利率：{lrate * 100}%/小时")
                lines.append("👉 你可以继续用 /还款 [金额] 压低欠款，或用 /查看债务 查看其他债务来源。")
            else:
                lines.extend(["", "👉 资金调度：/存款 [金额] /取款 [金额]", "👉 想提高上限可用 /升级信用，想领利息可用 /领取利息。"])
            if bank > 0 and pot > 0:
                lines.append("👉 当前已有可领利息，可直接使用 /领取利息。")
            yield event.plain_result("".join(lines))

    async def upgrade_bank(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if (jmsg := self._jailed_msg(gid, uid)):
            yield event.plain_result(jmsg)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            if (loan := user.get("loan_amount", 0)) > 0:
                yield event.plain_result(f"❌ 你还有 {loan} 金币的未清欠款，必须先还清贷款才能升级信用等级！\n💡 提示：使用 /还款 来偿还贷款。")
                return
            level = user.get("bank_level", 1)
            cost = self._get_upgrade_cost(level)
            if user.get("coins", 0) < cost:
                yield event.plain_result(f"❌ 升级需要 {cost} 金币，你的余额不足。")
                return
            before = user.get("coins", 0)
            user["coins"], user["bank_level"] = before - cost, level + 1
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"✅ 升级成功！信用等级提升至 Lv.{user['bank_level']}\n📦 新存储上限：{self._get_bank_limit(user['bank_level'])} 金币\n💰 消耗 {cost} 金币\n{self._format_amount_change(before, user['coins'], '💵 余额')}")

    async def bank_interest_rate(self, event: AstrMessageEvent):
        rate, mh = self.config.get("bank_interest_rate", 0.004), self.config.get("bank_max_interest_time", 24)
        yield event.plain_result(f"【💹 银行利息说明】\n📈 每小时利率：{rate * 100:.2f}%\n🔄 计息方式：复利\n⏰ 最大计息时间：{mh} 小时\n\n示例：存款1000金币，{mh}小时后：\n利息 = 1000 × ({1 + rate:.4f})^{mh} - 1000 ≈ {self._calculate_compound_interest(1000, rate, mh)} 金币")

    async def collect_interest(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            bank = user.get("bank", 0)
            if bank == 0:
                yield event.plain_result("❌ 你没有银行存款，无法领取利息。")
                return
            now = int(time.time())
            last_interest = min(int(user.get("last_interest_time", now)), now)
            max_hours = int(self.config.get("bank_max_interest_time", 24))
            elapsed_hours = max(0, (now - last_interest) // 3600)
            hours = min(elapsed_hours, max_hours)
            if hours < 1:
                yield event.plain_result("❌ 暂无利息可领取（至少需要1小时）。")
                return
            interest = self._calculate_compound_interest(bank, self.config.get("bank_interest_rate", 0.004), hours)
            user["last_interest_time"] = now if elapsed_hours > max_hours else last_interest + hours * 3600
            before = user.get("coins", 0)
            user["coins"] = before + interest
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"✅ 成功领取利息 {interest} 金币到余额。\n⏰ 计息时长：{hours} 小时\n{self._format_amount_change(before, user['coins'], '💵 余额')}\n🏦 当前存款：{user['bank']} 金币")

    async def _bank_cash_move(self, event: AstrMessageEvent, is_deposit: bool):
        gid, uid = self._event_ctx(event)
        amount = self._extract_amount(event)
        if (jmsg := self._jailed_msg(gid, uid)):
            yield event.plain_result(jmsg)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            lv, cur_bank = user.get("bank_level", 1), user.get("bank", 0)
            limit = self._get_bank_limit(lv)
            if not amount or amount <= 0:
                bline = f"🏦 存款：{cur_bank}/{limit} 金币 (Lv.{lv})\n💡 用法：/存款 金额" if is_deposit else f"🏦 存款：{cur_bank} 金币 (Lv.{lv})\n💡 用法：/取款 金额"
                yield event.plain_result(f"🏦 当前银行信息\n💵 现金：{user.get('coins', 0)} 金币\n{bline}")
                return
            cb, bb = user.get("coins", 0), cur_bank
            interest = self._settle_bank_interest(user)
            if is_deposit:
                if user.get("coins", 0) < amount:
                    yield event.plain_result("❌ 现金不足。")
                    return
                if cur_bank + amount > limit:
                    yield event.plain_result(f"❌ 存款失败！当前存款 {cur_bank}，上限 {limit}，\n最多还能存 {limit - cur_bank} 金币。\n提示：可使用 /升级信用 提升存储上限。")
                    return
                user["coins"] -= amount
                user["bank"] = cur_bank + amount
            else:
                if cur_bank < amount:
                    yield event.plain_result("❌ 银行存款不足。")
                    return
                user["bank"] = cur_bank - amount
                user["coins"] = user.get("coins", 0) + amount
            self._save_user_data(gid, uid, user)
            imsg = f"💹 已结算利息 {interest} 金币\n" if interest > 0 else ""
            tail = f"\n📦 存储上限：{limit} 金币" if is_deposit else ""
            yield event.plain_result(f"✅ {'存款成功！存入' if is_deposit else '取款成功！取出'} {amount} 金币。\n{imsg}{self._format_amount_change(cb, user['coins'], '💵 余额')}\n{self._format_amount_change(bb, user['bank'], '🏦 存款')}{tail}")

    async def deposit(self, event: AstrMessageEvent):
        async for r in self._bank_cash_move(event, True): yield r

    async def withdraw(self, event: AstrMessageEvent):
        async for r in self._bank_cash_move(event, False): yield r

    async def take_loan(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        amount = self._extract_amount(event)
        if not amount or amount <= 0:
            yield event.plain_result("❌ 请指定有效的贷款金额。用法: /贷款 500")
            return
        if (jmsg := self._jailed_msg(gid, uid, "🔒 你在监狱中，银行拒绝了你的贷款申请。")):
            yield event.plain_result(jmsg)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            self._update_loan_interest(user)
            if await self._check_and_liquidate(event, gid, uid, user):
                return
            limit, cur = self._get_loan_limit(user.get("bank_level", 1)), user.get("loan_amount", 0)
            if cur + amount > limit:
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"❌ 信用额度不足！上限 {limit}，剩余可贷 {max(0, limit - cur)}。")
                return
            before = user.get("coins", 0)
            if user.get("loan_principal", 0) == 0:
                user["loan_borrowed_at"] = int(time.time())
            user["loan_amount"], user["coins"], user["loan_principal"] = cur + amount, before + amount, user.get("loan_principal", 0) + amount
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"✅ 贷款成功！获得 {amount} 金币。\n💸 当前欠款：{user['loan_amount']} (本金 {user['loan_principal']})\n{self._format_amount_change(before, user['coins'], '💵 余额')}\n⚠️ 请按时还款，利息按小时复利计算！")

    async def repay_loan(self, event: AstrMessageEvent, amount: Optional[int] = None):
        gid, uid = self._event_ctx(event)
        if (jmsg := self._jailed_msg(gid, uid, "🔒 监狱里无法办理银行业务。")):
            yield event.plain_result(jmsg)
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            self._update_loan_interest(user)
            if await self._check_and_liquidate(event, gid, uid, user):
                return
            cur, principal = user.get("loan_amount", 0), user.get("loan_principal", 0)
            if cur <= 0:
                user["loan_principal"], user["loan_interest_frozen"] = 0, False
                self._save_user_data(gid, uid, user)
                yield event.plain_result("✅ 你当前没有欠款，无债一身轻！")
                return
            tamt = amount if amount is not None else cur
            if tamt <= 0:
                yield event.plain_result("❌ 还款金额必须大于 0。")
                return
            repay = min(tamt, cur)
            if (coins := user.get("coins", 0)) < repay:
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"❌ 余额不足！需还 {repay}，余额 {coins}。")
                return
            user["coins"], user["loan_amount"] = coins - repay, cur - repay
            if user["loan_amount"] < principal:
                user["loan_principal"] = user["loan_amount"]
            if user["loan_amount"] <= 0:
                user.update(loan_amount=0, loan_principal=0, loan_interest_frozen=False, loan_transfers=[], loan_robberies=[])
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"✅ 还款成功！支付 {repay} 金币。\n💸 剩余欠款：{user['loan_amount']} (本金 {user['loan_principal']})\n{self._format_amount_change(coins, user['coins'], '💵 余额')}")

    def _get_personal_loan_requests(self, group_id: str) -> list:
        gd = self.pet_data.setdefault(group_id, {})
        if not isinstance(gd, dict): gd = self.pet_data[group_id] = {}
        reqs = gd.get("_personal_loan_requests")
        if not isinstance(reqs, list): reqs = gd["_personal_loan_requests"] = []
        elif any(not isinstance(r, dict) for r in reqs): reqs[:] = [r for r in reqs if isinstance(r, dict)]
        return reqs

    def _find_pending_loan_request(self, group_id: str, borrower_id: str, lender_id: str) -> Optional[Dict]:
        for i, r in enumerate(self._get_personal_loan_requests(group_id)):
            if r.get("borrower_id") == borrower_id and r.get("lender_id") == lender_id and r.get("status") == "pending":
                return {**r, "_index": i}
        return None

    def _extract_rate(self, event: AstrMessageEvent) -> Optional[float]:
        ats = {str(c.qq) for c in event.message_obj.message if isinstance(c, At)}
        for tok in _RE_RATE.findall(event.message_str):
            if tok not in ats:
                try:
                    return float(tok)
                except ValueError:
                    pass
        return None

    async def request_personal_loan(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        target_id, amount = self._extract_target_and_amount(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定借贷对象。")
            return
        if target_id == uid:
            yield event.plain_result("❌ 不能向自己借贷。")
            return
        if not amount or amount <= 0:
            yield event.plain_result("❌ 请指定有效金额。用法: /请求借贷 @用户 金额")
            return
        max_amt = int(self.config.get("personal_loan_max_amount", 10000))
        if amount > max_amt:
            yield event.plain_result(f"❌ 个人借贷单笔上限为 {max_amt} 金币。")
            return
        if (jmsg := self._jailed_msg(gid, uid, "🔒 监狱中无法申请借贷。")):
            yield event.plain_result(jmsg)
            return
        if (req := self._find_pending_loan_request(gid, uid, target_id)):
            yield event.plain_result(f"❌ 你已向对方发起过 {req.get('amount', 0)} 金币的借贷请求，请等待对方处理。")
            return
        self._get_personal_loan_requests(gid).append({"borrower_id": uid, "lender_id": target_id, "amount": amount, "status": "pending", "created_at": int(time.time())})
        self._mark_dirty()
        lname = self._get_user_data(gid, target_id).get("nickname") or target_id
        yield event.plain_result(f"📝 借贷请求已发送！\n向 {lname} 请求借贷 {amount} 金币。\n对方使用 /同意借贷 @你 利率 同意（利率 0.1%~3% 由放贷人设置），或 /拒绝借贷 @你 拒绝。")

    async def approve_personal_loan(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        tid, rate = self._extract_target(event), self._extract_rate(event)
        if rate is None:
            yield event.plain_result("❌ 请指定利率。用法: /同意借贷 @用户 利率（0.1~3，如 1 表示 1%）")
            return
        rmin, rmax = float(self.config.get("personal_loan_rate_min", 0.1)), float(self.config.get("personal_loan_rate_max", 3.0))
        if rate < rmin or rate > rmax:
            yield event.plain_result(f"❌ 利率需在 {rmin}%~{rmax}% 之间。")
            return
        if not tid or tid == uid:
            yield event.plain_result("❌ 请使用@或QQ号指定借款人。")
            return
        req = self._find_pending_loan_request(gid, tid, uid)
        if not req:
            yield event.plain_result("❌ 未找到该用户向你发起的待处理借贷请求。")
            return
        amount = req.get("amount", 0)
        async with self._sorted_pair_locks(gid, uid, tid):
            lender, borrower = self._get_user_data(gid, uid), self._get_user_data(gid, tid)
            if lender.get("coins", 0) < amount:
                yield event.plain_result(f"❌ 你的余额不足 {amount} 金币，无法放贷。")
                return
            reqs, idx = self._get_personal_loan_requests(gid), req.get("_index")
            if idx is not None and 0 <= idx < len(reqs):
                reqs.pop(idx)
            lender["coins"] -= amount
            borrower["coins"] = borrower.get("coins", 0) + amount
            now, total_repay = int(time.time()), int(amount * (1 + rate / 100))
            borrower.setdefault("personal_loans", []).append({"lender_id": uid, "principal": amount, "rate": rate, "created_at": now, "remaining": total_repay})
            lender.setdefault("personal_loans_out", []).append({"borrower_id": tid, "principal": amount, "rate": rate, "created_at": now, "remaining": total_repay})
            self._save_user_data(gid, uid, lender)
            self._save_user_data(gid, tid, borrower)
            self._mark_dirty()
        bname = borrower.get("nickname") or tid
        yield event.plain_result(f"✅ 借贷成功！\n你向 {bname} 借出 {amount} 金币，利率 {rate}%。\n对方需偿还 {total_repay} 金币（本金+利息）。\n借款人使用 /还个人借贷 @你 进行还款。")

    async def reject_personal_loan(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        tid = self._extract_target(event)
        if not tid or tid == uid:
            yield event.plain_result("❌ 请使用@或QQ号指定借款人。")
            return
        req = self._find_pending_loan_request(gid, tid, uid)
        if not req:
            yield event.plain_result("❌ 未找到该用户向你发起的待处理借贷请求。")
            return
        reqs, idx = self._get_personal_loan_requests(gid), req.get("_index")
        if idx is not None and 0 <= idx < len(reqs):
            reqs.pop(idx)
        self._mark_dirty()
        yield event.plain_result(f"✅ 已拒绝 {self._get_user_data(gid, tid).get('nickname') or tid} 的借贷请求。")

    async def repay_personal_loan(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        target_id, amount = self._extract_target_and_amount(event)
        if not target_id or target_id == uid:
            yield event.plain_result("❌ 请使用@或QQ号指定放贷人。")
            return
        async with self._sorted_pair_locks(gid, uid, target_id):
            borrower, lender = self._get_user_data(gid, uid), self._get_user_data(gid, target_id)
            self._settle_all_loans(borrower)
            my_loans = borrower.get("personal_loans", [])
            idx = next((i for i, ln in enumerate(my_loans) if ln.get("lender_id") == target_id), None)
            if idx is None:
                yield event.plain_result("❌ 你并未向该用户借贷。")
                return
            loan = my_loans[idx]
            owed = loan["remaining"] if loan.get("remaining", 0) > 0 else int(loan.get("principal", 0) * (1 + loan.get("rate", 0) / 100))
            loan["remaining"] = owed
            repay = owed if not amount or amount <= 0 else min(amount, owed)
            if borrower.get("coins", 0) < repay:
                yield event.plain_result(f"❌ 余额不足，需支付 {repay} 金币。")
                return
            louts = lender.get("personal_loans_out", [])
            match_j = next((j for j, lo in enumerate(louts) if lo.get("borrower_id") == uid and lo.get("created_at") == loan.get("created_at")), None)
            if repay >= owed:
                my_loans.pop(idx)
                if match_j is not None:
                    louts.pop(match_j)
                actual = owed
            else:
                loan["remaining"] = owed - repay
                if match_j is not None:
                    louts[match_j]["remaining"] = loan["remaining"]
                actual = repay
            borrower["coins"] -= actual
            lender["coins"] = lender.get("coins", 0) + actual
            self._save_user_data(gid, uid, borrower)
            self._save_user_data(gid, target_id, lender)
            self._mark_dirty()
        lname = lender.get("nickname") or target_id
        yield event.plain_result(f"✅ 已向 {lname} 还清个人借贷 {actual} 金币（含利息）。" if repay >= owed else f"✅ 已偿还 {actual} 金币，剩余待还约 {owed - actual} 金币。")

    async def my_personal_loans(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        ud = self._get_user_data(gid, uid)
        self._settle_all_loans(ud)
        self._save_user_data(gid, uid, ud)
        lines = ["【📋 个人借贷】"]
        for title, items, id_key, fmt in (
            ("💸 我欠别人的", ud.get("personal_loans", []), "lender_id", "  · 欠 {n}：本金 {p}，利率 {r}%，待还 {t} 金币"),
            ("💰 别人欠我的", ud.get("personal_loans_out", []), "borrower_id", "  · {n} 欠我：本金 {p}，利率 {r}%，待还 {t} 金币"),
        ):
            if items:
                lines.append(f"\n{title}：")
                for ln in items:
                    p, r = ln.get("principal", 0), ln.get("rate", 0)
                    oid = ln.get(id_key, "")
                    lines.append(fmt.format(n=self._get_user_data(gid, oid).get("nickname") or oid, p=p, r=r, t=ln.get("remaining", int(p * (1 + r / 100)))))
            else:
                lines.append(f"\n{title}：无")
        reqs = self._get_personal_loan_requests(gid)
        my_p = [r for r in reqs if r.get("borrower_id") == uid and r.get("status") == "pending"]
        lines.append("\n📤 我发起的待处理请求：" if my_p else "\n📤 我发起的待处理请求：无")
        for r in my_p:
            lid = r.get("lender_id", "")
            lines.append(f"  · 向 {self._get_user_data(gid, lid).get('nickname') or lid} 请求 {r.get('amount', 0)} 金币，等待对方处理")
        inc = [r for r in reqs if r.get("lender_id") == uid and r.get("status") == "pending"]
        if inc:
            lines.append("\n📥 发给我的待处理请求：")
            for r in inc:
                bid = r.get("borrower_id", "")
                bn = self._get_user_data(gid, bid).get("nickname") or bid
                lines.extend([f"  · {bn} 请求借贷 {r.get('amount', 0)} 金币", f"    使用 /同意借贷 @{bn} 利率 或 /拒绝借贷 @{bn}"])
        yield event.plain_result("\n".join(lines))

    async def view_debt_detail(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        ud = self._get_user_data(gid, uid)
        self._settle_all_loans(ud)
        self._save_user_data(gid, uid, ud)
        lines = ["📋 【债务明细】"]
        bank_loan = ud.get("loan_amount", 0) or ud.get("loan_principal", 0)
        if bank_loan > 0:
            ba = ud.get("loan_borrowed_at", 0)
            lines.extend([f"\n🏦 银行贷款：{bank_loan} 金币", f"   借贷时间：{datetime.fromtimestamp(ba).strftime('%Y-%m-%d %H:%M') if ba else '（历史借款）'}", "   结算方式：每 6 小时计息一次，无固定到期日，请尽快 /还款 减少利息。"])
        if (casino := ud.get("casino_debt", 0)) > 0:
            lines.extend([f"\n🎰 赌场债务：{casino} 金币", "   借贷方：赌场", "   结算方式：每 1 小时计息，建议尽快 /赌场还债。"])
        if (med := ud.get("medical_debt", 0)) > 0:
            lines.extend([f"\n🏥 医疗债务：{med} 金币", "   借贷方：医院", "   结算方式：每 3 小时计息，无固定到期日，可 /还医疗债。"])
        my_loans = ud.get("personal_loans", [])
        if my_loans:
            lines.append("\n👤 个人借贷：")
            for ln in my_loans:
                lid, p, r = ln.get("lender_id", ""), ln.get("principal", 0), ln.get("rate", 0)
                rem = ln.get("remaining", int(p * (1 + r / 100)))
                when = datetime.fromtimestamp(ln["created_at"]).strftime("%Y-%m-%d %H:%M") if ln.get("created_at") else "—"
                lines.extend([f"   欠 {self._get_user_data(gid, lid).get('nickname') or lid}：本金 {p}，利率 {r}%，待还 {rem} 金币", f"   借贷时间：{when}；按周期计息，无固定到期日，可 /还个人借贷 @对方"])
        if bank_loan <= 0 and casino <= 0 and med <= 0 and not my_loans:
            lines.append("\n✅ 当前无任何债务。")
        yield event.plain_result("\n".join(lines))

    async def transfer(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        at_targets = [str(comp.qq) for comp in event.message_obj.message if isinstance(comp, At)]
        if not at_targets:
            yield event.plain_result("❌ 请使用 @ 指定转账目标。")
            return
        target_id = self._extract_target(event)
        amount = self._extract_amount(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定转账目标。")
            return
        if not amount or amount <= 0:
            yield event.plain_result("❌ 请指定有效的转账金额。用法: /转账 @用户 金额")
            return
        if target_id == uid:
            yield event.plain_result("❌ 不能转账给自己。")
            return
        if (jmsg := self._jailed_msg(gid, uid)):
            yield event.plain_result(jmsg)
            return
        if self._check_jailed(gid, target_id)[0]:
            yield event.plain_result("❌ 目标玩家在监狱中，无法转账。")
            return
        min_a, max_a = self.config.get("transfer_min_amount", 100), self.config.get("transfer_max_amount", 100000)
        if amount < min_a:
            yield event.plain_result(f"❌ 最低转账金额为 {min_a} 金币。")
            return
        if max_a and amount > max_a:
            yield event.plain_result(f"❌ 单笔转账金额不能超过 {max_a} 金币。")
            return
        async with self._sorted_pair_locks(gid, uid, target_id):
            ud, td = self._get_user_data(gid, uid), self._get_user_data(gid, target_id)
            in_cd, rem = self._check_cooldown(ud, "transfer", self.config.get("transfer_cooldown", 1800))
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ 转账冷却中，剩余 {rem//60}分{rem%60}秒。"))
                return
            fr = self._get_number_conf("transfer_fee_rate", 0.1)
            fee = int(amount * fr * self._get_career_effects(ud).get("transfer_fee_mult", 1.0))
            total_cost, now_ts = amount + fee, int(time.time())
            aml_on, frozen = bool(self.config.get("aml_enabled", True)), 0
            if aml_on:
                active = [r for r in (ud.get("aml_frozen_inflows") or []) if not (r.get("expire") and r["expire"] < now_ts)]
                frozen = sum(max(0, int(r.get("amount", 0))) for r in active)
                ud["aml_frozen_inflows"] = active
            avail = ud.get("coins", 0) - frozen
            if avail < total_cost:
                if frozen > 0 and aml_on:
                    yield event.plain_result(f"❌ 账户中部分资金处于监管冻结状态，暂时无法全部转出。\n本次转账总需：{total_cost} 金币（含手续费），当前可自由支配：{max(0, avail)} 金币。\n请稍后再试，或减少转账金额。")
                else:
                    yield event.plain_result(f"❌ 金币不足。\n转账金额：{amount}\n手续费：{fee} ({int(fr * 100)}%)\n总计需要：{total_cost} 金币")
                return
            sb, tb = ud.get("coins", 0), td.get("coins", 0)
            ud["coins"] -= total_cost
            td["coins"] = tb + amount
            self._set_cooldown(ud, "transfer")
            ud["transfer_history"] = ([{"type": "send", "target": target_id, "amount": amount, "fee": fee, "timestamp": now_ts}] + ud.get("transfer_history", []))[:20]
            td["transfer_history"] = ([{"type": "receive", "target": uid, "amount": amount, "fee": 0, "timestamp": now_ts}] + td.get("transfer_history", []))[:20]
            loan_msg, has_b, has_p = "", ud.get("loan_amount", 0) > 0, self._get_total_personal_debt(ud) > 0
            trec = {"target": target_id, "amount": amount, "time": now_ts, "target_name": td.get("nickname", target_id)}
            if has_b:
                loan_msg = "\n⚠️ 注意：您当前处于负债状态！此笔转账已被银行记录。若您逾期未还款，银行有权追回此笔资金！"
                ud.setdefault("loan_transfers", []).append(dict(trec))
            if has_p:
                loan_msg += "\n⚠️ 您当前有个人借贷未还清！此笔转账已被记录，用于防范多号洗钱。" if loan_msg else "\n⚠️ 注意：您当前有个人借贷未还清！此笔转账已被记录，用于防范多号洗钱。"
                ud.setdefault("personal_loan_transfers", []).append(dict(trec))
            if (has_b or has_p) and aml_on and amount >= int(self.config.get("aml_suspicious_transfer_min_amount", 10000)):
                fh = int(self.config.get("aml_freeze_hours", 6))
                td.setdefault("aml_frozen_inflows", []).append({"from": uid, "amount": int(amount), "time": now_ts, "expire": now_ts + fh * 3600})
                loan_msg += f"\n🧊 风控：收款方收到的 {amount} 金币中存在可疑资金，已临时冻结约 {fh} 小时，用于防范多号洗钱。"
            self._save_user_data(gid, uid, ud)
            self._save_user_data(gid, target_id, td)
            un, tn = ud.get("nickname") or await self._fetch_nickname(event, uid), td.get("nickname") or await self._fetch_nickname(event, target_id)
            yield event.plain_result(
                f"✅ 转账成功！\n💸 从 {un} 转给 {tn}\n💰 转账金额：{amount} 金币\n💵 手续费：{fee} 金币 ({int(fr * 100)}%){self._format_career_effects_hint(ud, 'transfer')}\n"
                f"{self._format_amount_change(sb, ud['coins'], '📊 你的余额')}\n{self._format_amount_change(tb, td['coins'], '📊 对方余额')}{loan_msg}"
            )

    async def transfer_history(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        hist = self._get_user_data(gid, uid).get("transfer_history", [])
        if not hist:
            yield event.plain_result("❌ 暂无转账记录。")
            return
        lines = ["【💸 转账记录】（最近10条）"]
        for i, rec in enumerate(hist[:10], 1):
            ts = datetime.fromtimestamp(rec.get("timestamp", 0)).strftime("%m-%d %H:%M")
            tn = await self._fetch_nickname(event, rec.get("target"))
            lines.append(f"{i}. [{ts}] 转出 {rec.get('amount', 0)} 给 {tn}（手续费{rec.get('fee', 0)}）" if rec.get("type") == "send" else f"{i}. [{ts}] 收到 {rec.get('amount', 0)} 来自 {tn}")
        yield event.plain_result("\n".join(lines))
