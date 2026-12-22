"""Taiwan Traditional Chinese (台灣正體中文) normalization with protected spans."""

from __future__ import annotations

import re
import threading
from typing import Any, Optional

_CJK_RE = re.compile(r"[\u3400-\u9FFF]")
_KANA_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")

_USER_REQ_SIMPLIFIED_NEG_RE = re.compile(
    r"(?:為什麼|为什么|為何|为何|怎麼|怎么|幹嘛|干嘛|不要|別|别|不能|不准|不可|禁止|嚴禁|严禁|不該|不该|不想|不希望).{0,8}(?:簡體|简体|簡中|简中)",
    re.IGNORECASE,
)
_USER_REQ_SIMPLIFIED_RE = re.compile(
    r"(?:請?用|改用|切換成?|切换成?|轉成?|转成?|翻譯?成?|翻译?成?|寫成|写成)\s*(?:簡體|简体|簡中|简中)"
    r"|(?:輸出|输出)\s*(?:簡體(?:中文)?|简体(?:中文)?|簡中|简中)(?!字)"
    r"|(?:簡體中文|简体中文)(?:回覆|回复|輸出|输出|翻譯|翻译|版本)",
    re.IGNORECASE,
)

# Protected spans preserved verbatim before Chinese conversion:
# 1. Fenced code blocks
# 2. Inline code
# 3. URLs
# 4. Discord mentions, channels, custom emojis, and timestamps
# 5. Japanese quoted phrases containing Kana (e.g. 「図書館で勉強する」)
# 6. Japanese ruby annotations (e.g. 図書館（としょかん）, 美味（おい）しい)
_PROTECTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```"
    r"|`[^`\n]+`"
    r"|https?://[^\s<>)\]]+"
    r"|<(?:@[!&]?|#|a?:[A-Za-z0-9_]+:|t:)\d+(?::[tTdDfFR])?>"
    r"|「[^」\n]*[\u3040-\u309F\u30A0-\u30FF][^」\n]*」"
    r"|『[^』\n]*[\u3040-\u309F\u30A0-\u30FF][^』\n]*』"
    r"|[\u3400-\u9FFF\u3005\u3040-\u30FF]{1,12}[（(][\u3040-\u309F\u30A0-\u30FFー・\s]{1,24}[）)][\u3040-\u309F\u30A0-\u30FF]*"
)

_CLAUSE_SPLIT_RE = re.compile(r"([\n：:（）()「」『』。！？!?；;]+)")

