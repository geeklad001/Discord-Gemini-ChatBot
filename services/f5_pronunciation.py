"""Per-request Taiwan Mandarin word readings for the standalone F5 service."""

from __future__ import annotations

import gzip
import json
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

_MOE_LEXICON_PATH = Path(__file__).resolve().parent / "data" / "moe_tw_lexicon.json.gz"
_MOE_LOCK = threading.Lock()
_MOE_CACHE: Optional[dict[str, Any]] = None
_MOE_LOAD_ATTEMPTED: bool = False
_SANDHI_CHARS = frozenset(("一", "不"))
# Skip specific outdated MOE literary readings where modern Taiwan oral speech
# matches F5's base reading (e.g., 播 bo1 instead of bo4, 伐 fa2 instead of fa1).
_SKIP_G2PW_CHAR_SYLLABLES = frozenset((("播", "bo4"), ("伐", "fa1")))


def _load_moe_lexicon() -> Optional[dict[str, Any]]:
    """Lazy-load offline MOE《國語辭典簡編本》diff tables with O(1) lookup structures."""
    global _MOE_CACHE, _MOE_LOAD_ATTEMPTED
    if _MOE_LOAD_ATTEMPTED:
        return _MOE_CACHE
    with _MOE_LOCK:
        if _MOE_LOAD_ATTEMPTED:
            return _MOE_CACHE
        _MOE_LOAD_ATTEMPTED = True
        if not _MOE_LEXICON_PATH.is_file():
            return None
        try:
            with gzip.open(_MOE_LEXICON_PATH, "rt", encoding="utf-8") as fh:
                raw = json.load(fh)
            tw_raw = raw.get("tw_regional") or {}
            trad_raw = raw.get("trad_diff") or {}
            tw_regional = {
                word: {int(k): str(v) for k, v in diffs.items()}
                for word, diffs in tw_raw.items()
                if isinstance(diffs, dict)
            }
            trad_diff = {
                word: {int(k): str(v) for k, v in diffs.items()}
                for word, diffs in trad_raw.items()
                if isinstance(diffs, dict)
            }
            _MOE_CACHE = {
                "tw_regional": tw_regional,
                "trad_diff": trad_diff,
                "tw_max_len": max((len(w) for w in tw_regional), default=0),
                "trad_max_len": max((len(w) for w in trad_diff), default=0),
            }
        except Exception:
            _MOE_CACHE = None
        return _MOE_CACHE


def get_moe_lexicon_stats() -> dict[str, int]:
    """Return loaded MOE lexicon entry counts (empty dict if unavailable)."""
    lex = _load_moe_lexicon()
    if not lex:
        return {}
    return {
        "tw_regional": len(lex["tw_regional"]),
        "trad_diff": len(lex["trad_diff"]),
    }


def _iter_fmm_matches(text: str, table: dict[str, dict[int, str]], max_len: int):
    """Forward maximum matching scanner over `table`."""
    if not text or not table or max_len <= 1:
        return
    n = len(text)
    i = 0
    while i < n:
        matched = False
        upper = min(max_len, n - i)
        for length in range(upper, 1, -1):
            word = text[i:i + length]
            reading = table.get(word)
            if reading is not None:
                yield i, word, reading
                i += length
                matched = True
                break
        if not matched:
            i += 1

# Only replace the specified character positions. Leave F5's other syllables intact.
BASE_READINGS: dict[str, dict[int, str]] = {
    "垃圾": {0: "le4", 1: "se4"},
    "蝸牛": {0: "gua1"},
    "角色": {0: "jiao3"},
    "音樂": {1: "yue4"},
    "配樂": {1: "yue4"},
    "星期": {1: "qi2"},
    "日期": {1: "qi2"},
    "期待": {0: "qi2"},
    "假期": {1: "qi2"},
    "期間": {0: "qi2"},
    "企業": {0: "qi4"},
    "企劃": {0: "qi4"},
    "危險": {0: "wei2"},
    "危機": {0: "wei2"},
    "微波": {0: "wei2"},
    "暫時": {0: "zhan4"},
    "打擊": {1: "ji2"},
}

POLYPHONE_READINGS: dict[str, dict[int, str]] = {
    "銀行": {1: "hang2"},
    "行業": {0: "hang2"},
    "行員": {0: "hang2"},
    "行長": {0: "hang2"},
    "重複": {0: "chong2"},
    "重來": {0: "chong2"},
    "重新": {0: "chong2"},
    "重播": {0: "chong2"},
    "樂團": {0: "yue4"},
    "樂器": {0: "yue4"},
    "樂曲": {0: "yue4", 1: "qu3"},
    "輕快樂曲": {2: "yue4", 3: "qu3"},
    "樂隊": {0: "yue4"},
    "古典樂": {2: "yue4"},
    "管弦樂": {2: "yue4"},
    "聲樂": {1: "yue4"},
}

