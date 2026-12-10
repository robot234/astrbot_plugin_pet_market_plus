"""Shared constants, compact factory-built game tables, font & temporary PNG utilities."""
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional

from astrbot.api import logger

PLUGIN_DIR = os.path.dirname(os.path.dirname(__file__))
PLUGIN_NAME = "astrbot_plugin_pet_market_plus"
LEGACY_PLUGIN_NAME = "astrbot_plugin_pet_market"
DATA_DIR = DATA_FILE = BACKUP_DIR = None
COPYWRITING_FILE = os.path.join(PLUGIN_DIR, "resources", "data", "pet_copywriting.json")
TRAIN_COPYWRITING_FILE = os.path.join(PLUGIN_DIR, "resources", "data", "train_copywriting.json")
MENU_TEMPLATE = os.path.join(PLUGIN_DIR, "menu_template.html")
PNG_GRACE_SECONDS = 300
PNG_OWNER_PREFIX = "astrbot_pet_market_plus"
_executor = ThreadPoolExecutor(max_workers=1)

INITIAL_COINS = 150
PET_DATA_SCHEMA_VERSION = 3
COMPANY_DATA_SCHEMA_VERSION = 2
MAX_COMPOUND_INTEREST = 10**12
CLEANUP_CONFIRM_TIMEOUT_SEC = 120

CRYPTO_NAME_POOL = ["笑脸币", "环保币", "宇宙币", "元气币", "幸运币", "梦想币"]
STOCK_NAME_POOL = ["蓝天环保", "星河科技", "元宇宙娱乐", "绿色能源", "未来制造"]


def _generated_png_path(directory: Path, prefix: str) -> Path:
    safe = "".join(ch for ch in str(prefix) if ch.isalnum() or ch in "-_") or "chart"
    return Path(directory) / f"{PNG_OWNER_PREFIX}_{safe}_{time.time_ns()}_{uuid.uuid4().hex}.png"


def _generated_png_name_pattern(prefix: str):
    safe = "".join(ch for ch in str(prefix) if ch.isalnum() or ch in "-_") or "chart"
    return re.compile(
        rf"^{re.escape(PNG_OWNER_PREFIX)}_{re.escape(safe)}_\d{{10,20}}_[0-9a-f]{{12}}4[0-9a-f]{{3}}[89ab][0-9a-f]{{15}}\.png$"
    )


def _reap_generated_pngs(
    directory: Path, prefix: str, *, current_path: Optional[Path] = None,
    ttl_seconds: int = 86400, keep_count: int = 50, grace_seconds: int = PNG_GRACE_SECONDS,
) -> int:
    root = Path(directory)
    if not root.exists():
        return 0
    now, min_age, pat = time.time(), max(0, int(ttl_seconds), int(grace_seconds)), _generated_png_name_pattern(prefix)
    cur_res = None
    if current_path is not None:
        try:
            cur_res = Path(current_path).resolve()
        except OSError:
            cur_res = Path(current_path)
    matching, cands = [], []
    for p in root.iterdir():
        if not p.is_file() or not pat.fullmatch(p.name):
            continue
        try:
            st = p.stat()
            age = now - st.st_mtime
        except OSError:
            continue
        matching.append(p)
        try:
            is_cur = cur_res is not None and p.resolve() == cur_res
        except OSError:
            is_cur = current_path is not None and p == Path(current_path)
        if not is_cur and age >= min_age:
            cands.append((st.st_mtime_ns, p.name, p))
    cands.sort()
    keep, removed, remaining = max(1, int(keep_count)), 0, len(matching)
    for _, _, p in cands:
        if remaining <= keep:
            break
        try:
            p.unlink()
            removed += 1
            remaining -= 1
        except OSError:
            continue
    if remaining > keep:
        logger.warning(f"[宠物市场] PNG 保留上限暂时无法满足：matching={remaining}, keep={keep}, protected={remaining - len(cands) + removed}")
    return removed


_CHINESE_FONT_PATHS = [
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy-microhei/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
]
_FONT_CONFIGURED = False


