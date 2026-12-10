"""AstrBot entrypoint for astrbot_plugin_pet_market_plus (173 commands bound to __name__)."""
import asyncio
import functools
import importlib
import inspect
from typing import Optional, Tuple

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Star
from astrbot.core.utils.session_lock import session_lock_manager

_PKG = f"{__package__}.pet_market" if __package__ else "pet_market"
_const = importlib.import_module(f"{_PKG}.constants")
_domains = importlib.import_module(f"{_PKG}.domains")
_rb = importlib.import_module(f"{_PKG}.runtime_bridge")
globals().update({k: v for k, v in vars(_const).items() if not k.startswith("__")})
MarketManager = importlib.import_module(f"{_PKG}.market_manager").MarketManager
HelpersMixin = importlib.import_module(f"{_PKG}.helpers").HelpersMixin
StorageMixin = importlib.import_module(f"{_PKG}.storage").StorageMixin

LOAD_MISSING, LOAD_RECOVERED, LOAD_UNRECOVERABLE, LOAD_VALID = _rb.LOAD_MISSING, _rb.LOAD_RECOVERED, _rb.LOAD_UNRECOVERABLE, _rb.LOAD_VALID
USER_SCHEMA_VERSION, PersistenceUnavailableError = _rb.USER_SCHEMA_VERSION, _rb.PersistenceUnavailableError
atomic_write_json, atomic_write_yaml, quarantine_corrupt_file = _rb._real_atomic_write_json, _rb._real_atomic_write_yaml, _rb._real_quarantine_corrupt_file
copy_to_unique_backup, rotate_backups = _rb.copy_to_unique_backup, _rb.rotate_backups
load_json_or_default, load_json_state, load_state_with_backups = _rb.load_json_or_default, _rb.load_json_state, _rb.load_state_with_backups
load_yaml_or_default, load_yaml_state = _rb.load_yaml_or_default, _rb.load_yaml_state
migrate_user_data_schema, normalize_user_containers = _rb.migrate_user_data_schema, _rb.normalize_user_containers
bounded_additive_multiplier, bounded_probability, calculate_release_refund = _rb.bounded_additive_multiplier, _rb.bounded_probability, _rb.calculate_release_refund
calculate_idle_income, idle_window = _rb.calculate_idle_income, _rb.idle_window
_rb.bind_main_module(__name__)


def _state_guarded_command(function):
    @functools.wraps(function)
    async def guarded(self, event, *args, **kwargs):
        if getattr(self, "_data_load_failed", False):
            yield event.plain_result("❌ 数据存储当前不可用，操作已取消，请检查存储后重试。")
            return
        inner = function(self, event, *args, **kwargs)
        try:
            while True:
                try:
                    async with self._persistence_transaction_scope():
                        try:
                            self._sync_sender_nickname_from_event(event)
                        except Exception:
                            pass
                        result = await inner.__anext__()
                except StopAsyncIteration:
                    break
                except PersistenceUnavailableError:
                    yield event.plain_result("❌ 数据存储当前不可用，操作已取消，请检查存储后重试。")
                    break
                yield result
        finally:
            try:
                await inner.aclose()
            except Exception:
                pass
    return guarded


_NO_TX_LOCK_COMMANDS = frozenset({
    "pet_menu", "basic_menu", "casino_menu", "finance_menu", "crime_menu",
    "police_menu", "prison_menu", "rank_menu", "admin_menu", "config_help", "market_help",
})


def _guard_public_async_commands(cls):
    for name, fn in list(vars(cls).items()):
        if (
            not name.startswith("_")
            and name not in _NO_TX_LOCK_COMMANDS
            and inspect.isasyncgenfunction(fn)
            and not getattr(fn, "_pet_state_guarded", False)
        ):
            wrapped = _state_guarded_command(fn)
            wrapped._pet_state_guarded = True
            setattr(cls, name, wrapped)
    return cls