REGIONAL_READINGS: dict[str, dict[int, str]] = {
    "質量": {0: "zhi2"},
    "品質": {1: "zhi2"},
    "研究": {1: "jiu4"},
    "暫停": {0: "zhan4"},
    "熟悉": {0: "shou2"},
    "熟練": {0: "shou2"},
    "延期": {1: "qi2"},
    "突然": {0: "tu2"},
    "材質": {1: "zhi2"},
    "性質": {1: "zhi2"},
    "突破": {0: "tu2"},
    "微笑": {0: "wei2"},
    "攻擊": {1: "ji2"},
    "反擊": {1: "ji2"},
}

# High-frequency Traditional Chinese polyphones that F5's Simplified rjieba+pypinyin
# frontend misreads because the Traditional character maps to a different default.
TRADITIONAL_POLYPHONE_READINGS: dict[str, dict[int, str]] = {
    # 覺 (jue2 -> jiao4)
    "睡覺": {1: "jiao4"},
    "午覺": {1: "jiao4"},
    "補覺": {1: "jiao4"},
    "睡大覺": {2: "jiao4"},
    "睡個覺": {2: "jiao4"},
    "睡一覺": {2: "jiao4"},
    "一覺醒來": {1: "jiao4"},
    "回籠覺": {2: "jiao4"},
    "懶覺": {1: "jiao4"},
    "睡不著覺": {3: "jiao4"},
    "睡得著覺": {3: "jiao4"},
    "睡著覺": {2: "jiao4"},
    # 長 (zhang3 -> chang2)
    "長度": {0: "chang2"},
    "長期": {0: "chang2"},
    "長久": {0: "chang2"},
    "長遠": {0: "chang2"},
    "長短": {0: "chang2"},
    "長江": {0: "chang2"},
    "長城": {0: "chang2"},
    "長途": {0: "chang2"},
    "長達": {0: "chang2"},
    "長假": {0: "chang2"},
    "長廊": {0: "chang2"},
    "很長": {1: "chang2"},
    "好長": {1: "chang2"},
    "拉長": {1: "chang2"},
    "加長": {1: "chang2"},
    "延長": {1: "chang2"},
    "漫長": {1: "chang2"},
    "修長": {1: "chang2"},
    "狹長": {1: "chang2"},
    "冗長": {1: "chang2"},
    "擅長": {1: "chang2"},
    "專長": {1: "chang2"},
    "特長": {1: "chang2"},
    "長處": {0: "chang2"},
    "波長": {1: "chang2"},
    "全長": {1: "chang2"},
    "時長": {1: "chang2"},
    "總長": {1: "chang2"},
    "細長": {1: "chang2"},
    "瘦長": {1: "chang2"},
    "身長": {1: "chang2"},
    "特長生": {1: "chang2"},
    # 為 (wei4 -> wei2)
    "成為": {1: "wei2"},
    "行為": {1: "wei2"},
    "作為": {1: "wei2"},
    "認為": {1: "wei2"},
    "以為": {1: "wei2"},
    "為止": {0: "wei2"},
    "為主": {0: "wei2"},
    "為難": {0: "wei2"},
    "為人": {0: "wei2"},
    "人為": {1: "wei2"},
    "無為": {1: "wei2"},
    "修為": {1: "wei2"},
    "大有可為": {3: "wei2"},
    "自以為": {2: "wei2"},
    "化為": {1: "wei2"},
    "轉為": {1: "wei2"},
    "列為": {1: "wei2"},
    "視為": {1: "wei2"},
    "定為": {1: "wei2"},
    "選為": {1: "wei2"},
    "稱為": {1: "wei2"},
    "改為": {1: "wei2"},
    "降為": {1: "wei2"},
    "升為": {1: "wei2"},
    "分為": {1: "wei2"},
    "變為": {1: "wei2"},
    "稱之為": {2: "wei2"},
    # 彈 (dan4 -> tan2)
    "彈琴": {0: "tan2"},
    "彈吉他": {0: "tan2"},
    "彈鋼琴": {0: "tan2"},
    "彈性": {0: "tan2"},
    "彈簧": {0: "tan2"},
    "反彈": {1: "tan2"},
    "動彈": {1: "tan2"},
    "彈跳": {0: "tan2"},
    "彈開": {0: "tan2"},
    "彈出": {0: "tan2"},
    "彈回": {0: "tan2"},
    "彈奏": {0: "tan2"},
    "彈唱": {0: "tan2"},
    "彈指": {0: "tan2"},
    "彈力": {0: "tan2"},
    "彈劾": {0: "tan2"},
    # 調 (diao4 -> tiao2)
    "調整": {0: "tiao2"},
    "調皮": {0: "tiao2"},
    "調味": {0: "tiao2"},
    "調和": {0: "tiao2"},
    "調解": {0: "tiao2"},
    "協調": {1: "tiao2"},
    "調色": {0: "tiao2"},
    "調音": {0: "tiao2"},
    "調高": {0: "tiao2"},
    "調低": {0: "tiao2"},
    "調大": {0: "tiao2"},
    "調小": {0: "tiao2"},
    "調快": {0: "tiao2"},
    "調慢": {0: "tiao2"},
    "空調": {1: "tiao2"},
    "微調": {1: "tiao2"},
    "特調": {1: "tiao2"},
    "調酒": {0: "tiao2"},
    "調料": {0: "tiao2"},
    "調養": {0: "tiao2"},
    "調理": {0: "tiao2"},
    "調節": {0: "tiao2"},
    "調適": {0: "tiao2"},
    "調校": {0: "tiao2"},
    "調配": {0: "tiao2"},
    "調侃": {0: "tiao2"},
    "調戲": {0: "tiao2"},
    "調停": {0: "tiao2"},
    "調勻": {0: "tiao2"},
    # 還 (hai2 -> huan2)
    "還錢": {0: "huan2"},
    "歸還": {1: "huan2"},
    "退還": {1: "huan2"},
    "償還": {1: "huan2"},
    "還款": {0: "huan2"},
    "還原": {0: "huan2"},
    "還手": {0: "huan2"},
    "還擊": {0: "huan2"},
    "還嘴": {0: "huan2"},
    "還禮": {0: "huan2"},
    "還願": {0: "huan2"},
    "還債": {0: "huan2"},
    "還給": {0: "huan2"},
    "交還": {1: "huan2"},
    "返還": {1: "huan2"},
    "送還": {1: "huan2"},
    "生還": {1: "huan2"},
    "往還": {1: "huan2"},
    "以牙還牙": {2: "huan2"},
    "還清": {0: "huan2"},
    "還書": {0: "huan2"},
    "還俗": {0: "huan2"},
    # 處 (chu4 -> chu3)
    "處理": {0: "chu3"},
    "相處": {1: "chu3"},
    "處罰": {0: "chu3"},
    "處分": {0: "chu3"},
    "處決": {0: "chu3"},
    "處置": {0: "chu3"},
    "處境": {0: "chu3"},
    "處於": {0: "chu3"},
    "處事": {0: "chu3"},
    "處世": {0: "chu3"},
    "處方": {0: "chu3"},
    "處女": {0: "chu3"},
    "共處": {1: "chu3"},
    "獨處": {1: "chu3"},
    "身處": {1: "chu3"},
    "地處": {1: "chu3"},
    "設身處地": {2: "chu3"},
    # 應 (ying1 -> ying4)
    "回應": {1: "ying4"},
    "反應": {1: "ying4"},
    "答應": {1: "ying4"},
    "應用": {0: "ying4"},
    "應對": {0: "ying4"},
    "應付": {0: "ying4"},
    "應急": {0: "ying4"},
    "應變": {0: "ying4"},
    "應戰": {0: "ying4"},
    "應援": {0: "ying4"},
    "應徵": {0: "ying4"},
    "應聘": {0: "ying4"},
    "應考": {0: "ying4"},
    "應邀": {0: "ying4"},
    "應酬": {0: "ying4"},
    "供應": {1: "ying4"},
    "響應": {1: "ying4"},
    "呼應": {1: "ying4"},
    "順應": {1: "ying4"},
    "適應": {1: "ying4"},
    "感應": {1: "ying4"},
    "照應": {1: "ying4"},
    "接應": {1: "ying4"},
    "對應": {1: "ying4"},
    "報應": {1: "ying4"},
    "效應": {1: "ying4"},
    "應和": {0: "ying4", 1: "he4"},
    "有求必應": {3: "ying4"},
    "得心應手": {2: "ying4"},
    # 沒 (mei2 -> mo4)
    "淹沒": {1: "mo4"},
    "沉沒": {1: "mo4"},
    "沒收": {0: "mo4"},
    "出沒": {1: "mo4"},
    "埋沒": {1: "mo4"},
    "吞沒": {1: "mo4"},
    "覆沒": {1: "mo4"},
    "隱沒": {1: "mo4"},
    "沒落": {0: "mo4"},
    "沒頂": {0: "mo4"},
    "神出鬼沒": {3: "mo4"},
    "全軍覆沒": {3: "mo4"},
    # 累 (lei4 -> lei3)
    "累積": {0: "lei3"},
    "累計": {0: "lei3"},
    "累進": {0: "lei3"},
    "累犯": {0: "lei3"},
    "長年累月": {2: "lei3"},
    "日積月累": {3: "lei3"},
    # 興 (xing4 -> xing1)
    "興奮": {0: "xing1"},
    "復興": {1: "xing1"},
    "振興": {1: "xing1"},
    "興建": {0: "xing1"},
    "興起": {0: "xing1"},
    "興盛": {0: "xing1"},
    "興旺": {0: "xing1"},
    "興隆": {0: "xing1"},
    "新興": {1: "xing1"},
    "興辦": {0: "xing1"},
    "興修": {0: "xing1"},
    "興師動眾": {0: "xing1"},
    "興風作浪": {0: "xing1"},
    "方興未艾": {1: "xing1"},
    # 難 (nan2 -> nan4)
    "災難": {1: "nan4"},
    "空難": {1: "nan4"},
    "海難": {1: "nan4"},
    "礦難": {1: "nan4"},
    "難民": {0: "nan4"},
    "避難": {1: "nan4"},
    "遇難": {1: "nan4"},
    "逃難": {1: "nan4"},
    "受難": {1: "nan4"},
    "落難": {1: "nan4"},
    "罹難": {1: "nan4"},
    "患難": {1: "nan4"},
    "劫難": {1: "nan4"},
    "磨難": {1: "nan4"},
    "苦難": {1: "nan4"},
    "大難不死": {1: "nan4"},
    # 藏 (cang2 -> zang4)
    "寶藏": {1: "zang4"},
    "西藏": {1: "zang4"},
    "藏族": {0: "zang4"},
    "藏語": {0: "zang4"},
    "藏傳": {0: "zang4"},
    "藏青": {0: "zang4"},
    "藏紅花": {0: "zang4"},
    "礦藏": {1: "zang4"},
    "道藏": {1: "zang4"},
    "大藏經": {1: "zang4"},
    # 稱 (cheng1 -> chen4)
    "對稱": {1: "chen4"},
    "相稱": {1: "chen4"},
    "稱職": {0: "chen4"},
    "稱心": {0: "chen4"},
    "稱意": {0: "chen4"},
    "稱身": {0: "chen4"},
    "勻稱": {1: "chen4"},
    "不對稱": {2: "chen4"},
    # 切 (qie4 -> qie1)
    "切菜": {0: "qie1"},
    "切斷": {0: "qie1"},
    "切割": {0: "qie1"},
    "切換": {0: "qie1"},
    "切片": {0: "qie1"},
    "切開": {0: "qie1"},
    "切除": {0: "qie1"},
    "切碎": {0: "qie1"},
    "切磋": {0: "qie1"},
    "切入": {0: "qie1"},
    "切線": {0: "qie1"},
    "切點": {0: "qie1"},
    "切掉": {0: "qie1"},
    "切出": {0: "qie1"},
    # 傳 (chuan2 -> zhuan4)
    "傳記": {0: "zhuan4"},
    "自傳": {1: "zhuan4"},
    "列傳": {1: "zhuan4"},
    "外傳": {1: "zhuan4"},
    "別傳": {1: "zhuan4"},
    "小傳": {1: "zhuan4"},
    "正傳": {1: "zhuan4"},
    "水滸傳": {2: "zhuan4"},
    # 數 (shu4 -> shu3)
    "倒數": {1: "shu3"},
    "數一數": {0: "shu3", 2: "shu3"},
    "數數": {0: "shu3", 1: "shu3"},
    "數錢": {0: "shu3"},
    "數不清": {0: "shu3"},
    "數不盡": {0: "shu3"},
    "數得出來": {0: "shu3"},
    "數落": {0: "shu3"},
    "細數": {1: "shu3"},
    "屈指可數": {3: "shu3"},
    "如數家珍": {1: "shu3"},
    "數典忘祖": {0: "shu3"},
    "歷歷可數": {3: "shu3"},
    # 教 (jiao4 -> jiao1)
    "教書": {0: "jiao1"},
    "教我": {0: "jiao1"},
    "教你": {0: "jiao1"},
    "教他": {0: "jiao1"},
    "教她": {0: "jiao1"},
    "教大家": {0: "jiao1"},
    # 假 (jia3 -> jia4)
    "放假": {1: "jia4"},
    "請假": {1: "jia4"},
    "休假": {1: "jia4"},
    "暑假": {1: "jia4"},
    "寒假": {1: "jia4"},
    "年假": {1: "jia4"},
    "病假": {1: "jia4"},
    "事假": {1: "jia4"},
    "公假": {1: "jia4"},
    "婚假": {1: "jia4"},
    "產假": {1: "jia4"},
    "喪假": {1: "jia4"},
    "連假": {1: "jia4"},
    "假日": {0: "jia4"},
    "渡假": {1: "jia4"},
    "度假": {1: "jia4"},
    "銷假": {1: "jia4"},
    "續假": {1: "jia4"},
    "批假": {1: "jia4"},
    # 量 (liang4 -> liang2)
    "衡量": {1: "liang2"},
    "測量": {1: "liang2"},
    "度量": {1: "liang2"},
    "估量": {1: "liang2"},
    "思量": {1: "liang2"},
    "考量": {1: "liang2"},
    "商量": {1: "liang2"},
    "丈量": {1: "liang2"},
    "打量": {1: "liang2"},
    "量體溫": {0: "liang2"},
    "量身高": {0: "liang2"},
    "量體重": {0: "liang2"},
    "量血壓": {0: "liang2"},
    "量尺寸": {0: "liang2"},
    "量測": {0: "liang2"},
    # 強 (qiang2 -> qiang3 / jiang4)
    "勉強": {1: "qiang3"},
    "強迫": {0: "qiang3"},
    "強求": {0: "qiang3"},
    "強忍": {0: "qiang3"},
    "強顏歡笑": {0: "qiang3"},
    "強人所難": {0: "qiang3"},
    "強詞奪理": {0: "qiang3"},
    "倔強": {1: "jiang4"},
    # 倒 (dao4 -> dao3)
    "倒下": {0: "dao3"},
    "摔倒": {1: "dao3"},
    "跌倒": {1: "dao3"},
    "推倒": {1: "dao3"},
    "打倒": {1: "dao3"},
    "擊倒": {1: "dao3"},
    "昏倒": {1: "dao3"},
    "暈倒": {1: "dao3"},
    "累倒": {1: "dao3"},
    "壓倒": {1: "dao3"},
    "倒閉": {0: "dao3"},
    "倒台": {0: "dao3"},
    "倒塌": {0: "dao3"},
    "顛倒": {1: "dao3"},
    "傾倒": {1: "dao3"},
    "東倒西歪": {1: "dao3"},
    # 空 (kong4 -> kong1)
    "空白": {0: "kong1"},
    "空白鍵": {0: "kong1"},
    # 了 (le -> liao3)
    "了結": {0: "liao3"},
    "了斷": {0: "liao3"},
    "終了": {1: "liao3"},
    "了然": {0: "liao3"},
    "一目了然": {2: "liao3"},
    "了如指掌": {0: "liao3"},
    "不了了之": {1: "liao3", 2: "liao3"},
    "草草了事": {2: "liao3"},
    "敷衍了事": {2: "liao3"},
    "了無": {0: "liao3"},
    # 鮮 (xian1 -> xian3)
    "鮮少": {0: "xian3"},
    "鮮為人知": {0: "xian3"},
    "寡廉鮮恥": {2: "xian3"},
    "鮮有": {0: "xian3"},
    "鮮見": {0: "xian3"},
    # 看 (kan4 -> kan1)
    "看門": {0: "kan1"},
    "看守": {0: "kan1"},
    "看家": {0: "kan1"},
    "看護": {0: "kan1"},
    "看管": {0: "kan1"},
    "看押": {0: "kan1"},
    # 炸 (zha4 -> zha2)
    "炸雞": {0: "zha2"},
    "炸豬排": {0: "zha2"},
    "炸薯條": {0: "zha2"},
    "油炸": {1: "zha2"},
    "酥炸": {1: "zha2"},
    "現炸": {1: "zha2"},
    "炸物": {0: "zha2"},
    "氣炸鍋": {1: "zha2"},
}

