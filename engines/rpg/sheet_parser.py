"""Universal multi-genre RPG character sheet parser and applier."""

from __future__ import annotations

import re

from engines.rpg.characters import update_rpg_character
from engines.rpg.schema import _resolve, init_rpg_tables


def extract_sheet_field(raw_text: str, patterns: list[str]) -> str:
    for pat in patterns:
        m = re.search(pat, raw_text, re.IGNORECASE)
        if m and m.group(1).strip():
            val = m.group(1).strip().strip("*-` \t")
            if val:
                return val
    return ""


def parse_character_sheet(raw_text: str, default_name: str = "冒險者") -> dict:
    """
    通用自適應角色卡解析器（Universal Multi-Genre Character Parser）
    支援 D&D、克蘇魯 (CoC)、修仙仙俠、賽博龐克、都市異能、現代校園或任意自定義自由劇本。
    """
    sheet = {
        "char_name": "",
        "race": "",
        "char_class": "冒險者",
        "alignment": "",
        "background": "",
        "backstory": "",
        "stats": {},
        "hp": 100,
        "max_hp": 100,
        "ac": None,
        "skills": [],
        "inventory": [],
        "custom_traits": {}
    }

    # 1. 角色名稱（支援：角色名稱、Name、姓名、道號、代號、稱號、名字）
    m_name = re.search(r"\*\*(?:角色名稱|Name|姓名|道號|代號|稱號|名字)[^\*]*\*\*[ \t\:\：]+([^\r\n]+)", raw_text, re.IGNORECASE)
    if not m_name:
        m_name = re.search(r"^(?:[\-\*][ \t]*)?(?:角色名稱|姓名|道號|代號|稱號)[ \t\:\：]+([^\r\n]+)", raw_text, re.MULTILINE)
    if m_name and m_name.group(1).strip():
        val = m_name.group(1).strip().strip("*-` \t")
        if val and not val.startswith("**") and not val.startswith("-"):
            sheet["char_name"] = val

    # 2. 職業 / 身分 / 門派 / 宗門 / 境界 / 定位
    class_val = extract_sheet_field(raw_text, [
        r"(?:[\-\*][ \t]*)?\*\*(?:職業|Class|身分|身份|宗門|門派|修為境界|修為|境界|定位)[^\*]*\*\*[ \t\:\：]+([^\r\n]+)",
        r"(?:職業|Class|身分|身份|宗門|門派|修為境界|修為|境界|定位)[ \t\:\：]+([^\r\n]+)"
    ])
    if class_val:
        sheet["char_class"] = class_val

    # 3. 種族 / 靈根 / 派系 / 陣營
    race_val = extract_sheet_field(raw_text, [
        r"(?:[\-\*][ \t]*)?\*\*(?:種族|Race|靈根)[^\*]*\*\*[ \t\:\：]+([^\r\n]+)",
        r"(?:種族|Race|靈根)[ \t\:\：]+([^\r\n]+)"
    ])
    if race_val:
        sheet["race"] = race_val

    align_val = extract_sheet_field(raw_text, [
        r"(?:[\-\*][ \t]*)?\*\*(?:陣營|Alignment)[^\*]*\*\*[ \t\:\：]+([^\r\n]+)",
        r"(?:陣營|Alignment)[ \t\:\：]+([^\r\n]+)"
    ])
    if align_val:
        sheet["alignment"] = align_val

    # 4. 背景
    bg_val = extract_sheet_field(raw_text, [
        r"(?:[\-\*][ \t]*)?\*\*(?:背景|Background)[^\*]*\*\*[ \t\:\：]+([^\r\n]+)",
        r"(?:背景|Background)[ \t\:\：]+([^\r\n]+)"
    ])
    if bg_val:
        sheet["background"] = bg_val

    # 5. 背景故事 / 外觀描述 / 性格描述 / 經歷
    m_story = re.search(r"(?:[\-\*][ \t]*)?\*\*(?:背景故事|外觀描述|故事|描述|性格描述|人設|背景經歷|經歷|Backstory)[^\*]*\*\*[ \t\:\：]+([^\r\n]+(?:\r?\n(?![ \t]*[\-\*#])[^\r\n]+)*)", raw_text, re.IGNORECASE)
    if m_story and m_story.group(1).strip():
        sheet["backstory"] = m_story.group(1).strip().strip("*-` ")

    # 6. 專長技能 / 擅長 / 異能 / 功法
    m_skills = re.search(r"(?:擅長[^\n\r\?\？]*[？\?\:\：]|(?:\*\*|#)[ \t]*(?:專長|技能|Skills|擅長|功法|異能|特技)[^\*\n\r]*[\*\:\：]+)[ \t]*([^\r\n]+)", raw_text, re.IGNORECASE)
    if m_skills:
        raw_skills = m_skills.group(1).strip().strip("*-` ")
        skills_list = [s.strip() for s in re.split(r"[,，、\s]+", raw_skills) if s.strip()]
        if skills_list:
            sheet["skills"] = skills_list

    # 7. 初始裝備 / 隨身道具 / 武器 / 防具 / 法寶 / 義體
    inv_items = []
    equip_matches = re.findall(r"(?:[\-\*][ \t]*)?\*\*(?:武器|防具|特殊道具|道具|裝備|隨身裝備|隨身物品|攜帶物品|本命法寶|法寶|義體|義體植入)[^\*]*\*\*[ \t\:\：]+([^\r\n]+)", raw_text)
    if not equip_matches:
        equip_matches = re.findall(r"^(?:[\-\*][ \t]*)?(?:武器|防具|特殊道具|道具|裝備|隨身裝備|隨身物品|攜帶物品|本命法寶|法寶|義體|義體植入)[ \t\:\：]+([^\r\n]+)", raw_text, re.MULTILINE)
    if equip_matches:
        for em in equip_matches:
            item_clean = em.strip().strip("*-` ")
            if item_clean:
                for sub_it in re.split(r"[,，、]+", item_clean):
                    sub_clean = sub_it.strip()
                    if sub_clean and sub_clean not in inv_items:
                        inv_items.append(sub_clean)

    if not inv_items:
        m_sec5 = re.search(r"(?:\*\*|#)\s*5[^\r\n]*\r?\n([\s\S]*?)(?=\r?\n(?:\*\*|#)|\Z)", raw_text)
        if m_sec5:
            lines = m_sec5.group(1).splitlines()
            for line in lines:
                line = line.strip().lstrip("-*•0123456789. \t")
                if line and not line.startswith("#"):
                    inv_items.append(line)

    if inv_items:
        sheet["inventory"] = inv_items
    else:
        sheet["inventory"] = ["隨身物品"]

    # 8. 掃描自定義世界觀專屬特質 (Custom Traits)
    for line in raw_text.splitlines():
        line = line.strip()
        m_kv = re.match(r"^(?:[\-\*][ \t]*)?\*\*([^\*\:\：]+)\*\*[\s\:\：]+([^\r\n]+)$", line)
        if m_kv:
            k = m_kv.group(1).strip()
            v = m_kv.group(2).strip().strip("*-` \t")
            ignore_keys = (
                "角色名稱", "name", "姓名", "道號", "代號", "稱號",
                "背景故事", "外觀描述", "性格描述", "背景經歷", "backstory",
                "種族", "race", "職業", "class", "陣營", "alignment", "背景", "background",
                "生命值", "hp", "防禦等級", "ac", "武器", "防具", "道具", "裝備", "特殊道具",
                "力量", "敏捷", "體質", "智力", "感知", "魅力", "str", "dex", "con", "int", "wis", "cha"
            )
            if not any(ik in k.lower() for ik in ignore_keys) and v:
                sheet["custom_traits"][k] = v

    # 9. 六大核心屬性 (若有填寫 D&D 屬性才解析)
    stat_patterns = {
        "STR": [r"\*\*(?:力量|STR)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:力量|STR)[ \t\:\：]+(\d+)"],
        "DEX": [r"\*\*(?:敏捷|DEX)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:敏捷|DEX)[ \t\:\：]+(\d+)"],
        "CON": [r"\*\*(?:體質|CON)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:體質|CON)[ \t\:\：]+(\d+)"],
        "INT": [r"\*\*(?:智力|INT)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:智力|INT)[ \t\:\：]+(\d+)"],
        "WIS": [r"\*\*(?:感知|WIS)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:感知|WIS)[ \t\:\：]+(\d+)"],
        "CHA": [r"\*\*(?:魅力|CHA)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:魅力|CHA)[ \t\:\：]+(\d+)"]
    }
    has_dnd_stats = False
    temp_stats = {}
    for stat_key, pats in stat_patterns.items():
        val_str = extract_sheet_field(raw_text, pats)
        if val_str and val_str.isdigit():
            temp_stats[stat_key] = int(val_str)
            has_dnd_stats = True

    if has_dnd_stats:
        sheet["stats"] = temp_stats
        dex = sheet["stats"].get("DEX", 2)
        con = sheet["stats"].get("CON", 1)
        ac_bonus = dex if dex <= 5 else (dex - 10) // 2
        sheet["ac"] = 10 + ac_bonus
        con_bonus = con if con <= 5 else (con - 10) // 2
        sheet["hp"] = max(50, 80 + (con_bonus * 10))
        sheet["max_hp"] = sheet["hp"]

    # 生命值與 AC 顯式覆寫（將理智值 SAN 與 HP 分離，避免覆蓋血量）
    hp_val = extract_sheet_field(
        raw_text,
        [
            r"\*\*(?:生命值|HP)[^\*]*\*\*[ \t\:\：]+(\d+)",
            r"(?:生命值|HP)(?:\s*[\(\[（][^)\]\r\n]*[\)\]）])?[ \t\:\：]+(\d+)",
        ],
    )
    if hp_val and hp_val.isdigit():
        parsed_hp = max(1, int(hp_val))
        sheet["hp"] = parsed_hp
        sheet["max_hp"] = parsed_hp

    san_val = extract_sheet_field(
        raw_text,
        [
            r"\*\*(?:理智值|SAN)[^\*]*\*\*[ \t\:\：]+(\d+)",
            r"(?:理智值|SAN)(?:\s*[\(\[（][^)\]\r\n]*[\)\]）])?[ \t\:\：]+(\d+)",
        ],
    )
    if san_val and san_val.isdigit() and not any("san" in k.lower() or "理智" in k for k in sheet["custom_traits"]):
        sheet["custom_traits"]["理智值 (SAN)"] = san_val

    ac_val = extract_sheet_field(raw_text, [r"\*\*(?:防禦等級|AC)[^\*]*\*\*[ \t\:\：]+(\d+)", r"(?:防禦等級|AC)[ \t\:\：]+(\d+)"])
    if ac_val and ac_val.isdigit():
        sheet["ac"] = int(ac_val)

    # 10. 決定角色名稱
    if not sheet["char_name"]:
        if sheet["background"]:
            sheet["char_name"] = sheet["background"]
        else:
            sheet["char_name"] = default_name

    return sheet


def apply_character_sheet(channel_id: int, user_id: int, user_name: str, sheet_data: dict) -> dict:
    """將解析後的角色卡完整套用到該玩家的權威狀態機"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    profile = {
        "race": sheet_data.get("race", ""),
        "alignment": sheet_data.get("alignment", ""),
        "background": sheet_data.get("background", ""),
        "backstory": sheet_data.get("backstory", ""),
        "stats": sheet_data.get("stats", {}),
        "skills": sheet_data.get("skills", []),
        "ac": sheet_data.get("ac"),
        "custom_traits": sheet_data.get("custom_traits", {})
    }
    updated = _resolve("update_rpg_character", update_rpg_character)(
        channel_id=channel_id,
        user_id=user_id,
        user_name=user_name,
        char_name=sheet_data.get("char_name"),
        char_class=sheet_data.get("char_class"),
        set_hp=sheet_data.get("hp"),
        max_hp=sheet_data.get("max_hp"),
        set_items=sheet_data.get("inventory"),
        profile=profile
    )
    return updated
