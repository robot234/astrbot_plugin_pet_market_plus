"""Domain commands mixin: finance (market, trading, charts, intel, bookkeeping)."""
import random
import time

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..runtime_bridge import session_lock_manager

_BUY_FEE_SPECS = {
    "stock": ("market_stock_buy_fee_rate", 0.0003, "market_stock_buy_min_fee", 5, "股票买入手续费", True),
    "fund": ("market_fund_buy_fee_rate", 0.001, "market_fund_buy_min_fee", 0, "基金申购费用", False),
    "crypto": ("market_crypto_buy_fee_rate", 0.001, "market_crypto_buy_min_fee", 0, "虚拟币买入手续费", False),
}


class FinanceMixin:
    async def _post_invest_feedback(self, event: AstrMessageEvent, gid: str, uid: str, user: dict, exp_bonus: int, res_gain: int, pet_event_text: str) -> str:
        cid = (user.get("career") or {}).get("id", "unemployed")
        parts = []
        for txt in (
            self._gain_career_exp(gid, uid, user, int(self.config.get("career_exp_base_invest", 45)) + exp_bonus, "invest"),
            self._gain_career_resource(user, "broker", res_gain),
            self._get_career_status_event_text(user, cid, "invest"),
        ):
            if txt:
                parts.append(txt)
        if (fl := self._get_career_status_flavor(user, cid, "invest")):
            parts.append(f"🎴 {fl}")
        parts.extend(self._inc_pet_commission_progress(gid, uid, user, "pet_finance_count", 1))
        self._update_club_contrib(gid, uid, 2)
        if (fpid := self._pick_focus_pet_id(user)):
            fp = self._get_user_data(gid, fpid)
            shifted = self._grow_pet_specialty(fp, "finance", 2)
            self._record_pet_event(fp, pet_event_text, event_type="daily")
            self._save_user_data(gid, fpid, fp)
            if shifted:
                fname = fp.get("nickname") or await self._fetch_nickname(event, fpid)
                parts.append(f"🎯 {fname} 的专精逐渐转向了【{shifted}】")
        return ("\n" + "\n".join(parts)) if parts else ""

    async def market_help(self, event: AstrMessageEvent):
        yield event.plain_result("📊 【金融市场操作指南】\n/金融市场 - 查看大盘行情\n/买入 [代码] [金额] - 买入理财产品\n/卖出 [代码] [全部/金额] - 卖出变现\n/我的持仓 - 查看持有盈亏\n\n💡 提示：投资有风险，入市需谨慎！")

    async def world_news_view(self, event: AstrMessageEvent):
        news = self._check_and_trigger_world_news()
        if not news or not news.get("active_id"):
            yield event.plain_result("📰 当前暂无突发新闻，市场平稳运行。")
            return
        rem = max(0, news.get("until_ts", 0) - int(time.time()))
        eff = news.get("effects", {})
        descs = [f"{lbl}×{eff[k]}" for k, lbl in (("market_crypto_mult", "虚拟币收益"), ("search_success_mult", "搜查成功率"), ("market_volatility_mult", "市场波动")) if eff.get(k)]
        yield event.plain_result(f"📰 【城市突发新闻】\n{news.get('message', '')}\n\n⏱️ 剩余时间：{rem//3600}小时{(rem%3600)//60}分钟\n📊 当前影响：{' | '.join(descs) if descs else '无'}")

    async def market_view(self, event: AstrMessageEvent):
        if int(time.time()) - self.market_manager.market_data["last_update"] > 1800:
            self._check_and_trigger_world_news()
            if not self.market_manager.update_market():
                yield event.plain_result("❌ 市场数据暂时无法保存，请稍后重试。")
                return
            self._process_auto_delist_events()
            self._clear_delisted_holdings()
        summary = self.market_manager.get_market_summary()
        yield event.plain_result(summary)

    async def buy_instrument(self, event: AstrMessageEvent):
        group_id, user_id = self._event_ctx(event)
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法: /买入 [代码] [金额] (例如: /买入 F101 1000)\n可在 /金融市场 查看代码")
            return
        code, amount = None, 0
        for arg in args:
            if arg.isdigit():
                amount = int(arg)
            else:
                code, _ = self.market_manager.get_instrument(arg)
        if not code:
            yield event.plain_result("❌ 未找到该代码的产品，请检查输入。")
            return
        if amount < 100:
            yield event.plain_result("❌ 最低买入金额为 100 金币。")
            return
        in_prison, _ = self._check_jailed(group_id, user_id)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            cd_sec = int(self.config.get("market_trade_cooldown_seconds", 300))
            in_cd, rem = self._check_cooldown(user, "market_trade", cd_sec)
            if in_cd:
                yield event.plain_result(f"⏰ 股市交易冷却中，需等待 {rem//3600}小时{(rem%3600)//60}分 后才能继续买入或卖出。")
                return
            _, inst = self.market_manager.get_instrument(code)
            itype = self.market_manager.default_instruments.get(code, {}).get("type", inst.get("type", "stock") if inst else "stock")
            cfg = self.config if isinstance(self.config, dict) else {}
            buy_fee, fee_desc = 0, ""
            if in_prison:
                fr = float(cfg.get("prison_stock_fee_rate", 0.05))
                buy_fee = max(1, int(amount * fr))
                fee_desc = f"\n💱 监狱秘密渠道手续费：{buy_fee} 金币（费率 {fr:.0%}）"
            elif itype in _BUY_FEE_SPECS:
                rk, rd, mk, md, lbl, always = _BUY_FEE_SPECS[itype]
                fr, mf = self._get_number_conf(rk, rd), int(cfg.get(mk, md))
                buy_fee = max(mf, int(amount * fr)) if amount * fr > 0 else 0
                if always or buy_fee > 0:
                    fee_desc = f"\n💱 {lbl}：{buy_fee} 金币（费率≈{fr:.4%}，最低 {mf}）"
            eff = self._get_career_effects(user)
            smods = self._get_career_status_modifiers(user, (user.get("career") or {}).get("id", "unemployed"), "invest")
            club_fee_red = self._get_club_bonuses(group_id, user).get("market_fee_reduce", 0.0)
            buy_fee = max(0, int(max(0, int(buy_fee * eff.get("invest_fee_mult", 1.0))) * smods.get("fee_mult", 1.0) * (1.0 - club_fee_red)))
            total_cost = amount + buy_fee
            if user.get("coins", 0) < total_cost:
                yield event.plain_result(f"❌ 余额不足！本次买入需要 {total_cost} 金币（含手续费），当前余额 {user.get('coins', 0)}。")
                return
            if user.get("investments"):
                refund = sum(inv["current_value"] for inv in user.pop("investments") if inv["status"] == "active")
                if refund > 0:
                    user["coins"] += refund
                    self._save_user_data(group_id, user_id, user)
                    yield event.plain_result(f"⚠️ 检测到旧版投资数据，系统升级，正在为您结算旧版投资...\n✅ 旧投资已结算，返还 {refund} 金币。请重新操作。")
                    return
            holdings = user.setdefault("holdings", {})
            before = user.get("coins", 0)
            user["coins"] -= total_cost
            _, data = self.market_manager.get_instrument(code)
            shares = amount / data["current_price"]
            h = holdings.get(code, {"shares": 0.0, "total_cost": 0.0, "avg_price": 0.0})
            h["shares"] += shares
            h["total_cost"] += total_cost
            h["avg_price"] = h["total_cost"] / h["shares"]
            holdings[code] = h
            now_ts = int(time.time())
            win = int(cfg.get("market_financial_crime_window_seconds", 3600))
            hist = [x for x in user.get("stock_trade_history", []) if now_ts - x["ts"] <= win] + [{"code": code, "ts": now_ts, "amount": amount}]
            user["stock_trade_history"] = hist
            if not in_prison and sum(1 for x in hist if x["code"] == code) >= int(cfg.get("market_financial_crime_threshold", 10)) and random.random() < float(cfg.get("market_financial_crime_jail_probability", 0.2)):
                fine = int(amount * float(cfg.get("market_financial_crime_fine_rate", 0.2)))
                user["coins"], user["jailed_until"] = max(0, user.get("coins", 0) - fine), now_ts + 12 * 3600
                self._add_criminal_record(group_id, user_id, "金融异常操作被调查")
                self._save_user_data(group_id, user_id, user)
                yield event.plain_result(f"🚨 因短时间内对同一标的频繁操作，你被调查并罚款 {fine} 金币，入狱 12 小时。")
                return
            self._set_cooldown(user, "market_trade")
            if (user.get("career") or {}).get("id") == "wall_street_wolf":
                self._gain_career_resource(user, "wall_street_wolf", max(2, amount // 1000 + 2))
                self._inc_career_task_progress(user, "wolf_capital_ops")
                self._record_shift_career_action(user, "finance")
            tip = await self._post_invest_feedback(event, group_id, user_id, user, max(1, amount // 200), max(1, amount // 1000 + 1), f"跟着主人研究 {data['name']} 的买入时机")
            self._save_user_data(group_id, user_id, user)
            pnote = "\n🔒 监狱秘密渠道交易，所得需扣除上供金。" if in_prison else ""
            cnote = f"\n⏰ 下次交易需等待 {cd_sec // 3600} 小时。" if cd_sec >= 3600 else ""
            yield event.plain_result(f"✅ 买入成功！\n📄 产品：{data['name']} ({code})\n💰 成交金额：{amount} 金币{fee_desc}\n📊 份额：{shares:.4f}\n{self._format_amount_change(before, user['coins'], '💵 余额')}{pnote}{cnote}{tip}")

    async def sell_instrument(self, event: AstrMessageEvent):
        group_id, user_id = self._event_ctx(event)
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法: /卖出 [代码] [全部/份额/金额]")
            return
        tcode, samt, sell_all = None, None, False
        for arg in args:
            if arg in ("全部", "all", "ALL"):
                sell_all = True
            elif arg.replace(".", "", 1).isdigit():
                samt = float(arg)
            else:
                tcode = arg
        code, inst = self.market_manager.get_instrument(tcode) if tcode else (None, None)
        if not code:
            yield event.plain_result("❌ 请指定正确的产品代码。")
            return
        jailed, _ = self._check_jailed(group_id, user_id)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            cd_sec = int(self.config.get("market_trade_cooldown_seconds", 300))
            in_cd, rem = self._check_cooldown(user, "market_trade", cd_sec)
            if in_cd:
                yield event.plain_result(f"⏰ 股市交易冷却中，需等待 {rem//3600}小时{(rem%3600)//60}分 后才能继续买入或卖出。")
                return
            holdings = user.get("holdings", {})
            if code not in holdings:
                yield event.plain_result(f"❌ 你没有持有 {inst['name']}。")
                return
            h, price = holdings[code], inst["current_price"]
            max_val = h["shares"] * price
            if sell_all:
                sell_shares, sell_val = h["shares"], max_val
            elif samt is not None:
                if not samt.is_integer():
                    yield event.plain_result("❌ 卖出金额必须是整数金币。")
                    return
                sell_val = int(samt)
                if sell_val <= 0:
                    yield event.plain_result("❌ 卖出金额必须大于 0。")
                    return
                if sell_val > max_val:
                    yield event.plain_result(f"❌ 持仓价值不足，当前仅有 {max_val:.2f} 金币。")
                    return
                sell_shares = sell_val / price
            else:
                yield event.plain_result("❌ 请输入要卖出的金额或“全部”。")
                return
            h["shares"] -= sell_shares
            cb = h["avg_price"] * sell_shares
            itype = self.market_manager.default_instruments.get(code, {}).get("type", inst.get("type", "stock"))
            profit = (sell_val - cb) * (self._get_world_news_effects().get("market_crypto_mult", 1.0) if itype == "crypto" else 1.0)
            eff = self._get_career_effects(user)
            smods = self._get_career_status_modifiers(user, (user.get("career") or {}).get("id", "unemployed"), "invest")
            pbonus = profit * (1.0 + eff.get("invest_return_bonus", 0.0)) * smods.get("profit_mult", 1.0)
            now_sell = int(time.time())
            sig_mult = 1.0
            sig_notes = []
            itip = user.get("insider_tip")
            if isinstance(itip, dict) and itip.get("code") == code and int(itip.get("until", 0) or 0) > now_sell and profit > 0:
                sig_mult += 0.06
                sig_notes.append("内线消息择时 +6%")
            ar = user.get("analyst_report")
            if isinstance(ar, dict) and ar.get("code") == code and int(ar.get("until", 0) or 0) > now_sell and profit > 0:
                sig_mult += 0.03
                sig_notes.append("分析师报告择时 +3%")
            if sig_mult > 1.0 and profit > 0:
                intel_bonus = float(eff.get("intel_profit_bonus", 0.0) or 0.0)
                if intel_bonus > 0:
                    sig_mult += intel_bonus
                    sig_notes.append(f"择时盈利加成 +{round(intel_bonus * 100, 1):g}%")
            if sig_mult > 1.0:
                pbonus *= sig_mult
            club_fee_red = self._get_club_bonuses(group_id, user).get("market_fee_reduce", 0.0)
            tribute = int(pbonus * float(self.config.get("prison_stock_tribute_rate", 0.2)) * (1.0 - club_fee_red)) if jailed and pbonus > 0 else 0
            payout = int(cb + pbonus) - tribute
            before = user.get("coins", 0)
            user["coins"] += payout
            h["total_cost"] -= cb
            if h["shares"] < 0.0001:
                del holdings[code]
            self._inc_career_task_progress(user, "invest_sell")
            if (user.get("career") or {}).get("id") == "wall_street_wolf":
                self._gain_career_resource(user, "wall_street_wolf", max(2, int(abs(profit)) // 500 + 2))
                self._inc_career_task_progress(user, "wolf_capital_ops")
                self._record_shift_career_action(user, "finance")
            d_rew = self._inc_daily_task_progress(group_id, user_id, user, "daily_invest_sell", 1) + self._inc_daily_task_progress(group_id, user_id, user, "daily_leisure_count", 1)
            self._set_cooldown(user, "market_trade")
            tip = await self._post_invest_feedback(event, group_id, user_id, user, max(1, int(abs(profit)) // 200), max(1, int(abs(profit)) // 500 + 1), f"跟着主人复盘 {inst['name']} 的卖出收益")
            self._save_user_data(group_id, user_id, user)
            pnote = f"\n🔒 监狱上供金已扣除 {tribute} 金币。" if tribute else ""
            signote = f"\n📡 情报加成：{'、'.join(sig_notes)}" if sig_notes else ""
            cnote = f"\n⏰ 下次交易需等待 {cd_sec // 3600} 小时。" if cd_sec >= 3600 else ""
            dsuf = ("\n" + "\n".join(d_rew)) if d_rew else ""
            yield event.plain_result(f"✅ 卖出成功！\n📄 产品：{inst['name']}\n💰 获得资金：{payout} 金币\n📈 盈亏：{pbonus:+.0f} 金币{self._format_career_effects_hint(user, 'invest')}\n{self._format_amount_change(before, user['coins'], '💵 余额')}{pnote}{signote}{cnote}{tip}{dsuf}")

    async def my_notifications(self, event: AstrMessageEvent):
        key = self._notification_key(str(event.get_sender_id()))
        msgs = self._pending_notifications.pop(key, [])
        if not msgs:
            yield event.plain_result("📭 暂无待读通知。")
            return
        lines = ["📢 【待读通知】"] + [f"• {m}" for m in msgs[-10:]] + ([f"... 共 {len(msgs)} 条"] if len(msgs) > 10 else [])
        self._pending_notifications[key] = []
        yield event.plain_result("\n".join(lines))

    async def kline_chart(self, event: AstrMessageEvent):
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法：/K线 [代码]\n例如：/K线 S201 或 /K线 比特币")
            return
        code, inst = self.market_manager.get_instrument(args[0])
        if not code:
            yield event.plain_result(f"❌ 未找到标的「{args[0]}」。使用 /金融市场 查看代码。")
            return
        hist = inst.get("price_history", [])
        if len(hist) < 2:
            yield event.plain_result("❌ 该标的暂无足够历史数据。")
            return
        def _draw(plt):
            fig, ax = plt.subplots(figsize=(12, 6))
            ax.plot(range(len(hist)), hist, color="#2196F3", linewidth=2)
            ax.fill_between(range(len(hist)), hist, alpha=0.3)
            ax.set_title(f"{inst.get('name', code)} 价格走势", fontsize=14)
            ax.set_xlabel("时间（最近数据点）", fontsize=10)
            ax.set_ylabel("价格", fontsize=10)
            ax.grid(True, alpha=0.3)
            ymin, ymax = min(hist), max(hist)
            m = (ymax - ymin) * 0.05 if ymax > ymin else 0.01
            ax.set_ylim(max(0, ymin - m), ymax + m)
            ax.set_xlim(-0.5, len(hist) - 0.5)
            plt.subplots_adjust(left=0.08, right=0.96, top=0.92, bottom=0.1)
            return fig
        try:
            yield event.image_result(str(self._render_chart_png("kline", _draw, dpi=120, pad_inches=0.2)))
        except ImportError:
            yield event.plain_result("❌ 需要安装 matplotlib 才能生成图表：pip install matplotlib")
        except Exception as e:
            logger.error(f"[宠物市场] K线图生成失败: {e}")
            yield event.plain_result(f"❌ 图表生成失败：{e}")

    async def portfolio_pie_chart(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            holdings = self._get_user_data(gid, uid).get("holdings", {})
            if not holdings:
                yield event.plain_result("👜 你当前没有持仓。使用 /买入 进行投资后即可查看饼图。")
                return
            labels, sizes = [], []
            for code, data in holdings.items():
                _, info = self.market_manager.get_instrument(code)
                if info and (mv := data["shares"] * info["current_price"]) > 0:
                    labels.append(f"{info['name']}\n({code})")
                    sizes.append(mv)
            if not sizes:
                yield event.plain_result("❌ 无法获取持仓数据。")
                return
            def _draw(plt):
                fig, ax = plt.subplots(figsize=(7, 7))
                ax.pie(sizes, labels=labels, autopct="%1.1f%%", colors=plt.cm.Set3(range(len(sizes))), startangle=90)
                ax.set_title("持仓市值分布", fontsize=12)
                plt.tight_layout()
                return fig
            try:
                yield event.image_result(str(self._render_chart_png("pie", _draw, dpi=100)))
            except ImportError:
                yield event.plain_result("❌ 需要安装 matplotlib 才能生成图表：pip install matplotlib")
            except Exception as e:
                logger.error(f"[宠物市场] 持仓饼图生成失败: {e}")
                yield event.plain_result(f"❌ 图表生成失败：{e}")

    async def my_portfolio(self, event: AstrMessageEvent):
        group_id, user_id = self._event_ctx(event)
        if int(time.time()) - self.market_manager.market_data["last_update"] > 1800:
            if not self.market_manager.update_market():
                yield event.plain_result("❌ 市场数据暂时无法保存，请稍后重试。")
                return
            self._process_auto_delist_events()
            self._clear_delisted_holdings()
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            holdings = user.get("holdings", {})
            if not holdings:
                yield event.plain_result("👜 你当前没有持有任何理财产品。\n使用 /金融市场 查看行情，/买入 进行投资。")
                return
            lines, total_mv, total_p = ["👜 【我的持仓元宇宙】"], 0.0, 0.0
            for code, data in holdings.items():
                _, info = self.market_manager.get_instrument(code)
                if not info:
                    continue
                mv, cost = data["shares"] * info["current_price"], data["total_cost"]
                profit = mv - cost
                total_mv += mv
                total_p += profit
                lines.extend([
                    f"{'📈' if profit >= 0 else '📉'} {info['name']} ({code})",
                    f"   持有: {data['shares']:.2f} 份 | 市值: {int(mv)}",
                    f"   盈亏: {profit:+.2f} ({(profit / cost if cost > 0 else 0):+.2%})",
                ])
            lines.extend(["-" * 20, f"💰 总市值: {int(total_mv)} 金币", f"💸 总盈亏: {total_p:+.2f} 金币"])
            if (pnotifs := self._pending_notifications.get(self._notification_key(user_id))):
                lines.append(f"\n\n📢 你有 {len(pnotifs)} 条待读通知，发送 /我的通知 查看。")
            yield event.plain_result("\n".join(lines))

    async def analyst_report(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱中无法购买。")
            return
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法：/分析师报告 [股票代码]。报告预测该股票下一期涨跌，准确率约40-60%。")
            return
        code, _ = self.market_manager.get_instrument(args[0].strip())
        if not code:
            yield event.plain_result("❌ 未找到该代码。")
            return
        base_price = int(self.config.get("market_analyst_report_price", 500))
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            eff = self._get_career_effects(user)
            disc = min(0.5, max(0.0, float(eff.get("intel_discount", 0.0) or 0.0)))
            price = max(1, int(round(base_price * (1.0 - disc))))
            if user.get("coins", 0) < price:
                yield event.plain_result(f"❌ 余额不足，报告价格 {price} 金币。")
                return
            user["coins"] -= price
            acc = random.random() < random.uniform(float(self.config.get("market_analyst_accuracy_min", 0.4)), float(self.config.get("market_analyst_accuracy_max", 0.6)))
            direction = "涨" if random.random() < 0.5 else "跌"
            dir_code = "up" if direction == "涨" else "down"
            user["analyst_report"] = {"code": code, "direction": dir_code, "accurate": acc, "until": int(time.time()) + 3600}
            if acc and hasattr(self.market_manager, "register_signal_bias"):
                self.market_manager.register_signal_bias(code, dir_code, 0.018)
            if (user.get("career") or {}).get("id") == "wall_street_wolf":
                self._gain_career_resource(user, "wall_street_wolf", 2)
                self._inc_career_task_progress(user, "wolf_capital_ops")
                self._record_shift_career_action(user, "finance")
            self._save_user_data(gid, uid, user)
        yield event.plain_result(f"📊 分析师报告：{code} 下一期预计{direction}（准确率约40-60%）。1小时内有效。")

    async def insider_tip(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱中无法购买。")
            return
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("❌ 用法：/内线消息 [股票代码]。内线会告知下次该股涨跌，但会增加被调查风险。")
            return
        code, _ = self.market_manager.get_instrument(args[0].strip())
        if not code:
            yield event.plain_result("❌ 未找到该代码。")
            return
        base_price = int(self.config.get("market_insider_price", 2000))
        jail_h = int(self.config.get("market_insider_jail_hours", 48))
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            eff = self._get_career_effects(user)
            disc = min(0.5, max(0.0, float(eff.get("intel_discount", 0.0) or 0.0)))
            price = max(1, int(round(base_price * (1.0 - disc))))
            if user.get("coins", 0) < price:
                yield event.plain_result(f"❌ 余额不足，内线价格 {price} 金币。")
                return
            if random.random() < float(self.config.get("market_insider_betray_prob", 0.3)):
                deduct = price * 2
                user["coins"], user["jailed_until"], user["insider_risk"] = max(0, user.get("coins", 0) - deduct), int(time.time()) + jail_h * 3600, 0
                self._add_criminal_record(gid, uid, "内线交易被出卖入狱")
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🚨 内线出卖了你！你已被捕入狱 {jail_h} 小时，并扣除双倍费用 {deduct} 金币。")
                return
            user["coins"] -= price
            user["insider_risk"] = min(1.0, user.get("insider_risk", 0) + float(self.config.get("market_insider_risk_increase", 0.15)))
            if user["insider_risk"] >= float(self.config.get("market_insider_jail_threshold", 0.8)):
                user["jailed_until"], user["insider_risk"] = int(time.time()) + jail_h * 3600, 0
                self._add_criminal_record(gid, uid, "内线交易被查入狱")
                self._save_user_data(gid, uid, user)
                yield event.plain_result(f"🚨 内线交易被查！你已被捕入狱 {jail_h} 小时。")
                return
            pred = self.market_manager.simulate_single_update(code)
            direction = pred or ("涨" if random.random() < 0.5 else "跌")
            accurate = True
            if pred and random.random() > random.uniform(float(self.config.get("market_insider_accuracy_min", 0.7)), float(self.config.get("market_insider_accuracy_max", 0.9))):
                direction = "跌" if direction == "涨" else "涨"
                accurate = False
            elif random.random() >= 0.9:
                accurate = False
            dir_code = "up" if direction == "涨" else "down"
            user["insider_tip"] = {"code": code, "direction": dir_code, "accurate": accurate, "until": int(time.time()) + 3600}
            if accurate and hasattr(self.market_manager, "register_signal_bias"):
                self.market_manager.register_signal_bias(code, dir_code, 0.03)
            if (user.get("career") or {}).get("id") == "wall_street_wolf":
                self._gain_career_resource(user, "wall_street_wolf", 3)
                self._inc_career_task_progress(user, "wolf_capital_ops")
                self._record_shift_career_action(user, "finance")
            self._save_user_data(gid, uid, user)
        yield event.plain_result(f"📞 内线消息：{code} 下次更新将{direction}。（准确率约70%-90%，但有30%被出卖风险）")

    async def finance_bookkeeping_cover(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if self._check_jailed(gid, uid)[0]:
            yield event.plain_result("🔒 监狱中无法做账。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            self._ensure_career_profile(user)
            cid = user["career"].get("id", "unemployed")
            if cid not in ("merchant", "broker", "wall_street_wolf"):
                yield event.plain_result("❌ 只有商人、经纪人或华尔街之狼职业才能做账。")
                return
            in_cd, rem = self._check_cooldown(user, "bookkeeping_cover", 10800)
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"📚 做账冷却中，剩余 {max(1, rem // 60)} 分钟。"))
                return
            eff = self._get_career_effects(user)
            cost = max(200, int((1200 if cid in ("broker", "wall_street_wolf") else 900) * eff.get("invest_fee_mult", 1.0)))
            if user.get("coins", 0) < cost:
                yield event.plain_result(f"❌ 做账需要 {cost} 金币，当前余额不足。")
                return
            power_mult = 1.0 + max(0.0, float(eff.get("bookkeeping_power_bonus", 0.0) or 0.0))
            dur, before = int((5400 if cid in ("broker", "wall_street_wolf") else 4200) * power_mult), user.get("coins", 0)
            user["coins"] -= cost
            user["bookkeeping_until"] = int(time.time()) + dur
            user["bookkeeping_power"] = round(power_mult, 4)
            self._set_cooldown(user, "bookkeeping_cover")
            if cid == "wall_street_wolf":
                rtip = self._gain_career_resource(user, "wall_street_wolf", 4)
                self._inc_career_task_progress(user, "wolf_capital_ops")
                self._record_shift_career_action(user, "finance")
            else:
                rtip = self._gain_career_resource(user, "broker" if cid == "broker" else "merchant", 3)
            self._save_user_data(gid, uid, user)
            fl = self._get_career_status_flavor(user, cid, "invest" if cid in ("broker", "wall_street_wolf") else "trade")
            msg = f"📚 你整理并遮蔽了近期账目，接下来 {dur // 60} 分钟内更不容易被反贪调查直接坐实。\n💸 花费：{cost} 金币\n{self._format_amount_change(before, user['coins'], '💵 余额')}"
            if rtip:
                msg += f"\n{rtip}"
            if fl:
                msg += f"\n🎴 {fl}"
            yield event.plain_result(msg)