READINGS = BASE_READINGS | POLYPHONE_READINGS | REGIONAL_READINGS | TRADITIONAL_POLYPHONE_READINGS
WORDS = re.compile("|".join(map(re.escape, sorted(READINGS, key=len, reverse=True))))
_OVERLAPPING_WORDS = re.compile(f"(?=({WORDS.pattern}))")

# Keep the reading of a character in these contexts when a phrase from the
# polyphone list also starts there, e.g. 快樂+團隊, 體重+複查, 校長+達成, 音調+高.
_PROTECTED_SYLLABLES = {
    **dict.fromkeys(("快樂", "娛樂", "歡樂", "喜樂", "安樂", "作樂", "享樂"), 1),
    **dict.fromkeys(("步行", "遊行", "飛行", "旅行", "執行", "通行", "進行", "航行", "運行", "現行"), 1),
    **dict.fromkeys(("尊重", "敬重", "注重", "看重", "著重", "側重", "嚴重", "過重", "慎重", "保重", "重重"), 1),
    "體重複查": 1,
    "體重複測": 1,
    # 為
    **dict.fromkeys(("因為", "專為", "只為"), 1),
    **dict.fromkeys(("為了", "為什麼", "為何", "為啥", "為此", "為的"), 0),
    # 長
    **dict.fromkeys((
        "校長", "班長", "部長", "會長", "社長", "家長", "店長", "團長", "組長",
        "隊長", "館長", "市長", "縣長", "院長", "學長", "局長", "處長", "科長",
        "董事長", "總經理長",
    ), 1),
    # 調
    **dict.fromkeys(("音調", "語調", "聲調", "曲調", "基調", "格調", "色調", "低調", "高調", "單調", "強調"), 1),
    # 處
    **dict.fromkeys((
        "到處", "壞處", "用處", "短處", "深處", "遠處", "近處", "高處",
        "低處", "暗處", "明處", "住處", "去處", "出處", "無處", "處處",
    ), 1),
    # 教
    **dict.fromkeys(("請教", "指教", "宗教", "佛教", "道教", "家教", "助教", "管教", "說教"), 1),
    # 切
    **dict.fromkeys(("一切", "親切", "密切", "迫切", "關切", "確切", "貼切"), 1),
    # 量
    **dict.fromkeys((
        "大量", "少量", "微量", "重量", "能量", "力量", "容量", "含量", "產量",
        "銷量", "流量", "數量", "質量", "音量", "電量", "血量", "熱量", "劑量",
        "分量", "適量", "超量", "過量", "定量", "限量", "盡量", "儘量",
    ), 1),
    # 說
    "說服務": 0,
}
_PROTECTED_WORDS = re.compile(
    "(?=(" + "|".join(map(re.escape, sorted(_PROTECTED_SYLLABLES, key=len, reverse=True))) + "))"
)