def _find_chinese_font_path() -> Optional[str]:
    try:
        import subprocess
        out = subprocess.run(["fc-list", ":lang=zh", "file"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout:
            for line in out.stdout.strip().splitlines():
                path = line.strip().split(":")[0]
                if path and (".ttc" in path or ".ttf" in path) and os.path.exists(path):
                    return path
    except Exception:
        pass
    return None


def _setup_matplotlib_chinese_font():
    global _FONT_CONFIGURED
    if _FONT_CONFIGURED:
        return
    import matplotlib.font_manager as fm
    import matplotlib.pyplot as plt
    paths = list(_CHINESE_FONT_PATHS)
    fc = _find_chinese_font_path()
    if fc and fc not in paths:
        paths.insert(0, fc)
    for fp in paths:
        if os.path.exists(fp):
            try:
                fm.fontManager.addfont(fp)
                plt.rcParams["font.sans-serif"] = [fm.FontProperties(fname=fp).get_name()]
                plt.rcParams["axes.unicode_minus"] = False
                _FONT_CONFIGURED = True
                return
            except Exception as e:
                logger.warning(f"[宠物市场] 加载字体 {fp} 失败: {e}")
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "SimSun", "WenQuanYi Micro Hei", "Noto Sans CJK SC", "PingFang SC", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    _FONT_CONFIGURED = True


# ==================== 宠物成长、形态与兼容表 ====================

EVOLUTION_STAGES = {
    "普通": {"min": 100, "max": 499, "work_bonus": 0, "train_bonus": 0, "color": "#999999"},
    "稀有": {"min": 500, "max": 1999, "work_bonus": 0.1, "train_bonus": 0, "color": "#4CAF50"},
    "史诗": {"min": 2000, "max": 4999, "work_bonus": 0.2, "train_bonus": 0.05, "color": "#9C27B0"},
    "传说": {"min": 5000, "max": 999999, "work_bonus": 0.3, "train_bonus": 0.08, "color": "#FF9800"},
}
PET_EVOLUTION_BONUS_KEYS = ("work_mult", "train_mult", "pk_mult", "escape_bonus", "social_mult")


def _evo(fid, name, title, icon, desc, bonuses):
    return {"id": fid, "name": name, "title": title, "icon": icon, "desc": desc, "bonuses": bonuses}


PET_EVOLUTION_FORMS = {
    "稀有": [
        _evo("work_sprite", "工装兽", "卷王预备役", "🛠️", "偏向打工与稳定成长的成熟期路线。", {"work_mult": 0.12, "train_mult": 0.03}),
        _evo("battle_wolf", "斗魂兽", "斗技预备役", "⚔️", "偏向 PK 与高压训练的成熟期路线。", {"pk_mult": 0.14, "train_mult": 0.02}),
        _evo("idol_sprite", "星秀兽", "舞台预备役", "🎤", "偏向社交、比赛与故事积累的成熟期路线。", {"social_mult": 0.18, "work_mult": 0.04, "train_mult": 0.04}),
        _evo("wander_elm", "巡梦兽", "旅记预备役", "🧭", "偏向逛街、故事积累与收藏成长的成熟期路线。", {"social_mult": 0.12, "train_mult": 0.05, "work_mult": 0.03}),
        _evo("ledger_fox", "筹算狐", "理财预备役", "🦊", "偏向金融、打工与资源滚雪球的成熟期路线。", {"work_mult": 0.10, "social_mult": 0.06, "train_mult": 0.03}),
        _evo("dark_pup", "黑噬幼体", "黑化成熟体", "🖤", "首次进化失败后开始回应黑暗的成熟期路线。", {"pk_mult": 0.08, "escape_bonus": 0.06, "train_mult": 0.03}),
    ],
    "史诗": [
        _evo("overclock_beast", "社畜机甲兽", "极限打工体", "🤖", "工装兽的高压超频进化，打工收益极高。", {"work_mult": 0.20, "train_mult": 0.08}),
        _evo("goldcore_beast", "金算兽", "财富演算体", "💹", "工装兽的理财分支，兼顾收益与社交表现。", {"work_mult": 0.12, "train_mult": 0.06, "social_mult": 0.10}),
        _evo("harvest_keeper", "丰仓管家兽", "后勤收成体", "🌾", "工装兽的稳健分支，偏向打工续航与日常收益。", {"work_mult": 0.16, "social_mult": 0.08, "train_mult": 0.05}),
        _evo("stormblade_beast", "狂岚战虎机", "暴风斗战体", "🦾", "斗魂兽的狂战分支，PK 爆发最强。", {"pk_mult": 0.22, "train_mult": 0.05}),
        _evo("oathguard_beast", "守誓骑士兽", "誓约守护体", "🛡️", "斗魂兽的守护分支，战斗更稳，成长更均衡。", {"pk_mult": 0.16, "train_mult": 0.08, "social_mult": 0.06}),
        _evo("trickshot_lynx", "灵袭游侠兽", "机动奇袭体", "🏹", "斗魂兽的灵巧分支，擅长奇袭、逃脱与比赛表现。", {"pk_mult": 0.18, "escape_bonus": 0.08, "social_mult": 0.08}),
        _evo("diva_beast", "顶流歌姬兽", "人气引爆体", "🌟", "星秀兽的舞台分支，比赛和社交表现最亮眼。", {"social_mult": 0.24, "train_mult": 0.06, "work_mult": 0.04}),
        _evo("archive_beast", "幻藏策展兽", "故事策展体", "🖼️", "星秀兽的收藏分支，擅长积累经历与养成收益。", {"social_mult": 0.14, "train_mult": 0.14, "work_mult": 0.05}),
        _evo("dream_traveler", "幻旅巡星兽", "旅途纪行体", "🌌", "巡梦兽或星秀兽的旅途分支，重视故事与广域社交。", {"social_mult": 0.18, "train_mult": 0.10, "work_mult": 0.04}),
        _evo("market_mirage", "市蜃金狐兽", "幻市操盘体", "🪙", "筹算狐的进阶分支，偏向金融、收藏与资源调度。", {"work_mult": 0.15, "social_mult": 0.12, "train_mult": 0.06}),
        _evo("abyss_rex", "深渊裂爪兽", "深渊暴走体", "☠️", "黑噬幼体在连续失败中暴走出的黑暗史诗体。", {"pk_mult": 0.24, "escape_bonus": 0.08, "train_mult": 0.04}),
        _evo("nightmare_diva", "梦魇歌祸兽", "灾厄舞台体", "🎭", "黑噬幼体吸收负面情绪后诞生的黑暗舞台分支。", {"social_mult": 0.20, "pk_mult": 0.10, "train_mult": 0.08}),
    ],
    "传说": [
        _evo("factory_titan", "天穹厂长兽", "工业传说", "🏭", "社畜机甲兽的究极体，打工收益与训练效率全面拉满。", {"work_mult": 0.28, "train_mult": 0.12}),
        _evo("fortune_terminal", "财神终端兽", "资本传说", "💎", "金算兽的究极体，财富与舞台影响力并存。", {"work_mult": 0.18, "train_mult": 0.10, "social_mult": 0.18}),
        _evo("granary_monarch", "丰穰司库皇", "丰仓传说", "🏦", "丰仓管家兽的究极体，重视长期收益、储备与稳定成长。", {"work_mult": 0.22, "train_mult": 0.10, "social_mult": 0.12}),
        _evo("doombringer_dragon", "终焉战龙兽", "战场传说", "🐉", "狂岚战虎机的究极体，决斗爆发达到顶峰。", {"pk_mult": 0.30, "train_mult": 0.08}),
        _evo("paladin_arbiter", "圣律裁决兽", "圣盾传说", "⚖️", "守誓骑士兽的究极体，战斗、社交与忠诚兼备。", {"pk_mult": 0.22, "train_mult": 0.10, "social_mult": 0.10}),
        _evo("nova_ranger", "天巡裂风皇", "奇袭传说", "🌪️", "灵袭游侠兽的究极体，机动、PK 与社交声势并重。", {"pk_mult": 0.24, "escape_bonus": 0.10, "social_mult": 0.12}),
        _evo("supernova_idol", "星冠偶像皇", "舞台传说", "👑", "顶流歌姬兽的究极体，比赛和社交统治力最强。", {"social_mult": 0.30, "train_mult": 0.10, "work_mult": 0.06}),
        _evo("library_dragon", "万象藏书龙", "典藏传说", "📚", "幻藏策展兽的究极体，最擅长积累故事与成长。", {"social_mult": 0.18, "train_mult": 0.18, "work_mult": 0.08}),
        _evo("astral_caravan", "星旅万象王", "巡旅传说", "🪐", "幻旅巡星兽的究极体，最擅长故事、比赛和群内互动影响力。", {"social_mult": 0.24, "train_mult": 0.14, "work_mult": 0.08}),
        _evo("doom_lord", "末日魔神兽", "终末黑皇", "👹", "深渊裂爪兽在黑暗完全失控后诞生的究极灾厄体。", {"pk_mult": 0.34, "escape_bonus": 0.10, "train_mult": 0.08}),
        _evo("void_diva", "虚空歌灾皇", "虚空黑后", "🕳️", "梦魇歌祸兽把舞台彻底拖进深渊后的黑暗究极体。", {"social_mult": 0.32, "pk_mult": 0.14, "train_mult": 0.12}),
    ],
}
PET_EVOLUTION_FORM_INDEX = {f["id"]: (stage, f) for stage, forms in PET_EVOLUTION_FORMS.items() for f in forms}
PET_DARK_FORM_IDS = {"dark_pup", "abyss_rex", "nightmare_diva", "doom_lord", "void_diva"}

PET_DARK_PK_FLAVOR = {
    "dark_pup": {"win": "黑噬幼体像闻到血味一样突然前扑，整场对局都被拖进了它的节奏里。", "lose": "黑噬幼体本想强行撕开局面，却在最后一瞬被反压回去。", "intro": "空气里先是一阵轻微失真，随后黑噬幼体的影子比本体先一步扑上擂台。", "tag_win": "暗潮初醒", "tag_lose": "黑噬受创"},
    "abyss_rex": {"win": "深渊裂爪兽一爪接一爪把场面撕开，像要把对手连同擂台一起拖进裂隙。", "lose": "深渊裂爪兽暴冲得太深，反而在回身时露出了致命破绽。", "intro": "擂台边缘像裂开一道深渊口子，深渊裂爪兽踩着黑雾缓缓逼近。", "tag_win": "裂爪处刑", "tag_lose": "深渊反噬"},
    "nightmare_diva": {"win": "梦魇歌祸兽像在无声献唱，每一次转身都把对手逼进更深的错拍里。", "lose": "梦魇歌祸兽的节拍突然断裂，整场灾厄舞台也在那一刻失去重心。", "intro": "灯光暗到只剩一圈猩红边线，梦魇歌祸兽像谢幕前那样缓步登场。", "tag_win": "梦魇安可", "tag_lose": "灾厄走调"},
    "doom_lord": {"win": "末日魔神兽抬手的瞬间像宣判落下，整个战场都只能顺着它的意志坍缩。", "lose": "末日魔神兽虽强行镇压全场，却在力量回卷时被自己的末日余波震退。", "intro": "黑焰在场地上铺开王座般的轮廓，末日魔神兽像灾变本身一样坐镇中央。", "tag_win": "末日降临", "tag_lose": "魔神裂痕"},
    "void_diva": {"win": "虚空歌灾皇像把整片空间都调成了她的主场，对手每一步都踩在错误的拍点上。", "lose": "虚空歌灾皇本已把观感拉满，却在最后一击前让虚空回响反噬了自己。", "intro": "掌声像从很远的空洞里回荡而来，虚空歌灾皇站上场时连光线都被压成薄片。", "tag_win": "虚空谢幕", "tag_lose": "空洞回响"},
}
PET_DARK_ACTION_FLAVOR = {
    "dark_pup": {"work_success": "黑噬幼体一边盯着工位阴影，一边把杂活做得异常利索，像在积攒下一次扑杀前的耐心。", "work_fail": "黑噬幼体突然对某个角落炸毛，整轮打工节奏都被它自己搅乱了。", "train_success": "黑噬幼体在训练中像咬住了某个执念，硬生生把动作磨到了发狠的程度。", "train_fail": "黑噬幼体训练到一半忽然躁动，像是被体内那点黑暗回声扯偏了重心。"},
    "abyss_rex": {"work_success": "深渊裂爪兽把整天的活做得像在拆解战场，每一步都透着危险的效率。", "work_fail": "深渊裂爪兽情绪上头，差点把普通工作做成一场拆迁演练。", "train_success": "深渊裂爪兽在训练场上来回撕开气浪，像连空气都被它当成了对手。", "train_fail": "深渊裂爪兽用力过猛，黑暗力量反折回来，训练场地都跟着震了一下。"},
    "nightmare_diva": {"work_success": "梦魇歌祸兽把日常流程踩成了诡异的节拍，周围人明明不安却又忍不住跟着走。", "work_fail": "梦魇歌祸兽沉进自己的舞台幻觉里，现实工作的拍点因此全乱了。", "train_success": "梦魇歌祸兽一遍遍重排动作与节奏，像在把训练课写成一首危险的副歌。", "train_fail": "梦魇歌祸兽在最关键的一拍忽然走调，整段训练都像断进了梦魇。"},
    "doom_lord": {"work_success": "末日魔神兽只是站在那里，周围的任务就像被强制排进了它的毁灭秩序。", "work_fail": "末日魔神兽把压迫感开得太满，连最简单的流程都在它手里濒临失控。", "train_success": "末日魔神兽的每次出手都像在演练真正的灭世动作，力量沉得让人发冷。", "train_fail": "末日魔神兽体内的灾厄波动猛地回卷，训练场一瞬间像快被压塌。"},
    "void_diva": {"work_success": "虚空歌灾皇像把整片空间静音后重新编排了一遍，效率高得让人头皮发麻。", "work_fail": "虚空歌灾皇让周围节拍全部错位，最后连自己的流程都被拖进了空洞。", "train_success": "虚空歌灾皇在空无般的沉默里完成每个动作，像连训练本身都成了她的舞台。", "train_fail": "虚空歌灾皇被回响反噬，训练场上只剩一段让人背后发凉的断拍。"},
}

PET_TRAITS = {
    "勤劳": {"name": "勤劳", "icon": "💪", "work_mult": 0.15, "train_mult": 0.0, "pk_mult": 0.0, "desc": "打工收入+15%"},
    "灵巧": {"name": "灵巧", "icon": "✨", "work_mult": 0.0, "train_mult": 0.12, "pk_mult": 0.0, "desc": "训练成功率与收益+12%"},
    "战斗": {"name": "战斗", "icon": "⚔️", "work_mult": 0.0, "train_mult": 0.0, "pk_mult": 0.15, "desc": "PK 胜率+15%"},
    "财运": {"name": "财运", "icon": "💰", "work_mult": 0.08, "train_mult": 0.0, "pk_mult": 0.0, "desc": "打工收入+8%，主人金融市场收益略升"},
    "幸运": {"name": "幸运", "icon": "🍀", "work_mult": 0.05, "train_mult": 0.05, "pk_mult": 0.08, "desc": "打工/训练/PK 小幅全面加成"},
    "狡诈": {"name": "狡诈", "icon": "🦊", "work_mult": 0.0, "train_mult": 0.0, "pk_mult": 0.0, "escape_bonus": 0.1, "desc": "宠物逃跑成功率+10%"},
}
PET_TRAIT_IDS = list(PET_TRAITS.keys())
PET_EQUIPMENT_SLOTS = ["collar", "toy"]

# ==================== 医疗、商店与违禁品 ====================

DISEASES = {
    "cold": {"name": "感冒", "icon": "🤧", "desc": "流涕咳嗽，轻度不适", "progression_hours": 12, "cure_items": ["301"], "hospital_cost_base": 500, "severity_effects": {
        1: {"work_mult": 0.9, "train_mult": 0.95, "desc": "轻微不适"}, 2: {"work_mult": 0.7, "train_mult": 0.8, "desc": "浑身乏力"},
        3: {"work_mult": 0.5, "train_mult": 0.6, "desc": "卧床难起"}, 4: {"work_mult": 0, "train_mult": 0, "block_economy": True, "desc": "病入膏肓"},
    }},
    "fever": {"name": "发烧", "icon": "🌡️", "desc": "高热不退，影响行动", "progression_hours": 8, "cure_items": ["302", "303"], "hospital_cost_base": 800, "severity_effects": {
        1: {"work_mult": 0.85, "train_mult": 0.9, "desc": "头昏脑涨"}, 2: {"work_mult": 0.6, "train_mult": 0.7, "desc": "高烧难耐"},
        3: {"work_mult": 0.35, "train_mult": 0.45, "desc": "意识模糊"}, 4: {"work_mult": 0, "train_mult": 0, "block_economy": True, "desc": "高热昏迷"},
    }},
    "fracture": {"name": "骨折", "icon": "🦴", "desc": "骨骼损伤，行动受限", "progression_hours": 24, "cure_items": ["304"], "hospital_cost_base": 3000, "severity_effects": {
        1: {"work_mult": 0.8, "train_mult": 0.7, "pk_mult": 0.9, "desc": "轻微骨裂"}, 2: {"work_mult": 0.5, "train_mult": 0.4, "pk_mult": 0.6, "desc": "骨折疼痛"},
        3: {"work_mult": 0.2, "train_mult": 0.15, "pk_mult": 0.3, "desc": "严重骨折"}, 4: {"work_mult": 0, "train_mult": 0, "pk_mult": 0, "block_economy": True, "desc": "多处骨折卧床"},
    }},
    "addiction": {"name": "药物成瘾", "icon": "💊", "desc": "长期使用成瘾性药物导致依赖", "progression_hours": 6, "cure_items": ["305"], "hospital_cost_base": 5000, "severity_effects": {
        1: {"work_mult": 0.95, "desc": "轻微依赖"}, 2: {"work_mult": 0.7, "train_mult": 0.8, "desc": "渴求发作"},
        3: {"work_mult": 0.4, "train_mult": 0.5, "desc": "戒断症状"}, 4: {"work_mult": 0, "train_mult": 0, "block_economy": True, "desc": "重度成瘾无法自理"},
    }},
    "bleeding": {"name": "流血", "icon": "🩸", "desc": "外伤出血，免疫力下降，易患病，行动成功率降低", "progression_hours": 12, "cure_items": ["309"], "hospital_cost_base": 600, "severity_effects": {
        1: {"work_mult": 0.85, "train_mult": 0.85, "pk_mult": 0.9, "immunity_mult": 0.7, "disease_mult": 1.5, "desc": "轻微出血"},
        2: {"work_mult": 0.7, "train_mult": 0.7, "pk_mult": 0.75, "immunity_mult": 0.5, "disease_mult": 2.0, "desc": "持续流血"},
        3: {"work_mult": 0.5, "train_mult": 0.5, "pk_mult": 0.5, "immunity_mult": 0.3, "disease_mult": 2.5, "desc": "失血较多"},
        4: {"work_mult": 0.2, "train_mult": 0.2, "pk_mult": 0.2, "block_economy": True, "immunity_mult": 0.2, "disease_mult": 3.0, "desc": "严重失血"},
    }},
}

MEDICAL_ITEMS = {
    "301": {"name": "感冒药", "price": 200, "desc": "【处方药】治疗感冒，轻度有效", "icon": "💊", "type": "medicine", "cures": ["cold"]},
    "302": {"name": "退烧药", "price": 350, "desc": "【处方药】退热镇痛，治疗发烧", "icon": "🌡️", "type": "medicine", "cures": ["fever"]},
    "303": {"name": "抗生素", "price": 15000, "desc": "【管制药】强效抗菌，治疗发烧/感染。获取极难、限量供应", "icon": "💉", "type": "antibiotic", "cures": ["fever"], "drop_rate": 0.005, "max_per_user": 2},
    "304": {"name": "石膏绷带", "price": 800, "desc": "【医疗器械】骨折固定，需配合医院", "icon": "🩹", "type": "medicine", "cures": ["fracture"]},
    "309": {"name": "绷带", "price": 300, "desc": "【急救用品】止血包扎，治疗流血状态", "icon": "🩹", "type": "medicine", "cures": ["bleeding"]},
    "305": {"name": "戒毒疗程", "price": 8000, "desc": "【医院专供】戒除药物成瘾", "icon": "🏥", "type": "medicine", "cures": ["addiction"], "hospital_only": True},
    "306": {"name": "吗啡", "price": 5000, "desc": "【成瘾性药物】强效镇痛，使用后30%概率成瘾", "icon": "💉", "type": "addictive_drug", "addiction_chance": 0.3, "pain_relief": ["fracture", "fever"]},
    "307": {"name": "阿片类止痛药", "price": 2000, "desc": "【成瘾性药物】缓解疼痛，15%概率成瘾", "icon": "💊", "type": "addictive_drug", "addiction_chance": 0.15, "pain_relief": ["fracture", "fever", "cold"]},
    "308": {"name": "镇静剂", "price": 1500, "desc": "【成瘾性药物】舒缓焦虑，10%概率成瘾", "icon": "🧪", "type": "addictive_drug", "addiction_chance": 0.1, "pain_relief": ["cold", "fever"]},
}
HOSPITAL_SERVICES = {
    "cold": {"name": "感冒门诊", "base_cost": 500, "severity_mult": 1.5},
    "fever": {"name": "发热急诊", "base_cost": 800, "severity_mult": 2.0},
    "fracture": {"name": "骨科手术", "base_cost": 3000, "severity_mult": 1.8},
    "addiction": {"name": "戒毒康复", "base_cost": 5000, "severity_mult": 1.5},
    "bleeding": {"name": "止血包扎", "base_cost": 600, "severity_mult": 1.5},
}
ITEM_DISEASE_RISK_ITEMS = {
    "107": 0.08, "108": 0.12, "110": 0.15, "111": 0.05, "112": 0.10, "113": 0.08,
    "114": 0.20, "115": 0.06, "116": 0.05, "117": 0.04, "118": 0.07, "119": 0.03, "101": 0.02,
}

SHOP_ITEMS = {
    "101": {"name": "精力药水", "price": 2500, "desc": "【效率道具】重置日常打工/训练/交易/股市等冷却（不含暗杀/抢劫等高危冷却，每日限用2次）", "icon": "🧪"},
    "102": {"name": "护身符", "price": 3500, "desc": "【保命神器】放在背包自动抵挡一次抢劫或暗杀并消耗（每人最多持有3个）", "icon": "🧿"},
    "104": {"name": "初级刮刮乐", "price": 200, "desc": "【小赌怡情】最高赢 2000 金币 (10倍)，回本率 55%", "icon": "🎫", "type": "scratch_card", "awards": [
        {"name": n, "prob": p, "amount": a} for n, p, a in (
            ("谢谢惠顾", 0.45, 0), ("安慰奖", 0.20, 20), ("回本奖", 0.15, 100),
            ("小赚一比", 0.10, 200), ("运气不错", 0.08, 500), ("手气爆棚", 0.018, 1000), ("天选之子", 0.002, 2000),
        )
    ]},
    "105": {"name": "宠物零食", "price": 300, "desc": "【养成必备】喂食增加 20-50 身价，提升PK胜率", "icon": "🦴"},
    "106": {"name": "高级刮刮乐", "price": 1000, "desc": "【搏一搏】最高赢 10000 金币 (10倍)，有机会暴富", "icon": "🎫", "type": "scratch_card", "awards": [
        {"name": n, "prob": p, "amount": a} for n, p, a in (
            ("谢谢惠顾", 0.50, 0), ("安慰奖", 0.20, 100), ("回本奖", 0.15, 500),
            ("小赚一比", 0.10, 1200), ("财神附体", 0.04, 3000), ("超级大奖", 0.01, 10000),
        )
    ]},
    "107": {"name": "基因药剂", "price": 2000, "desc": "【高风险】30%概率身价翻倍，70%概率身价减半", "icon": "💉", "use_cost_coins": 500},
    "108": {"name": "潘多拉魔盒", "price": 2000, "desc": "【极致心跳】8%赢10倍大奖，但也有大概率坐牢或破产", "icon": "📦", "use_cost_coins": 800},
    "120": {"name": "HMO 基础保险", "price": 500, "desc": "【30天月卡】本人医院看病 7 折；意外受伤仅需 Copay 200 金币", "icon": "🏥", "type": "insurance", "duration_days": 30, "copay_rate": 0.7, "injury_copay": 200},
    "121": {"name": "PPO 高级保险", "price": 1500, "desc": "【30天尊享】本人与宠物看病均享 4 折；意外受伤全额报销（免 Copay）", "icon": "🚑", "type": "insurance", "duration_days": 30, "copay_rate": 0.4, "injury_copay": 0, "includes_ambulance": True},
    "122": {"name": "屏蔽器", "price": 3000, "desc": "【反侦察】使用后 24 小时内线人打探你的情报会失效或失真", "icon": "📡", "type": "anti_intel", "effects": {"block_hours": 24}},
    "110": {"name": "能量水晶", "price": 1500, "desc": "【禁售品】宠物比赛中使用的违禁物品，使用后立即提升宠物50-100身价，但30%概率被警察检测到", "icon": "💎", "type": "illegal_drug", "effects": {"value_increase": (50, 100), "detection_rate": 0.3, "penalty": {"jail_hours": 4, "fine": 1000}}},
    "111": {"name": "幻影货币", "price": 3000, "desc": "【伪造品】高风险洗出 4200-6200 金币，但 50% 概率被查出伪造罚款入狱", "icon": "💴", "type": "counterfeit", "effects": {"reward_range": (4200, 6200), "detection_rate": 0.5, "penalty": {"jail_hours": 6, "fine": 2000}}},
    "112": {"name": "记忆消融剂", "price": 4000, "desc": "【非法药剂】使用后清除自己最近一次犯罪记录，但40%概率留下副作用（随机减少宠物身价）", "icon": "🧪", "type": "memory_eraser", "effects": {"clear_crime": True, "side_effect_rate": 0.4, "side_effect": "pet_value_decrease"}},
    "113": {"name": "数字幽灵", "price": 5000, "desc": "【黑客工具】入侵银行系统盗取 6500-10500 金币，但 35% 概率触发警报被追踪", "icon": "👻", "type": "hacker_tool", "effects": {"reward_range": (6500, 10500), "alarm_rate": 0.35, "penalty": {"jail_hours": 8, "fine": 3000}}},
    "114": {"name": "蓝色妖精", "price": 2500, "desc": "【高风险商品】转售可获得4000-6000金币，但55%概率被警察查获并罚款", "icon": "🧚", "type": "illicit_substance", "effects": {"resale_value": (4000, 6000), "seizure_rate": 0.55, "penalty": {"jail_hours": 12, "fine": 5000}}},
    "115": {"name": "月光画卷", "price": 8000, "desc": "【走私艺术品】稀有收藏品，持有7天后可卖出15000金币，但每天有10%概率被警方收缴", "icon": "🖼️", "type": "smuggled_art", "effects": {"hold_days": 7, "final_value": 15000, "daily_seizure_rate": 0.1, "penalty": {"jail_hours": 10, "fine": 8000}}},
    "116": {"name": "影子武器", "price": 6000, "desc": "【非法装备】永久增加抢劫成功率15%，但每次使用抢劫时有20%概率被警察发现武器", "icon": "🗡", "type": "illegal_weapon", "effects": {"rob_success_bonus": 0.15, "discovery_rate": 0.2, "penalty": {"jail_hours": 5, "fine": 4000, "item_confiscated": True}}},
    "117": {"name": "幽灵系统", "price": 2000, "desc": "【盗版软件】安装后每天自动获得300金币收入，持续7天，但25%概率系统崩溃并罚款", "icon": "💿", "type": "pirated_software", "effects": {"daily_income": 300, "duration": 7, "crash_rate": 0.25, "penalty": {"fine": 1500, "income_stop": True}}},
    "118": {"name": "欺诈骰子", "price": 3500, "desc": "【作弊工具】赌场专用，使用后接下来3次赌博必赢，但每次赢后有15%概率被庄家发现", "icon": "🎲", "type": "cheating_tool", "effects": {"guaranteed_wins": 3, "discovery_rate": 0.15, "penalty": {"jail_hours": 6, "fine": 5000, "ban_from_casino": True}}},
    "119": {"name": "末日保险箱", "price": 10000, "desc": "【终极违禁品】存放非法所得，被警察逮捕时只没收保险箱内30%资产，但保险箱本身可能被警方定位", "icon": "📦", "type": "illegal_safe", "effects": {"confiscation_rate": 0.3, "tracking_rate": 0.2, "penalty": {"jail_hours": 24, "safe_confiscated": True}}},
    "201": {"name": "打工项圈", "price": 800, "slot": "collar", "icon": "📿", "desc": "【宠物装备】宠物打工收入+10%", "type": "pet_equipment", "effects": {"work_mult": 0.1}},
    "202": {"name": "训练手册", "price": 800, "slot": "toy", "icon": "📖", "desc": "【宠物装备】宠物训练收益+10%", "type": "pet_equipment", "effects": {"train_mult": 0.1}},
    "203": {"name": "战斗护符", "price": 1200, "slot": "toy", "icon": "🛡️", "desc": "【宠物装备】宠物 PK 胜率+8%", "type": "pet_equipment", "effects": {"pk_mult": 0.08}},
    "204": {"name": "幸运铃铛", "price": 1500, "slot": "collar", "icon": "🔔", "desc": "【宠物装备】打工/训练小幅全面+5%", "type": "pet_equipment", "effects": {"work_mult": 0.05, "train_mult": 0.05}},
    "205": {"name": "逃逸之羽", "price": 1000, "slot": "toy", "icon": "🪶", "desc": "【宠物装备】宠物逃跑成功率+8%", "type": "pet_equipment", "effects": {"escape_bonus": 0.08}},
    **MEDICAL_ITEMS,
}

CHECKIN_SAFE_DROP_ITEM_IDS = ("104", "105", "301", "302", "309")
SMUGGLE_NORMAL_ITEM_IDS = ["110", "111", "112", "113", "114", "117", "118"]
SMUGGLE_ADVANCED_ITEM_IDS = ["115", "116", "119"]
SMUGGLE_DIFFICULTY = {
    "low": {"cols": 3, "rows": 6, "need_safe": 3, "base_safe_rate": 0.68, "career_bonus_cap": 0.05},
    "medium": {"cols": 4, "rows": 6, "need_safe": 3, "base_safe_rate": 0.60, "career_bonus_cap": 0.10},
    "high": {"cols": 6, "rows": 6, "need_safe": 4, "base_safe_rate": 0.52, "career_bonus_cap": 0.18},
}
PET_MANSIONS = {
    0: {"name": "无", "price": 0, "work_buff": 0, "train_buff": 0, "capacity_bonus": 0},
    1: {"name": "温馨小屋", "price": 50000, "work_buff": 0.05, "train_buff": 0.05, "capacity_bonus": 0},
    2: {"name": "豪华别墅", "price": 150000, "work_buff": 0.10, "train_buff": 0.10, "capacity_bonus": 5},
    3: {"name": "宠物庄园", "price": 500000, "work_buff": 0.15, "train_buff": 0.15, "capacity_bonus": 10},
}

# ==================== 工作、公司、日常与事件 ====================

WORK_TYPES = {
    "default": {"name": "打零工", "icon": "💼", "aliases": ["零工", "默认"], "income_mult": 1.0, "fatigue_mult": 1.0, "success_rate": 0.8, "injury_rate": 1.0, "career_exp_bonus": 0},
    "white_collar": {"name": "白领上班", "icon": "👔", "aliases": ["白领", "上班", "坐班"], "income_mult": 1.1, "fatigue_mult": 0.9, "success_rate": 0.9, "injury_rate": 0.5, "career_exp_bonus": 0.05},
    "programmer": {"name": "程序员", "icon": "💻", "aliases": ["程序员", "码农", "写代码"], "income_mult": 1.4, "fatigue_mult": 1.3, "success_rate": 0.75, "injury_rate": 1.5, "career_exp_bonus": 0.1},
    "delivery": {"name": "外卖员", "icon": "🛵", "aliases": ["外卖", "送外卖", "骑手"], "income_mult": 1.25, "fatigue_mult": 1.2, "success_rate": 0.85, "injury_rate": 1.8, "career_exp_bonus": 0.05},
    "courier": {"name": "快递员", "icon": "📦", "aliases": ["快递", "送快递"], "income_mult": 1.2, "fatigue_mult": 1.15, "success_rate": 0.82, "injury_rate": 1.4, "career_exp_bonus": 0.05},
    "waiter": {"name": "服务员", "icon": "🍽️", "aliases": ["服务员", "端盘子"], "income_mult": 0.85, "fatigue_mult": 0.9, "success_rate": 0.9, "injury_rate": 0.6, "career_exp_bonus": 0.08},
    "teacher": {"name": "老师/家教", "icon": "📚", "aliases": ["老师", "家教", "教书"], "income_mult": 1.15, "fatigue_mult": 0.95, "success_rate": 0.9, "injury_rate": 0.3, "career_exp_bonus": 0.1},
    "police_patrol": {"name": "巡逻执勤", "icon": "🚓", "aliases": ["巡逻", "执勤", "警察"], "income_mult": 1.25, "fatigue_mult": 0.95, "success_rate": 0.93, "injury_rate": 0.35, "career_exp_bonus": 0.14, "require_career": "police"},
    "smuggler_run": {"name": "跑货接头", "icon": "📦", "aliases": ["跑货", "接头", "送货"], "income_mult": 1.45, "fatigue_mult": 1.15, "success_rate": 0.82, "injury_rate": 0.9, "career_exp_bonus": 0.14, "require_career": "smuggler"},
    "insurance_sales": {"name": "推销保单", "icon": "📄", "aliases": ["保单", "保险", "推销"], "income_mult": 1.3, "fatigue_mult": 1.0, "success_rate": 0.8, "injury_rate": 0.2, "career_exp_bonus": 0.14, "require_career": "insurance_agent"},
    "broker_advisor": {"name": "代客理财", "icon": "📈", "aliases": ["理财", "顾问", "盯盘顾问"], "income_mult": 1.35, "fatigue_mult": 0.95, "success_rate": 0.9, "injury_rate": 0.15, "career_exp_bonus": 0.14, "require_career": "broker"},
    "merchant_stall": {"name": "摆摊进货", "icon": "🛒", "aliases": ["摆摊", "进货", "商贩"], "income_mult": 1.25, "fatigue_mult": 0.95, "success_rate": 0.88, "injury_rate": 0.2, "career_exp_bonus": 0.12, "require_career": "merchant"},
    "collector_appraisal": {"name": "鉴宝摆摊", "icon": "🪙", "aliases": ["鉴宝", "摆摊鉴定", "看摊"], "income_mult": 1.2, "fatigue_mult": 0.9, "success_rate": 0.9, "injury_rate": 0.2, "career_exp_bonus": 0.12, "require_career": "collector"},
    "tamer_care": {"name": "宠物寄养", "icon": "🐾", "aliases": ["寄养", "训练代工", "宠物护理"], "income_mult": 1.2, "fatigue_mult": 1.0, "success_rate": 0.88, "injury_rate": 0.25, "career_exp_bonus": 0.12, "require_career": "tamer"},
    "doctor_clinic": {"name": "医生坐诊", "icon": "🩺", "aliases": ["医生", "坐诊", "看病"], "income_mult": 1.6, "fatigue_mult": 1.0, "success_rate": 0.95, "injury_rate": 0.2, "career_exp_bonus": 0.15, "require_career": "doctor"},
    "protection_fee": {"name": "收保护费", "icon": "🔪", "aliases": ["保护费", "收数", "灰产"], "income_mult": 1.7, "fatigue_mult": 1.25, "success_rate": 0.72, "injury_rate": 1.1, "career_exp_bonus": 0.18, "require_career": "outlaw"},
    "wolf_roadshow": {"name": "资本路演", "icon": "🐺", "aliases": ["路演", "华尔街", "操盘路演", "做市"], "income_mult": 1.5, "fatigue_mult": 1.1, "success_rate": 0.86, "injury_rate": 0.25, "career_exp_bonus": 0.16, "require_career": "wall_street_wolf"},
}
WORK_STAT_DEFS = {
    "mind": {"name": "脑力", "desc": "影响知识、判断与精细工作"},
    "charm": {"name": "话术", "desc": "影响沟通、服务与销售工作"},
    "stamina": {"name": "体能", "desc": "影响高负荷、长时间劳动"},
    "dexterity": {"name": "手法", "desc": "影响执行、跑腿与稳定度"},
}
CAREER_WORK_STAT_BONUS = {
    "unemployed": {"stamina": 1, "dexterity": 1}, "worker": {"stamina": 3, "dexterity": 2},
    "broker": {"mind": 3, "charm": 2}, "merchant": {"charm": 3, "mind": 2},
    "doctor": {"mind": 3, "dexterity": 2}, "police": {"stamina": 2, "dexterity": 2, "mind": 1},
    "tamer": {"charm": 2, "dexterity": 2}, "collector": {"mind": 2, "dexterity": 2},
    "insurance_agent": {"charm": 3, "mind": 1}, "smuggler": {"dexterity": 3, "stamina": 2},
    "outlaw": {"stamina": 3, "charm": 1}, "gambler": {"mind": 2, "charm": 1},
    "wall_street_wolf": {"mind": 3, "charm": 3},
    "phoenix": {"mind": 1, "stamina": 2, "dexterity": 1}, "beggar_king": {"charm": 2, "stamina": 2},
    "medical_bankrupt": {"mind": 1, "stamina": 2},
}
WORK_TYPE_STAT_WEIGHTS = {
    "default": {"stamina": 0.35, "dexterity": 0.35, "mind": 0.15, "charm": 0.15},
    "white_collar": {"mind": 0.45, "charm": 0.3, "dexterity": 0.15, "stamina": 0.1},
    "programmer": {"mind": 0.55, "dexterity": 0.25, "stamina": 0.1, "charm": 0.1},
    "delivery": {"stamina": 0.4, "dexterity": 0.35, "mind": 0.1, "charm": 0.15},
    "courier": {"stamina": 0.35, "dexterity": 0.4, "mind": 0.1, "charm": 0.15},
    "waiter": {"charm": 0.45, "dexterity": 0.25, "stamina": 0.2, "mind": 0.1},
    "teacher": {"mind": 0.45, "charm": 0.35, "dexterity": 0.1, "stamina": 0.1},
    "police_patrol": {"stamina": 0.35, "dexterity": 0.3, "mind": 0.2, "charm": 0.15},
    "smuggler_run": {"dexterity": 0.4, "stamina": 0.25, "mind": 0.2, "charm": 0.15},
    "insurance_sales": {"charm": 0.5, "mind": 0.3, "dexterity": 0.1, "stamina": 0.1},
    "broker_advisor": {"mind": 0.5, "charm": 0.25, "dexterity": 0.15, "stamina": 0.1},
    "merchant_stall": {"charm": 0.4, "mind": 0.25, "dexterity": 0.2, "stamina": 0.15},
    "collector_appraisal": {"mind": 0.45, "dexterity": 0.3, "charm": 0.15, "stamina": 0.1},
    "tamer_care": {"charm": 0.35, "dexterity": 0.3, "stamina": 0.2, "mind": 0.15},
    "doctor_clinic": {"mind": 0.5, "dexterity": 0.25, "charm": 0.15, "stamina": 0.1},
    "protection_fee": {"stamina": 0.35, "charm": 0.25, "dexterity": 0.25, "mind": 0.15},
    "wolf_roadshow": {"charm": 0.45, "mind": 0.4, "dexterity": 0.1, "stamina": 0.05},
}

SHIFT_MIN_DURATION_SEC, SHIFT_MAX_DURATION_SEC = 30 * 60, 8 * 3600
SHIFT_BASE_SALARY_PER_HOUR, SHIFT_BASE_EXP_PER_HOUR = 120, 25
CAREER_DEFAULT_WORK_TYPE = {
    "worker": "white_collar",
    "police": "police_patrol",
    "smuggler": "smuggler_run",
    "insurance_agent": "insurance_sales",
    "broker": "broker_advisor",
    "merchant": "merchant_stall",
    "collector": "collector_appraisal",
    "tamer": "tamer_care",
    "doctor": "doctor_clinic",
    "outlaw": "protection_fee",
    "wall_street_wolf": "wolf_roadshow",
}
CAREER_SHIFT_CONFIG = {
    k: {"name": n, "name_end": e, "salary_mult": s, "exp_mult": x}
    for k, n, e, s, x in (
        ("default", "值班", "下班", 1.0, 1.0), ("worker", "公司上班", "下班", 1.5, 1.4),
        ("doctor", "坐诊", "收诊", 1.4, 1.3), ("police", "执勤", "交班", 1.35, 1.3),
        ("broker", "盯盘", "收盘", 1.25, 1.2), ("merchant", "开店", "打烊", 1.2, 1.2),
        ("insurance_agent", "跑业务", "收工", 1.2, 1.2), ("tamer", "出工", "收工", 1.1, 1.1),
        ("collector", "看摊", "收摊", 1.1, 1.1), ("smuggler", "上工跑货", "收工", 1.05, 1.2),
        ("outlaw", "出门收数", "收工", 0.95, 1.25), ("gambler", "坐台", "下台", 0.9, 1.0),
        ("wall_street_wolf", "敲钟操盘", "收盘", 1.35, 1.3),
        ("unemployed", "闲逛", "回家", 0.8, 0.9),
        ("phoenix", "浴火当班", "收班", 1.15, 1.15),
        ("beggar_king", "巡街讨活", "收摊", 1.05, 1.1),
        ("medical_bankrupt", "带病出勤", "收工", 1.05, 1.1),
    )
}
CAREER_SHIFT_ALLOWED_ACTIONS = {
    "gambler": frozenset({"casino"}),
    "smuggler": frozenset({"smuggle"}),
    "outlaw": frozenset({"crime", "rob", "assassinate"}),
    "wall_street_wolf": frozenset({"finance"}),
}
WORKPLACE_ACCIDENTS = [
    {"prob": 0.025, "msg": "💨 办公室空调坏了，热到中暑……", "effect": "disease", "disease_id": "fever"},
    {"prob": 0.02, "msg": "📦 搬货时扭伤，算工伤但需先垫付。", "effect": "injury"},
    {"prob": 0.03, "msg": "💻 电脑蓝屏，加班修了一晚上，疲劳大增。", "effect": "fatigue", "fatigue": 25},
    {"prob": 0.04, "msg": "👀 被领导抓包摸鱼，扣发部分工资。", "effect": "coins", "coins_min": 30, "coins_max": 120},
    {"prob": 0.015, "msg": "🔧 设备故障导致轻微受伤。", "effect": "injury"},
    {"prob": 0.035, "msg": "🪑 长时间久坐，腰酸背痛，疲劳增加。", "effect": "fatigue", "fatigue": 18},
    {"prob": 0.02, "msg": "🤧 同事传染，感冒了……", "effect": "disease", "disease_id": "cold"},
    {"prob": 0.025, "msg": "📉 项目延期被扣绩效。", "effect": "coins", "coins_min": 50, "coins_max": 150},
]
CAREER_ACCIDENT_GROUP = {
    "worker": "office",
    "broker": "office",
    "insurance_agent": "office",
    "doctor": "office",
    "collector": "office",
    "police": "field",
    "merchant": "field",
    "tamer": "field",
    "unemployed": "field",
    "phoenix": "field",
    "beggar_king": "field",
    "medical_bankrupt": "field",
    "outlaw": "underworld",
    "smuggler": "underworld",
    "gambler": "underworld",
}
WORKPLACE_ACCIDENTS_BY_GROUP = {
    "office": WORKPLACE_ACCIDENTS,
    "field": [
        {"prob": 0.025, "msg": "☀️ 外勤奔波暴晒，头晕中暑……", "effect": "disease", "disease_id": "fever"},
        {"prob": 0.02, "msg": "🚧 街面执勤或跑腿时崴脚扭伤，需先垫付处理。", "effect": "injury"},
        {"prob": 0.03, "msg": "🌧️ 突遇暴雨赶路，全身湿透且疲劳大增。", "effect": "fatigue", "fatigue": 25},
        {"prob": 0.04, "msg": "🧾 街面账目对不上，自掏腰包补齐差额。", "effect": "coins", "coins_min": 30, "coins_max": 120},
        {"prob": 0.015, "msg": "🐕 街头突发状况导致轻微擦伤。", "effect": "injury"},
        {"prob": 0.035, "msg": "🚶 长时间街头跑动，双腿酸胀，疲劳增加。", "effect": "fatigue", "fatigue": 18},
        {"prob": 0.02, "msg": "🌬️ 昼夜温差大吹风受凉，感冒了……", "effect": "disease", "disease_id": "cold"},
        {"prob": 0.025, "msg": "📉 临时变故导致当班跑单补贴缩水。", "effect": "coins", "coins_min": 50, "coins_max": 150},
    ],
    "underworld": [
        {"prob": 0.025, "msg": "🌃 暗巷通宵盯梢受寒，发烧中暑……", "effect": "disease", "disease_id": "fever"},
        {"prob": 0.02, "msg": "💥 黑吃黑或牌桌冲突时擦伤扭伤，需自行垫付。", "effect": "injury"},
        {"prob": 0.03, "msg": "🎲 连续熬夜看场子与算账，疲劳大增。", "effect": "fatigue", "fatigue": 25},
        {"prob": 0.04, "msg": "💸 线头临时抽成打点，交出部分进账。", "effect": "coins", "coins_min": 30, "coins_max": 120},
        {"prob": 0.015, "msg": "🔪 撤离时翻越围栏导致轻微受伤。", "effect": "injury"},
        {"prob": 0.035, "msg": "🃏 久坐牌桌与暗线潜伏，腰背僵硬，疲劳增加。", "effect": "fatigue", "fatigue": 18},
        {"prob": 0.02, "msg": "🦠 地下窝点空气潮湿闷热，感冒了……", "effect": "disease", "disease_id": "cold"},
        {"prob": 0.025, "msg": "📉 销赃或坐台临时分润被压低。", "effect": "coins", "coins_min": 50, "coins_max": 150},
    ],
}
SHIFT_BLOCK_MSG = "⏰ 上班期间禁止进行赌场、抢劫等非法行为，请先 /下班 再操作。"

COMPANY_MAX_LEVEL = 10
COMPANY_LEVEL_UP_FEE = {2: 2000, 3: 5000, 4: 10000, 5: 18000, 6: 28000, 7: 40000, 8: 55000, 9: 72000, 10: 90000}
COMPANY_DAILY_TAX_BASE = 50
COMPANY_INCOME_PER_EMPLOYEE_PER_LEVEL = 100
COMPANY_SALARY_PER_EMPLOYEE = 40
COMPANY_BANKRUPTCY_DAYS = 3
COMPANY_TEAM_BUILDING_FATIGUE_RECOVER = 25
COMPANY_TEAM_BUILDING_COST_PER_MEMBER = 80
COMPANY_FATIGUE_REDUCE_PER_LEVEL = 0.02

DAILY_TASK_TEMPLATES = [
    {"id": "relaxed_checkin", "desc": "完成今日签到", "progress_type": "daily_checkin_count", "target": 1, "reward_coins": 100, "reward_exp": 20},
    {"id": "relaxed_idle", "desc": "完成一次挂机结算", "progress_type": "daily_idle_count", "target": 1, "reward_coins": 150, "reward_exp": 30},
    {"id": "relaxed_leisure", "desc": "任选一次训练、投资或小游戏", "progress_type": "daily_leisure_count", "target": 1, "reward_coins": 120, "reward_exp": 25},
]

PRISON_REST_EVENTS_FRIENDS = [
    "你帮狱霸『大飞』洗了袜子，对方表示很满意，传授了你一点【格斗技巧】。（身价微增）",
    "你因为睡觉打呼噜被狱友修理了一顿，患上了『轻微骨折』。",
    "你在睡觉时，隔壁的重刑犯正在磨牙，你隐约听到他在计划一场暴动。（暴动值 +5%）",
    "你和隔壁牢房的人聊了一晚人生，对方告诉你一条“狱警换班规律”（探查成功率小幅提升）。",
]
PRISON_REST_EVENTS_MONEY = [
    "监狱突击检查，你藏在枕头底下的【违禁品：影子武器】被没收了。",
    "你通过贿赂狱警，成功保住了本月的外汇汇款。",
    "趁你熟睡，一名狱卒偷偷翻了你的兜，拿走了 50 金币。但由于你之前探查过他，你记住了他的工号（买通概率增加）。",
    "你替狱友跑腿，换来了一点“烟草”作为报酬（获得少量金币）。",
]
PRISON_REST_EVENTS_WORLD = [
    "监狱放风时间改为劳动改造，由于你表现良好，刑期缩短了 1 小时。",
    "发生了一场小规模骚乱，你趁乱捡到了一块【磨尖的铁片】。",
    "昨晚发生了大规模停电，监狱警戒值下降了 15%，这是越狱的最佳时机！",
    "狱警临检加强，所有牢房进行搜查（警戒值上升，越狱更难了）。",
]
HOUSE_REST_EVENTS = [
    "你躺在公寓的旧沙发上刷着手机，什么正事也没干，但精神恢复了一点点。",
    "你和宠物一起看了半晚电视剧，笑得前仰后合，疲劳有所缓解。",
    "你关掉所有电子设备，认真做了一次冥想呼吸，感觉整个人都轻松了许多。",
    "你在阳台上晒太阳发呆，什么也没想，时间就这么过去了。",
]

ENCOUNTERS = [
    {"id": "beggar", "prob": 0.02, "trigger": "work", "npc": "神秘乞丐", "msg": "一位衣衫褴褛的乞丐拦住了你...", "choices": [{"cost": 100, "reward": "coins", "reward_val": 200, "prob": 0.6, "desc": "施舍 100 金币"}, {"cost": 0, "reward": "nothing", "prob": 0.4, "desc": "拒绝"}]},
    {"id": "merchant", "prob": 0.02, "trigger": "work", "npc": "行脚商人", "msg": "商人向你推销神秘商品...", "choices": [{"cost": 500, "reward": "coins", "reward_val": 800, "prob": 0.5, "desc": "花 500 购买"}, {"cost": 0, "reward": "nothing", "prob": 0.5, "desc": "婉拒"}]},
    {"id": "trainer", "prob": 0.02, "trigger": "train", "npc": "隐世驯兽师", "msg": "一位老者对你的宠物很感兴趣...", "choices": [{"cost": 200, "reward": "value", "reward_val": 50, "prob": 0.7, "desc": "支付 200 请教"}, {"cost": 0, "reward": "nothing", "prob": 0.3, "desc": "谢绝"}]},
]
WORK_ENCOUNTERS = [
    {"id": "boss_pie", "prob": 0.025, "msg": "🍩 老板画饼：『年底给大家涨薪 20%！』", "effect": "fake_buff", "fake_text": "（虚假 Buff：你以为下一笔收入+20%，实际并没有）"},
    {"id": "department_meal", "prob": 0.02, "msg": "🍽️ 部门聚餐！大家AA制吃火锅。", "effect": "fatigue_recover_cost", "cost": 150, "fatigue": -25},
    {"id": "optimized", "prob": 0.008, "msg": "📦 你被「优化」了……HR 找你谈话，收拾东西走人。", "effect": "force_unemployed"},
    {"id": "overtime_pay", "prob": 0.03, "msg": "🌙 加班到深夜，领到一笔加班费。", "effect": "coins_gain", "min": 80, "max": 200},
    {"id": "colleague_tea", "prob": 0.035, "msg": "🧋 同事请你喝奶茶，心情好了不少。", "effect": "fatigue_recover", "fatigue": -15},
    {"id": "printer_jam", "prob": 0.025, "msg": "🖨️ 打印机卡纸，你掏钱请人修，还耽误了时间。", "effect": "coins_loss", "min": 30, "max": 80},
    {"id": "boss_inspect", "prob": 0.02, "msg": "👔 领导突然巡视，你正襟危坐一上午。", "effect": "fatigue_add", "fatigue": 10},
    {"id": "slack_off", "prob": 0.028, "msg": "📱 摸鱼成功！刷了半天手机没人发现。", "effect": "fatigue_recover", "fatigue": -12},
    {"id": "take_blame", "prob": 0.015, "msg": "😇 项目出问题，你被迫背锅，罚款。", "effect": "coins_loss", "min": 100, "max": 250},
    {"id": "year_end_bonus", "prob": 0.012, "msg": "🎉 领导说提前发年终奖，你拿到一小笔。", "effect": "coins_gain", "min": 200, "max": 500},
    {"id": "team_lottery", "prob": 0.022, "msg": "🎲 团建抽奖：你抽到了「谢谢参与」……", "effect": "flavor"},
    {"id": "ac_broken", "prob": 0.018, "msg": "❄️ 空调坏了，办公室像蒸笼，你头昏脑涨。", "effect": "fatigue_add", "fatigue": 18},
    {"id": "training_day", "prob": 0.015, "msg": "📚 全员培训日，不用干活但也没钱拿。", "effect": "flavor"},
    {"id": "keyboard_gone", "prob": 0.01, "msg": "⌨️ 你的键盘被保洁当废品收走了……只好自费买新的。", "effect": "coins_loss", "min": 50, "max": 120},
]
WORLD_NEWS = [
    {"id": "crypto_crash", "prob": 0.03, "duration_hours": 2, "message": "📉 虚拟币市场暴跌！土狗归零潮来袭", "effects": {"market_crypto_mult": 0.7}},
    {"id": "crypto_bull", "prob": 0.02, "duration_hours": 2, "message": "📈 虚拟币暴涨！马斯克发推带货", "effects": {"market_crypto_mult": 1.3}},
    {"id": "police_raid", "prob": 0.04, "duration_hours": 1, "message": "🚔 警察大扫除！违禁品搜查率提升", "effects": {"search_success_mult": 1.2}},
    {"id": "market_calm", "prob": 0.05, "duration_hours": 3, "message": "🌤️ 市场风平浪静，波动减小", "effects": {"market_volatility_mult": 0.7}},
    {"id": "medicare_expansion", "prob": 0.03, "duration_hours": 1, "message": "📉 政府扩大医疗补助！本小时内无保险看病费用减半。", "effects": {"uninsured_medical_mult": 0.5}},
    {"id": "pharma_strike", "prob": 0.02, "duration_hours": 2, "message": "💊 药厂大罢工！所有恢复类道具（如精力药水）价格翻倍。", "effects": {"recovery_item_price_mult": 2.0}},
]

PET_MOODS = {
    "excited": {"name": "兴奋", "icon": "✨", "work_mult": 0.08, "train_mult": 0.08, "pk_mult": 0.02, "social_mult": 0.10},
    "chill": {"name": "松弛", "icon": "😌", "work_mult": 0.03, "train_mult": 0.03, "pk_mult": 0.00, "social_mult": 0.05},
    "showoff": {"name": "社牛", "icon": "🕺", "work_mult": 0.00, "train_mult": 0.02, "pk_mult": 0.02, "social_mult": 0.18},
    "slack": {"name": "摆烂", "icon": "🛋️", "work_mult": -0.08, "train_mult": -0.05, "pk_mult": -0.03, "social_mult": -0.02},
    "emo": {"name": "emo", "icon": "🌧️", "work_mult": -0.03, "train_mult": 0.06, "pk_mult": -0.02, "social_mult": 0.00},
}
PET_MOOD_IDS = list(PET_MOODS.keys())
PET_SPECIALTIES = {
    "worker": {"name": "打工型", "icon": "💼", "work_mult": 0.12, "train_mult": 0.00, "pk_mult": 0.00, "social_mult": 0.00},
    "fighter": {"name": "战斗型", "icon": "⚔️", "work_mult": 0.00, "train_mult": 0.03, "pk_mult": 0.12, "social_mult": 0.00},
    "social": {"name": "社交型", "icon": "🎤", "work_mult": 0.02, "train_mult": 0.02, "pk_mult": 0.00, "social_mult": 0.16},
    "collector": {"name": "收藏型", "icon": "🖼️", "work_mult": 0.00, "train_mult": 0.08, "pk_mult": 0.00, "social_mult": 0.08},
    "finance": {"name": "金融型", "icon": "📈", "work_mult": 0.05, "train_mult": 0.00, "pk_mult": 0.00, "social_mult": 0.12},
}
PET_SPECIALTY_IDS = list(PET_SPECIALTIES.keys())
PET_SPECIALTY_NAME_TO_ID = {cfg.get("name", sid): sid for sid, cfg in PET_SPECIALTIES.items()}
PET_COMMISSION_TEMPLATES = [
    {"id": "pc_work", "desc": "安排宠物打工 2 次", "progress_type": "pet_work_count", "target": 2, "reward_coins": 180, "reward_bond": 4},
    {"id": "pc_train", "desc": "完成训练成功 1 次", "progress_type": "pet_train_success", "target": 1, "reward_coins": 220, "reward_bond": 5},
    {"id": "pc_pk", "desc": "参与宠物PK 1 次", "progress_type": "pet_pk_count", "target": 1, "reward_coins": 180, "reward_bond": 3},
    {"id": "pc_social", "desc": "完成宠物互动 2 次", "progress_type": "pet_social_count", "target": 2, "reward_coins": 160, "reward_bond": 5},
    {"id": "pc_contest", "desc": "参加宠物比赛 1 次", "progress_type": "pet_contest_count", "target": 1, "reward_coins": 260, "reward_bond": 6},
    {"id": "pc_finance", "desc": "买入或卖出金融产品 1 次", "progress_type": "pet_finance_count", "target": 1, "reward_coins": 200, "reward_bond": 3},
]
PET_CONTEST_TYPES = {
    "选美": {"key": "beauty", "name": "宠物选美", "icon": "👑", "social_weight": 1.2, "pk_weight": 0.2, "reward": 260},
    "才艺": {"key": "talent", "name": "宠物才艺秀", "icon": "🎭", "social_weight": 1.0, "pk_weight": 0.5, "reward": 320},
    "联赛": {"key": "league", "name": "宠物赛季联赛", "icon": "🏆", "social_weight": 0.8, "pk_weight": 0.8, "reward": 400},
}
PET_ACHIEVEMENT_TEMPLATES = {
    "bond_80": {"name": "黏人精", "desc": "任意宠物羁绊达到 80"},
    "contest_champion": {"name": "群宠顶流", "desc": "获得 1 次宠物比赛冠军"},
    "story_legend": {"name": "传奇群友", "desc": "拥有 4 个宠物经历标签"},
    "dark_awakening": {"name": "暗潮初醒", "desc": "首次解锁任意黑暗进化形态"},
    "dark_overlord": {"name": "黑皇降临", "desc": "进化至黑暗传说形态"},
    "corruption_5": {"name": "深渊共鸣", "desc": "黑暗侵蚀达到 5"},
    "purify_once": {"name": "净光初现", "desc": "完成 1 次净化"},
    "purify_master": {"name": "赎光者", "desc": "累计完成 3 次净化"},
    "light_return": {"name": "回归光域", "desc": "将黑暗形态净化回正常路线"},
}
BLACK_MARKET_PRICES = {"base_multiplier": 1.2, "demand_factor": 0.05, "supply_factor": 0.03, "police_factor": 0.10}

# ==================== 职业系统（紧凑表驱动构建） ====================

CAREER_DEFINITIONS = {
    "merchant": {"name": "商人", "color": "#FFD700", "aliases": ["商人", "商业", "老板", "商贩", "贸易"], "hidden_title": "财富之神"},
    "tamer": {"name": "驯兽师", "color": "#4CAF50", "aliases": ["驯兽师", "训练师", "培育", "宠物大师"], "hidden_title": "万物之友"},
    "broker": {"name": "经纪人", "color": "#2196F3", "aliases": ["经纪人", "金融", "投资", "操盘手"], "hidden_title": "股神"},
    "collector": {"name": "收藏家", "color": "#9C27B0", "aliases": ["收藏家", "鉴赏家", "博物馆"], "hidden_title": "图鉴大师"},
    "unemployed": {"name": "无业游民", "color": "#808080", "aliases": ["无业", "游民", "自由职业", "躺平"], "hidden_title": "躺平大师"},
    "gambler": {"name": "赌徒", "color": "#FF69B4", "aliases": ["赌徒", "赌棍", "赌博", "赌神"], "hidden_title": "破产专家"},
    "worker": {"name": "打工仔", "color": "#4682B4", "aliases": ["打工", "上班", "社畜", "打工人"], "hidden_title": "劳模"},
    "outlaw": {"name": "法外之徒", "color": "#8B0000", "aliases": ["法外之徒", "黑道", "黑帮", "帮派", "教父", "罪犯", "通缉", "逃犯"], "hidden_title": "全民公敌"},
    "police": {"name": "警察", "color": "#1E90FF", "aliases": ["警察", "警官", "刑警", "治安"], "hidden_title": "治安之神"},
    "smuggler": {"name": "走私贩子", "color": "#556B2F", "aliases": ["走私", "黑市商人", "货运"], "hidden_title": "走私之王"},
    "doctor": {"name": "执业医生", "color": "#E3F2FD", "aliases": ["医生", "医师", "大夫"], "hidden_title": "手术刀之神"},
    "insurance_agent": {"name": "保险经纪", "color": "#FFCCBC", "aliases": ["保险", "推销员", "保险经纪"], "hidden_title": "保单之王"},
    "wall_street_wolf": {"name": "华尔街之狼", "color": "#D4AF37", "aliases": ["华尔街之狼", "华尔街", "资本大鳄", "金融大鳄", "大鳄", "wolf"], "hidden_title": "资本之王"},
}
CAREER_LEVEL_REQUIREMENTS = {lv: 100 * (2 ** (lv - 2)) for lv in range(2, 11)}
CAREER_SKILLPOINT_BONUS = {5: 2, 10: 2}
CAREER_PROMOTION_TASKS = {
    k: {10: {"task_type": tt, "target": tgt, "desc": d}}
    for k, tt, tgt, d in (
        ("police", "search_success", 10, "成功搜查并抓获 10 次违禁品"), ("outlaw", "rob_success", 8, "抢劫成功 8 次"),
        ("broker", "invest_sell", 10, "卖出投资 10 次（含盈利）"), ("gambler", "casino_win", 10, "赌场赢钱 10 次"),
        ("smuggler", "smuggle_success", 8, "走私成功 8 次"), ("worker", "work_count", 15, "打工 15 次"),
        ("tamer", "train_success", 10, "训练成功 10 次"), ("merchant", "trade_count", 8, "购买/交易宠物 8 次"),
        ("collector", "gem_stone_count", 10, "赌石 10 次"), ("doctor", "heal_count", 8, "救治他人或宠物 8 次"),
        ("insurance_agent", "insurance_sold", 5, "成功推销保险 5 份"),
        ("wall_street_wolf", "wolf_capital_ops", 12, "完成金融交易、内线消息或做账累计 12 次"),
    )
}
HIDDEN_CAREERS = {
    "phoenix": {"name": "不死鸟", "color": "#FF4500", "aliases": ["不死鸟", "凤凰", "涅槃"], "hidden_title": "浴火重生", "unlock_type": "suicide_fail_streak", "unlock_value": 7, "unlock_desc": "连续 7 天因欠债无法跳楼重开"},
    "beggar_king": {"name": "丐帮帮主", "color": "#8B4513", "aliases": ["丐帮帮主", "丐帮", "乞丐"], "hidden_title": "天下第一丐", "unlock_type": "value_zero_count", "unlock_value": 10, "unlock_desc": "身价归零（≤0）累计 10 次"},
    "medical_bankrupt": {"name": "医疗破产者", "color": "#B0BEC5", "aliases": ["医疗破产", "白卡", "Medicaid"], "hidden_title": "白卡持有者", "unlock_type": "medical_bankrupt", "unlock_value": 1, "unlock_desc": "因支付医疗账单导致金币归零且负债超过 10000"},
}
CAREER_TITLES = {
    "merchant": [(1, "小贩"), (3, "店主"), (5, "老板"), (8, "商业大亨"), (10, "商业皇帝")],
    "tamer": [(1, "宠物爱好者"), (3, "训练师"), (5, "培育专家"), (8, "动物学家"), (10, "宠物大师")],
    "broker": [(1, "股民"), (3, "分析师"), (5, "操盘手"), (8, "投资家"), (10, "金融巨鳄")],
    "collector": [(1, "收集者"), (3, "鉴赏家"), (5, "收藏家"), (8, "博物馆长"), (10, "收藏之王")],
    "unemployed": [(1, "流浪汉"), (3, "街头艺人"), (5, "自由职业者"), (8, "都市闲人"), (10, "无业之王")],
    "gambler": [(1, "赌徒"), (3, "赌棍"), (5, "赌侠"), (8, "赌圣"), (10, "赌神")],
    "worker": [(1, "临时工"), (3, "合同工"), (5, "正式工"), (8, "部门主管"), (10, "打工皇帝")],
    "outlaw": [(1, "街头狠角"), (3, "地痞"), (5, "恶霸"), (8, "黑帮头目"), (10, "法外之王")],
    "police": [(1, "协警"), (3, "巡警"), (5, "刑警"), (8, "警司"), (10, "警界传奇")],
    "smuggler": [(1, "搬运工"), (3, "地摊商贩"), (5, "走私中间商"), (8, "黑市大商人"), (10, "走私之王")],
    "wall_street_wolf": [(1, "电话推销员"), (3, "垃圾债贩子"), (5, "华尔街恶狼"), (8, "对冲基金巨鳄"), (10, "华尔街之狼")],
    "phoenix": [(1, "涅槃雏鸟"), (3, "浴火新羽"), (5, "不死之身"), (8, "重生之翼"), (10, "不死鸟")],
    "beggar_king": [(1, "小乞丐"), (3, "丐帮弟子"), (5, "分舵主"), (8, "丐帮长老"), (10, "丐帮帮主")],
    "doctor": [(1, "实习医生"), (3, "住院医师"), (5, "主治医师"), (8, "副主任医师"), (10, "手术刀之神")],
    "insurance_agent": [(1, "保险新人"), (3, "客户经理"), (5, "高级顾问"), (8, "区域总监"), (10, "保单之王")],
    "medical_bankrupt": [(1, "白卡持有者"), (3, "医疗难民"), (5, "破产幸存者"), (8, "Medicaid 老手"), (10, "医疗破产者")],
}


def _sk(name, tag, bonus, max_lv, desc, effects, branch="core", unlock=1):
    return {"name": name, "tag": tag, "bonus_per_level": bonus, "max_level": max_lv, "desc": desc, "effects": effects, "branch": branch, "unlock_level": unlock}


CAREER_SKILLS: Dict[str, Dict[str, Dict]] = {
    "unemployed": {
        "free_spirit": _sk("自由之魂", "all", 0.03, 5, "什么都干一点，所有活动获得的职业经验小幅提升。", {}, "work", 1),
        "slacker_luck": _sk("躺平欧皇", "gamble", 0.05, 3, "参与赌博时职业经验提升；小幅提升赌场净盈利。", {"casino_odds_bonus": 0.005}, "core", 3),
        "odd_job_expert": _sk("零活老手", "work", 0.08, 4, "提升岗位适配与零工收益，跨职业打工也不容易吃亏。", {"work_fit_bonus": 0.03, "work_income_bonus": 0.02}, "core", 5),
    },
    "merchant": {
        "trade_master": _sk("贸易大师", "trade", 0.08, 5, "交易类职业经验提升；降低转账手续费。", {"transfer_fee_reduce": 0.02}, "core", 1),
        "bank_investor": _sk("理财高手", "bank", 0.05, 3, "银行相关职业经验提升；投资手续费略降。", {"invest_fee_reduce": 0.03}, "survival", 3),
        "stall_operator": _sk("摊位经营", "work", 0.08, 4, "摆摊、进货和日常工作效率更高，商人真正能靠工作线滚雪球。", {"merchant_stall_bonus": 0.05, "work_fit_bonus": 0.02, "trade_purchase_discount": 0.03, "merchant_trade_rebate": 0.02}, "core", 5),
    },
    "tamer": {
        "trainer": _sk("训练专家", "train", 0.1, 5, "训练/进化职业经验提升；宠物逃跑成功率略升。", {"pet_escape_bonus": 0.03}, "core", 1),
        "pet_caretaker": _sk("寄养管理", "work", 0.08, 4, "宠物寄养、护理类工作更稳定，训练失败带来的损失也更低。", {"work_fit_bonus": 0.02, "train_loss_reduce": 0.04}, "core", 3),
        "beast_empathy": _sk("兽心共鸣", "train", 0.06, 3, "降低宠物疲劳转嫁给主人概率，偏养成与续航。", {"pet_fatigue_reduce": 0.05}, "core", 5),
    },
    "broker": {
        "market_vision": _sk("市场洞察", "invest", 0.12, 5, "金融市场职业经验提升；卖出股票/基金/虚拟币时收益加成。", {"invest_return_bonus": 0.02}, "core", 1),
        "cold_calculation": _sk("冷静交易", "trade", 0.06, 3, "交易类职业经验提升；投资手续费降低。", {"invest_fee_reduce": 0.02}, "survival", 3),
        "client_book": _sk("客户账本", "work", 0.08, 4, "代客理财和上班收益更高，偏稳定赚钱。", {"shift_salary_bonus": 0.04, "work_fit_bonus": 0.02}, "core", 5),
    },
    "gambler": {
        "lucky_hand": _sk("天选之手", "gamble", 0.12, 5, "赌博职业经验提升；赌场赢局净盈利小幅加成。", {"casino_odds_bonus": 0.006}, "core", 1),
        "risk_taker": _sk("风险投资", "invest", 0.06, 3, "高风险投资职业经验提升；投资卖出收益略升。", {"invest_return_bonus": 0.01}, "survival", 3),
        "table_read": _sk("读桌直觉", "gamble", 0.08, 4, "兼顾赌场和高压工作，爆发不再只靠赔率。", {"casino_odds_bonus": 0.003, "work_fit_bonus": 0.015}, "core", 5),
    },
    "worker": {
        "workaholic": _sk("工作狂", "work", 0.12, 5, "打工职业经验提升；打工金币收入加成。", {"work_income_bonus": 0.05}, "work", 1),
        "steady_saver": _sk("稳健储蓄", "bank", 0.05, 3, "银行相关职业经验提升；转账手续费略降。", {"transfer_fee_reduce": 0.015}, "survival", 3),
        "team_player": _sk("团队骨干", "work", 0.08, 4, "提升上班工资、全勤奖与适岗度，让打工仔有完整上班线。", {"shift_salary_bonus": 0.05, "shift_attendance_bonus": 0.1, "work_fit_bonus": 0.02, "work_fatigue_reduce": 0.08, "shift_overtime_bonus": 0.2}, "core", 5),
    },
    "outlaw": {
        "notorious": _sk("恶名远扬", "crime", 0.08, 5, "犯罪职业经验提升；抢劫成功率提升。", {"rob_success_bonus": 0.02}, "core", 1),
        "prison_veteran": _sk("牢饭老饕", "jail", 0.1, 3, "监狱相关职业经验提升；刑期与罚款减免、越狱成功率与劳动减刑提升。", {"jail_time_reduce": 0.05, "fine_reduce": 0.05, "prison_escape_bonus": 0.05, "prison_labor_reduce_bonus": 0.1}, "survival", 3),
        "assassin_instinct": _sk("行刺熟手", "crime", 0.08, 4, "提高踩点与监狱行刺成功率。", {"prison_assassinate_bonus": 0.04}, "core", 5),
        "prison_fixer": _sk("狱中老油子", "jail", 0.06, 3, "降低监狱恶性行为暴露率，并减轻失败反噬。", {"prison_assassinate_exposure_reduce": 0.08}, "survival", 6),
        "desperado": _sk("亡命徒", "jail", 0.08, 3, "暴动、越狱与监狱行刺在高混乱环境下更容易成功。", {"prison_chaos_bonus": 0.03}, "work", 8),
    },
    "police": {
        "detective": _sk("侦查专精", "search", 0.1, 5, "搜查职业经验提升；搜查成功率与成功时奖金加成；赌场验牌成功率小幅提升。", {"search_success_bonus": 0.04, "search_reward_bonus": 0.2, "casino_inspect_success_bonus": 0.02}, "core", 1),
        "law_guardian": _sk("治安守护", "police", 0.05, 3, "警方相关职业经验提升；赌场突袭时自己入狱概率降低。", {"casino_raid_jail_reduce": 0.15}, "survival", 3),
        "informant_network": _sk("线网经营", "police", 0.08, 4, "提升线人容量、打探质量，并降低线人维护成本。", {"informant_capacity_bonus": 1, "informant_maintain_discount": 0.08, "informant_intel_bonus": 0.06}, "core", 5),
        "warrant_specialist": _sk("法务专员", "search", 0.08, 3, "降低搜查令经验消耗与反贪调查阈值，但不再简单叠高成功率。", {"search_warrant_cost_reduce": 0.12, "anti_corruption_threshold_reduce": 0.05}, "core", 7),
    },
    "smuggler": {
        "black_market_expert": _sk("黑市专家", "illegal", 0.1, 5, "黑市/违禁品职业经验提升；走私成功率与成功时售价提升。", {"smuggle_success_bonus": 0.03, "smuggle_profit_bonus": 0.02}, "core", 1),
        "route_master": _sk("路线掌控", "smuggle", 0.1, 5, "走私职业经验提升；走私成功率与售价进一步提升。", {"smuggle_success_bonus": 0.04, "smuggle_profit_bonus": 0.03}, "work", 3),
        "clean_route": _sk("净空路线", "smuggle", 0.08, 4, "降低走私链条成本与黑市暴露风险，偏稳健经营。", {"smuggle_black_market_discount": 0.05, "smuggle_success_bonus": 0.015, "smuggle_trade_detection_reduce": 0.08}, "core", 5),
    },
    "doctor": {
        "medical_expert": _sk("医学专家", "heal", 0.1, 5, "救治他人/宠物职业经验提升；减少自己和宠物受伤后的冷却时间。", {"injury_cooldown_reduce": 0.05}, "core", 1),
        "bill_maestro": _sk("账单大师", "heal", 0.08, 3, "救治他人可获得对方支付的医疗费分成。", {"heal_fee_share": 0.1}, "survival", 3),
        "emergency_triage": _sk("急诊分流", "heal", 0.08, 4, "治疗自己和宠物都更便宜，坐诊工作与救治玩法更成体系。", {"doctor_treat_discount": 0.06, "doctor_pet_treat_discount": 0.06, "shift_salary_bonus": 0.03, "doctor_treat_refund": 0.03}, "core", 5),
    },
    "insurance_agent": {
        "policy_seller": _sk("保单推销", "insurance", 0.12, 5, "向其他玩家推销保险，每有一人购买可获得佣金。", {"insurance_commission_rate": 0.2}, "core", 1),
        "risk_control": _sk("风控核保", "insurance", 0.08, 4, "购买保险更便宜，也更适合做稳健工作。", {"insurance_sale_discount": 0.05, "work_fit_bonus": 0.02}, "core", 3),
        "network_broker": _sk("佣金网络", "insurance", 0.08, 4, "保险玩法进入滚佣金阶段，强化长期收益。", {"insurance_commission_rate": 0.08, "insurance_sale_rebate": 0.04}, "core", 5),
    },
    "wall_street_wolf": {
        "quant_harvest": _sk("高频收割", "invest", 0.12, 5, "金融投资经验提升；卖出收益加成、手续费降低，敲钟操盘薪资提升。", {"invest_return_bonus": 0.025, "invest_fee_reduce": 0.02, "shift_salary_bonus": 0.03}, "work", 1),
        "insider_hunter": _sk("内幕猎手", "invest", 0.08, 4, "购买分析师报告与内线消息打折，并强化择时盈利加成。", {"intel_discount": 0.08, "intel_profit_bonus": 0.025}, "core", 3),
        "offshore_books": _sk("离岸做账", "trade", 0.08, 4, "提升做账遮蔽效果，并降低反贪调查命中率。", {"bookkeeping_power_bonus": 0.12, "anti_corruption_resist": 0.08}, "survival", 5),
    },
    "collector": {
        "appraiser": _sk("鉴赏之眼", "collect", 0.12, 5, "收藏/鉴定职业经验提升；赌石金币与道具产出小幅加成。", {"gem_stone_gold_bonus": 0.025, "gem_stone_item_bonus": 0.03}, "core", 1),
        "exhibit_planner": _sk("展览策划", "exhibit", 0.08, 3, "展览类职业经验提升；宠物市场/购买宠物时身价鉴定有小概率暴击加成。", {"trade_value_crit_bonus": 0.05}, "survival", 3),
        "restorer": _sk("藏品修复", "collect", 0.08, 4, "赌石和收藏之外，补上稳定收益与鉴定效率。", {"merchant_stall_bonus": 0.03, "gem_stone_item_bonus": 0.02}, "core", 5),
    },
    "phoenix": {
        "rebirth": _sk("涅槃", "all", 0.05, 5, "全活动经验提升；跳楼冷却缩短。", {}, "survival", 1),
        "ember_body": _sk("余烬之躯", "all", 0.06, 3, "高疲劳下仍能维持岗位发挥，偏生存续航。", {"work_fit_bonus": 0.03}, "core", 4),
    },
    "beggar_king": {
        "beggar_way": _sk("丐道", "work", 0.1, 5, "打工经验与收入提升。", {"work_income_bonus": 0.08}, "work", 1),
        "street_network": _sk("街头情报", "work", 0.08, 3, "虽然不是警察，但街面信息更灵，低成本打工收益更稳。", {"work_fit_bonus": 0.03, "shift_attendance_bonus": 0.08}, "core", 4),
    },
    "medical_bankrupt": {
        "medicaid_shield": _sk("白卡兜底", "heal", 0.12, 4, "降低治疗与意外受伤的医疗成本。", {"medical_cost_reduce": 0.12}, "survival", 1),
        "debt_hustle": _sk("带病挣钱", "work", 0.08, 4, "打工收入略升，且更多收入用于冲抵医疗债务。", {"work_income_bonus": 0.03, "medical_debt_payment_bonus": 0.08}, "work", 3),
        "bankruptcy_survivor": _sk("破产幸存", "bank", 0.08, 3, "降低伤病恢复惩罚，带病生存能力更强。", {"injury_cooldown_reduce": 0.05}, "core", 5),
    },
}
CAREER_SKILL_BRANCHES: Dict[str, Dict[str, str]] = {
    cid: {sid: meta["branch"] for sid, meta in skills.items()} for cid, skills in CAREER_SKILLS.items()
}
CAREER_SKILL_UNLOCK_LEVELS: Dict[str, Dict[str, int]] = {
    cid: {sid: meta["unlock_level"] for sid, meta in skills.items()} for cid, skills in CAREER_SKILLS.items()
}
CAREER_BRANCH_META = {
    "work": {"name": "谋生线", "desc": "强化上班、打工、稳定收入与效率"},
    "core": {"name": "职业线", "desc": "强化该职业的核心主动玩法"},
    "survival": {"name": "生存线", "desc": "强化容错、反制、风险控制与续航"},
}
CAREER_RESOURCE_META = {
    cid: {"key": k, "name": n, "cap": 100, "decay_start_hours": ds, "decay_step_hours": st, "decay_amount": da}
    for cid, k, n, ds, st, da in (
        ("merchant", "merchant_reputation", "商誉", 48, 24, 4), ("doctor", "clinic_reputation", "诊所声望", 72, 24, 3),
        ("worker", "worker_performance", "部门绩效", 48, 24, 5), ("smuggler", "route_heat", "路线熟练", 36, 18, 4),
        ("broker", "client_trust", "客户信任", 60, 24, 4), ("collector", "collection_fame", "鉴藏名望", 72, 24, 3),
        ("insurance_agent", "policy_network", "保单网络", 60, 24, 4), ("tamer", "beast_bond", "兽缘", 72, 24, 3),
        ("gambler", "table_feel", "牌桌手感", 30, 12, 5), ("wall_street_wolf", "capital_heat", "资本热度", 48, 24, 5),
        ("phoenix", "ember_resonance", "余烬共鸣", 48, 24, 4),
        ("beggar_king", "street_prestige", "街头威望", 72, 24, 4), ("medical_bankrupt", "survival_margin", "生存余裕", 48, 24, 5),
    )
}

CAREER_STATUS_FLAVOR_MAP = {
    "merchant": {"panel": {"金字招牌": "客人会主动找上门，议价空间也更大。", "口碑低迷": "摊位人流偏少，最近得多做几单把名声拉回来。"}, "trade": {"金字招牌": "老客户认你的招牌，这单做得很顺。", "口碑低迷": "顾客明显更谨慎，成交手感发涩。"}, "work": {"金字招牌": "摊前总有人驻足，开张节奏很顺。", "口碑低迷": "今天的人流一般，吆喝都得更卖力。"}},
    "doctor": {"panel": {"名医坐镇": "病人更愿意买单，坐诊节奏也更稳。", "门可罗雀": "最近名气偏弱，得多接诊把口碑攒起来。"}, "heal": {"名医坐镇": "病人对你的判断很信服，治疗反馈更好。", "门可罗雀": "这次治完能帮你慢慢把诊所名气拉回来。"}, "work": {"名医坐镇": "候诊区一直有人，今天的诊室不缺病人。", "门可罗雀": "诊室有些冷清，得靠稳定接诊慢慢回暖。"}},
    "worker": {"panel": {"季度冲刺": "领导最近很看重你，但加班压力也开始上来了。", "绩效低迷": "状态有点掉线，先把基本盘稳住更重要。"}, "shift": {"季度冲刺": "你正处在冲业绩的窗口期，奖金和压力一起上升。", "绩效低迷": "今天先把出勤和任务量补回来。"}, "work": {"季度冲刺": "手头项目一个接一个，忙但也更容易出成绩。", "绩效低迷": "节奏有点散，先把效率找回来。"}},
    "smuggler": {"panel": {"路线过热": "整条线跑得太勤了，利润高，但风控也在盯。", "线路生疏": "太久没跑线，得先重新把门路摸熟。"}, "smuggle": {"路线过热": "这条线最近赚得猛，但风声也明显更紧。", "线路生疏": "今天更像是在重新踩线，别急着贪大。"}, "trade": {"路线过热": "买家来得快，盯梢的人也更多。", "线路生疏": "这单更像试水，先把关系重新接稳。"}},
    "broker": {"panel": {"明星顾问": "客户更愿意跟着你的判断走，盯盘和成交都更顺。", "信任危机": "最近几单口碑一般，客户会更谨慎地观望。"}, "invest": {"明星顾问": "你的名字在客户群里很吃香，这笔交易更容易拿到好价。", "信任危机": "对手盘和客户都更犹豫，你得用更稳的节奏取回信任。"}, "work": {"明星顾问": "今天的咨询单几乎没断过。", "信任危机": "你得先把每一份建议做扎实。"}},
    "collector": {"panel": {"馆藏名家": "好货更愿意流向你手里，眼力和名气都在上升。", "眼力失准": "最近看走眼的传闻在圈子里传开了。"}, "collect": {"馆藏名家": "今天一摸原石就觉得手感很对。", "眼力失准": "你不得不反复确认切面和纹理。"}, "work": {"馆藏名家": "摊前总有人拿旧物来让你掌眼。", "眼力失准": "今天更适合慢慢看，不适合激进出手。"}},
    "insurance_agent": {"panel": {"金牌保代": "你的人脉网已经滚起来了，客户会更愿意续单转介绍。", "客源流失": "最近跟进断了几次，名单上的名字正在变冷。"}, "trade": {"金牌保代": "客户几乎是带着意向来的，这单推进得很丝滑。", "客源流失": "你得多解释几句，对方才肯继续往下聊。"}, "work": {"金牌保代": "今天的电话和回访很有转化感。", "客源流失": "每个新客户都得重新破冰。"}},
    "tamer": {"panel": {"万物亲和": "宠物对你的气息很熟，训练和照看都更容易上手。", "兽缘低迷": "最近宠物明显更挑剔，你得多花时间安抚。"}, "train": {"万物亲和": "宠物一看到你就放松下来，今天的训练很顺手。", "兽缘低迷": "这次训练更像先重新建立信任。"}, "work": {"万物亲和": "寄养区的宠物都愿意听你招呼。", "兽缘低迷": "今天得多靠耐心把节奏拉回来。"}},
    "gambler": {"panel": {"手气正热": "你一坐上牌桌就有种节奏在手里的感觉。", "霉运缠身": "今天的桌感发涩，最好别硬追。"}, "gamble": {"手气正热": "骰盅和纸牌都像在给你面子。", "霉运缠身": "你刚摸到筹码就觉得今天不太妙。"}, "work": {"手气正热": "连普通活儿都做得顺风顺水。", "霉运缠身": "小差错总在你不注意时冒出来。"}},
    "wall_street_wolf": {"panel": {"资本狂潮": "资金与筹码都在向你集中，操盘和做局节奏极顺。", "资金冰点": "市场流动性收紧，先稳住仓位和账目再找机会。"}, "invest": {"资本狂潮": "盘面情绪沸腾，你的进出场更容易拿到溢价。", "资金冰点": "盘面偏冷，每次出手都要算准成本与滑点。"}, "trade": {"资本狂潮": "资金流向顺畅，谈判与对敲都更得心应手。", "资金冰点": "对手盘谨慎观望，成交需要更强的筹码说服力。"}, "work": {"资本狂潮": "路演与操盘气氛火热，投资人愿意听你讲故事。", "资金冰点": "市场情绪偏保守，路演更看重扎实逻辑。"}},
    "phoenix": {"panel": {"浴火回响": "你像刚从低谷里走出来，越疲惫越有一股回光。", "余烬黯淡": "最近那股硬撑下去的劲儿明显弱了。"}, "work": {"浴火回响": "哪怕状态发沉，你也还能把事情顶住。", "余烬黯淡": "今天的身体反馈比平时更诚实。"}},
    "beggar_king": {"panel": {"街头王气": "你在街面上的名号已经有人认，很多消息和小机会会主动靠过来。", "人情冷暖": "最近街坊对你没那么熟了，得重新把人情走热。"}, "work": {"街头王气": "随便一开口都更容易有人搭理。", "人情冷暖": "今天得靠更勤快的腿脚去换回面子。"}, "trade": {"街头王气": "这次转手和打点都更讲情面。", "人情冷暖": "对面明显更公事公办了一点。"}},
    "medical_bankrupt": {"panel": {"苦尽甘来": "你终于攒出一点缓冲，处理治疗和债务都没那么窒息了。", "债压难行": "每一次花钱和恢复都像在和债单拉扯。"}, "heal": {"苦尽甘来": "这次看病终于不像一脚踏进更深的坑。", "债压难行": "你在付款前下意识先看了一眼债务。"}, "work": {"苦尽甘来": "今天干活时终于有了一点喘息空间。", "债压难行": "你很清楚今天赚到的很多都得先拿去填坑。"}, "bank": {"苦尽甘来": "你终于能主动安排收支，不再总被账单推着走。", "债压难行": "每一笔还款都像在挤最后一点余地。"}},
}

CAREER_STATUS_EVENT_TEXT_MAP = {
    "merchant": {"work": {"金字招牌": ["📣 摊子刚支起来就有人来问价。", "🛍️ 还没完全摆开，就已经有人围过来看货。"], "口碑低迷": ["🪧 你多吆喝了几句，路人还是有些犹豫。", "😮‍💨 有人驻足看了看，最后还是转头走了。"]}, "trade": {"金字招牌": ["🧾 老顾客认出你的招牌，这单谈得格外顺。", "🤝 对方一听是你出的货，明显少了很多试探。"], "口碑低迷": ["🤝 对方压价很凶，你只能慢慢磨。", "🪙 买家先把你上下打量了一遍，语气也更谨慎。"]}},
    "doctor": {"heal": {"名医坐镇": ["🩺 对方明显更信任你的判断，流程推进得很稳。", "📄 病人几乎没有犹豫，就照着你的方案执行了。"], "门可罗雀": ["📋 你认真处理每一步，想把这次治疗做成口碑。", "🧴 你格外仔细地解释每个步骤，希望病人愿意再来。"]}, "work": {"名医坐镇": ["🧑‍⚕️ 候诊区一直有人排队。", "🚑 刚送走上一位，下一位病人已经坐下了。"], "门可罗雀": ["🪑 候诊区有点空，你只能靠稳定接诊回暖。", "📉 诊室显得有些安静，今天更像是在慢慢养口碑。"]}},
    "worker": {"work": {"季度冲刺": ["📈 手头任务一波接一波，今天就是冲业绩的节奏。", "🧠 群消息和任务提醒一起跳，你几乎没空停下来。"], "绩效低迷": ["🗂️ 你先把手边的活一件件补起来。", "📄 今天更像是在补前几天落下的进度。"]}, "shift": {"季度冲刺": ["💼 领导盯得紧，但奖金也确实更近了。", "📊 你一打卡就被拉进了今天的冲刺节奏里。"], "绩效低迷": ["⏳ 今天得把出勤和进度先稳住。", "🧾 同事都在赶进度，你只能先把状态找回来。"]}},
    "smuggler": {"smuggle": {"路线过热": ["🚨 这条线最近太热，连空气里都像有风声。", "🕶️ 你总觉得背后有人在盯着这批货。"], "线路生疏": ["🧭 你更像是在重新摸路线，动作明显谨慎。", "📍 每到转角你都会下意识多看两眼。"]}, "trade": {"路线过热": ["👀 买家来得快，周围盯梢的人也更多。", "🚚 货刚一露面，周围的视线就明显多了起来。"], "线路生疏": ["📦 这单更像试水，双方都在重新试探。", "🤫 你和对方都没敢把话说得太满。"]}},
    "broker": {"invest": {"明星顾问": ["📈 还没开盘就有客户来问你意见。", "🧾 对手盘一看是你，报价都利索了些。"], "信任危机": ["📉 对方先沉默了一会儿，显然还在评估你。", "🕯️ 这单更像是你在重新修复客户信心。"]}},
    "collector": {"collect": {"馆藏名家": ["🪙 你一上手就感觉这块石头不普通。", "🔍 旁人还在犹豫，你已经盯上了细节。"], "眼力失准": ["🪨 你先绕着原石看了两圈才下手。", "🧩 这次你明显比平时谨慎得多。"]}},
    "insurance_agent": {"trade": {"金牌保代": ["📄 客户几乎是带着签单意向来的。", "🤝 你刚开口，对方就愿意继续谈细节。"], "客源流失": ["📞 对方先问了不少基础问题。", "🪫 这单得多靠耐心把关系拉回来。"]}},
    "tamer": {"train": {"万物亲和": ["🐾 宠物一见到你就明显放松了。", "🦴 这次训练刚开始就进入了节奏。"], "兽缘低迷": ["🐕 你先花了些时间让宠物安静下来。", "🌧️ 今天更像是在重新磨合默契。"]}},
    "gambler": {"gamble": {"手气正热": ["🎲 你摸到筹码时就觉得今天有戏。", "♠️ 牌桌上的节奏像在主动迎合你。"], "霉运缠身": ["🫥 还没开局你就先闻到一点霉味。", "🎭 你刚坐下，直觉就提醒你别上头。"]}},
    "wall_street_wolf": {"invest": {"资本狂潮": ["📈 交易大厅报价此起彼伏，你的单子顺利吃进。", "🐺 资金潮水涌向你的方向，盘感格外敏锐。"], "资金冰点": ["📉 成交量偏清淡，你反复核对挂单与成本。", "🧊 市场情绪谨慎，每一步出手都更克制。"]}, "trade": {"资本狂潮": ["💼 资金通道畅通，这笔交易推进得相当利落。", "🔥 圈内都在聊你的动向，筹码流转极快。"], "资金冰点": ["🧾 对方对报价斤斤计较，你只能稳扎稳打。", "⏳ 资金面偏紧，这单花了不少口舌才谈拢。"]}, "work": {"资本狂潮": ["🎤 路演现场气氛热烈，资本方频频点头。", "🛎️ 敲钟与路演节奏紧凑，气场全开。"], "资金冰点": ["📊 听众更看重稳健回报，你把风控讲得更细。", "☕ 市场偏冷静，你用数据慢慢拉回关注度。"]}},
    "phoenix": {"work": {"浴火回响": ["🔥 明明很累，你却又把状态一点点顶了回来。", "🪽 你像在疲惫里又撑出一口新的气。"], "余烬黯淡": ["🫧 今天的恢复感没有那么快回来。", "🌫️ 你得更小心分配自己的体力。"]}},
    "beggar_king": {"work": {"街头王气": ["🧥 路边的人看到你，语气都熟络了几分。", "🪙 你一开口就有人愿意给你留点面子。"], "人情冷暖": ["🍂 今天得多跑几步，街面才会重新认你。", "🫱 你得先把人情重新暖起来。"]}},
    "medical_bankrupt": {"heal": {"苦尽甘来": ["🏥 这次治疗终于不像以前那样喘不过气。", "🧾 账单落下来时，你第一次没那么慌。"], "债压难行": ["💸 你先看了一眼余额，又看了一眼债单。", "🩹 每一次恢复都像是在和债务拔河。"]}},
}

CAREER_ACTIVITY_AFFINITY = {
    "merchant": {"trade": 1.5, "bank": 1.5, "invest": 1.2, "collect": 1.2},
    "tamer": {"train": 1.5, "evolve": 1.5, "pk": 1.2, "work": 1.1},
    "broker": {"invest": 1.5, "trade": 1.3, "gamble": 1.1},
    "collector": {"collect": 1.5, "trade": 1.2, "exhibit": 1.2},
    "unemployed": {"all": 1.2},
    "gambler": {"gamble": 1.5, "invest": 1.2, "trade": 1.1},
    "worker": {"work": 1.5, "bank": 1.2},
    "outlaw": {"crime": 1.5, "rob": 1.5, "jail": 1.3},
    "police": {"police": 1.6, "search": 1.6, "crime": 1.2},
    "smuggler": {"illegal": 1.6, "smuggle": 1.6, "trade": 1.3, "crime": 1.2},
    "doctor": {"heal": 1.6, "work": 1.2},
    "insurance_agent": {"insurance": 1.6, "trade": 1.3},
    "wall_street_wolf": {"invest": 1.5, "trade": 1.5, "bank": 1.2, "work": 1.1},
    "phoenix": {"all": 1.3},
    "beggar_king": {"work": 1.5, "bank": 1.2},
    "medical_bankrupt": {"heal": 1.5, "work": 1.3, "bank": 1.2},
}


def calculate_black_market_price(item_id: str, market_conditions: Dict, config: Optional[Dict] = None) -> int:
    item = SHOP_ITEMS.get(item_id)
    if not item:
        return 0
    cfg = dict(BLACK_MARKET_PRICES)
    for k, v in ((config or {}).get("black_market_prices") or {}).items():
        if k in cfg:
            cfg[k] = float(v)
    demand = float(market_conditions.get("demand", 1.0))
    police = float(market_conditions.get("police_pressure", 1.0))
    price = item["price"] * cfg["base_multiplier"] * (1 + (demand - 1.0) * cfg["demand_factor"]) * (1 + police * cfg["police_factor"])
    return max(1, int(price))
