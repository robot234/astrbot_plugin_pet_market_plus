"""Domain commands mixin: unified modular menus."""
import asyncio
import time
from typing import Dict, List

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..constants import MENU_TEMPLATE
from ..runtime_bridge import fast_clone

_HOME_MENU_RAW = (
    ("🌙 每日兜底（稳健成长）", (
        ("/宠物签到", "每天先发一次；会自动补领挂机收益并享社团吉祥物加成"),
        ("/挂机结算", "最多补领 72 小时离线收益、疲劳与轻症恢复"),
        ("/我的宠物", "查看金币、宠物、社团身份、最近挂机与资产状态"),
        ("/日常任务", "签到、挂机 + 任选一次娱乐即可领奖，无高风险强迫"),
    )),
    ("🌱 宠物与经营", (
        ("/宠物市场", "查看群内宠物与挂牌价格"), ("/购买宠物 @群友", "购买挂牌宠物；未挂牌目标可尝试诱拐"),
        ("/训练 @群友", "培养宠物身价，享受豪宅/装备/社团多重加成"), ("/我的公寓", "查看公寓容量、豪宅组合与抵押状态"),
        ("/基础菜单", "展开养成、打工、职业、银行与公司全部指令"),
    )),
    ("🤝 社团与赛事", (
        ("/社团", "创建/加入/查看社团、活跃等级 Buff 与岗位专属加成"),
        ("/社团管理", "退出、踢人、任命岗位（门面/打手/吉祥物/经纪宠）、移交或解散"),
        ("/宠物比赛", "报名/投票宠物比赛，每周按社团周榜派发分红"),
        ("/排行菜单", "查看身价、资金、总资产排行榜"),
    )),
    ("🔥 高风险硬核对抗", (
        ("/娱乐菜单", "赌场、21点、轮盘、老虎机、赛马、赌石、高利贷与玩家赌局"),
        ("/金融菜单", "股市/基金/虚拟币大盘、K线、持仓饼图、内线与做账"),
        ("/黑市菜单", "违禁品、走私、抢劫、偷袭、暗杀与悬赏猎杀"),
        ("/警察菜单", "搜查、布控、线人、反贪调查与悬赏通缉"),
        ("/监狱菜单", "重刑犯/死刑犯分级、越狱、暴动、监狱行刺与坦然赴死"),
    )),
    ("🛠️ 管理与配置", (("/管理菜单", "管理员调试、发放与安全清理确认入口"), ("/配置帮助", "查看 WebUI 核心配置调整建议"))),
)
_CONFIG_HELP_TEXT = "\n".join((
    "⚙️ 配置帮助（统一模式）", "",
    "📌 模式说明：日常签到与挂机（最多 72h）提供稳健保底；赌场、借贷、黑市、警察与监狱保持原汁原味高风险对抗（含复利、强平、重刑犯与死刑）。", "",
    "常用调整（按顺序）：",
    "1. 日常挂机兜底：idle_base_daily_income、idle_per_pet_daily_income、idle_max_hours",
    "2. 暗杀与悬赏：assassinate_cost、assassinate_success_rate、assassinate_cooldown、bounty_max_per_wanted",
    "3. 房产与成长上限：mansion_total_buff_cap、max_pet_work_bonus、max_pet_train_bonus",
    "4. 高风险数值：casino_*、prison_*、smuggle_*、loan_*、bank_interest_rate", "",
    "💡 管理建议：一次只调整一组参数，观察 2–3 天后再微调。",
    "📖 玩家入口：/宠物菜单 | 豪宅说明：/豪宅列表 | 资产状态：/我的宠物。",
))