# --- Contextual rules for 著 (U+8457) ---
_ZHU4_UNCONDITIONAL = (
    "著作權", "著作者", "編著者", "合著者", "原著者", "譯著者",
    "名著", "原著", "巨著", "譯著", "專著", "論著", "撰著", "遺著", "拙著",
    "著書立說", "立說著書", "著有成效", "著有功績", "著有戰功", "著述頗豐",
    "顯著", "卓著", "昭著", "土著", "見微知著", "以微知著", "彰明較著",
    "所著", "親著", "不著名",
)
_ZHU4_GUARDED: tuple[tuple[str, str, str], ...] = (
    # (word, excluded_prev_chars, excluded_next_chars)
    ("著名", "", "字單稱額片牌冊錄"),
    ("著作", "", "業品戰法息為用祟惡弊假夢怪證風曲畫詞文主伴客響"),
    ("著稱", "", "呼號讚贊謂"),
    ("著錄", "", "影音製播取像"),
    ("著述", "", "說"),
)
_ZHUO2_UNCONDITIONAL = (
    "執著", "沉著", "衣著", "附著", "黏著", "粘著", "膠著", "著陸",
    "著眼於", "著眼點", "處著眼", "遠著眼",
    "著力於", "著力點", "著力推動", "著力改善", "著力加強", "著力打造",
    "著意於", "著意經營", "著意刻畫", "著意安排",
    "不著邊際", "不著痕跡", "不著一字",
    "無所著落", "有著落", "沒著落", "沒有著落",
    # Nominal 穿著 collocations (verb+object like 穿著外套/穿著裝備 falls through to zhe)
    "穿著打扮", "穿著得體", "穿著整齊", "穿著樸素", "穿著時尚", "穿著風格",
    "穿著品味", "穿著講究", "穿著隨便", "穿著暴露", "穿著正式", "穿著清涼",
    "穿著搭配", "穿著保守", "穿著前衛", "穿著體面", "穿著規範", "穿著規定",
    "日常穿著", "職場穿著", "服裝穿著", "他的穿著", "她的穿著", "你的穿著",
    "我的穿著", "這身穿著",
)
_ZHUO2_GUARDED: tuple[tuple[str, str, str], ...] = (
    ("著手", "拿牽拉握看滑玩盯舉揮拍按戴套插背擺抱托託捂抓摸碰甩搖招伸墊撐洗擦搓烤暖凍燙咬舔", "機錶表套環鍊鏈鐲指掌心背臂腕肘腳電槍柄冊稿續勢藝法段帕巾袋提推拉工繪辦遊把感速氣動寫術下上裡中邊頭"),
    ("著想", "想站坐躺看聽笑哭忙急等試走跑靠蹲趴悶憋盯望", "著要說問買吃玩去做看試法念像象起到出不過了"),
    ("著色", "帶配透閃泛冒發映", "差彩澤調溫盲弱狼情誘"),
    ("著裝", "", "備置飾潢修箱袋滿載卸填甲配死傻笨乖睡病忙作"),
    ("著實", "", "況力物體驗際例測戰裝踐施現習話情在質用惠名業彈"),
    ("著落", "", "葉日幕淚水雨雪雷石地空敗後選榜差點實腳伍魄"),
    ("著床", "躺睡靠坐趴扶摸拍踢踩掀鋪搬換", "單墊頭尾邊板架鋪位上下前旁"),
    ("著重", "", "物傷量力擔砲炮甲裝兵機型播來新複逢生建置啟演現要大度症擊拳鎚槌"),
    ("著墨", "", "水汁條池"),
)
_ZHAO1_WORDS = (
    "著數", "高著", "絕著", "妙著", "奇著", "陰著", "狠著", "壞著", "怪著", "失著",
    "一著不慎", "一著棋", "棋高一著", "走為上著", "沒著了", "沒著兒", "這著棋", "那著棋", "好一著",
)
_ZHAO2_UNCONDITIONAL = (
    "睡著", "睡不著", "睡得著", "著慌", "著惱", "著忙", "歪打正著", "不著調",
    "上不著天", "下不著地", "前不著村", "後不著店",
    "著了急", "著了火", "著了涼", "著了迷", "著了魔", "著了慌", "著了道",
    "點著火", "燒著了", "燙著了", "凍著了", "嚇著了", "累著了", "餓著了",
    "撐著了", "噎著了", "嗆著了", "摔著了", "碰著了", "壓著了", "猜著了",
    "閃著腰", "扭著腳", "別凍著", "別燙著", "別累著", "別餓著", "別嚇著",
    "別噎著", "別嗆著", "別摔著", "別碰著", "別壓著", "別淋著", "別傷著",
    "別閃著", "別扭著", "別冷著", "別熱著", "乾著急",
)
_ZHAO2_GUARDED: tuple[tuple[str, str, str], ...] = (
    ("著急", "", "救診件事單忙行速促迫轉彎剎停症性需用"),
    ("著火", "坐搭趕乘追等看盯烤圍拿舉揮捧帶噴吐冒頂扛撐玩救滅隔避", "車站票把炬箭砲炮槍力焰花苗光爐鍋腿柴龍鳥鳳山星藥器石種系屬傷毒攻盾"),
    ("著涼", "吹喝吃穿戴乘納透享", "風茶水麵粉拌皮菜鞋帽亭席爽快意薄涼"),
    ("著迷", "", "宮霧路惑茫失題語團信藥彩你人"),
    ("著魔", "", "法物王獸鬼女杖石具導術力怪陣鏡藥戒界族神塔龍兵劍"),
)