# Compact fallback map of unambiguous high-frequency 1-to-1 Simplified -> Traditional characters
# used only when `opencc` is unavailable.
_FALLBACK_S2T_MAP = {
    "这": "這", "个": "個", "为": "為", "与": "與", "对": "對", "时": "時", "会": "會",
    "来": "來", "没": "沒", "说": "說", "让": "讓", "关": "關", "进": "進", "实": "實",
    "现": "現", "体": "體", "验": "驗", "确": "確", "认": "認", "还": "還", "从": "從",
    "点": "點", "电": "電", "数": "數", "据": "據", "软": "軟", "网": "網", "络": "絡",
    "资": "資", "图": "圖", "简": "簡", "单": "單", "杂": "雜", "问": "問", "题": "題",
    "处": "處", "转": "轉", "换": "換", "显": "顯", "击": "擊", "杀": "殺", "装": "裝",
    "备": "備", "奖": "獎", "励": "勵", "获": "獲", "总": "總", "结": "結", "记": "記",
    "录": "錄", "频": "頻", "语": "語", "设": "設", "选": "選", "项": "項", "错": "錯",
    "间": "間", "队": "隊", "阳": "陽", "阴": "陰", "阶": "階", "际": "際", "陆": "陸",
    "陈": "陳", "险": "險", "随": "隨", "隐": "隱", "难": "難", "韩": "韓", "页": "頁",
    "顶": "頂", "顺": "順", "须": "須", "顾": "顧", "预": "預", "领": "領", "颜": "顏",
    "愿": "願", "类": "類", "风": "風", "飞": "飛", "饭": "飯", "饮": "飲", "饰": "飾",
    "馆": "館", "马": "馬", "骑": "騎", "骗": "騙", "鱼": "魚", "鸟": "鳥", "龙": "龍",
    "龟": "龜", "们": "們", "应": "應", "该": "該", "经": "經", "过": "過", "边": "邊",
    "连": "連", "达": "達", "运": "運", "远": "遠", "适": "適", "遗": "遺", "写": "寫",
    "读": "讀", "听": "聽", "见": "見", "觉": "覺", "观": "觀", "视": "視", "规": "規",
    "触": "觸", "证": "證", "评": "評", "识": "識", "词": "詞", "译": "譯", "试": "試",
    "话": "話", "详": "詳", "误": "誤", "请": "請", "课": "課", "谁": "誰", "调": "調",
    "谈": "談", "谢": "謝", "买": "買", "卖": "賣", "财": "財", "责": "責", "败": "敗",
    "货": "貨", "质": "質", "购": "購", "贵": "貴", "费": "費", "赛": "賽", "赞": "讚",
    "赠": "贈", "赢": "贏", "车": "車", "轮": "輪", "轻": "輕", "较": "較", "输": "輸",
    "长": "長", "门": "門", "闭": "閉", "开": "開", "闪": "閃", "闲": "閒", "闹": "鬧",
    "闻": "聞", "阅": "閱", "铁": "鐵", "钱": "錢", "锁": "鎖", "键": "鍵", "锤": "錘",
    "镜": "鏡", "红": "紅", "级": "級", "纪": "紀", "纯": "純", "纸": "紙", "线": "線",
    "练": "練", "组": "組", "细": "細", "织": "織", "终": "終", "给": "給", "绝": "絕",
    "统": "統", "继": "繼", "绩": "績", "续": "續", "维": "維", "综": "綜", "绿": "綠",
    "缓": "緩", "编": "編", "缩": "縮", "补": "補", "蓝": "藍", "药": "藥", "营": "營",
    "节": "節", "艺": "藝", "苏": "蘇", "荣": "榮", "虽": "雖", "虫": "蟲", "脑": "腦",
    "脸": "臉", "脚": "腳", "脱": "脫", "胜": "勝", "联": "聯", "聪": "聰", "声": "聲",
    "职": "職", "义": "義", "习": "習", "专": "專", "业": "業", "东": "東", "两": "兩",
    "严": "嚴", "举": "舉", "乐": "樂", "书": "書", "乱": "亂", "争": "爭", "产": "產",
    "亲": "親", "仅": "僅", "优": "優", "传": "傳", "伤": "傷", "儿": "兒", "兴": "興",
    "养": "養", "兽": "獸", "军": "軍", "农": "農", "决": "決", "况": "況", "冻": "凍",
    "净": "淨", "减": "減", "创": "創", "删": "刪", "剂": "劑", "剑": "劍", "剧": "劇",
    "办": "辦", "务": "務", "动": "動", "劳": "勞", "势": "勢", "勋": "勳", "区": "區",
    "医": "醫", "华": "華", "协": "協", "卫": "衛", "却": "卻", "厂": "廠", "厅": "廳",
    "压": "壓", "厌": "厭", "县": "縣", "参": "參", "双": "雙", "变": "變", "号": "號",
    "吗": "嗎", "启": "啟", "员": "員", "响": "響", "喷": "噴", "团": "團", "园": "園",
    "围": "圍", "国": "國", "圆": "圓", "圣": "聖", "场": "場", "坏": "壞", "块": "塊",
    "坚": "堅", "墙": "牆", "够": "夠", "头": "頭", "夺": "奪", "奋": "奮", "奥": "奧",
    "妇": "婦", "妈": "媽", "娱": "娛", "孙": "孫", "学": "學", "宝": "寶", "宠": "寵",
    "审": "審", "宽": "寬", "宾": "賓", "导": "導", "将": "將", "尔": "爾", "尘": "塵",
    "尽": "盡", "层": "層", "届": "屆", "属": "屬", "岁": "歲", "岛": "島", "岭": "嶺",
    "峡": "峽", "币": "幣", "帅": "帥", "师": "師", "带": "帶", "帧": "幀", "帮": "幫",
    "广": "廣", "庆": "慶", "库": "庫", "废": "廢", "异": "異", "弃": "棄", "张": "張",
    "弹": "彈", "强": "強", "归": "歸", "当": "當", "彻": "徹", "忆": "憶", "忧": "憂",
    "怀": "懷", "态": "態", "恋": "戀", "恶": "惡", "恼": "惱", "惊": "驚", "惧": "懼",
    "惨": "慘", "惯": "慣", "愤": "憤", "懒": "懶", "戏": "戲", "战": "戰", "执": "執",
    "扩": "擴", "扫": "掃", "扬": "揚", "扰": "擾", "护": "護", "报": "報", "拟": "擬",
    "拥": "擁", "择": "擇", "挂": "掛", "挤": "擠", "挥": "揮", "损": "損", "掷": "擲",
    "抢": "搶", "摆": "擺", "摇": "搖", "摊": "攤", "撑": "撐", "敌": "敵", "断": "斷",
    "无": "無", "旧": "舊", "晒": "曬", "晓": "曉", "暂": "暫", "机": "機", "权": "權",
    "条": "條", "极": "極", "构": "構", "枪": "槍", "柜": "櫃", "标": "標", "栈": "棧",
    "栏": "欄", "树": "樹", "样": "樣", "档": "檔", "桥": "橋", "检": "檢", "梦": "夢",
    "楼": "樓", "欢": "歡", "残": "殘", "毁": "毀", "毕": "畢", "气": "氣", "汇": "匯",
    "汉": "漢", "汤": "湯", "沟": "溝", "泪": "淚", "泽": "澤", "洁": "潔", "浅": "淺",
    "测": "測", "济": "濟", "浑": "渾", "浓": "濃", "涂": "塗", "涌": "湧", "涛": "濤",
    "涨": "漲", "渐": "漸", "温": "溫", "湾": "灣", "湿": "濕", "满": "滿", "灭": "滅",
    "灯": "燈", "灵": "靈", "灾": "災", "炉": "爐", "炼": "煉", "烂": "爛", "烦": "煩",
    "烧": "燒", "热": "熱", "烟": "煙", "爱": "愛", "爷": "爺", "牵": "牽", "牺": "犧",
    "犹": "猶", "状": "狀", "独": "獨", "狭": "狹", "狱": "獄", "猎": "獵", "猪": "豬",
    "猫": "貓", "献": "獻", "环": "環", "画": "畫", "畅": "暢", "疗": "療", "疯": "瘋",
    "痒": "癢", "盐": "鹽", "监": "監", "盖": "蓋", "盗": "盜", "盘": "盤", "矿": "礦",
    "码": "碼", "砖": "磚", "础": "礎", "硕": "碩", "碍": "礙", "礼": "禮", "祸": "禍",
    "离": "離", "种": "種", "积": "積", "称": "稱", "税": "稅", "稳": "穩", "穷": "窮",
    "窃": "竊", "窝": "窩", "竞": "競", "笔": "筆", "笼": "籠", "筑": "築", "筛": "篩",
    "签": "簽", "筹": "籌", "粮": "糧", "紧": "緊",
}
_FALLBACK_TRANS = str.maketrans(_FALLBACK_S2T_MAP)

