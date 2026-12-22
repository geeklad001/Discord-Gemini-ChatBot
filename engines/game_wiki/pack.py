"""External wiki pack resolution, wiki_pack.json loading, prompt_rules.md caching, and pack_hooks loader."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import sys
import threading
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from engines.game_wiki.constants import _WHITESPACE_RE, logger

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
_SENTINEL_WIKI_DIR = _BASE_DIR / "data" / "game_wiki"
_SENTINEL_CHAR_CSV_PATH = _SENTINEL_WIKI_DIR / "character_translations_tw.csv"
_SENTINEL_COMMUNITY_WIKI_PATH = _SENTINEL_WIKI_DIR / "community_contributions.md"
_LOCAL_WIKI_DIR_FILE = _BASE_DIR / "data" / "wiki_dir.local"
_EXAMPLE_WIKI_DIR = _BASE_DIR / "data" / "game_wiki_example"

DEFAULT_WIKI_PACK: dict[str, Any] = {
    "pack_name": "社群知識庫",
    "display_title": "社群知識庫",
    "icon": "📚",
    "header_prefix": "",
    "character_csv_file": "character_translations_tw.csv",
    "image_catalog_file": "image_catalog.json",
    "categories": {
        "guide": "玩法與系統指南",
        "slang": "黑話與術語對照",
        "character": "角色與設定總覽",
        "character_dict": "譯名與角色對照表",
        "lore": "世界觀與劇情整理",
        "community_contrib": "社群補充與勘誤",
    },
    "category_aliases": {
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
    },
    "domain_triggers": [],
    "common_kr_stopwords": [],
    "generic_keywords": [
        "模式",
        "角色",
        "劇情",
        "攻略",
        "基本規則",
        "核心機制",
        "詳細說明",
    ],
    "modifier_chapter_tokens": [
        "ep0",
        "ep1",
        "ep2",
        "ep3",
        "ep4",
        "ep.0",
        "ep.1",
        "ep.2",
        "ep.3",
        "ep.4",
        "第一章",
        "第二章",
        "第三章",
        "第四章",
    ],
    "query_synonyms": {},
    "group_query_cues": [],
    "story_overview_query_cues": ["故事", "劇情", "主線", "世界觀", "時間軸"],
    "kr_translation_guidance": "",
    "section_titles": {
        "slang": "📖 **【對應之黑話與術語釋義】**：",
        "lore": "🗂️ **【對應之角色譯名／模式／劇情與設定資料】**：",
        "related": "🔗 **【延伸背景補充】**：",
        "dynamic_notes": "⚡ **【動態語法與複合縮寫判定（最高優先）】**：",
    },
    "tool_description": (
        "查詢本地結構化社群知識庫（Contextual-LightRAG）。"
        "可依關鍵字查詢詞條設定、術語對照、活動攻略與導覽連結。"
    ),
    "ocr_prompt": (
        "請判斷這張圖片是否為遊戲畫面，或含有需要識別的外文／遊戲專有文字：\n"
        "- 若這只是日常迷因梗圖、一般表情貼圖、風景／貓狗照片或無關圖片，請直接只輸出「NONE」四個英文字母，不要輸出任何其他文字。\n"
        "- 若這是遊戲畫面或含有遊戲文字，請執行【雙重視覺客觀提取】（不要進行主觀翻譯或腦補，只需客觀描述）：\n"
        "  1. 【OCR 文字抄錄】：將圖中出現的所有外文、中文、英文、縮寫與數字原封不動逐行抄錄出來。\n"
        "  2. 【畫面視覺實體】：用 1~2 句話客觀描述畫面中「實際看得到的場景、UI 類型與物件」。"
    ),
    "rag_banner": "🎯【{display_title} 參考資料（嚴格依資料回答）】",
    "crag_rules": (
        "\n🛡️ **【100% 閉卷考防幻覺鐵律（務必遵守）】**：\n"
        "1. **「不知道就直說、有幾分證據講幾分話」（最高核心原則）**：\n"
        "   - 只有上方【參考資料】白紙黑字寫出來的設定、角色、機制、術語與連結才能當作確定事實回答！\n"
        "   - 如果對方問的某個細節、關卡、角色或詞彙**沒有出現在上方【參考資料】中**，"
        "**請直接坦白說這部分手邊沒有確切資料、沒記那麼細，就不瞎掰了**，絕對禁止靠自己的預訓練記憶硬湊答案！\n"
        "2. **譯名口徑與來源區分**：\n"
        "   - 若資料中同時標註「🇹🇼 台服官方譯名」與「🇰🇷 韓服中文圈／社群慣稱」且兩者不同，必須明確區分並分別標註，嚴禁將社群慣稱冒充官方譯名。\n"
        "   - 當需要同時列出中文與外文原名時，一律保持完整分隔（例如 `中文名稱（원어）`），嚴禁混拼成半中半外錯字。\n"
        "3. **連結一對一歸屬鐵律**：\n"
        "   - 引用上方【攻略影片與文章導覽】或【站內圖文攻略導覽】時，必須遵守「單一作者／單一主題 ↔ 單一網址」一對一綁定，"
        "**嚴禁將多位作者或不同影片標題合併掛到同一條網址下**，亦嚴禁自行捏造或改寫網址。\n"
        "4. **白話文解說與禁洩漏後台字眼**：請用自然好懂的群友口吻說明重點，**絕對禁止**在回覆中提及「知識庫」、「閉卷考」、「系統提示」或「檢索系統」等後台字眼！"
    ),
}

_PACK_LOCK = threading.RLock()
_PACK_JSON_CACHE: dict[str, Any] = {"path": "", "mtime_ns": None, "data": {}}
_PROMPT_RULES_CACHE: dict[str, Any] = {"path": "", "mtime_ns": None, "text": ""}
_HOOKS_CACHE: dict[str, Any] = {"path": "", "mtime_ns": None, "module": None}


def _resolve_user_path(raw_path: str) -> Path:
    p = Path(raw_path).expanduser()
    if p.is_absolute():
        return p.resolve()
    rel_to_base = (_BASE_DIR / p).resolve()
    if rel_to_base.exists():
        return rel_to_base
    return p.resolve()


def _read_local_wiki_dir_pointer() -> Optional[Path]:
    if not _LOCAL_WIKI_DIR_FILE.is_file():
        return None
    try:
        raw_text = _LOCAL_WIKI_DIR_FILE.read_text(encoding="utf-8-sig")
    except OSError as exc:
        logger.warning(f"⚠️ 讀取 {_LOCAL_WIKI_DIR_FILE} 失敗: {exc}")
        return None
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if cleaned and not cleaned.startswith("#"):
            return _resolve_user_path(cleaned)
    return None


def _load_pack_json(pack_json_path: Path) -> dict[str, Any]:
    if not pack_json_path.is_file():
        return {}
    try:
        mtime_ns = pack_json_path.stat().st_mtime_ns
    except OSError:
        return {}
    path_str = str(pack_json_path)
    with _PACK_LOCK:
        if (
            _PACK_JSON_CACHE["path"] == path_str
            and _PACK_JSON_CACHE["mtime_ns"] == mtime_ns
            and isinstance(_PACK_JSON_CACHE["data"], dict)
        ):
            return _PACK_JSON_CACHE["data"]
        try:
            raw_data = json.loads(pack_json_path.read_text(encoding="utf-8-sig"))
            parsed = raw_data if isinstance(raw_data, dict) else {}
        except Exception as exc:
            logger.error(f"❌ 解析 wiki_pack.json 失敗 ({pack_json_path}): {exc}")
            parsed = {}
        _PACK_JSON_CACHE["path"] = path_str
        _PACK_JSON_CACHE["mtime_ns"] = mtime_ns
        _PACK_JSON_CACHE["data"] = parsed
        return parsed


def _build_pack_paths(
    pack_root: Path,
    entries_dir: Path,
    pack_json_data: dict[str, Any],
    *,
    char_csv_override: Optional[Path] = None,
    comm_wiki_override: Optional[Path] = None,
    is_monkeypatched: bool = False,
) -> dict[str, Any]:
    char_csv_file = str(pack_json_data.get("character_csv_file") or "character_translations_tw.csv").strip()
    if not char_csv_file:
        char_csv_file = "character_translations_tw.csv"
    img_catalog_file = str(pack_json_data.get("image_catalog_file") or "image_catalog.json").strip()
    if not img_catalog_file:
        img_catalog_file = "image_catalog.json"

    return {
        "pack_root": pack_root,
        "entries_dir": entries_dir,
        "char_csv_path": char_csv_override if char_csv_override is not None else (entries_dir / char_csv_file),
        "community_wiki_path": (
            comm_wiki_override if comm_wiki_override is not None else (entries_dir / "community_contributions.md")
        ),
        "pack_json_path": pack_root / "wiki_pack.json",
        "prompt_rules_path": pack_root / "prompt_rules.md",
        "hooks_path": pack_root / "pack_hooks.py",
        "image_catalog_path": pack_root / img_catalog_file,
        "images_dir": pack_root / "images",
        "is_monkeypatched": is_monkeypatched,
    }


def resolve_wiki_paths() -> dict[str, Any]:
    """
    動態解析目前生效的 Wiki Pack 路徑群（嚴禁於 import 階段快取環境變數）。
    優先順序：
    1. 測試對 `engines.game_wiki_engine` 的 monkeypatch（WIKI_DIR / CHAR_CSV_PATH / COMMUNITY_WIKI_PATH）。
    2. 環境變數 `GAME_WIKI_DIR`（若存在且非空則採用；若顯式設為空字串則忽略 `data/wiki_dir.local`）。
    3. 本地指標檔 `data/wiki_dir.local`（僅於未設定 `GAME_WIKI_DIR` 時讀取）。
    4. `data/game_wiki/*.md`（若存在任何條目檔）→ 否則回退 `data/game_wiki_example`。
    """
    facade = sys.modules.get("engines.game_wiki_engine")
    if facade is not None:
        f_wiki_dir = Path(getattr(facade, "WIKI_DIR", _SENTINEL_WIKI_DIR))
        f_char_csv = Path(getattr(facade, "CHAR_CSV_PATH", _SENTINEL_CHAR_CSV_PATH))
        f_comm_path = Path(getattr(facade, "COMMUNITY_WIKI_PATH", _SENTINEL_COMMUNITY_WIKI_PATH))
        if (
            f_wiki_dir != _SENTINEL_WIKI_DIR
            or f_char_csv != _SENTINEL_CHAR_CSV_PATH
            or f_comm_path != _SENTINEL_COMMUNITY_WIKI_PATH
        ):
            entries_dir = f_wiki_dir
            pack_root = entries_dir.parent if entries_dir.name == "wiki" else entries_dir
            pack_json_data = _load_pack_json(pack_root / "wiki_pack.json")
            return _build_pack_paths(
                pack_root,
                entries_dir,
                pack_json_data,
                char_csv_override=f_char_csv,
                comm_wiki_override=f_comm_path,
                is_monkeypatched=True,
            )

    pack_root: Optional[Path] = None
    if "GAME_WIKI_DIR" in os.environ:
        raw_env = os.environ["GAME_WIKI_DIR"].strip()
        if raw_env:
            pack_root = _resolve_user_path(raw_env)
    else:
        pack_root = _read_local_wiki_dir_pointer()

    if pack_root is None:
        if _SENTINEL_WIKI_DIR.is_dir() and any(_SENTINEL_WIKI_DIR.glob("*.md")):
            pack_root = _SENTINEL_WIKI_DIR
        else:
            pack_root = _EXAMPLE_WIKI_DIR

    entries_dir = (pack_root / "wiki") if (pack_root / "wiki").is_dir() else pack_root
    pack_json_data = _load_pack_json(pack_root / "wiki_pack.json")
    return _build_pack_paths(
        pack_root,
        entries_dir,
        pack_json_data,
        is_monkeypatched=False,
    )


def get_active_wiki_paths() -> dict[str, Any]:
    """回傳目前生效的 Wiki Pack 路徑設定字典（`resolve_wiki_paths` 別名）。"""
    return resolve_wiki_paths()


def get_active_wiki_pack() -> dict[str, Any]:
    """回傳合併 `DEFAULT_WIKI_PACK` 與目前 pack `wiki_pack.json` 後的完整設定字典。"""
    paths = resolve_wiki_paths()
    raw = _load_pack_json(paths["pack_json_path"])
    pack = copy.deepcopy(DEFAULT_WIKI_PACK)
    if not raw:
        return pack

    for str_key in (
        "pack_name",
        "display_title",
        "icon",
        "header_prefix",
        "character_csv_file",
        "image_catalog_file",
        "kr_translation_guidance",
        "tool_description",
        "ocr_prompt",
        "rag_banner",
        "crag_rules",
    ):
        if str_key in raw and raw[str_key] is not None:
            pack[str_key] = str(raw[str_key])

    for list_key in (
        "domain_triggers",
        "common_kr_stopwords",
        "generic_keywords",
        "modifier_chapter_tokens",
        "group_query_cues",
        "story_overview_query_cues",
    ):
        if isinstance(raw.get(list_key), list):
            pack[list_key] = [str(x) for x in raw[list_key] if str(x).strip()]

    if isinstance(raw.get("categories"), dict) and raw["categories"]:
        cats = {str(k): str(v) for k, v in raw["categories"].items() if str(k).strip()}
        cats.setdefault("community_contrib", DEFAULT_WIKI_PACK["categories"]["community_contrib"])
        pack["categories"] = cats

    if isinstance(raw.get("category_aliases"), dict) and raw["category_aliases"]:
        pack["category_aliases"] = {
            str(k): str(v) for k, v in raw["category_aliases"].items() if str(k).strip() and str(v).strip()
        }

    if isinstance(raw.get("query_synonyms"), dict):
        syns: dict[str, list[str] | tuple[str, ...]] = {}
        for k, vals in raw["query_synonyms"].items():
            if isinstance(vals, (list, tuple)):
                syns[str(k)] = [str(v) for v in vals if str(v).strip()]
        pack["query_synonyms"] = syns

    if isinstance(raw.get("section_titles"), dict):
        merged_titles = dict(DEFAULT_WIKI_PACK["section_titles"])
        for k, v in raw["section_titles"].items():
            if v is not None:
                merged_titles[str(k)] = str(v)
        pack["section_titles"] = merged_titles
    else:
        merged_titles = dict(pack["section_titles"])
        if raw.get("lore_section_title") is not None:
            merged_titles["lore"] = str(raw["lore_section_title"])
        if raw.get("slang_section_title") is not None:
            merged_titles["slang"] = str(raw["slang_section_title"])
        pack["section_titles"] = merged_titles

    if "lore_section_title" in raw and raw["lore_section_title"] is not None:
        pack["section_titles"].setdefault("lore", str(raw["lore_section_title"]))
    if "slang_section_title" in raw and raw["slang_section_title"] is not None:
        pack["section_titles"].setdefault("slang", str(raw["slang_section_title"]))

    if isinstance(raw.get("story_overview_cues"), list) and not isinstance(raw.get("story_overview_query_cues"), list):
        pack["story_overview_query_cues"] = [str(x) for x in raw["story_overview_cues"] if str(x).strip()]
    elif isinstance(raw.get("story_overview_query_cues"), list) and not isinstance(raw.get("story_overview_cues"), list):
        pack["story_overview_cues"] = list(pack["story_overview_query_cues"])

    for extra_key, extra_val in raw.items():
        if extra_key not in pack and extra_val is not None:
            pack[extra_key] = copy.deepcopy(extra_val)

    return pack


def get_active_wiki_hooks() -> Optional[ModuleType]:
    """若目前啟用中的 pack 根目錄存在 `pack_hooks.py`，動態載入並依 mtime 快取回傳模組。"""
    paths = resolve_wiki_paths()
    hooks_path: Path = paths["hooks_path"]
    if not hooks_path.is_file():
        return None
    try:
        mtime_ns = hooks_path.stat().st_mtime_ns
    except OSError:
        return None

    path_str = str(hooks_path)
    with _PACK_LOCK:
        if (
            _HOOKS_CACHE["path"] == path_str
            and _HOOKS_CACHE["mtime_ns"] == mtime_ns
            and _HOOKS_CACHE["module"] is not None
        ):
            return _HOOKS_CACHE["module"]

        try:
            mod_name = f"engines.game_wiki._ext_hooks_{abs(hash(path_str))}_{mtime_ns}"
            spec = importlib.util.spec_from_file_location(mod_name, hooks_path)
            if spec is None or spec.loader is None:
                return None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _HOOKS_CACHE["path"] = path_str
            _HOOKS_CACHE["mtime_ns"] = mtime_ns
            _HOOKS_CACHE["module"] = mod
            return mod
        except Exception as exc:
            logger.error(f"❌ 載入外部知識庫 pack_hooks.py 失敗 ({hooks_path}): {exc}", exc_info=True)
            return None


def get_wiki_pack_prompt_rules() -> str:
    """讀取目前生效 pack 的 `prompt_rules.md`（具 mtime 快取），不存在時回傳空字串。"""
    paths = resolve_wiki_paths()
    rules_path: Path = paths["prompt_rules_path"]
    if not rules_path.is_file():
        return ""
    try:
        mtime_ns = rules_path.stat().st_mtime_ns
    except OSError:
        return ""

    path_str = str(rules_path)
    with _PACK_LOCK:
        if (
            _PROMPT_RULES_CACHE["path"] == path_str
            and _PROMPT_RULES_CACHE["mtime_ns"] == mtime_ns
        ):
            return str(_PROMPT_RULES_CACHE["text"] or "")

        try:
            text = rules_path.read_text(encoding="utf-8").strip()
        except Exception as exc:
            logger.error(f"❌ 讀取知識庫 prompt_rules.md 失敗 ({rules_path}): {exc}")
            text = ""
        _PROMPT_RULES_CACHE["path"] = path_str
        _PROMPT_RULES_CACHE["mtime_ns"] = mtime_ns
        _PROMPT_RULES_CACHE["text"] = text
        return text


def get_category_labels() -> dict[str, str]:
    """回傳目前生效 pack 的分類代碼與顯示名稱對照表。"""
    cats = get_active_wiki_pack().get("categories") or DEFAULT_WIKI_PACK["categories"]
    return {str(k): str(v) for k, v in cats.items()}


def get_category_aliases() -> dict[str, str]:
    """回傳正規化（去空白、小寫）後的分類指令別名對照表。"""
    aliases = get_active_wiki_pack().get("category_aliases") or DEFAULT_WIKI_PACK["category_aliases"]
    return {
        _WHITESPACE_RE.sub("", str(k).lower()): str(v)
        for k, v in aliases.items()
        if str(k).strip() and str(v).strip()
    }


def get_generic_keywords() -> set[str]:
    """回傳目前生效 pack 的泛用詞集合（小寫）。"""
    kws = get_active_wiki_pack().get("generic_keywords") or DEFAULT_WIKI_PACK["generic_keywords"]
    return {str(k).strip().lower() for k in kws if str(k).strip()}


def get_modifier_chapter_tokens() -> set[str]:
    """回傳目前生效 pack 的跨系列章節修飾詞集合（小寫）。"""
    toks = get_active_wiki_pack().get("modifier_chapter_tokens") or DEFAULT_WIKI_PACK["modifier_chapter_tokens"]
    return {str(t).strip().lower() for t in toks if str(t).strip()}


def get_query_synonyms_lower() -> dict[str, tuple[str, ...]]:
    """回傳目前生效 pack 的查詢同義詞對照表（全部轉小寫）。"""
    raw_syns = get_active_wiki_pack().get("query_synonyms") or {}
    out: dict[str, tuple[str, ...]] = {}
    for k, vals in raw_syns.items():
        kl = str(k).strip().lower()
        if not kl or not isinstance(vals, (list, tuple)):
            continue
        cleaned = tuple(str(v).strip().lower() for v in vals if str(v).strip())
        if cleaned:
            out[kl] = cleaned
    return out


def get_tool_description() -> str:
    """回傳目前生效 pack 的 Gemini Function Calling 工具描述文字。"""
    return str(get_active_wiki_pack().get("tool_description") or DEFAULT_WIKI_PACK["tool_description"])