# --- Contextual rules for 乾 (U+4E7E) ---
_QIAN2_WORDS = (
    "乾坤", "乾隆", "乾卦", "乾元", "乾清宮", "乾綱", "乾道", "乾象", "乾造", "乾宅",
)


def _matches_phrase_at(
    sentence: str,
    idx: int,
    phrase: str,
    excluded_prev: str = "",
    excluded_next: str = "",
) -> bool:
    """Return True if `phrase` covers `idx` inside `sentence` and passes optional neighbor exclusions."""
    pos = phrase.find(sentence[idx])
    while pos != -1:
        start = idx - pos
        end = start + len(phrase)
        if 0 <= start and end <= len(sentence) and sentence[start:end] == phrase:
            prev_ch = sentence[start - 1] if start > 0 else ""
            next_ch = sentence[end] if end < len(sentence) else ""
            if (not excluded_prev or not prev_ch or prev_ch not in excluded_prev) and (
                not excluded_next or not next_ch or next_ch not in excluded_next
            ):
                return True
        pos = phrase.find(sentence[idx], pos + 1)
    return False


def _resolve_zhu_reading(sentence: str, idx: int) -> str:
    """Resolve context-dependent reading for Traditional 著 (zhu4 / zhuo2 / zhao1 / zhao2 / zhe)."""
    for phrase in _ZHU4_UNCONDITIONAL:
        if _matches_phrase_at(sentence, idx, phrase):
            return "zhu4"
    for phrase, excl_prev, excl_next in _ZHU4_GUARDED:
        if _matches_phrase_at(sentence, idx, phrase, excl_prev, excl_next):
            return "zhu4"

    for phrase in _ZHUO2_UNCONDITIONAL:
        if _matches_phrase_at(sentence, idx, phrase):
            return "zhuo2"
    for phrase, excl_prev, excl_next in _ZHUO2_GUARDED:
        if _matches_phrase_at(sentence, idx, phrase, excl_prev, excl_next):
            return "zhuo2"

    for phrase in _ZHAO1_WORDS:
        if _matches_phrase_at(sentence, idx, phrase):
            return "zhao1"

    for phrase in _ZHAO2_UNCONDITIONAL:
        if _matches_phrase_at(sentence, idx, phrase):
            return "zhao2"
    for phrase, excl_prev, excl_next in _ZHAO2_GUARDED:
        if _matches_phrase_at(sentence, idx, phrase, excl_prev, excl_next):
            return "zhao2"

    # Productive V不著 / V得著 potential complement pattern (e.g. 睡不著, 找不著, 摸不著, 睡得著)
    if idx >= 2 and sentence[idx - 1] in ("不", "得") and "\u4e00" <= sentence[idx - 2] <= "\u9fff":
        return "zhao2"

    return "zhe"