_OPENCC_LOCK = threading.Lock()
_OPENCC_UNSET = object()
_OPENCC_INSTANCE: Any = _OPENCC_UNSET


def _get_opencc() -> Optional[Any]:
    """Lazily initialize and cache a thread-safe OpenCC `s2tw` converter."""
    global _OPENCC_INSTANCE
    if _OPENCC_INSTANCE is not _OPENCC_UNSET:
        return _OPENCC_INSTANCE
    with _OPENCC_LOCK:
        if _OPENCC_INSTANCE is _OPENCC_UNSET:
            try:
                from opencc import OpenCC

                _OPENCC_INSTANCE = OpenCC("s2tw")
            except Exception:
                _OPENCC_INSTANCE = None
    return _OPENCC_INSTANCE


def user_requested_simplified_chinese(user_text: str) -> bool:
    """Return True when the user explicitly asks to reply in or convert to Simplified Chinese."""
    if not user_text:
        return False
    if _USER_REQ_SIMPLIFIED_NEG_RE.search(user_text):
        return False
    return bool(_USER_REQ_SIMPLIFIED_RE.search(user_text))


def _preserve_taiwan_usage(original: str, converted: str) -> str:
    """Preserve common Taiwan `台` spelling (台灣/台服/平台/後台/工作台/台詞/台北) and fix `僵屍`."""
    if len(original) == len(converted) and "臺" in converted and "台" in original:
        chars = list(converted)
        changed = False
        for i, (orig_ch, conv_ch) in enumerate(zip(original, chars, strict=False)):
            if orig_ch == "台" and conv_ch == "臺":
                # Keep OpenCC's conversion for 颱風 / 檯燈 (from 台风 / 台灯)
                next_conv = chars[i + 1] if i + 1 < len(chars) else ""
                if next_conv in ("風", "燈"):
                    continue
                chars[i] = "台"
                changed = True
        if changed:
            converted = "".join(chars)

    if "僵屍" in converted:
        converted = converted.replace("僵屍", "殭屍")
    return converted