COMMAND_ROUTES: Tuple[Tuple[str, str, Optional[Tuple[str, ...]]], ...] = (
    ("pet_menu", "宠物菜单", ("宠物帮助",)), ("basic_menu", "基础菜单", None), ("casino_menu", "娱乐菜单", None),
    ("finance_menu", "金融菜单", None), ("crime_menu", "黑市菜单", None), ("police_menu", "警察菜单", None),
    ("prison_menu", "监狱菜单", None), ("rank_menu", "排行菜单", None), ("admin_menu", "管理菜单", None),
    ("config_help", "配置帮助", ("配置菜单",)), ("career_profile", "职业", ("当前职业", "职业信息")),
    ("career_skills_view", "职业技能", ("技能列表", "技能树", "职业技能树")), ("career_add_skillpoint", "加技能点", ("技能加点", "职业加点")),
    ("career_list", "职业列表", ("可选职业", "职业大全")), ("career_task_view", "职业任务", ("晋升任务",)),
    ("choose_career", "选择职业", ("职业选择", "转职")), ("pet_list", "宠物市场", None), ("purchase_pet", "购买宠物", None),
    ("list_pet_for_sale", "挂牌", ("上架", "挂牌出售")), ("unlist_pet_for_sale", "取消挂牌", ("下架",)), ("release_pet", "放生宠物", None),
    ("work", "打工", None), ("work_types_list", "打工类型", ("工作类型", "打工列表")), ("shift_clock_in", "上班", ("开始上班", "打卡")),
    ("shift_clock_out", "下班", ("交班", "打卡下班", "打烊", "收工")), ("shift_status", "上班状态", ("在班状态", "打卡状态")),
    ("company_create", "创建公司", ("公司创建", "创办公司", "成立公司")), ("company_join", "加入公司", ("加入工会", "进公司")),
    ("company_leave", "离开公司", ("离开工会", "退出公司", "退出工会")), ("company_info", "公司信息", ("公司", "公司状态", "我的公司")),
    ("company_list", "公司列表", ("企业列表",)), ("company_upgrade", "公司升级", ("升级公司",)),
    ("company_team_building", "团建", ("公司团建",)), ("company_disband", "解散公司", ("公司解散", "解散工会")),
    ("escape", "逃跑", None), ("pet_info", "宠物信息", ("宠物详情", "我的宠物")), ("pet_profile", "宠物档案", None),
    ("pet_log", "宠物日志", None), ("pet_equip", "宠物装备", ("给宠物装备", "装备宠物")),
    ("train_pet", "训练", None), ("ransom", "赎身", None), ("batch_train", "一键训练", ("全部训练", "批量训练", "训练全部")),
    ("my_pets", "我的宠物", None), ("bank_info", "银行信息", None), ("upgrade_bank", "升级信用", None),
    ("bank_interest_rate", "银行利息", None), ("collect_interest", "领取利息", None), ("deposit", "存款", None),
    ("withdraw", "取款", None), ("take_loan", "贷款", None), ("repay_loan", "还款", None),
    ("request_personal_loan", "请求借贷", ("借钱申请", "申请借贷")), ("approve_personal_loan", "同意借贷", ("同意借钱", "批准借贷")),
    ("reject_personal_loan", "拒绝借贷", ("拒绝借钱",)), ("repay_personal_loan", "还个人借贷", ("偿还个人借贷", "还借贷")),
    ("my_personal_loans", "我的借贷", ("个人借贷", "借贷", "借贷记录")), ("view_debt_detail", "查看债务", ("债务明细", "我的债务")),
    ("transfer", "转账", None), ("transfer_history", "转账记录", None), ("value_ranking", "宠物身价排行榜", None),
    ("coin_ranking", "宠物资金排行榜", None), ("total_rich_ranking", "群内十大首富", None), ("pk_battle", "PK", ("pk", "决斗", "对战")),
    ("rob", "抢劫", None), ("pay_rob_fine", "交罚款", None), ("go_to_jail", "坐牢", None),
    ("suicide_reset", "跳楼", ("重开", "重置人生")), ("give_me_money", "我发钱", None),
    ("cooldown_status", "冷却状态", ("冷却提醒", "查看冷却")), ("skip_cooldown", "跳过冷却", None),
    ("buy_house", "购买公寓", None), ("rent_house", "租房", None), ("mansion_list", "豪宅列表", None),
    ("buy_mansion", "购买豪宅", ("豪宅",)), ("mortgage_mansion", "抵押豪宅", ("抵押房产",)), ("redeem_mansion", "赎回豪宅", ("赎回房产",)),
    ("my_house", "我的公寓", ("我的房产",)), ("house_rest", "公寓休息", ("在家休息", "房间休息")),
    ("shop_view", "商店", ("道具商店",)), ("buy_item", "购买道具", None), ("my_inventory", "我的背包", ("背包",)),
    ("hospital", "医院", ("医疗", "治疗", "看病")), ("my_health", "我的病情", ("健康", "病情")),
    ("treat_pet", "治疗宠物", ("宠物治疗", "给宠物治疗")), ("illegal_market", "违禁品市场", None),
    ("use_illegal_item_cmd", "使用违禁品", None), ("smuggle_grid", "走私", ("走",)), ("destroy_illegal_item", "销毁违禁品", None),
    ("smuggle_trade", "走私交易", None), ("use_item", "使用道具", None), ("idle_settlement", "挂机结算", ("挂机收益", "收取挂机")),
    ("daily_tasks_view", "日常任务", ("每日", "每日任务")), ("daily_checkin", "宠物签到", ("签到",)),
    ("pet_commissions_view", "宠物委托", ("委托", "每日委托")), ("pet_contest", "宠物比赛", ("宠物大赛", "比赛")),
    ("pet_club", "社团", ("我的社团", "社团列表")), ("pet_club_manage", "社团管理", ("管理社团",)),
    ("welfare_lottery", "福利彩票", ("双色球", "彩票")),
    ("casino_hall", "赌场", ("赌场大厅",)), ("casino_blackjack", "21点", ("blackjack", "黑杰克")),
    ("casino_inspect_cards", "验牌", ("检查牌", "质疑庄家")), ("casino_roulette", "轮盘", ("轮盘赌",)),
    ("casino_slots", "老虎机", ("slots", "老虎機")), ("casino_pet_race", "赛马", ("宠物赛跑", "赛马下注")),
    ("gem_stone", "赌石", ("开原石",)), ("lottery_3d", "3D彩票", ("3D", "3d彩票")),
    ("lottery_mark_six", "六合彩", ("mark6", "六合彩彩票")), ("casino_loan", "赌场借贷", ("赌场贷款", "非法借贷")),
    ("smuggler_counterintel", "反侦查", ("反跟踪", "布置反侦查")), ("outlaw_ambush_police", "偷袭", ("打警察", "袭警", "黑道偷袭", "黑道袭警")),
    ("finance_bookkeeping_cover", "做账", ("假账", "账目遮蔽")), ("police_search", "搜查", None), ("police_stakeout", "布控", None),
    ("police_crackdown", "扫黑", None), ("recruit_informant", "收为线人", None), ("set_informant", "设置线人", None),
    ("informant_list", "线人列表", None), ("maintain_informant", "维持线人", None), ("police_investigate", "打探情报", None),
    ("police_search_warrant", "搜查令", None), ("police_anti_corruption", "反贪调查", ("反腐调查",)),
    ("police_bounty", "悬赏令", None), ("police_bounty_cancel", "取消悬赏", None), ("wanted_list", "通缉名单", None),
    ("tip_off", "提供线索", None), ("bribe_informant", "贿赂线人", None), ("assassinate_informant", "行刺线人", ("暗杀线人",)),
    ("assassinate", "暗杀", ("刺杀",)),
    ("prison_assassinate_scout", "踩点牢房", ("监狱踩点", "踩点")), ("prison_assassinate_bribe_inmate", "收买狱友", None),
    ("prison_smuggle_weapon", "偷运凶器", None), ("prison_confinement_status", "禁闭状态", None),
    ("prison_wound_status", "重伤状态", None), ("prison_assassinate", "监狱行刺", ("监狱暗杀",)),
    ("casino_repay", "赌场还债", ("赌场还贷", "还赌场债")), ("medical_repay", "还医疗债", ("医疗还债",)),
    ("prison_labor", "监狱劳动", ("做工", "劳动")), ("prison_rest", "监狱休息", ("牢休", "牢里休息")),
    ("prison_list", "监狱名单", ("牢里都有谁", "监狱人员")), ("prison_status", "监狱状态", ("我的监狱状态", "牢状态")),
    ("death_desperate_escape", "孤注一掷越狱", ("孤注一掷", "绝地越狱")), ("death_accept_fate", "坦然赴死", ("坦然面对死亡", "接受死刑")),
    ("prison_escape", "越狱", None), ("prison_scout_guard", "探查狱警", ("探查", "观察狱警")),
    ("prison_bribe_guard", "买通狱警", ("打点狱警", "贿赂狱警")), ("pay_prison_late_fee", "交滞纳金", ("临时出狱", "保释")),
    ("frame_someone", "陷害", ("栽赃",)), ("prison_riot", "监狱暴动", ("暴动", "牢狱暴动")),
    ("criminal_record", "犯罪记录", ("前科", "我的犯罪记录")), ("police_crime_log", "线索追踪", ("收网", "犯罪日志")),
    ("underground_create", "开赌局", ("开设赌局",)), ("underground_join", "参与赌局", None), ("underground_settle", "开奖赌局", None),
    ("prison_trade", "监狱交易", None), ("prison_external_transfer", "监狱汇款", ("内外交易",)),
    ("prison_rob", "监狱抢劫", None), ("prison_random_event", "监狱奇遇", ("牢中奇遇", "监狱事件")),
    ("analyst_report", "分析师报告", ("购买分析师报告",)), ("insider_tip", "内线消息", ("购买内线",)),
    ("admin_give_coins", "管理员发金币", None), ("manual_cleanup", "手动清理", None), ("confirm_cleanup", "确认清理", None),
    ("cancel_cleanup", "取消清理", None), ("release_jail", "释放监狱", None), ("market_help", "金融帮助", None),
    ("world_news_view", "世界新闻", ("城市新闻", "突发新闻")), ("market_view", "金融市场", ("大盘", "股市")),
    ("buy_instrument", "买入", ("投资",)), ("sell_instrument", "卖出", ("赎回",)), ("my_notifications", "我的通知", ("待读通知", "查看通知")),
    ("kline_chart", "K线", ("K线图", "k线", "行情图")), ("portfolio_pie_chart", "持仓饼图", ("持仓图", "资产分布")),
    ("my_portfolio", "我的持仓", ("持仓",)),
)