def _resolve_qian_gan_reading(sentence: str, idx: int) -> str:
    """Resolve context-dependent reading for Traditional 乾 (qian2 vs gan1)."""
    for phrase in _QIAN2_WORDS:
        if _matches_phrase_at(sentence, idx, phrase):
            return "qian2"
    return "gan1"


def has_pronunciation_overrides(text: str) -> bool:
    """Return True if `text` contains any character or phrase with Taiwan reading rules."""
    if not text:
        return False
    return "著" in text or "乾" in text or bool(WORDS.search(text))


def _is_blocked_boundary_word(sentence: str, start: int, word: str) -> bool:
    """Block known cross-word boundary false matches shared by Layer 2 and Layer 3b."""
    if word == "銀行" and sentence[start - 1:start + 3] == "金銀行業":
        return True
    if word == "還願" and sentence[start + 2:start + 3] == "意":
        return True
    if word == "長處" and sentence[start + 2:start + 3] in "理罰分置決境於事世":
        return True
    if word == "長達" and sentence[start + 2:start + 3] == "成":
        return True
    return False


def _is_tone3_sandhi_preserved(
    orig_tok: str,
    new_tok: str,
    next_orig_tok: Optional[str],
    next_g2pw_tok: Optional[str],
) -> bool:
    """Keep F5's 3rd-tone sandhi (e.g. zheng2 hao3 / ni2 hao3) when g2pW gives base tone 3."""
    if not (new_tok.endswith("3") and orig_tok.endswith("2") and orig_tok[:-1] == new_tok[:-1]):
        return False
    next_ref = next_g2pw_tok or next_orig_tok or ""
    return next_ref.endswith("3")


