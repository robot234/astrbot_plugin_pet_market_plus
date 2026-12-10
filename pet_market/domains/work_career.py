"""Domain commands mixin: work_career."""
import random
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..constants import *
from ..runtime_bridge import bounded_additive_multiplier, calculate_idle_income, idle_window, session_lock_manager

# career_id -> (role, resource_name, cmds_with_dunhao, next_step_tip)
_CAREER_GUIDE: Dict[str, Tuple[str, str, str, str]] = {
    "merchant": ("经营型职业，靠采购、摆摊和做账滚雪球。", "商誉", "/购买道具、/做账、/打工类型", "去 /购买道具、/做账 或看 /打工类型 把商誉滚起来。"),
    "tamer": ("宠物养成专精，训练、寄养和档案经营节奏最顺。", "兽缘", "/训练、/一键训练、/宠物档案", "去 /训练、/一键训练、/宠物档案，把兽缘和训练链稳步养起来。"),
    "broker": ("金融投机职业，靠客户信任放大买卖节奏。", "客户信任", "/金融市场、/买入、/卖出", "去 /金融市场、/买入、/卖出，把客户信任转成交易节奏。"),
    "collector": ("鉴定收藏职业，赌石和稳定捡漏并行。", "鉴藏名望", "/赌石、/打工类型、/职业技能", "去 /赌石 或看 /职业技能，把鉴藏名望慢慢养高。"),
    "unemployed": ("自由流职业，门槛低、转向快，适合过渡或混搭。", "无固定资源", "/打工、/职业任务、/选择职业", "先 /打工 或 /选择职业，尽快确定主发展方向。"),
    "gambler": ("高波动职业，围绕赌场玩法吃手感与连胜。", "牌桌手感", "/21点、/轮盘、/老虎机", "去 /21点、/轮盘、/老虎机，观察手气状态再决定下注节奏。"),
    "worker": ("稳定成长职业，上班、全勤和绩效循环最扎实。", "部门绩效", "/上班、/下班、/打工类型", "去 /上班 或 /打工类型，把部门绩效和岗位熟练一起养。"),
    "outlaw": ("黑道爆发职业，抢劫和偷袭都偏主动压制。", "无固定资源", "/抢劫、/偷袭 @目标、/坐牢", "去 /抢劫 或 /偷袭 @目标，但要留意坐牢和反制风险。"),
    "police": ("执法控制职业，靠线人、布控和扫黑掌握节奏。", "无固定资源", "/收为线人、/布控 @目标、/扫黑 @目标", "先 /收为线人 或 /打探情报，再用 /布控 @目标 或 /搜查。"),
    "smuggler": ("黑市经营职业，高收益但要管理侦查风险。", "路线熟练", "/违禁品市场、/走私、/反侦查", "先 /反侦查，再跑 /走私 或 /走私交易，别让线路太热。"),
    "doctor": ("治疗与续航职业，坐诊和救治会持续反哺成长。", "诊所声望", "/医院、/治疗宠物、/打工类型", "去 /医院、/治疗宠物 或做医疗类工作，把声望抬起来。"),
    "insurance_agent": ("稳健经营职业，围绕保单与返佣慢慢滚利。", "保单网络", "/购买道具 120、/职业、/职业技能", "围绕 /购买道具 120 和稳健经营，把保单网络养起来。"),
    "wall_street_wolf": ("资本操盘职业，靠金融买卖、情报套利与离岸做账滚大盘子。", "资本热度", "/金融市场、/买入、/卖出、/做账", "去 /金融市场、/买入、/卖出 或 /做账，把资本热度拉升至资本狂潮。"),
    "phoenix": ("逆风续航职业，越疲惫越讲究恢复和回气。", "余烬共鸣", "/打工、/上班、/下班", "用 /打工 和 /上班 维持续航，慢慢把余烬共鸣拉高。"),
    "beggar_king": ("街头经营职业，靠低谷翻盘和人情节奏成长。", "街头威望", "/签到、/打工、/上班", "靠 /签到、/打工、/上班 维持街头威望和翻盘节奏。"),
    "medical_bankrupt": ("生存反击职业，在债务和治疗之间艰难滚动。", "生存余裕", "/医院、/还医疗债、/打工", "在 /医院、/还医疗债、/打工 之间平衡现金流。"),
}
_TASK_REC_OVERRIDE = {
    "collector": "/赌石、/职业技能、/打工类型", "unemployed": "/打工、/职业列表、/选择职业",
    "police": "/收为线人、/打探情报、/布控 @目标", "insurance_agent": "/购买道具 120、/职业技能、/职业",
}
_HIDDEN_HINTS = {
    "phoenix": "建议多观察：欠债重开失败次数、疲劳与上班续航。",
    "beggar_king": "建议多观察：身价归零次数，以及低谷翻盘节奏。",
    "medical_bankrupt": "建议多观察：医疗债务、治疗支出和金币压力。",
}
_WORK_TYPE_RESOURCES = {
    "merchant_stall": ("merchant", False), "doctor_clinic": ("doctor", False), "smuggler_run": ("smuggler", True),
    "broker_advisor": ("broker", False), "collector_appraisal": ("collector", False),
    "insurance_sales": ("insurance_agent", False), "tamer_care": ("tamer", False),
    "wolf_roadshow": ("wall_street_wolf", False),
}
_CAREER_WORK_RESOURCES = {"gambler": True, "phoenix": True, "beggar_king": False, "medical_bankrupt": False, "worker": False}
_SHIFT_RESOURCES = {
    "worker": (4, 2, True), "doctor": (3, 1, False), "merchant": (3, 1, False), "smuggler": (3, 1, False),
    "broker": (3, 1, False), "collector": (2, 1, False), "insurance_agent": (3, 1, False), "tamer": (2, 1, False),
    "gambler": (2, 1, False), "wall_street_wolf": (3, 1, True), "phoenix": (3, 1, False), "beggar_king": (2, 1, False), "medical_bankrupt": (3, 1, False),
}


