"""Domain commands mixin: admin & cleanup confirmation workflow."""
import hmac
import re
import secrets
import time
from typing import List

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..constants import CLEANUP_CONFIRM_TIMEOUT_SEC
from ..runtime_bridge import fast_clone, session_lock_manager


class AdminMixin:
    def _init_admins(self) -> List[str]:
        admins = set()
        def _parse(val):
            if isinstance(val, list):
                for item in val:
                    _parse(item)
            elif isinstance(val, str):
                admins.update(s for p in re.split(r"[,;，；\s]+", val) if (s := p.strip()).isdigit())
            elif isinstance(val, (int, float)):
                admins.add(str(int(val)))
        _parse(self.config.get("admin_uins", []))
        try:
            if "admins_id" in self.config:
                _parse(self.config["admins_id"])
            gcfg = self.context.get_config()
            if isinstance(gcfg, dict) and "admins_id" in gcfg:
                _parse(gcfg["admins_id"])
        except Exception as e:
            logger.warning(f"[宠物市场] 从全局配置获取管理员失败: {e}")
        res = list(admins)
        logger.info(f"[宠物市场] 已加载 {len(res)} 个管理员: {res}") if res else logger.warning("[宠物市场] 未配置管理员列表，管理员指令将不可用。请在 WebUI 配置 admin_uins。")
        return res

    def _is_admin(self, user_id: str) -> bool:
        return str(user_id).strip() in self.admins

    async def give_me_money(self, event: AstrMessageEvent, amount: int):
        gid, uid = self._event_ctx(event)
        if not self._is_admin(uid):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        if amount <= 0 or amount > 10000:
            yield event.plain_result("❌ 一次最多 10000 金币。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            before = user.get("coins", 0)
            user["coins"] = before + amount
            self._save_user_data(gid, uid, user)
            yield event.plain_result(f"✅ 已发放 {amount} 金币。\n{self._format_amount_change(before, user['coins'], '💵 余额')}")

    async def cooldown_status(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        lines = self._get_cooldown_summary(self._get_user_data(gid, uid), gid, event)
        yield event.plain_result("⏳ 【冷却状态】\n" + "\n".join(lines) if lines else "✅ 当前无冷却中的操作，可自由行动。")

    async def skip_cooldown(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._is_admin(uid):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{uid}"):
            user = self._get_user_data(gid, uid)
            user["cooldowns"] = {}
            self._save_user_data(gid, uid, user)
            yield event.plain_result("✅ 已清空所有冷却时间。")

    async def admin_give_coins(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._is_admin(uid):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        target_id, amount = self._extract_target_and_amount(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定用户。")
            return
        if not amount or amount <= 0 or amount > 100000:
            yield event.plain_result("❌ 请指定有效金额（1-100000）。用法: /管理员发金币 @用户 金额")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{target_id}"):
            target = self._get_user_data(gid, target_id)
            target["coins"] = target.get("coins", 0) + amount
            self._save_user_data(gid, target_id, target)
            tname = target.get("nickname") or await self._fetch_nickname(event, target_id)
            yield event.plain_result(f"✅ 已向 {tname} 发放 {amount} 金币。")

    async def manual_cleanup(self, event: AstrMessageEvent):
        uid = str(event.get_sender_id())
        if not self._is_admin(uid):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        group_raw = getattr(event.message_obj, "group_id", None)
        if not group_raw:
            yield event.plain_result("❌ 该指令只能在群聊中使用。")
            return
        gid = str(group_raw)
        removed, token = len(self._get_pets_in_group(gid)), secrets.token_hex(3).upper()
        self._pending_cleanups[(gid, uid)] = {"token": token, "expires_at": time.monotonic() + CLEANUP_CONFIRM_TIMEOUT_SEC, "removed": removed}
        yield event.plain_result(f"⚠️ 即将清空本群 {removed} 条宠物数据。请在 {CLEANUP_CONFIRM_TIMEOUT_SEC} 秒内发送 /确认清理 {token}；发送 /取消清理 {token} 可取消。")

    def _get_cleanup_confirmation(self, event: AstrMessageEvent):
        group_raw = getattr(event.message_obj, "group_id", None)
        if not group_raw:
            return None
        key = (str(group_raw), str(event.get_sender_id()))
        parts = (event.message_str or "").split()
        token = parts[1].strip().upper() if len(parts) >= 2 else ""
        pending = self._pending_cleanups.get(key)
        if not pending:
            return None
        if time.monotonic() > float(pending["expires_at"]):
            self._pending_cleanups.pop(key, None)
            return None
        return (key, pending) if token and hmac.compare_digest(str(pending["token"]), token) else None

    async def confirm_cleanup(self, event: AstrMessageEvent):
        if not self._is_admin(str(event.get_sender_id())):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        confirmation = self._get_cleanup_confirmation(event)
        if not confirmation:
            yield event.plain_result("❌ 确认码无效、已过期或用法错误。请重新发送 /手动清理。")
            return
        key, pending = confirmation
        group_id = key[0]
        async with session_lock_manager.acquire_lock(f"pet_market_{group_id}__cleanup"):
            cur = self._pending_cleanups.get(key)
            if not cur or str(cur.get("token")) != str(pending.get("token")) or time.monotonic() > float(cur.get("expires_at", 0)):
                yield event.plain_result("❌ 确认码无效、已过期或已被使用。请重新发送 /手动清理。")
                return
            pending = cur
            tx = self._begin_company_transaction()
            if tx is None:
                yield event.plain_result("❌ 数据存储当前不可用，清理操作已取消，请检查存储后重试。")
                return
            self._pending_cleanups.pop(key, None)
            prev_companies = fast_clone(getattr(self, "company_data", {}).get(group_id, {}))
            self.pet_data[group_id] = {}
            if isinstance(getattr(self, "company_data", None), dict):
                self.company_data[group_id] = {}
            for gu in (self.global_user_data or {}).values():
                if isinstance(gu, dict) and isinstance((cbg := gu.get("company_boss_by_group")), dict):
                    for rg in list(cbg):
                        if str(rg) == group_id:
                            cbg.pop(rg, None)
            self._set_group_profile_cleared(group_id, tombstone={"group_id": group_id, "cleared_at": int(time.time()), "removed": int(pending.get("removed", 0) or 0), "pet_data_cleared": True, "pet_equipment_cleared": True, "bond_map_cleared": True})
            self._mark_dirty()
            data_saved = False
            if not self._save_data():
                save_ok = False
            else:
                data_saved = save_ok = True
            company_save_failed = False
            if save_ok and prev_companies and not self._save_company_data():
                save_ok, company_save_failed = False, True
            if not save_ok:
                rollback_ok = self._rollback_company_transaction(tx)
                comp_ok = bool(self._save_data()) if (company_save_failed and data_saved) else True
                self._mark_dirty()
                if not rollback_ok or not comp_ok:
                    self._mark_fail_closed("company")
                    yield event.plain_result("❌ 清理保存失败，数据状态无法确认，请检查存储后再重试。")
                    return
                yield event.plain_result("❌ 清理保存失败，已恢复本群数据；请检查存储后重试。")
                return
        yield event.plain_result(f"✅ 已清空本群所有数据，共 {pending['removed']} 条。")

    async def cancel_cleanup(self, event: AstrMessageEvent):
        if not self._is_admin(str(event.get_sender_id())):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        conf = self._get_cleanup_confirmation(event)
        if not conf:
            yield event.plain_result("❌ 确认码无效、已过期或用法错误。")
            return
        self._pending_cleanups.pop(conf[0], None)
        yield event.plain_result("✅ 已取消本群数据清理。")

    async def release_jail(self, event: AstrMessageEvent):
        gid, uid = self._event_ctx(event)
        if not self._is_admin(uid):
            yield event.plain_result("❌ 你没有权限使用该指令。")
            return
        target_id = self._extract_target(event)
        if not target_id:
            yield event.plain_result("❌ 请使用@或QQ号指定用户。")
            return
        async with session_lock_manager.acquire_lock(f"pet_market_{gid}_{target_id}"):
            target = self._get_user_data(gid, target_id)
            target.update(
                jailed_until=0,
                jailed_reason="",
                prison_class="",
                death_countdown_until=0,
                death_accept=False,
                prison_confinement_until=0,
                prison_rest_until=0,
                prison_wound_level=0,
            )
            self._save_user_data(gid, target_id, target)
            tname = target.get("nickname") or await self._fetch_nickname(event, target_id)
            yield event.plain_result(f"✅ 已释放 {tname} 出监狱。")
