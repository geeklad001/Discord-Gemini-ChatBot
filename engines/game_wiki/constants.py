"""Constants, paths, domain triggers, stopwords, synonyms, and precompiled regexes for game_wiki."""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger("DiscordGeminiBot.GameWiki")

WIKI_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "game_wiki"
CHAR_CSV_PATH = WIKI_DIR / "character_translations_tw.csv"
COMMUNITY_WIKI_PATH = WIKI_DIR / "community_contributions.md"
MAX_COMMUNITY_IMPORT_BATCH = 30
MAX_COMMUNITY_ENTRIES = 200

CATEGORY_LABELS = {
    "guide": "玩法與系統指南",
    "slang": "黑話與術語對照",
    "character": "角色與設定總覽",
    "character_dict": "譯名與角色對照表",
    "lore": "世界觀與劇情整理",
    "community_contrib": "社群補充與勘誤",
}

# 預設領域觸發特徵詞為空（實際執行期由 pack.get_active_wiki_pack() 載入）
GAME_DOMAIN_TRIGGERS: tuple[str, ...] = ()

_COMMON_KR_STOPWORDS: set[str] = set()

# 泛用大類詞與條目段落標題詞預設值（實際執行期由 pack.get_generic_keywords() 動態讀取）
_GENERIC_GAME_KEYWORDS = {
    "模式", "角色", "劇情", "攻略", "基本規則", "核心機制", "詳細說明",
}

# 跨系列重複之章節修飾詞預設值（實際執行期由 pack.get_modifier_chapter_tokens() 動態讀取）
_MODIFIER_CHAPTER_TOKENS = {
    "ep0", "ep1", "ep2", "ep3", "ep4", "ep.0", "ep.1", "ep.2", "ep.3", "ep.4",
    "第一章", "第二章", "第三章", "第四章",
}

_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {}
_QUERY_SYNONYMS_LOWER: dict[str, tuple[str, ...]] = {}

_CATEGORY_QUERY_ALIASES: dict[str, str] = {
    "目錄": "guide",
    "指南": "guide",
    "攻略": "guide",
    "黑話": "slang",
    "術語": "slang",
    "縮寫": "slang",
    "角色": "character_dict",
    "譯名": "character_dict",
    "角色列表": "character_dict",
    "角色目錄": "character_dict",
    "世界觀": "lore",
    "劇情": "lore",
    "補充": "community_contrib",
    "社群補充": "community_contrib",
    "群友補充": "community_contrib",
}

_SHORT_QUALIFIER_STOP_CHARS = set("的了嗎呢吧喔啊是在有和跟或與怎啥誰幾哪要會能可給把被去來打用看說")

_KR_PARTICLES = (
    "인데도", "이라서", "인데", "에서", "으로", "부터", "까지", "한테", "보다",
    "처럼", "이랑", "하고", "이면", "라서",
    "은", "는", "이", "가", "을", "를", "에", "로", "도", "만", "와", "과", "랑", "면", "의", "께",
)

_KR_TRANSLATION_CUES = (
    "翻譯", "翻一下", "翻成中文", "幫我翻", "這句韓文", "韓文意思",
    "韓文是什麼", "看不懂這句", "寫什麼", "在說什麼", "什麼意思", "啥意思", "translate",
)

# Precompiled regular expressions
_WHITESPACE_RE = re.compile(r"\s+")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_DELIM_SPLIT_RE = re.compile(r"[\s/、,，]+")
_SUBJECT_SPLIT_RE = re.compile(r"[/（）()、,，&與和及]")
_TITLE_SPLIT_RE = re.compile(r"[/,，、|｜()（）]")

_HANGUL_RE = re.compile(r"[\u3131-\u3163\uac00-\ud7a3]")
_HANGUL_TOKEN_RE = re.compile(r"[\u3131-\u3163\uac00-\ud7a3]{2,}")
_HANGUL_SYLLABLE_ONLY_RE = re.compile(r"[\uac00-\ud7a3]+")
_HANGUL_SYLLABLE_TOKEN_RE = re.compile(r"[\uac00-\ud7a3]{2,}")
_CHOSEONG_JAMO_RE = re.compile(r"[\u3131-\u3163]")
_CJK_HANGUL_CHAR_RE = re.compile(r"[\u4e00-\u9fff\uac00-\ud7a3\u3131-\u3163]")
_NON_CJK_RE = re.compile(r"[^\u4e00-\u9fff]+")
_ZH_X_OF_Y_RE = re.compile(r"([\u4e00-\u9fff]{2,4})的([\u4e00-\u9fff]{2,4})")

# 口語問句與連接詞停用表（保留「的」以利辨識「X的Y」這類複合專有名詞）：用於切分核心檢索詞
_ZH_STOP_PHRASES_WITHOUT_DE_RE = re.compile(
    r"(?:什麼時候|什麼地方|哪裡可以|哪裡有|哪裡|怎麼走|怎麼打|怎麼拿|怎麼開|怎麼玩|怎麼用|怎麼辦|怎麼|"
    r"要注意什麼|有什麼用|有什麼|為什麼|是不是|好不好|比較好|比較容易|一定要|如果想要|如果|想要|"
    r"第一階段|第二階段|第三階段|左上角|右上角|左下角|右下角|選的是|記得留|記得|的時候|打爆之後|之後|"
    r"會出特殊的|會出特殊|會出|另外|隊友|還有|比較|容易|遇到|可以疊加|可以|疊加|三次|幾次|裡面|裡|請問|能問|介紹一下|介紹|"
    r"講一下|說明一下|解釋一下|有關|關於|的問題嗎|的問題|是什麼意思|是什麼|是啥|"
    r"這個|那個|哪些|哪個|因為|所以|但是|而且|或者|還是|應該|需要|必須|不要|不能|一下|一個|一些|非常|特別|直接|"
    r"[了嗎呢吧喔啊是在有與和跟或把被去打買開走拿用看說讓給到從對向往上])+"
)

_QUERY_FILLER_RE = re.compile(
    r"(?:你可以|可以|能不能|能問|請問一下|請問|幫我|跟我說一下|跟我講一下|幫我說一下|跟我說|跟我講|給我說|給我講|跟我|告訴我|介紹一下|介紹|講解|講講|說說|說一下|講一下|聊一下|談一下|說明一下|解釋一下|有哪些|有關|關於|的問題嗎|的問題|是什麼意思|是什麼|是啥|嗎|呢|吧|喔|啊|[?？!！。，,\s])+"
)

_FRONTMATTER_BLOCK_RE = re.compile(
    r"(?:^|\n)---\r?\n(id:\s*[^\r\n]+.*?)\r?\n---\r?\n",
    flags=re.DOTALL,
)
_BODY_TERM_EXTRACT_RE = re.compile(r"(?:「([^」]{2,15})」|〈([^〉]{2,15})〉|\*\*([^*：:]{2,15})\*\*)")

_COORD_EP_RES: dict[str, re.Pattern[str]] = {
    "ep0": re.compile(r"(?:ep\.?\s*0(?![0-9])|第\s*0\s*章|序章)"),
    "ep1": re.compile(r"(?:ep\.?\s*1(?![0-9])|第\s*[一1]\s*[章關部])"),
    "ep2": re.compile(r"(?:ep\.?\s*2(?![0-9])|第\s*[二2]\s*[章關部])"),
    "ep3": re.compile(r"(?:ep\.?\s*3(?![0-9])|第\s*[三3]\s*[章關部])"),
    "ep4": re.compile(r"(?:ep\.?\s*4(?![0-9])|第\s*[四4]\s*[章關部])"),
}