class WorkCareerMixin:
    @staticmethod
    def _add(lines: list, *items) -> None:
        lines.extend(x for x in items if x)

    @staticmethod
    def _next_promotion_task(cid: str, level: int):
        return next(((rl, cfg) for rl, cfg in sorted(CAREER_PROMOTION_TASKS.get(cid, {}).items()) if level < rl), None)

    def _commit_company_tx(self, tx, label: str, save_fn, fail_msg: str = "❌ 公司保存失败，已恢复原状态；请检查存储后重试。") -> Optional[str]:
        try:
            data_saved, company_saved = save_fn()
        except Exception as exc:
            logger.error(f"[宠物市场] {label}保存失败: {exc}")
            data_saved = company_saved = False
        return None if self._finish_company_transaction(tx, data_saved, company_saved) else fail_msg

    async def _run_company_tx(self, event: AstrMessageEvent, label: str, fn) -> str:
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            if (tx := self._begin_company_transaction()) is None:
                return "❌ 数据存储当前不可用，公司操作已取消，请检查存储后重试。"
            ok, msg = fn(group_id, user_id)
            if not ok:
                return msg
            if err := self._commit_company_tx(tx, label, lambda: (d := bool(self._save_data()), bool(self._save_company_data()) if d else False)):
                return err
            return msg

    async def career_profile(self, event: AstrMessageEvent):
        """查看当前职业、等级、经验与称号。"""
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            self._ensure_career_profile(user)
            self._ensure_work_profile(user)
            career = user["career"]
            cid, level, exp = career.get("id", "unemployed"), career.get("level", 1), career.get("exp", 0)
            meta, next_req = self._get_career_meta(cid), CAREER_LEVEL_REQUIREMENTS.get(level + 1)
            skills_state, skills_cfg = career.get("skills", {}), CAREER_SKILLS.get(cid, {})
            daily = user.get("career_daily", {"date": datetime.now().strftime("%Y-%m-%d"), "value": 0})
            cap = int(self._cfg("career_daily_exp_cap", 0) or 0)
            dom_name = WORK_TYPES.get(user.get("work_profile", {}).get("dominant_type", ""), {}).get("name", "未形成")
            rmeta = CAREER_RESOURCE_META.get(cid)
            decay_tip = self._apply_career_resource_decay(user, cid) if rmeta else None
            nxt, guide = self._next_promotion_task(cid, level), _CAREER_GUIDE.get(cid)
            lines = [
                f"🎯 职业：{meta['name']} ({cid})", f"⭐ 称号：{career.get('title', '无')}",
                f"📈 等级：Lv.{level}  经验：{exp}/{next_req}" if next_req else f"📈 等级：Lv.{level}  经验：{exp} (满级)",
                f"🧠 技能点：{career.get('skill_points', 0) - career.get('skill_points_spent', 0)} (总计 {career.get('skill_points', 0)})",
                f"🎨 职业色：{meta.get('color', '#FFFFFF')}",
                f"🎯 当前目标：Lv.{nxt[0]} 前完成「{nxt[1]['desc']}」({user.get('career_task_progress', {}).get(nxt[1]['task_type'], 0)}/{nxt[1]['target']})" if nxt else "🎯 当前目标：先继续经营职业资源和技能树，没有未完成的晋升门槛。",
                f"🪄 建议下一步：{guide[3]}" if guide else "🪄 建议下一步：查看 /职业技能 和 /职业任务，按当前流派继续推进。",
            ]
            if rmeta:
                st_fl = self._get_career_status_flavor(user, cid, "panel")
                self._add(
                    lines,
                    f"📦 职业资源：{rmeta['name']} {self._get_career_resource_value(user, cid)}/{rmeta.get('cap', 100)}",
                    f"📍 当前状态：{self._get_career_resource_status(user, cid)}",
                    f"💬 {st_fl}" if st_fl else "",
                    f"🕒 维护规则：{int(rmeta.get('decay_start_hours', 48))} 小时未经营后，每 {int(rmeta.get('decay_step_hours', 24))} 小时 -{int(rmeta.get('decay_amount', 1))}",
                    decay_tip,
                )
            lines.append("【技能分支】")
            groups = self._career_skill_groups(cid)
            for bid, bmeta in CAREER_BRANCH_META.items():
                if bskills := groups.get(bid, []):
                    lines.append(f"{bmeta['name']}：")
                    lines.extend(f"  - {sm['name']}（Lv.{int(skills_state.get(sid, 0))}/{int(sm.get('max_level', 1))}，解锁Lv.{int(sm.get('unlock_level', 1))}）" for sid, sm in bskills)
            self._add(
                lines, self._format_career_effects_summary(user),
                f"📅 今日经验：{daily.get('value', 0)}/{cap}" if cap > 0 else f"📅 今日经验：{daily.get('value', 0)}",
                "💼 工作属性：" + " | ".join(f"{WORK_STAT_DEFS[k]['name']}{v}" for k, v in self._get_work_stats(user).items()),
                f"🧭 当前主修岗位：{dom_name}",
            )
            if (cd_until := career.get("switch_cd_until", 0)) > int(time.time()):
                rem = cd_until - int(time.time())
                lines.append(f"⏳ 转职冷却：{rem // 3600} 小时 {(rem % 3600) // 60} 分钟")
            if skills_cfg:
                lines.append("\n🔧 职业技能：")
                lines.extend(
                    f"{i}. [{CAREER_BRANCH_META.get(sm.get('branch', 'core'), {}).get('name', '职业线')}] {sm['name']} Lv.{int(skills_state.get(sid, 0))}/{int(sm.get('max_level', 1))} ({sm.get('desc', '')})"
                    for i, (sid, sm) in enumerate(self._career_skill_items(cid), 1)
                )
                lines.append("👉 使用 /职业技能 查看详情，/加技能点 [序号] 分配技能点")
            yield event.plain_result("\n".join(lines))

    async def career_skills_view(self, event: AstrMessageEvent):
        """查看当前职业可用的技能树与剩余技能点。"""
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            self._ensure_career_profile(user)
            career = user["career"]
            cid, level, skills_state = career.get("id", "unemployed"), int(career.get("level", 1)), career.get("skills", {})
            lines = [f"🔧 【{self._get_career_meta(cid)['name']} 职业技能】", f"🧠 可用技能点：{career.get('skill_points', 0) - career.get('skill_points_spent', 0)} | 职业等级：Lv.{level}", ""]
            if not CAREER_SKILLS.get(cid, {}):
                yield event.plain_result("\n".join(lines + ["当前职业暂无专属技能，后续版本将陆续开放。"]))
                return
            skills_list = self._career_skill_items(cid)
            for bid, bitems in self._career_skill_groups(cid).items():
                bmeta = CAREER_BRANCH_META.get(bid, {"name": bid, "focus": ""})
                lines.append(f"【{bmeta.get('name', bid)}】" + (f" {bmeta['focus']}" if bmeta.get("focus") else ""))
                for idx, (sid, sm) in enumerate(skills_list, 1):
                    if sm.get("branch") == bid:
                        ulvl = int(sm.get("unlock_level", 1))
                        lines.append(
                            f"{idx}. {sm['name']}  Lv.{int(skills_state.get(sid, 0))}/{int(sm.get('max_level', 1))}{f' | 解锁 Lv.{ulvl}' if level < ulvl else ''}\n"
                            f"   ▶ 成长：[{sm.get('tag', '相关')}] 活动经验 +{int(float(sm.get('bonus_per_level', 0.0)) * 100)}% /级\n   📝 {sm.get('desc', '')}"
                        )
                if bitems:
                    lines.append("")
            self._add(lines, self._format_career_effects_summary(user), "👉 使用：/加技能点 [序号]  分配 1 点到对应技能")
            yield event.plain_result("\n".join(lines))

    def _add_skillpoint_locked(self, group_id: str, user_id: str, idx: int) -> str:
        user = self._get_user_data(group_id, user_id)
        self._ensure_career_profile(user)
        career = user["career"]
        cid = career.get("id", "unemployed")
        if not CAREER_SKILLS.get(cid, {}):
            return "当前职业暂无可分配的技能。"
        if career.get("skill_points", 0) - career.get("skill_points_spent", 0) <= 0:
            return "❌ 你没有可用的技能点。可通过打工、训练等行为升级职业来获得。"
        skills_list = self._career_skill_items(cid)
        if not (1 <= idx <= len(skills_list)):
            return "❌ 技能序号超出范围，请先用 /职业技能 查看正确序号。"
        sid, sm = skills_list[idx - 1]
        if int(career.get("level", 1)) < (ulvl := int(sm.get("unlock_level", 1))):
            return f"❌ {sm['name']} 需职业达到 Lv.{ulvl} 才能学习。"
        skills_state = career.setdefault("skills", {})
        cur_lvl, max_lvl = int(skills_state.get(sid, 0)), int(sm.get("max_level", 1))
        if cur_lvl >= max_lvl:
            return f"❌ {sm['name']} 已达到满级 Lv.{max_lvl}。"
        skills_state[sid] = cur_lvl + 1
        career["skill_points_spent"] = career.get("skill_points_spent", 0) + 1
        self._save_user_data(group_id, user_id, user)
        return (
            f"✅ 已为 {self._get_career_meta(cid)['name']} 的技能【{sm['name']}】分配 1 点技能点。\n"
            f"🔧 当前等级：Lv.{skills_state[sid]}/{max_lvl}\n"
            f"📈 当前总加成：与 [{sm.get('tag', '相关')}] 活动的职业经验 +{int(float(sm.get('bonus_per_level', 0.0)) * 100 * skills_state[sid])}%\n"
            f"🧠 剩余可用技能点：{career.get('skill_points', 0) - career.get('skill_points_spent', 0)}"
        )

    async def career_add_skillpoint(self, event: AstrMessageEvent):
        """为当前职业技能分配技能点：/加技能点 [序号]"""
        group_id, user_id = self._event_ctx(event)
        args = self._extract_command_args(event)
        if not args:
            yield event.plain_result("用法：/加技能点 [序号]\n可用：/职业技能 查看技能列表与序号。")
            return
        try:
            idx = int(args[0])
        except ValueError:
            yield event.plain_result("❌ 技能序号必须是数字。请先用 /职业技能 查看序号。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            yield event.plain_result(self._add_skillpoint_locked(group_id, user_id, idx))

    async def career_list(self, event: AstrMessageEvent):
        """列出可选职业及隐藏称号。"""
        group_id, user_id = self._event_ctx(event)
        user = self._get_user_data(group_id, user_id)
        lines = ["【📜 职业列表】", "每个职业都拥有称号成长、三系技能树，以及不同的资源状态与代表玩法。", "技能树统一为：谋生线（稳定收益） / 职业线（核心玩法） / 生存线（容错反制）。", ""]
        def _card(cid: str, meta: dict, hid: bool):
            g = _CAREER_GUIDE.get(cid)
            title = CAREER_TITLES.get(cid, [(10, "?")] if hid else CAREER_TITLES["unemployed"])[-1][1]
            second = f"解锁条件：{meta.get('unlock_desc', '达成隐藏条件')}" if hid else f"隐藏称号：{meta.get('hidden_title', '未知')}"
            lines.extend([
                f"【{meta.get('name', cid)}】（{cid}）", f"定位：{g[0] if g else ('特殊成长职业。' if hid else '多方向成长职业。')}",
                f"终极称号：{title} | {second}", f"职业资源：{g[1] if g else '无固定资源'}",
                f"代表命令：{g[2].replace('、', ' ') if g else ('/职业 /职业任务' if hid else '/职业 /职业技能')}",
            ])
            if cid in CAREER_RESOURCE_META:
                lines.append(f"资源状态：{CAREER_RESOURCE_META[cid]['name']} {'会随对应玩法起伏' if hid else '会随经营累积，并进入职业状态'}")
            lines.append("")
        for cid, meta in CAREER_DEFINITIONS.items():
            _card(cid, meta, False)
        if unlocked := user.get("hidden_careers_unlocked", []):
            lines.append("\n【🔒 已解锁隐藏职业】")
            for cid in unlocked:
                _card(cid, HIDDEN_CAREERS.get(cid, {}), True)
        else:
            lines.extend(["【🔒 隐藏职业】", *(f"{m.get('name', c)}（{c}）：{m.get('unlock_desc', '达成隐藏条件后解锁')}" for c, m in HIDDEN_CAREERS.items()), ""])
        lines.extend(["👉 使用 /选择职业 职业名 进行转职", "👉 使用 /职业技能 查看技能树，/职业任务 查看晋升和隐藏职业进度"])
        yield event.plain_result("\n".join(lines))

    async def career_task_view(self, event: AstrMessageEvent):
        """查看当前职业的晋升任务进度。"""
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            self._ensure_career_profile(user)
            career = user["career"]
            cid, level, progress = career.get("id", "unemployed"), career.get("level", 1), user.get("career_task_progress", {})
            tasks = CAREER_PROMOTION_TASKS.get(cid, {})
            lines = [f"📋 【{self._get_career_meta(cid)['name']} 晋升任务】", f"当前等级：Lv.{level} | 当前称号：{career.get('title', '无')}"]
            if nxt := self._next_promotion_task(cid, level):
                cur = progress.get(nxt[1]["task_type"], 0)
                lines.extend([f"🎯 可选晋升挑战：{nxt[1]['desc']}（达标且升至 Lv.10 额外 +1 技能点）", f"📈 当前进度：{cur}/{nxt[1]['target']}，还差 {max(0, int(nxt[1]['target']) - int(cur))}"])
            else:
                lines.append("🎯 当前主线：该职业当前没有未完成的晋升门槛。")
            if cid in CAREER_RESOURCE_META:
                lines.append(f"🧭 资源提示：{CAREER_RESOURCE_META[cid]['name']} 当前状态为「{self._get_career_resource_status(user, cid)}」")
            rec = _TASK_REC_OVERRIDE.get(cid) or (_CAREER_GUIDE[cid][2] if cid in _CAREER_GUIDE else "/职业、/职业技能、/打工类型")
            lines.extend([f"推荐去做：{rec}", ""])
            if not tasks:
                lines.append("当前职业无晋升任务要求。")
            else:
                lines.extend(["【晋升进度】", *(f"{'✅' if progress.get(c['task_type'], 0) >= c['target'] else '⏳'} Lv.{rl}：{c['desc']} ({progress.get(c['task_type'], 0)}/{c['target']})" for rl, c in sorted(tasks.items()))])
            unlocked, stats, hlines = set(user.get("hidden_careers_unlocked", [])), user.get("achievement_stats", {}), []
            for hcid, meta in HIDDEN_CAREERS.items():
                if hcid in unlocked:
                    hlines.append(f"🔓 {meta['name']}：已解锁，可用 /选择职业 {meta['name']} 转职")
                else:
                    hlines.append(f"🔒 {meta['name']}：{meta['unlock_desc']} ({stats.get(meta.get('unlock_type'), 0)}/{meta.get('unlock_value', 0)})")
                    if hint := _HIDDEN_HINTS.get(hcid):
                        hlines.append(f"   {hint}")
            if hlines:
                lines.extend(["", "【隐藏职业】", *hlines])
            lines.extend(["", "👉 使用 /职业列表 查看所有职业定位", "👉 使用 /职业技能 查看技能树并决定下一步点法"])
            yield event.plain_result("\n".join(lines))

    def _choose_career_locked(self, group_id: str, user_id: str, target_text: str) -> str:
        user = self._get_user_data(group_id, user_id)
        target_cid = self._resolve_career_id(target_text, user)
        if not target_cid:
            return "❌ 未找到该职业，请检查名称或使用 /职业列表。隐藏职业需先解锁。"
        self._ensure_career_profile(user)
        if target_cid in HIDDEN_CAREERS and target_cid not in user.get("hidden_careers_unlocked", []):
            return f"❌ 隐藏职业【{HIDDEN_CAREERS[target_cid]['name']}】尚未解锁。"
        if target_cid == user["career"].get("id", "unemployed"):
            return f"你已是 {self._get_career_meta(target_cid)['name']}。"
        now, sw = int(time.time()), int(user.get("career_switch_count", 0) or 0)
        is_first_pick = sw == 0 and user["career"].get("id", "unemployed") == "unemployed"
        cd_hours = 0 if is_first_pick else self._cfg_int("career_switch_cooldown_hours", 24)
        if cd_hours > 0 and (cd_until := user["career"].get("switch_cd_until", 0)) > now:
            rem = cd_until - now
            return self._format_cooldown_reminder(rem, f"⏳ 转职冷却中，剩余 {rem // 3600} 小时 {(rem % 3600) // 60} 分钟。")
        cost = 0 if is_first_pick else self._cfg_int("career_switch_cost", 20000)
        coins_before = user.get("coins", 0)
        if cost > 0 and coins_before < cost:
            return f"❌ 转职需要 {cost} 金币，你的余额不足。"
        if cost > 0:
            user["coins"] -= cost
        user["career"] = self._default_career_profile(target_cid)
        user["career"]["switch_cd_until"] = now + cd_hours * 3600 if cd_hours > 0 else 0
        user["career_daily"] = {"date": datetime.now().strftime("%Y-%m-%d"), "value": 0}
        user["career_switch_count"] = sw + 1
        self._save_user_data(group_id, user_id, user)
        lines = [f"✅ 成功转职为 {self._get_career_meta(target_cid)['name']}！", f"⭐ 起始称号：{user['career']['title']} | Lv.1", f"🧠 技能点：{user['career']['skill_points']}（已重置）"]
        self._add(lines, self._format_amount_change(coins_before, user["coins"], "💵 余额") if cost > 0 else "", f"⏳ 下次可转职时间：{cd_hours} 小时后" if cd_hours > 0 else "")
        return "\n".join(lines)

    async def choose_career(self, event: AstrMessageEvent):
        """切换或选择职业。"""
        group_id, user_id = self._event_ctx(event)
        target_text = self._extract_command_tail(event)
        if not target_text:
            yield event.plain_result("用法：/选择职业 职业名\n可用：/职业列表 查看全部")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            yield event.plain_result(self._choose_career_locked(group_id, user_id, target_text))

    def _calc_work_fatigue_gains(self, group_id: str, user_id: str, user_data: dict, fatigue_mult: float, effects: dict, status_mods: dict) -> Tuple[int, int]:
        mult = 1.0 - max(0.0, min(0.5, float(effects.get("work_fatigue_reduce", 0.0) or 0.0)))
        pet_red_mult = 1.0 - max(0.0, min(0.4, float(effects.get("pet_fatigue_reduce", 0.0) or 0.0)))
        smult = status_mods.get("fatigue_mult", 1.0)
        pg = max(0, int(int(int(self._cfg("work_fatigue_gain_pet", 12) * fatigue_mult) * mult * pet_red_mult) * smult))
        og = max(0, int(int(int(self._cfg("work_fatigue_gain_owner", 10) * fatigue_mult) * mult * pet_red_mult) * smult))
        cboss = self._get_user_company_boss(group_id, user_data, user_id)
        company = self._get_company(group_id, cboss) if cboss else None
        if company and not company.get("paused_reason"):
            creduce = max(0.0, 1.0 - max(1, min(COMPANY_MAX_LEVEL, int(company.get("level", 1)))) * COMPANY_FATIGUE_REDUCE_PER_LEVEL)
            pg, og = max(0, int(pg * creduce)), max(0, int(og * creduce))
        return pg, og

    async def _run_work_dispatch(self, event: AstrMessageEvent, group_id: str, user_data: dict, pets: list, *, work_debuff: float, income_mult: float, success_rate: float, pet_gain: int, owner_gain: int, fatigue_max: int, overwork_threshold: int, lines: List[str]) -> Tuple[int, int, int, List[str]]:
        if not pets:
            income = int(random.randint(10, 50) * work_debuff * income_mult)
            lines.append(f"你没有宠物，只能自己去打工，赚了 {income} 金币。")
            user_data["fatigue"] = min(fatigue_max, int(user_data.get("fatigue", 0) or 0) + owner_gain)
            return income, 1, 0, [f"😮‍💨 你打工增加疲劳 +{owner_gain}（当前 {user_data['fatigue']}/{fatigue_max}）"]
        total = ok_cnt = fail_cnt = 0
        tamer_b = 0.05 if (user_data.get("career") or {}).get("id") == "tamer" else 0.0
        wcap = self._cfg_float("max_pet_work_bonus", 1.0)
        for pid in pets:
            pet = self._get_user_data(group_id, pid)
            self._update_fatigue(pet)
            name, stage, prog = pet.get("nickname") or await self._fetch_nickname(event, pid), pet.get("evolution_stage", "普通"), self._get_pet_progression_modifiers(pet)
            fm = f"{prog.get('form_icon', '')}{prog['form_name']}·" if prog.get("form_name") else ""
            pfx = f"[{stage}]{fm}{PET_TRAITS.get(pet.get('pet_trait'), {}).get('icon', '')} {name}"
            wmult = bounded_additive_multiplier(
                (self._get_pet_trait_equipment_bonuses(group_id, user_data, pid).get("work_mult", 0.0), tamer_b,
                 self._get_pet_social_modifiers(group_id, user_data, pid).get("work_mult", 0.0), prog.get("work_mult", 0.0)), positive_cap=wcap)
            if random.random() < success_rate:
                base = random.randint(20, 80) + self._calculate_work_value_bonus(pet.get("value", 100))
                inc = int(base * (1 + prog.get("work_bonus", 0.0)) * wmult * work_debuff * self._get_disease_debuffs(pet).get("work_mult", 1.0) * income_mult)
                total, ok_cnt = total + inc, ok_cnt + 1
                sc, dark, shifted = self._get_pet_specialty_scene(pet, "work", True), self._get_dark_action_flavor(pet, "work_success"), self._grow_pet_specialty(pet, "worker", 2)
                self._add(lines, f"{pfx}：{random.choice(self.copywriting.get('success', ['打工成功！']))} +{inc}", f"   📖 {sc.get('text', '')}",
                          f"   🖤 {dark}" if dark else "", f"   🎯 专精偏移：它逐渐转向了【{shifted}】" if shifted else "")
                self._record_pet_story(pet, sc.get("tag", ""))
                self._record_pet_event(pet, f"打工成功，赚了 {inc} 金币", event_type="work")
                self._change_bond(user_data, pid, 1)
            else:
                loss = random.randint(10, 30)
                pet["value"] = max(100, pet["value"] - loss)
                self._sync_pet_evolution_state(pet)
                fail_cnt += 1
                sc, dark = self._get_pet_specialty_scene(pet, "work", False), self._get_dark_action_flavor(pet, "work_fail")
                self._add(lines, f"{pfx}：{random.choice(self.copywriting.get('failure', ['打工失败...']))} 身价-{loss} (当前{pet['value']})", f"   📖 {sc.get('text', '')}", f"   🌑 {dark}" if dark else "")
                self._grow_pet_specialty(pet, "worker", 1)
                self._record_pet_story(pet, sc.get("tag", ""))
                self._record_pet_event(pet, f"打工翻车，身价下降 {loss}", event_type="work")
                self._change_bond(user_data, pid, -1)
            pf = int(pet.get("fatigue", 0) or 0)
            if pf >= overwork_threshold:
                user_data["fatigue"] = min(fatigue_max, int(user_data.get("fatigue", 0) or 0) + owner_gain)
            else:
                pet["fatigue"] = min(fatigue_max, pf + pet_gain)
            self._save_user_data(group_id, pid, pet)
        return total, ok_cnt, fail_cnt, [f"😮‍💨 打工消耗体力：宠物优先 +{pet_gain}，宠物过劳(≥{overwork_threshold})时改加主人 +{owner_gain}。"]

    async def _settle_work_rewards(self, event: AstrMessageEvent, group_id: str, user_id: str, user_data: dict, pets: list, *, wt_id: str, wt_cfg: dict, total: int, ok_cnt: int, fail_cnt: int, effects: dict, smods: dict, injury_mult: float, exp_bonus_rate: float, coins_before: int, fatigue_note: List[str], lines: List[str]) -> None:
        self._inc_career_task_progress(user_data, "work_count")
        self._gain_work_proficiency(user_data, wt_id, ok_cnt, fail_cnt)
        total = max(0, int(int(total * (1.0 + effects.get("work_income_bonus", 0.0))) * smods.get("income_mult", 1.0)))
        if wt_id in ("merchant_stall", "collector_appraisal"):
            total = int(total * (1.0 + effects.get("merchant_stall_bonus", 0.0)))
        if wt_id == "protection_fee":
            roll = random.random()
            if roll < 0.2:
                add_h = self._cfg_int("work_protection_fee_jail_hours", 16)
                user_data["jailed_until"] = max(int(time.time()), int(user_data.get("jailed_until", 0) or 0)) + add_h * 3600
                user_data["jailed_reason"] = "收保护费时闹出乱子"
                user_data["prison_alertness"] = min(100, int(user_data.get("prison_alertness", 100) or 100) + 18)
                user_data["prison_riot"] = min(100, int(user_data.get("prison_riot", 0) or 0) + 12)
                self._add_criminal_record(group_id, user_id, "收保护费被抓")
                lines.append(f"🚔 你收保护费时被人举报，当场入狱 {add_h} 小时。")
            elif roll < 0.5:
                bonus = int(total * 0.35)
                total += bonus
                user_data["prison_alertness"] = min(100, int(user_data.get("prison_alertness", 100) or 100) + 6)
                lines.append(f"🕶 灰产抽成到手，额外捞到 {bonus} 金币，但风声也更紧了。")
        total = int(total * (1.0 + self._get_mansion_buffs(user_data)[0] + self._get_club_bonuses(group_id, user_data).get("work_mult", 0.0)))
        if user_data.get("shift_start", 0) > 0:
            sb = self._cfg_float("shift_work_bonus", 0.1)
            bamt = int(total * sb)
            total += bamt
            user_data["shift_work_count"] = user_data.get("shift_work_count", 0) + 1
            lines.append(f"🟢 在班加成 +{int(sb * 100)}%（+{bamt}）")
        cid, med_debt = (user_data.get("career") or {}).get("id", "unemployed"), user_data.get("medical_debt", 0)
        if cid == "medical_bankrupt" and med_debt > 0 and total > 0:
            ded = min(int(total * (0.2 + effects.get("medical_debt_payment_bonus", 0.0))), med_debt)
            total, user_data["medical_debt"] = total - ded, max(0, med_debt - ded)
            if ded > 0:
                lines.append(f"📋 白卡还债：强制扣除 {ded} 金币偿还医疗债务。")
        total, repay_lines = self._apply_income_loan_repay(group_id, user_id, user_data, total)
        lines.extend(repay_lines)
        master_id, tax_rate = user_data.get("master", ""), self._cfg("work_tax_rate", 0.3)
        if master_id and total > 0:
            tax, mdata = int(total * tax_rate), self._get_user_data(group_id, master_id)
            mbefore = mdata.get("coins", 0)
            mdata["coins"] = mbefore + tax
            self._save_user_data(group_id, master_id, mdata)
            mname = mdata.get("nickname") or await self._fetch_nickname(event, master_id)
            user_data["coins"] = user_data.get("coins", 0) + (total - tax)
            lines.extend([f"\n💸 上交主人({mname}) {int(tax_rate * 100)}%：{tax} 金币", f"💰 实得收入：{total - tax} 金币", self._format_amount_change(mbefore, mdata["coins"], f"👑 主人({mname})余额")])
        else:
            user_data["coins"] = user_data.get("coins", 0) + total
            lines.append(f"\n💰 总计获得 {total} 金币")

        self._add(lines, self._try_encounter(user_data, group_id, user_id, "work", event), self._try_work_encounter(group_id, user_id, user_data))
        base_rate = self._cfg_float("hospital_disease_base_rate", 0.01) * (self._cfg_float("shift_disease_rate_mult", 1.5) if self._is_on_shift(user_data) else 1.0)
        if base_rate > 0:
            if dname := self._try_trigger_disease(group_id, user_id, user_data, base_rate, "work"):
                lines.append(f"🤒 打工劳累，你不幸患上了{dname}！请及时去医院治疗。")
            for pid in pets:
                pet = self._get_user_data(group_id, pid)
                if pd := self._try_trigger_disease(group_id, pid, pet, base_rate * 0.5, "work"):
                    lines.append(f"🤒 {pet.get('nickname') or f'宠物{pid}'} 打工时生病了（{pd}）！请带它去医院。")
                self._save_user_data(group_id, pid, pet)
        if self._add_antibiotic_to_inventory(group_id, user_id, user_data):
            lines.append("💉 打工时意外获得【抗生素】！稀有管制药品，请妥善使用。")
        if inj := self._try_injury_event(group_id, user_id, user_data, self._cfg_float("injury_probability", 0.01) * injury_mult):
            lines.append(inj[0])
            self._check_hidden_career_unlock(user_data, group_id, user_id)
        self._add(lines, self._try_workplace_accident(group_id, user_id, user_data))

        base_exp = self._cfg_int("career_exp_base_work", 50)
        career_tip = self._gain_career_exp(group_id, user_id, user_data, base_exp + total // 20 + (int(base_exp * exp_bonus_rate) if exp_bonus_rate else 0), "work")
        lines.extend(self._inc_daily_task_progress(group_id, user_id, user_data, "daily_work_count", 1))
        lines.extend(self._inc_pet_commission_progress(group_id, user_id, user_data, "pet_work_count", 1))
        self._update_club_contrib(group_id, user_id, max(1, ok_cnt))
        self._set_cooldown(user_data, "work")
        self._save_user_data(group_id, user_id, user_data)
        if fatigue_note:
            lines.extend(["", *fatigue_note])
        self._add(lines, self._format_amount_change(coins_before, user_data["coins"], "💵 余额"),
                  f"📈 本次熟练度：{wt_cfg.get('name', wt_id)} {self._get_work_proficiency(user_data, wt_id)}",
                  career_tip, self._format_career_effects_hint(user_data, "work"))
        rtip = None
        if wt_spec := _WORK_TYPE_RESOURCES.get(wt_id):
            rtip = self._gain_career_resource(user_data, wt_spec[0], max(1, ok_cnt + (fail_cnt if wt_spec[1] else 0)))
            if wt_id == "insurance_sales" and (user_data.get("career") or {}).get("id") == "insurance_agent" and total > 0:
                ic_rate = min(0.4, max(0.0, float(effects.get("insurance_commission_rate", 0.0) or 0.0) * 0.5))
                if ic_rate > 0:
                    ibonus = int(total * ic_rate)
                    if ibonus > 0:
                        user_data["coins"] = int(user_data.get("coins", 0) or 0) + ibonus
                        lines.append(f"💼 推销佣金加成 +{ibonus} 金币")
        elif (cur_cid := (user_data.get("career") or {}).get("id", "unemployed")) in _CAREER_WORK_RESOURCES:
            rtip = self._gain_career_resource(user_data, cur_cid, max(1, ok_cnt + (fail_cnt if _CAREER_WORK_RESOURCES[cur_cid] else 0)))
        if rtip:
            lines.append(rtip)
            self._save_user_data(group_id, user_id, user_data)

    async def work(self, event: AstrMessageEvent):
        group_id, user_id = self._event_ctx(event)
        args = self._extract_command_args(event)
        work_arg = args[0] if args else ""
        jailed, rem = self._check_jailed(group_id, user_id)
        if jailed:
            yield event.plain_result(f"🔒 你还在监狱中，剩余 {rem // 3600}小时{(rem % 3600) // 60}分钟。")
            return
        if self._hospital_enabled():
            blocked, reason = self._check_economy_blocked(self._get_user_data(group_id, user_id))
            if blocked:
                yield event.plain_result(f"🏥 {reason}")
                return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user_data = self._get_user_data(group_id, user_id)
            self._ensure_work_profile(user_data)
            if self._get_user_company_boss(group_id, user_data, user_id):
                self._settle_company_daily(group_id)
            wt_id, wt_cfg = (self._resolve_work_type(work_arg, user_data) if self._cfg("work_types_enabled", True) else ("default", WORK_TYPES["default"]))
            wfit = self._get_work_type_fit(user_data, wt_id, wt_cfg)
            self._update_fatigue(user_data)
            blocked, left, rtype = self._check_resting_block(user_data)
            if blocked:
                yield event.plain_result(self._format_prison_action_block(left, rtype))
                return
            reports = self._pop_reports(user_data)
            cd_sec = self._cfg("work_cooldown", 3600)
            in_cd, rem = self._check_cooldown(user_data, "work", cd_sec)
            if in_cd:
                yield event.plain_result(self._format_cooldown_reminder(rem, f"⏰ 打工冷却中，剩余 {rem // 60}分{rem % 60}秒。"))
                return
            coins_before = user_data.get("coins", 0)
            wdebuff = self._get_disease_debuffs(user_data).get("work_mult", 1.0) * (self._cfg_float("casino_fracture_work_mult", 0.5) if user_data.get("casino_fracture_until", 0) > int(time.time()) else 1.0)
            lines = [f"【{wt_cfg.get('icon', '💼')} {wt_cfg.get('name', '打零工')} 报告】", f"📌 岗位适配：{self._format_work_fit_badge(wfit)}"]
            if reports:
                lines.extend(["【🛌 上次休息结算】", *reports[:6], ""])
            lines.extend(self._progress_diseases(group_id, user_id, user_data))
            effects = self._get_career_effects(user_data)
            smods = self._get_career_status_modifiers(user_data, (user_data.get("career") or {}).get("id", "unemployed"), "work")
            pg, og = self._calc_work_fatigue_gains(group_id, user_id, user_data, wt_cfg.get("fatigue_mult", 1.0) * wfit.get("fatigue_mult", 1.0), effects, smods)
            pets = self._get_user_pets(user_data)
            total, ok_cnt, fail_cnt, fnote = await self._run_work_dispatch(
                event, group_id, user_data, pets, work_debuff=wdebuff, income_mult=wt_cfg.get("income_mult", 1.0) * wfit.get("income_mult", 1.0),
                success_rate=max(0.45, min(0.98, wt_cfg.get("success_rate", 0.8) + wfit.get("success_bonus", 0.0))),
                pet_gain=pg, owner_gain=og, fatigue_max=self._cfg_int("fatigue_max", 100), overwork_threshold=self._cfg_int("fatigue_overwork_threshold", 85), lines=lines,
            )
            await self._settle_work_rewards(
                event, group_id, user_id, user_data, pets, wt_id=wt_id, wt_cfg=wt_cfg, total=total, ok_cnt=ok_cnt, fail_cnt=fail_cnt,
                effects=effects, smods=smods, injury_mult=wt_cfg.get("injury_rate", 1.0), exp_bonus_rate=wt_cfg.get("career_exp_bonus", 0) + wfit.get("exp_bonus", 0.0),
                coins_before=coins_before, fatigue_note=fnote, lines=lines,
            )
            yield event.plain_result("\n".join(lines))

    async def work_types_list(self, event: AstrMessageEvent):
        """查看可选的正经工作类型"""
        group_id, user_id = self._event_ctx(event)
        ud = self._get_user_data(group_id, user_id)
        cid = (ud.get("career") or {}).get("id", "unemployed")
        self._ensure_work_profile(ud)
        lines = ["【💼 正经工作类型】", "用法：/打工 [类型名]", ""]
        if fl := self._get_career_status_flavor(ud, cid, "work"):
            lines.extend([f"💬 {fl}", ""])
        for wid, cfg in WORK_TYPES.items():
            if wid == "default" or (wid == "protection_fee" and cid != "outlaw"):
                continue
            req = cfg.get("require_career", "")
            fit = self._get_work_type_fit(ud, wid, cfg)
            req_txt = f"（需{CAREER_DEFINITIONS.get(req, {}).get('name', req)}）" if req else ""
            lines.extend([
                f"{cfg.get('icon', '')} {cfg.get('name', '')}{req_txt}",
                f"   别名：{'、'.join(cfg.get('aliases', []))} | 基础收入×{cfg.get('income_mult', 1)} 疲劳×{cfg.get('fatigue_mult', 1)} 成功率{int(cfg.get('success_rate', 0.8) * 100)}%",
                f"   你的适配：{self._format_work_fit_badge(fit)} | 动态收入×{fit['income_mult']:.2f} | 动态成功率{int((cfg.get('success_rate', 0.8) + fit['success_bonus']) * 100)}%",
            ])
        yield event.plain_result("\n".join(lines))

    async def shift_clock_in(self, event: AstrMessageEvent):
        """打卡上班，开始计班。"""
        group_id, user_id = self._event_ctx(event)
        args = self._extract_command_args(event)
        work_arg = args[0] if args else ""
        if self._check_jailed(group_id, user_id)[0]:
            yield event.plain_result("🔒 你还在监狱中，无法上班。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            ud = self._get_user_data(group_id, user_id)
            self._ensure_work_profile(ud)
            if ud.get("shift_start", 0) > 0:
                yield event.plain_result("⚠️ 你已经在上班中了，请先 /下班 再重新上班。")
                return
            cid = (ud.get("career") or {}).get("id", "unemployed")
            wt_id, wt_cfg = (self._resolve_work_type(work_arg, ud) if self._cfg("work_types_enabled", True) else ("default", WORK_TYPES["default"]))
            ud.update(shift_start=int(time.time()), shift_career=cid, shift_work_type=wt_id, shift_work_count=0)
            self._save_user_data(group_id, user_id, ud)
            fl = self._get_career_status_flavor(ud, cid, "shift")
            if cid == "gambler":
                mode_tip = "📌 在班期间可正常参与赌场玩法并累计出勤次数，下班时按在班时长结算工资与职业经验。"
            elif cid == "smuggler":
                mode_tip = "📌 在班期间可正常走私并累计出勤次数，下班时按在班时长结算工资与职业经验。"
            elif cid == "outlaw":
                mode_tip = "📌 在班期间可正常抢劫与暗杀并累计出勤次数，下班时按在班时长结算工资与职业经验。"
            elif cid == "wall_street_wolf":
                mode_tip = "📌 在班期间买卖金融标的、购入情报或做账均可累计出勤次数，下班时按在班时长结算工资与职业经验。"
            else:
                mode_tip = "📌 在班期间打工可享额外收益，下班时按在班时长结算工资与职业经验。"
            yield event.plain_result(
                f"✅ 已打卡【{self._get_shift_config(cid).get('name', '值班')}】！\n"
                f"💼 本班岗位：{wt_cfg.get('name', '打零工')}（{self._format_work_fit_badge(self._get_work_type_fit(ud, wt_id, wt_cfg))}）\n"
                f"{mode_tip}\n{f'💬 {fl}' + chr(10) if fl else ''}👉 记得 /下班 结算哦（至少在班 30 分钟）。"
            )

    async def shift_clock_out(self, event: AstrMessageEvent):
        """下班结算：按在班时长与职业发放工资与职业经验。"""
        group_id, user_id = self._event_ctx(event)
        if self._check_jailed(group_id, user_id)[0]:
            yield event.plain_result("🔒 你还在监狱中，无法下班。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            ud = self._get_user_data(group_id, user_id)
            if (shift_start := ud.get("shift_start", 0)) <= 0:
                yield event.plain_result("⚠️ 你当前没有在上班，请先 /上班 打卡。")
                return
            dur, cid = int(time.time()) - shift_start, ud.get("shift_career", (ud.get("career") or {}).get("id", "unemployed"))
            scfg, wt_id = self._get_shift_config(cid), ud.get("shift_work_type", "default")
            name_end, sfit = scfg.get("name_end", "下班"), self._get_work_type_fit(ud, wt_id, WORK_TYPES.get(wt_id, WORK_TYPES["default"]))
            if dur < SHIFT_MIN_DURATION_SEC:
                yield event.plain_result(f"⏰ 在班时间不足 30 分钟，无法结算。再坚持 {(SHIFT_MIN_DURATION_SEC - dur) // 60} 分钟即可 {name_end}。")
                return
            eff_sec, wc = min(dur, SHIFT_MAX_DURATION_SEC), ud.get("shift_work_count", 0)
            hours = eff_sec / 3600.0
            effects, smods = self._get_career_effects(ud), self._get_career_status_modifiers(ud, cid, "shift")
            att = int(min(wc * 20, 200) * (1.0 + effects.get("shift_attendance_bonus", 0.0)))
            if eff_sec >= 6 * 3600 and wc >= 3:
                att = int(att * (1.0 + effects.get("shift_overtime_bonus", 0.0)))
            att = max(0, int(att * smods.get("attendance_mult", 1.0)))
            base_sal = int(self._cfg_int("shift_base_salary_per_hour", SHIFT_BASE_SALARY_PER_HOUR) * hours * scfg.get("salary_mult", 1.0) * sfit.get("income_mult", 1.0))
            salary = max(0, int(int((base_sal + att) * (1.0 + effects.get("shift_salary_bonus", 0.0))) * smods.get("salary_mult", 1.0)))
            exp_gain = int(self._cfg_int("shift_base_exp_per_hour", SHIFT_BASE_EXP_PER_HOUR) * hours * scfg.get("exp_mult", 1.0) * (1.0 + sfit.get("exp_bonus", 0.0)))
            ud["coins"] = ud.get("coins", 0) + salary
            ud.update(shift_start=0, shift_career="", shift_work_type="", shift_work_count=0)
            self._gain_work_proficiency(ud, wt_id, max(1, wc or 1), 0)
            ctip = self._gain_career_exp(group_id, user_id, ud, exp_gain, "work")
            rtip = self._gain_career_resource(ud, cid, max(spec[1], int(hours * spec[0]) + (wc if spec[2] else 0))) if (spec := _SHIFT_RESOURCES.get(cid)) else None
            self._save_user_data(group_id, user_id, ud)
            fl = self._get_career_status_flavor(ud, cid, "shift")
            lines = [f"✅ 已{name_end}！【在班时长】{int(dur // 3600)}小时{int((dur % 3600) // 60)}分钟", f"💰 工资 +{salary} 金币" + (f"（含全勤奖 +{att}）" if att > 0 else ""), self._format_amount_change(ud["coins"] - salary, ud["coins"], "💵 余额")]
            self._add(lines, ctip, rtip, f"💬 {fl}" if fl else "")
            yield event.plain_result("\n".join(lines))

    async def shift_status(self, event: AstrMessageEvent):
        """查看当前是否在班及在班时长。"""
        group_id, user_id = self._event_ctx(event)
        ud = self._get_user_data(group_id, user_id)
        if (shift_start := ud.get("shift_start", 0)) <= 0:
            yield event.plain_result("📭 当前未在上班。\n👉 使用 /上班 打卡开始计班。\n👉 如果你想走稳定收益路线，建议先用 /职业 看当前职业，再决定是否上班。")
            return
        wt_id = ud.get("shift_work_type", "default")
        shift_cid = ud.get("shift_career") or (ud.get("career") or {}).get("id", "unemployed")
        wt_cfg, min_sec = WORK_TYPES.get(wt_id, WORK_TYPES["default"]), getattr(self, "SHIFT_MIN_DURATION_SEC", SHIFT_MIN_DURATION_SEC)
        dur = int(time.time()) - shift_start
        rem = max(0, min_sec - dur)
        if shift_cid == "gambler":
            count_line, action_tip = f"📋 在班期间出勤次数：{ud.get('shift_work_count', 0)}（下班时可有全勤奖）", "👉 现在可继续参与赌场玩法并累计出勤奖，也可 /打工 拿在班加成。"
        elif shift_cid == "smuggler":
            count_line, action_tip = f"📋 在班期间出勤次数：{ud.get('shift_work_count', 0)}（下班时可有全勤奖）", "👉 现在可继续走私并累计出勤奖，也可 /打工 拿在班加成。"
        elif shift_cid == "outlaw":
            count_line, action_tip = f"📋 在班期间出勤次数：{ud.get('shift_work_count', 0)}（下班时可有全勤奖）", "👉 现在可继续抢劫或暗杀并累计出勤奖，也可 /打工 拿在班加成。"
        elif shift_cid == "wall_street_wolf":
            count_line, action_tip = f"📋 在班期间出勤次数：{ud.get('shift_work_count', 0)}（下班时可有全勤奖）", "👉 现在可继续买卖金融标的、购入情报或做账并累计出勤奖，也可 /打工 拿在班加成。"
        else:
            count_line, action_tip = f"📋 在班期间打工次数：{ud.get('shift_work_count', 0)}（下班时可有全勤奖）", "👉 现在可继续 /打工，吃到在班加成并累计全勤奖。"
        yield event.plain_result("\n".join([
            f"🟢 【{self._get_shift_config(shift_cid).get('name', '值班')}中】",
            f"💼 本班岗位：{wt_cfg.get('name', '打零工')}（{self._format_work_fit_badge(self._get_work_type_fit(ud, wt_id, wt_cfg))}）",
            f"⏱️ 已持续 {dur // 3600}小时{(dur % 3600) // 60}分钟",
            count_line,
            action_tip,
            f"👉 距离可 /下班 还差 {rem // 3600}小时{(rem % 3600) // 60}分钟（至少 {max(1, int(min_sec // 60))} 分钟）。" if rem > 0 else "👉 已满足最低工时，可选择 /下班 结算，或继续 /打工 后再下班。",
        ]))

    async def company_create(self, event: AstrMessageEvent):
        """创建公司：/创建公司 公司名"""
        name = (self._extract_command_tail(event) or "未命名公司")[:20]
        def _op(gid, uid):
            ud = self._get_user_data(gid, uid)
            if self._get_user_company_boss(gid, ud, uid):
                return False, "❌ 你已在其他公司，请先 /离开公司。"
            if self._get_company(gid, uid):
                return False, "❌ 你已经是老板，无法重复创建。"
            self.company_data.setdefault(gid, {})[uid] = {
                "name": name, "boss_id": uid, "level": 1, "members": [uid], "created_at": int(time.time()),
                "last_settle_date": "", "bankruptcy_countdown": 0, "paused_reason": "", "last_team_building_date": "",
            }
            self._set_user_company_boss(gid, ud, uid)
            ud["company_boss_id"] = uid
            self._save_user_data(gid, uid, ud)
            return True, f"✅ 公司【{name}】创建成功！你是老板。可用 /公司列表 查看，邀请他人 /加入公司 @你。"
        yield event.plain_result(await self._run_company_tx(event, "创建公司", _op))

    async def company_join(self, event: AstrMessageEvent):
        """加入公司：/加入公司 @老板 或 /加入公司 公司名"""
        group_id, user_id = self._event_ctx(event)
        target_id, cargs = self._extract_target(event), self._extract_command_args(event)
        company_name = (" ".join(cargs).strip() or None) if cargs and not target_id else None
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            if (tx := self._begin_company_transaction()) is None:
                yield event.plain_result("❌ 数据存储当前不可用，公司操作已取消，请检查存储后重试。")
                return
            user_data = self._get_user_data(group_id, user_id)
            if user_data.get("company_boss_id"):
                if self._get_user_company_boss(group_id, user_data, user_id):
                    yield event.plain_result("❌ 你已在公司中，请先 /离开公司。")
                    return
            elif self._get_user_company_boss(group_id, user_data, user_id):
                yield event.plain_result("❌ 你已在公司中，请先 /离开公司。")
                return
            boss_id = target_id if (target_id and self._get_company(group_id, target_id)) else (
                next((b for b, c in (self.company_data.get(group_id) or {}).items() if isinstance(c, dict) and c.get("name") == company_name), None) if company_name else None
            )
            if not boss_id:
                yield event.plain_result("❌ 请 /加入公司 @公司老板 或 /加入公司 公司名。未找到该公司。")
                return
            company = self._get_company(group_id, boss_id)
            if user_id in company.get("members", []):
                yield event.plain_result("❌ 你已是该公司成员。")
                return
            company.setdefault("members", [boss_id])
            if user_id not in company["members"]:
                company["members"].append(user_id)
            self._set_user_company_boss(group_id, user_data, boss_id)
            user_data["company_boss_id"] = boss_id
            self._save_user_data(group_id, user_id, user_data)
            if err := self._commit_company_tx(tx, "加入公司", lambda: (d := bool(self._save_data()), bool(self._save_company_data()) if d else False)):
                yield event.plain_result(err)
                return
        yield event.plain_result(f"✅ 你已加入【{company.get('name', '未命名')}】！打工可享公司疲劳减免，老板可 /团建 恢复全员疲劳。")

    async def company_leave(self, event: AstrMessageEvent):
        """离开当前公司"""
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            if (tx := self._begin_company_transaction()) is None:
                yield event.plain_result("❌ 数据存储当前不可用，公司操作已取消，请检查存储后重试。")
                return
            user_data = self._get_user_data(group_id, user_id)
            boss_id = self._get_user_company_boss(group_id, user_data, user_id)
            if not boss_id:
                yield event.plain_result("❌ 你未加入任何公司。")
                return
            company = self._get_company(group_id, boss_id)
            if not company:
                self._set_user_company_boss(group_id, user_data, None)
                user_data["company_boss_id"] = None
                self._save_user_data(group_id, user_id, user_data)
                if err := self._commit_company_tx(tx, "清理公司状态", lambda: (bool(self._save_data()), True), "❌ 公司状态保存失败，已恢复原状态；请检查存储后重试。"):
                    yield event.plain_result(err)
                    return
                yield event.plain_result("❌ 原公司已不存在，已清除你的公司状态。")
                return
            if boss_id == user_id:
                yield event.plain_result("❌ 老板请用 /解散公司 解散公司，不能直接离开。")
                return
            company["members"] = [m for m in company.get("members", []) if m != user_id]
            self._set_user_company_boss(group_id, user_data, None)
            user_data["company_boss_id"] = None
            self._save_user_data(group_id, user_id, user_data)
            if err := self._commit_company_tx(tx, "离开公司", lambda: (d := bool(self._save_data()), bool(self._save_company_data()) if d else False)):
                yield event.plain_result(err)
                return
        yield event.plain_result("✅ 已离开公司。")

    async def company_info(self, event: AstrMessageEvent):
        """查看所在公司信息（会触发当日结算）"""
        group_id, user_id = self._event_ctx(event)
        if getattr(self, "_file_load_failed", {}).get("company"):
            yield event.plain_result("❌ 公司数据当前不可用，请检查存储后重试。")
            return
        settle_msgs = self._settle_company_daily(group_id)
        user_data = self._get_user_data(group_id, user_id)
        boss_id = self._get_user_company_boss(group_id, user_data, user_id)
        if not boss_id:
            if settle_msgs:
                yield event.plain_result("📋 今日公司结算：\n" + "\n".join(settle_msgs) + "\n\n你未加入任何公司。")
            else:
                yield event.plain_result("❌ 你未加入任何公司。可用 /公司列表 查看群内公司，/加入公司 @老板 加入。")
            return
        company = self._get_company(group_id, boss_id)
        if not company:
            self._set_user_company_boss(group_id, user_data, None)
            user_data["company_boss_id"] = None
            self._save_user_data(group_id, user_id, user_data)
            yield event.plain_result("❌ 原公司已不存在。")
            return
        level, members = company.get("level", 1), company.get("members", [])
        lines = ([*settle_msgs, ""] if settle_msgs else []) + [
            f"🏢 【{company.get('name', '未命名')}】 Lv.{level}",
            f"👑 老板：{boss_id}（你{'是老板' if boss_id == user_id else '是员工'}）",
            f"👥 成员：{len(members)} 人（员工 {max(0, len(members) - 1)}）",
            f"📉 打工疲劳减免：{int(level * COMPANY_FATIGUE_REDUCE_PER_LEVEL * 100)}%",
        ]
        if company.get("paused_reason"):
            lines.append(f"⏸️ 暂停状态：{company['paused_reason']}（补充资金后自动恢复）")
        elif company.get("bankruptcy_countdown", 0) > 0:
            lines.append(f"⚠️ 破产倒计时：{company['bankruptcy_countdown']}/{COMPANY_BANKRUPTCY_DAYS} 天")
        if boss_id == user_id:
            self._add(lines, f"⬆️ 升级到 Lv.{level + 1} 需 {fee} 金币：/公司升级" if (level < COMPANY_MAX_LEVEL and (fee := COMPANY_LEVEL_UP_FEE.get(level + 1))) else "", "🎉 团建：/团建（每日一次，恢复全员疲劳）")
        yield event.plain_result("\n".join(lines))

    async def company_list(self, event: AstrMessageEvent):
        """查看本群所有公司"""
        group_id = str(event.message_obj.group_id)
        if getattr(self, "_file_load_failed", {}).get("company"):
            yield event.plain_result("❌ 公司数据当前不可用，请检查存储后重试。")
            return
        self._settle_company_daily(group_id)
        groups = self.company_data.get(group_id, {})
        valid_groups = {b: c for b, c in groups.items() if isinstance(c, dict)} if isinstance(groups, dict) else {}
        if not valid_groups:
            yield event.plain_result("📋 本群暂无公司。可用 /创建公司 公司名 创建。")
            return
        yield event.plain_result("\n".join(["📋 【本群公司列表】", *(f"· 【{c.get('name', '未命名')}】 Lv.{c.get('level', 1)} 老板 {b} 成员{len(c.get('members', []))}人" for b, c in valid_groups.items()), "\n👉 /加入公司 @老板 加入某公司"]))

    async def company_upgrade(self, event: AstrMessageEvent):
        """老板消耗金币升级公司（最高10级）"""
        def _op(gid, uid):
            company = self._get_company(gid, uid)
            if not company or company.get("boss_id") != uid:
                return False, "❌ 只有公司老板可以升级。"
            level = max(1, min(COMPANY_MAX_LEVEL, int(company.get("level", 1))))
            fee = COMPANY_LEVEL_UP_FEE.get(level + 1) if level < COMPANY_MAX_LEVEL else None
            if not fee:
                return False, "✅ 公司已是最高等级。"
            ud = self._get_user_data(gid, uid)
            if int(ud.get("coins", 0) or 0) < fee:
                return False, f"❌ 升级需 {fee} 金币，当前余额不足。"
            ud["coins"] = int(ud.get("coins", 0) or 0) - fee
            company["level"] = level + 1
            self._save_user_data(gid, uid, ud)
            return True, f"✅ 公司已升级至 Lv.{level + 1}！打工疲劳减免提升，老板日收入增加。"
        yield event.plain_result(await self._run_company_tx(event, "公司升级", _op))

    async def company_team_building(self, event: AstrMessageEvent):
        """公司团建：消耗金币为全员恢复疲劳（每日一次）"""
        group_id, user_id = self._event_ctx(event)
        today = datetime.now().strftime("%Y-%m-%d")
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            if (tx := self._begin_company_transaction()) is None:
                yield event.plain_result("❌ 数据存储当前不可用，公司操作已取消，请检查存储后重试。")
                return
            self._settle_company_daily(group_id)
            user_data = self._get_user_data(group_id, user_id)
            if not (boss_id := self._get_user_company_boss(group_id, user_data, user_id)):
                yield event.plain_result("❌ 你未加入公司。")
                return
            if not (company := self._get_company(group_id, boss_id)):
                yield event.plain_result("❌ 公司不存在。")
                return
            if company.get("last_team_building_date") == today:
                yield event.plain_result("❌ 今日已团建过，明天再来。")
                return
            members = company.get("members", [])
            cost_per = COMPANY_TEAM_BUILDING_COST_PER_MEMBER
            total_cost = len(members) * cost_per
            boss_data = self._get_user_data(group_id, boss_id)
            if int(boss_data.get("coins", 0) or 0) < total_cost:
                yield event.plain_result(f"❌ 团建需老板支付 {total_cost} 金币（{len(members)} 人×{cost_per}），老板余额不足。")
                return
            boss_data["coins"] = int(boss_data.get("coins", 0) or 0) - total_cost
            self._save_user_data(group_id, boss_id, boss_data)
            recover = COMPANY_TEAM_BUILDING_FATIGUE_RECOVER
            for uid in members:
                ud = self._get_user_data(group_id, uid)
                ud["fatigue"] = max(0, int(ud.get("fatigue", 0) or 0) - recover)
                self._save_user_data(group_id, uid, ud)
            company["last_team_building_date"] = today
            if err := self._commit_company_tx(tx, "团建", lambda: (d := bool(self._save_data()), bool(self._save_company_data()) if d else False)):
                yield event.plain_result(err)
                return
        yield event.plain_result(f"🎉 团建成功！全员疲劳 -{recover}，老板支付 {total_cost} 金币。")

    async def company_disband(self, event: AstrMessageEvent):
        """老板解散公司"""
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            if (tx := self._begin_company_transaction()) is None:
                yield event.plain_result("❌ 数据存储当前不可用，公司操作已取消，请检查存储后重试。")
                return
            company = self._get_company(group_id, user_id)
            if not company or company.get("boss_id") != user_id:
                yield event.plain_result("❌ 只有老板可以解散公司。")
                return
            name = company.get("name", "未命名")
            for uid in company.get("members", []):
                ud = self._get_user_data(group_id, uid)
                self._set_user_company_boss(group_id, ud, None)
                ud["company_boss_id"] = None
                self._save_user_data(group_id, uid, ud)
            self.company_data.get(group_id, {}).pop(user_id, None)
            if err := self._commit_company_tx(tx, "解散公司", lambda: (d := bool(self._save_data()), bool(self._save_company_data()) if d else False)):
                yield event.plain_result(err)
                return
        yield event.plain_result(f"✅ 公司【{name}】已解散。")

    def _settle_idle_rewards(self, group_id: str, user_id: str, user: Dict) -> Tuple[bool, List[str]]:
        """Settle up to 72 hours of daily offline idle growth. Caller must hold the user lock."""
        now = int(time.time())
        claim_sec, cd_left = idle_window(user.get("last_idle_settlement", 0), now, self._cfg_int("idle_max_hours", 72), self._cfg_int("idle_min_hours", 20))
        if claim_sec <= 0:
            return False, [f"⏳ 挂机收益正在累积，约 {cd_left // 3600} 小时 {(cd_left % 3600) // 60} 分钟后可再次结算。"]
        days, pets = claim_sec / 86400.0, list(user.get("pets", []) or [])
        mult = 1.0 + max(0.0, float(self._get_career_effects(user).get("work_income_bonus", 0.0) or 0.0)) + max(0.0, float(self._get_mansion_buffs(user)[0] or 0.0)) + max(0.0, float(self._get_club_bonuses(group_id, user).get("idle_mult", 0.0) or 0.0))
        income_raw = calculate_idle_income(
            days, len(pets), base_daily=self._cfg_int("idle_base_daily_income", 300),
            per_pet_daily=self._cfg_int("idle_per_pet_daily_income", 120), multiplier=mult, multiplier_cap=self._cfg_float("idle_income_multiplier_cap", 2.0),
        )
        income, repay_lines = self._apply_income_loan_repay(group_id, user_id, user, income_raw)
        user["coins"] = int(user.get("coins", 0) or 0) + income
        recover = int(self._cfg_float("fatigue_recover_per_hour", 5) * (claim_sec / 3600.0))
        user["fatigue"] = max(0, int(user.get("fatigue", 0) or 0) - recover)
        recovered = []
        if claim_sec >= 86400:
            diseases = user.setdefault("diseases", {})
            for did in list(diseases):
                if (sev := int((diseases.get(did) or {}).get("severity", 1) or 1)) <= 2:
                    diseases.pop(did, None)
                    recovered.append(DISEASES.get(did, {}).get("name", did))
                else:
                    diseases[did]["severity"] = sev - 1
        for pid in pets:
            pet = self._get_user_data(group_id, pid)
            pet["fatigue"] = max(0, int(pet.get("fatigue", 0) or 0) - recover)
            self._record_pet_event(pet, f"完成 {days:.1f} 天挂机休整", event_type="daily")
            self._save_user_data(group_id, pid, pet)
        ctip = self._gain_career_exp(group_id, user_id, user, max(1, int(self._cfg_float("career_exp_base_idle", 40) * days)), "work")
        user.update(last_idle_settlement=now, idle_streak=int(user.get("idle_streak", 0) or 0) + 1, idle_summary=f"{days:.1f}天 / {len(pets)}只宠物 / +{income}金币")
        lines = [
            f"🌙 挂机结算完成：累计 {claim_sec / 3600:.1f} 小时", f"🐾 参与宠物：{len(pets)} 只",
            f"💰 挂机收入：{income} 金币" + (f"（自动还债 {income_raw - income}）" if income < income_raw else ""),
            f"😌 疲劳恢复：{recover}",
        ]
        self._add(lines, f"💚 离线康复：{'、'.join(recovered)}" if recovered else "", *repay_lines, ctip,
                  *self._inc_daily_task_progress(group_id, user_id, user, "daily_idle_count", 1), *self._settle_company_daily(group_id)[:4])
        return True, lines

    async def idle_settlement(self, event: AstrMessageEvent):
        """Claim daily offline idle income and recovery."""
        group_id, user_id = self._event_ctx(event)
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}_{user_id}"):
            user = self._get_user_data(group_id, user_id)
            claimed, lines = self._settle_idle_rewards(group_id, user_id, user)
            if claimed:
                self._save_user_data(group_id, user_id, user)
        yield event.plain_result("\n".join(lines))