def apply_readings(
    prompt: str,
    sentence: str,
    tokens: list[str],
    *,
    g2pw_readings: Optional[list[Optional[str]]] = None,
    use_moe_lexicon: bool = True,
) -> list[str]:
    """Align source characters to F5 tokens, ignoring inserted spaces. Fail closed on drift.

    Layers (applied in order so later layers strictly override earlier ones):
      1. Optional g2pW ONNX per-character predictions (preserves 一/不 and 3rd-tone sandhi).
      2. Optional offline MOE《國語辭典簡編本》FMM lexicon (`tw_regional` when g2pW is active,
         otherwise `trad_diff`).
      3. Oral Taiwan rules: contextual 著/乾 + BASE / POLYPHONE / REGIONAL / TRADITIONAL tables.
    """
    source = prompt + sentence
    chars = [i for i, char in enumerate(source) if not char.isspace()]
    positions = [i for i, token in enumerate(tokens) if not token.isspace()]
    if len(chars) != len(positions):
        return tokens
    offsets = dict(zip(chars, positions, strict=True))
    protected = {
        match.start() + _PROTECTED_SYLLABLES[match[1]]
        for match in _PROTECTED_WORDS.finditer(sentence)
    }
    result = tokens.copy()

    # Layer 1: g2pW ONNX context-aware predictions (sentence portion only)
    if g2pw_readings is not None and len(g2pw_readings) == len(sentence):
        sent_len = len(sentence)
        for idx, ch in enumerate(sentence):
            if ch.isspace() or ch in _SANDHI_CHARS:
                continue
            pred = g2pw_readings[idx]
            if not pred or (ch, pred) in _SKIP_G2PW_CHAR_SYLLABLES:
                continue
            tok_pos = offsets[len(prompt) + idx]
            orig_tok = result[tok_pos]
            next_orig = None
            next_g2pw = None
            if idx + 1 < sent_len and not sentence[idx + 1].isspace():
                next_orig = tokens[offsets[len(prompt) + idx + 1]]
                next_g2pw = g2pw_readings[idx + 1]
            if _is_tone3_sandhi_preserved(orig_tok, pred, next_orig, next_g2pw):
                continue
            result[tok_pos] = pred

    # Layer 2: Offline MOE lexicon FMM diff overrides
    if use_moe_lexicon:
        lex = _load_moe_lexicon()
        if lex:
            use_regional = g2pw_readings is not None and len(g2pw_readings) == len(sentence)
            table = lex["tw_regional"] if use_regional else lex["trad_diff"]
            max_len = lex["tw_max_len"] if use_regional else lex["trad_max_len"]
            for start, word, reading in _iter_fmm_matches(sentence, table, max_len):
                if _is_blocked_boundary_word(sentence, start, word):
                    continue
                for delta, syllable in reading.items():
                    ch_idx = start + delta
                    if sentence[ch_idx] in _SANDHI_CHARS or ch_idx in protected:
                        continue
                    result[offsets[len(prompt) + ch_idx]] = syllable

    # Layer 3a: Contextual character rules for 著 and 乾 (sentence portion only; never touch prompt)
    for idx, ch in enumerate(sentence):
        if ch == "著":
            result[offsets[len(prompt) + idx]] = _resolve_zhu_reading(sentence, idx)
        elif ch == "乾":
            result[offsets[len(prompt) + idx]] = _resolve_qian_gan_reading(sentence, idx)

    # Layer 3b: Curated phrase-scoped Taiwan oral reading overrides
    for match in _OVERLAPPING_WORDS.finditer(sentence):
        word = match[1]
        start = match.start()
        reading = READINGS[word]
        is_guarded_poly = word in POLYPHONE_READINGS or word in TRADITIONAL_POLYPHONE_READINGS
        if is_guarded_poly and start in protected:
            continue
        if _is_blocked_boundary_word(sentence, start, word):
            continue
        for delta, syllable in reading.items():
            if word in TRADITIONAL_POLYPHONE_READINGS and (start + delta) in protected:
                continue
            result[offsets[len(prompt) + start + delta]] = syllable
    return result