def _register_command_routes(cls):
    for method_name, command_name, aliases in COMMAND_ROUTES:
        impl = getattr(cls, method_name)

        def _make_handler(target_impl, mname):
            @functools.wraps(target_impl)
            async def _entry(self, event: AstrMessageEvent, *args, **kwargs):
                async for item in target_impl(self, event, *args, **kwargs):
                    yield item
            _entry.__name__, _entry.__qualname__, _entry.__module__ = mname, f"{cls.__name__}.{mname}", __name__
            return _entry

        raw_handler = _make_handler(impl, method_name)
        if method_name in _NO_TX_LOCK_COMMANDS:
            handler = raw_handler
        else:
            handler = _state_guarded_command(raw_handler)
            handler._pet_state_guarded = True
        handler.__name__, handler.__qualname__, handler.__module__ = method_name, f"{cls.__name__}.{method_name}", __name__
        handler = (filter.command(command_name, alias=set(aliases)) if aliases else filter.command(command_name))(handler)
        setattr(cls, method_name, handler)
    return cls


@_guard_public_async_commands
@_register_command_routes
class Main(
    _domains.MenuMixin, _domains.PetsMixin, _domains.WorkCareerMixin, _domains.LifeAssetsMixin,
    _domains.BankingMixin, _domains.FinanceMixin, _domains.CasinoLotteryMixin,
    _domains.CrimePoliceMixin, _domains.PrisonMixin, _domains.AdminMixin,
    HelpersMixin, StorageMixin, Star,
):
    """Group chat pet market plugin composed from modular domain mixins."""