def _convert_plain_zh(segment: str) -> str:
    """Convert a plain Chinese segment (no protected spans or Kana clauses) to Taiwan Traditional Chinese."""
    if not segment or not _CJK_RE.search(segment):
        return segment
    cc = _get_opencc()
    if cc is not None:
        converted = cc.convert(segment)
        return _preserve_taiwan_usage(segment, converted)
    converted = segment.translate(_FALLBACK_TRANS)
    return _preserve_taiwan_usage(segment, converted)


def _convert_clause_aware(text: str) -> str:
    """Split text into clauses and leave any clause containing Kana untouched."""
    if not text or not _CJK_RE.search(text):
        return text
    if not _KANA_RE.search(text):
        return _convert_plain_zh(text)
    parts = _CLAUSE_SPLIT_RE.split(text)
    out: list[str] = []
    for part in parts:
        if not part:
            continue
        if _KANA_RE.search(part):
            out.append(part)
        else:
            out.append(_convert_plain_zh(part))
    return "".join(out)


def _convert_mixed_markdown(text: str) -> str:
    """Convert Chinese prose while preserving code blocks, inline code, URLs, Discord tags, and JP spans."""
    if not text or not _CJK_RE.search(text):
        return text
    out: list[str] = []
    last_end = 0
    for match in _PROTECTED_SPAN_RE.finditer(text):
        start, end = match.span()
        if start > last_end:
            out.append(_convert_clause_aware(text[last_end:start]))
        out.append(match.group(0))
        last_end = end
    if last_end < len(text):
        out.append(_convert_clause_aware(text[last_end:]))
    return "".join(out)


def to_traditional_tw(text: str, *, is_japanese_dual_mode: bool = False) -> str:
    """Normalize stray Simplified Chinese in model output to Taiwan Traditional Chinese.

    Preserves `[JP]` blocks in dual-channel mode, code blocks, inline code, URLs,
    Discord tags, Korean Hangul, Japanese Kana clauses/ruby, and common Taiwan `台` spellings.
    """
    if not text:
        return text

    if "[ZH]" in text:
        prefix, zh_part = text.split("[ZH]", 1)
        return f"{prefix}[ZH]{_convert_mixed_markdown(zh_part)}"

    if is_japanese_dual_mode and ("[JP]" in text or _KANA_RE.search(text)):
        return text

    return _convert_mixed_markdown(text)