class PronunciationModel:
    """Wrap only this request's sample calls, including F5's concurrent chunk workers."""

    def __init__(
        self,
        model: Any,
        prompt: str,
        chunks: list[str],
        tokenize,
        *,
        g2pw_predict: Optional[Callable[[str], Optional[list[Optional[str]]]]] = None,
        use_moe_lexicon: bool = True,
    ):
        self._model = model
        self._readings: dict[tuple[str, ...], list[str]] = {}
        for chunk in chunks:
            original = tokenize([prompt + chunk])[0]
            key = tuple(original)
            g2pw_res: Optional[list[Optional[str]]] = None
            if g2pw_predict is not None:
                try:
                    candidate = g2pw_predict(chunk)
                    if candidate is not None and len(candidate) == len(chunk):
                        g2pw_res = candidate
                except Exception:
                    g2pw_res = None
            target = apply_readings(
                prompt,
                chunk,
                original,
                g2pw_readings=g2pw_res,
                use_moe_lexicon=use_moe_lexicon,
            )
            # Distinct homophone chunks may have identical model input. Keep the
            # original reading for ambiguous keys rather than changing both.
            if self._readings.setdefault(key, target) != target:
                self._readings[key] = original

    def sample(self, *, text: list[list[str]], **kwargs):
        adjusted = [self._readings.get(tuple(row), row) for row in text]
        return self._model.sample(text=adjusted, **kwargs)