class MenuMixin:
    def _build_menu_sections(self) -> List[Dict]:
        """统一维护菜单分组，确保全部注册指令在菜单可发现。"""
        raw = (
            ("help", "📋 帮助与导航", (
                ("/宠物菜单", "查看模块总菜单"), ("/基础菜单", "查看宠物养成、工作、银行与公司等高频玩法"),
                ("/金融菜单", "查看金融市场相关指令"), ("/娱乐菜单", "查看赌场与彩票玩法"),
                ("/黑市菜单", "查看黑市、走私、抢劫与暗杀玩法"), ("/警察菜单", "查看搜查、线人与悬赏执法玩法"),
                ("/监狱菜单", "查看监狱、越狱、行刺与死刑阶段指令"), ("/排行菜单", "查看排行榜指令"),
                ("/管理菜单", "查看管理员指令"), ("/配置帮助", "查看 WebUI 配置说明"),
            )),
            ("basic", "🐥 基础养成", (
                ("/宠物市场 [页码]", "查看群内宠物列表"), ("/我的宠物", "查看自己拥有的宠物、金币和状态"),
                ("/购买宠物 @群友", "购买挂牌宠物或尝试诱拐未挂牌目标"), ("/挂牌 @群友 [金额]", "把自己的宠物挂牌出售"),
                ("/取消挂牌 @群友", "取消宠物出售状态"), ("/放生宠物 @群友", "放生宠物并返还部分身价"),
                ("/赎身", "宠物支付身价恢复自由"), ("/训练 @群友", "训练单只宠物提升身价"),
                ("/一键训练", "批量训练全部宠物"), ("/逃跑", "宠物尝试从主人处逃离"), ("/PK @群友", "进行宠物决斗"),
            )),
            ("pet_social", "🌟 社交展示", (
                ("/宠物信息 @群友", "看当前状态：称号、阶段、装备与近期时间线"),
                ("/宠物档案 @群友", "看长期记录：羁绊、故事、成就与传记摘要"),
                ("/宠物日志 @群友 [页码]", "分页查看宠物生涯事件日志"),
            )),
            ("life", "🏠 生活与资产", (
                ("/购买公寓", "购买永久公寓提升容量"), ("/租房", "租用临时公寓短期扩容"),
                ("/我的公寓 [编号]", "查看公寓和入住情况"), ("/公寓休息 [分钟]", "快速恢复疲劳"),
                ("/豪宅列表", "查看豪宅档位和购买条件"), ("/购买豪宅 [编号]", "购买新档位豪宅；不同档位可同时持有"),
                ("/抵押豪宅 [编号]", "抵押指定档位豪宅换取现金"), ("/赎回豪宅 [编号]", "赎回抵押豪宅并恢复 Buff"),
                ("/商店", "查看可购买道具"), ("/购买道具 [ID] [数量]", "购买普通或特殊道具"),
                ("/我的背包", "查看背包内容"), ("/使用道具 [ID] [数量]", "使用或批量使用道具"),
                ("/宠物装备 @宠物 道具ID", "给宠物穿戴装备道具，如 201"), ("/宠物装备 @宠物 卸下 项圈/玩具", "卸下指定槽位装备"),
                ("/医院", "查看医院并治疗自己的疾病"), ("/我的病情", "查看自己或宠物当前病情"), ("/治疗宠物 @宠物", "带宠物去医院治疗"),
            )),
            ("economy", "💼 工作与银行", (
                ("/打工", "[工作] 安排宠物或主人工作赚金币"), ("/打工类型", "[工作] 查看不同工作风格"),
                ("/上班 [工作类型]", "[工作] 打卡开始职业工时结算"), ("/上班状态", "[工作] 查看在班时长与岗位"),
                ("/下班", "[工作] 结束上班并结算收益"), ("/职业", "[职业] 查看当前职业信息"),
                ("/职业任务", "[职业] 查看职业晋升挑战与隐藏职业进度"), ("/职业列表", "[职业] 查看可选职业与路线"),
                ("/选择职业 [职业名]", "[职业] 切换或选择职业路线"), ("/职业技能", "[职业] 查看职业技能树"),
                ("/加技能点 [序号]", "[职业] 分配职业技能点"), ("/银行信息", "[银行] 查看现金、存款、复利与贷款"),
                ("/存款 [金额]", "[银行] 把金币存入银行"), ("/取款 [金额]", "[银行] 从银行提取存款"),
                ("/领取利息", "[银行] 结算当前银行复利利息"), ("/升级信用", "[银行] 提升信用等级与存储上限"),
                ("/银行利息", "[银行] 查看利息规则与预估"), ("/贷款 [金额]", "[债务] 向银行贷款"),
                ("/还款 [金额]", "[债务] 偿还银行贷款"), ("/查看债务", "[债务] 查看银行、赌场、医疗与个人债务"),
                ("/还医疗债 [金额]", "[债务] 偿还医疗欠款"), ("/请求借贷 @对象 金额", "[借贷] 发起个人借贷请求"),
                ("/同意借贷 @对象", "[借贷] 批准个人借贷申请"), ("/拒绝借贷 @对象", "[借贷] 拒绝个人借贷申请"),
                ("/还个人借贷 @对象 [金额]", "[借贷] 偿还私人借贷"), ("/我的借贷", "[借贷] 查看个人借贷记录"),
                ("/转账 @对象 金额", "[转账] 向其他玩家转账"), ("/转账记录", "[转账] 查看最近转账流水"),
                ("/公司列表", "[公司] 查看本群已有公司"), ("/加入公司 @老板/公司名", "[公司] 加入群内某家公司"),
                ("/公司信息", "[公司] 查看公司状态与今日结算"), ("/创建公司 名称", "[公司] 创建自己的公司/工会"),
                ("/离开公司", "[公司] 离开当前公司"), ("/公司升级", "[公司] 升级公司容量和收益能力"),
                ("/团建", "[公司] 组织团建恢复成员疲劳"), ("/解散公司", "[公司] 解散自己名下的公司"),
            )),
            ("daily", "🎆 日常、社团与赛事", (
                ("/宠物签到", "每日主入口；顺带结算挂机收益，社团吉祥物额外加成"),
                ("/挂机结算", "单独领取最多 72 小时离线收益与恢复"),
                ("/日常任务", "签到、挂机、任选娱乐三项稳健日常目标"),
                ("/宠物委托", "每周可选委托，完成后奖励金币与羁绊"),
                ("/宠物比赛", "查看、报名或投票宠物比赛"), ("/宠物比赛 战报", "查看最近几期比赛战报"),
                ("/社团", "创建/加入/查看社团、等级 Buff、岗位加成与周榜分红"),
                ("/社团管理", "退出、踢人、任命岗位、移交团长或解散社团"),
            )),
            ("lottery", "🎟 彩票福利", (("/福利彩票 [号码]", "参与双色球玩法"), ("/3D彩票 [号码]", "参与 3D 数字彩票"), ("/六合彩 [号码]", "参与六合彩玩法"))),
            ("casino", "🎰 娱乐与赌场", (
                ("/赌场", "查看赌场大厅、庄家资金池与可玩项目"), ("/21点 金额 [次数]", "游玩 21 点"),
                ("/验牌", "质疑庄家上一局是否存在作弊"), ("/轮盘 选项 金额 [次数]", "游玩轮盘"),
                ("/老虎机 金额 [次数]", "游玩老虎机"), ("/赛马 金额 [次数]", "参与宠物赛马下注"),
                ("/赌石 [次数]", "开原石碰运气"), ("/赌场借贷", "向赌场借高利贷（逾期复利与入狱）"),
                ("/赌场还债 [金额]", "偿还赌场债务"), ("/开赌局 金额", "创建玩家赌局"),
                ("/参与赌局 [局号]", "参与他人赌局"), ("/开奖赌局 [局号]", "给自己开的赌局开奖"),
            )),
            ("finance", "📈 金融市场", (
                ("/金融帮助", "查看金融市场操作说明"), ("/金融市场", "查看基金、股票、虚拟币行情"),
                ("/世界新闻", "查看影响行情的突发新闻"), ("/买入 [代码] [金额]", "买入指定金融产品"),
                ("/卖出 [代码] [全部/金额]", "卖出持仓变现（社团经纪宠享手续费减免）"),
                ("/K线 [代码]", "生成对应标的 K 线图"), ("/持仓饼图", "查看持仓市值分布图"),
                ("/我的持仓", "查看持仓、成本和盈亏"), ("/我的通知", "查看市场波动、社团分红与交易通知"),
                ("/分析师报告 [代码]", "购买分析师预测报告"), ("/内线消息 [代码]", "购买高风险内线消息"),
                ("/做账", "通过假账遮蔽异常资金流动"),
            )),
            ("crime", "🕶 黑市、暗杀与犯罪", (
                ("/暗杀 @目标", "自由暗杀目标；命中悬赏通缉犯自动领赏，狱中自动衔接监狱行刺"),
                ("/违禁品市场", "查看黑市商品"), ("/使用违禁品 [ID]", "使用违禁品并承担风险"),
                ("/走私 [低级|中级|高级]", "进行走私小游戏"), ("/走私交易", "和他人进行违禁品交易"),
                ("/反侦查", "短时间降低被追踪和搜查概率"), ("/销毁违禁品", "主动销毁持有的违禁品"),
                ("/抢劫 @群友/QQ", "尝试抢劫其他玩家"), ("/偷袭 @目标", "针对警察发动高风险打击"),
                ("/交罚款", "犯罪失败后交罚款保留自由"), ("/坐牢", "主动选择坐牢服刑"), ("/跳楼", "重开角色的人类侧数据"),
            )),
            ("police", "🚨 警察与线人", (
                ("/搜查 @目标", "搜查目标是否持有违禁品"), ("/布控 @目标", "提高后续搜查和情报命中率"),
                ("/搜查令 @目标", "强制调取目标金融持仓明细"), ("/扫黑 @目标", "压制黑市与非法收益链条"),
                ("/收为线人 @目标", "把目标发展为自己的线人"), ("/设置线人 @目标", "设置当前启用线人"),
                ("/线人列表", "查看自己拥有的线人"), ("/维持线人 @线人", "维护线人关系避免失联"),
                ("/打探情报", "让线人去收集消息"), ("/反贪调查 @目标", "调查异常资金增长"),
                ("/悬赏令 @目标 金额", "发布悬赏通缉（提供线索或暗杀命中均可领赏）"),
                ("/取消悬赏 @目标", "撤销自己发布的悬赏"), ("/通缉名单", "查看当前通缉玩家与赏金"),
                ("/提供线索 @目标", "提交目标线索核实领赏"), ("/贿赂线人 @线人 [金额]", "打点线人令其提供假情报"),
                ("/行刺线人 @目标", "定点清除警察线人（别名 /暗杀线人）"), ("/线索追踪", "查看近期犯罪日志"),
            )),
            ("prison", "🔒 监狱与死刑", (
                ("/监狱状态", "查看刑期、刑级（轻/重/死刑）、警戒、暴动与倒计时"), ("/监狱名单", "查看当前在押人员"),
                ("/禁闭状态", "查看禁闭剩余时长"), ("/重伤状态", "查看监狱伤势情况"),
                ("/监狱劳动", "劳动赚金币并减刑"), ("/监狱休息 [分钟]", "在牢内休息恢复状态"),
                ("/越狱", "普通越狱尝试"), ("/孤注一掷越狱", "死刑犯绝地越狱"),
                ("/坦然赴死", "死刑犯接受终局重置并获债务减免"), ("/探查狱警", "观察狱警提升买通成功率"),
                ("/买通狱警", "提高越狱成功率"), ("/交滞纳金 [金额]", "缴清滞纳金减刑或出狱"),
                ("/踩点牢房 @目标", "提前侦查狱友作息积累行刺准备度"), ("/收买狱友 [金额]", "花钱提升行刺准备度"),
                ("/偷运凶器", "偷运凶器叠加行刺加成（失败关禁闭加刑）"), ("/监狱行刺 @目标", "重刑/死刑犯狱内行刺（别名 /监狱暗杀）"),
                ("/陷害 @目标", "栽赃他人入狱（失败反被抓）"), ("/监狱交易 @对方 金额", "狱内物资交易"),
                ("/监狱汇款 @目标 金额", "与狱外进行资金往来"), ("/监狱抢劫 @目标", "在狱中抢劫其他囚犯"),
                ("/监狱奇遇", "触发牢中随机事件"), ("/监狱暴动", "发动高风险越狱暴动（含流弹死亡风险）"), ("/犯罪记录", "查看个人前科案底"),
            )),
            ("rank", "🏆 排行榜", (("/宠物身价排行榜 [页码]", "查看宠物身价排行"), ("/宠物资金排行榜 [页码]", "查看金币余额排行"), ("/群内十大首富 [页码]", "查看总资产排行"))),
            ("admin", "🛠 管理员指令", (
                ("/我发钱 金额", "给自己发金币（管理员）"), ("/冷却状态", "查看当前各类冷却剩余"),
                ("/跳过冷却", "清空自己的操作冷却（管理员）"), ("/管理员发金币 @用户 金额", "给指定用户发金币"),
                ("/手动清理", "发起群数据清理（生成一次性确认码）"), ("/确认清理 [确认码]", "确认执行待处理清理"),
                ("/取消清理 [确认码]", "取消待处理清理"), ("/释放监狱 @用户", "管理员直接释放指定用户"),
            )),
        )
        return [{"key": k, "name": n, "items": [{"cmd": c, "desc": d} for c, d in items]} for k, n, items in raw]

    def _find_menu_sections(self, keys: List[str]) -> List[Dict]:
        key_map = {sec["key"]: sec for sec in self._build_menu_sections()}
        return [fast_clone(key_map[k]) for k in keys if k in key_map]

    @staticmethod
    def _format_text_menu(title: str, sections: List[Dict], footer: str = "") -> str:
        lines = [title, "=" * 22]
        for sec in sections:
            lines.append(f"\n【{sec['name']}】")
            for it in sec["items"]:
                lines.append(f"• {it['cmd']} — {it['desc']}")
        if footer:
            lines.extend(["", footer])
        return "\n".join(lines)

    async def _send_menu_sections(self, event: AstrMessageEvent, title: str, sections: List[Dict], footer: str = ""):
        if not self._cfg_bool("menu_image_enabled", False):
            yield event.plain_result(self._format_text_menu(title, sections, footer))
            return
        cache = getattr(self, "_menu_image_cache", None)
        if cache is None:
            cache = self._menu_image_cache = {}
        now = time.time()
        cache_key = (title, footer, tuple(s.get("name", "") for s in sections))
        if (cached_url := cache.get(cache_key)):
            yield event.image_result(cached_url)
            return
        if now < getattr(self, "_menu_render_blocked_until", 0.0):
            yield event.plain_result(self._format_text_menu(title, sections, footer))
            return
        menu_data = {"title": title, "sections": sections, "footer": footer, "items": [it for s in sections for it in s["items"]]}
        try:
            timeout_sec = max(1.0, self._cfg_float("menu_image_timeout_seconds", 3.5))
            url = await asyncio.wait_for(self.html_render(self._load_template(MENU_TEMPLATE), menu_data), timeout=timeout_sec)
            if url:
                cache[cache_key] = url
                yield event.image_result(url)
                return
        except Exception as e:
            self._menu_render_blocked_until = now + 300.0
            logger.warning(f"[宠物市场] 菜单图片生成超时/失败({e})，已切换纯文本并熔断远程渲染 5 分钟")
        yield event.plain_result(self._format_text_menu(title, sections, footer))

    async def _yield_menu(self, event: AstrMessageEvent, title: str, keys: List[str], footer: str = ""):
        async for res in self._send_menu_sections(event, title, self._find_menu_sections(keys), footer=footer):
            yield res

    async def pet_menu(self, event: AstrMessageEvent):
        sections = [{"name": n, "items": [{"cmd": c, "desc": d} for c, d in items]} for n, items in _HOME_MENU_RAW]
        async for r in self._send_menu_sections(event, "🐾 宠物市场模块菜单", sections, footer="💡 日常推荐：/宠物签到（顺带结算最多 72h 挂机）→ /我的宠物；高风险赌场/黑市/暗杀/监狱均为原汁原味真风险玩法（含死刑）。"):
            yield r

    async def basic_menu(self, event: AstrMessageEvent):
        footer = "💡 日常兜底：/宠物签到 + /挂机结算（最多补 72h 离线收益）；进阶推荐 /社团 获取等级与岗位加成。"
        async for r in self._yield_menu(event, "🐾 基础玩法菜单", ["basic", "pet_social", "life", "economy", "daily", "lottery"], footer): yield r

    async def casino_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "🎰 娱乐与赌场菜单", ["casino"], "⚠️ 赌场与高利贷为真实高风险博弈：逾期复利、突袭入狱与黑吃黑均正常触发，请量力下注。"): yield r

    async def finance_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "📈 金融市场菜单", ["finance"]): yield r

    async def crime_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "🕳️ 黑市、暗杀与犯罪菜单", ["crime"], "🗡️ 自由暗杀 /暗杀 @目标（命中悬赏犯可领赏）；前科累积与高风险失败可导致长刑期或重刑犯升级。"): yield r

    async def police_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "🕵️ 警察与线人菜单", ["police"]): yield r

    async def prison_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "🔒 监狱与死刑菜单", ["prison"], "⚖️ 狱内含轻刑/重刑/死刑三级进阶、踩点→收买→偷运凶器→/监狱行刺 完整链与死刑终局。"): yield r

    async def rank_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "🏆 排行菜单", ["rank"]): yield r

    async def admin_menu(self, event: AstrMessageEvent):
        async for r in self._yield_menu(event, "🛠️ 管理员菜单", ["admin"]): yield r

    async def config_help(self, event: AstrMessageEvent):
        yield event.plain_result(_CONFIG_HELP_TEXT)
