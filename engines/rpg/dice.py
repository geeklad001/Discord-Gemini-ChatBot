"""TRPG Dice Roller, DC action checks, stat bonus calculation, and interactive checks."""

from __future__ import annotations

import random
import re
from typing import Optional

from engines.rpg.characters import get_rpg_character
from engines.rpg.schema import _resolve


# -------------------------------------------------------------
# 2. 擲骰與判定檢定 (TRPG Dice Roll & DC Checks)
# -------------------------------------------------------------
def roll_dice(dice_str: str = "1d20") -> tuple[int, list[int], str]:
    """
    通用擲骰子引擎：支援例如 '1d20', '2d6', '1d100', '1d20+3'
    回傳：(總和, [各顆骰子點數], 格式化字串)
    """
    dice_str = dice_str.strip().lower()
    m = re.match(r"^(\d+)?d(\d+)([\+\-]\d+)?$", dice_str)
    if not m:
        # 預設 1d20
        count, sides, modifier = 1, 20, 0
    else:
        count = int(m.group(1)) if m.group(1) else 1
        sides = int(m.group(2))
        modifier = int(m.group(3)) if m.group(3) else 0

    count = max(1, min(10, count))  # 限制最多一次 10 顆
    sides = max(2, min(1000, sides))

    rolls = [random.randint(1, sides) for _ in range(count)]
    total = sum(rolls) + modifier

    mod_str = f"{modifier:+d}" if modifier != 0 else ""
    if count == 1:
        roll_desc = f"{rolls[0]}{mod_str} = {total}" if modifier != 0 else f"{rolls[0]}"
    else:
        roll_desc = f"{rolls}{mod_str} = {total}"

    return total, rolls, roll_desc


def perform_action_check(action_name: str, difficulty: str = "普通") -> tuple[int, int, str, str]:
    """
    進行難度檢定 (DC Check)
    難度分級：簡單(DC 8)、普通(DC 12)、困難(DC 15)、極難(DC 18)
    回傳：(擲骰點數, DC, 結果等級, 提示描述)
    """
    diff_map = {
        "簡單": 8, "easy": 8,
        "普通": 12, "normal": 12,
        "困難": 15, "hard": 15,
        "極難": 18, "extreme": 18
    }
    dc = diff_map.get(difficulty.lower(), 12)
    roll, _, roll_desc = _resolve("roll_dice", roll_dice)("1d20")

    if roll == 20:
        outcome = "大成功 (Critical Success)"
        guidance = "擲出 20 滿分大成功！請描寫極度幸運、超乎預期的華麗神操作或意想不到的驚喜收穫！"
    elif roll == 1:
        outcome = "大失敗 (Critical Fumble)"
        guidance = "擲出 1 點大失敗！請描寫嚴重失手、引來意外危險或尷尬搞笑的突發危機！"
    elif roll >= dc:
        outcome = "成功 (Success)"
        guidance = f"檢定成功 ({roll} >= DC {dc})！請生動描寫順利完成「{action_name}」的帥氣過程。"
    else:
        outcome = "失敗 (Failure)"
        guidance = f"檢定失敗 ({roll} < DC {dc})！請描寫未能成功「{action_name}」，並產生緊張的波折或需另尋出路。"

    return roll, dc, outcome, guidance


_STAT_ALIASES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("STR", ("str", "strength"), ("力量",)),
    ("DEX", ("dex", "dexterity"), ("敏捷",)),
    ("CON", ("con", "constitution"), ("體質",)),
    ("INT", ("int", "intelligence"), ("智力",)),
    ("WIS", ("wis", "wisdom"), ("感知",)),
    ("CHA", ("cha", "charisma"), ("魅力",)),
)
_SHORT_STAT_CODES: frozenset[str] = frozenset({"str", "dex", "con", "int", "wis", "cha"})


def _normalize_dice_expr(dice_expr: str) -> str:
    cleaned = re.sub(r"\s+", "", str(dice_expr or "").lower())
    m = re.fullmatch(r"(\d+)?d(\d+)([+-]\d+)?", cleaned)
    if not m:
        return "1d20"
    count = max(1, min(10, int(m.group(1)) if m.group(1) else 1))
    sides = max(2, min(1000, int(m.group(2))))
    mod = m.group(3) or ""
    return f"{count}d{sides}{mod}"


def compute_rpg_stat_bonus(char: Optional[dict], stat_or_skill: str) -> tuple[int, str]:
    """根據角色屬性與熟練技能計算檢定加值與說明標籤（支援中英雙語，CoC SAN 回傳 0）。"""
    if not char or not stat_or_skill or not str(stat_or_skill).strip():
        return 0, ""

    query = str(stat_or_skill).strip()
    q_low = query.lower()
    prof = char.get("profile") or {}
    stats_raw = prof.get("stats") or {}
    skills = prof.get("skills") or []
    custom_traits = prof.get("custom_traits") or {}

    stats = {str(k).strip().upper(): v for k, v in stats_raw.items()}

    matched_stat_key = None
    for stat_key, en_aliases, zh_aliases in _STAT_ALIASES:
        en_hit = any(re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", q_low) for alias in en_aliases)
        zh_hit = any(alias in q_low for alias in zh_aliases)
        if en_hit or zh_hit:
            matched_stat_key = stat_key
            break

    has_san_trait = any("san" in str(k).lower() or "理智" in str(k) for k in custom_traits)
    mentions_san = bool(re.search(r"(?<![a-z])san(?![a-z])", q_low) or "理智" in q_low)
    if matched_stat_key is None and mentions_san and has_san_trait:
        return 0, ""

    bonus = 0
    label_parts: list[str] = []

    if matched_stat_key and matched_stat_key in stats:
        try:
            val = int(stats[matched_stat_key])
            mod = val if val <= 5 else (val - 10) // 2
            bonus += mod
            if mod != 0:
                label_parts.append(f"{matched_stat_key} {mod:+d}")
        except (TypeError, ValueError):
            pass

    query_tokens = [
        tok.strip().lower()
        for tok in re.split(r"[/／,，、()（）\[\]\s:+]+", query)
        if tok.strip()
    ]
    skill_matched = False
    for sk in skills:
        s_low = str(sk or "").strip().lower()
        if not s_low:
            continue
        if s_low == q_low:
            skill_matched = True
            break
        if len(s_low) >= 2 and s_low in q_low:
            skill_matched = True
            break
        if q_low not in _SHORT_STAT_CODES and len(q_low) >= 2 and q_low in s_low:
            skill_matched = True
            break
        if any(tok not in _SHORT_STAT_CODES and len(tok) >= 2 and (tok == s_low or tok in s_low or s_low in tok) for tok in query_tokens):
            skill_matched = True
            break

    if skill_matched:
        bonus += 2
        label_parts.append("熟練 +2")

    return bonus, " + ".join(label_parts)


def execute_interactive_check(channel_id: int, user_id: int, user_name: str, check_req: dict) -> dict:
    """執行互動式按鈕檢定：自動查找角色屬性加值、擲骰並產出權威結果字典。"""
    char = _resolve("get_rpg_character", get_rpg_character)(channel_id, user_id)
    safe_user_name = str(user_name or "冒險者").strip() or "冒險者"
    char_name = (char.get("char_name") if char else None) or safe_user_name

    check_name = str(check_req.get("check_name") or "行動檢定").strip()[:100] or "行動檢定"
    try:
        dc = max(1, min(100, int(check_req.get("dc", 12))))
    except (TypeError, ValueError):
        dc = 12
    stat_or_skill = str(check_req.get("stat_or_skill") or "").strip()[:80]
    dice_expr = _normalize_dice_expr(str(check_req.get("dice_expr") or "1d20"))
    reason = str(check_req.get("reason") or "").strip()[:200]

    roll_fn = _resolve("roll_dice", roll_dice)
    try:
        raw_total, rolls, _desc = roll_fn(dice_expr)
    except ValueError:
        dice_expr = "1d20"
        raw_total, rolls, _desc = roll_fn(dice_expr)

    is_roll_under = dice_expr.lower().replace(" ", "") == "1d100"
    if is_roll_under:
        bonus, bonus_label = 0, ""
        total = raw_total
        passed = total <= dc
        is_crit_success = total <= 5
        is_crit_fail = total >= 96
    else:
        bonus, bonus_label = _resolve("compute_rpg_stat_bonus", compute_rpg_stat_bonus)(char, stat_or_skill)
        total = raw_total + bonus
        is_d20_single = len(rolls) == 1 and bool(re.match(r"^1d20(?:$|[+-])", dice_expr.lower()))
        is_crit_success = is_d20_single and rolls[0] == 20
        is_crit_fail = is_d20_single and rolls[0] == 1
        if is_crit_success:
            passed = True
        elif is_crit_fail:
            passed = False
        else:
            passed = total >= dc

    if is_crit_success:
        outcome_label = "🌟 大成功"
    elif is_crit_fail:
        outcome_label = "💀 大失敗"
    elif passed:
        outcome_label = "✅ 檢定成功"
    else:
        outcome_label = "❌ 檢定失敗"

    rolls_str = "+".join(str(r) for r in rolls) if len(rolls) > 1 else str(rolls[0])
    if is_roll_under:
        summary_text = (
            f"{char_name} ({safe_user_name}) 進行【{check_name}】"
            f"({dice_expr} = {total} vs 目標 <= {dc}) ➔ {outcome_label}"
        )
    else:
        bonus_part = f" {bonus:+d} ({bonus_label})" if bonus != 0 else ""
        summary_text = (
            f"{char_name} ({safe_user_name}) 進行【{check_name}】"
            f"({dice_expr}: {rolls_str}{bonus_part} = {total} vs DC {dc}) ➔ {outcome_label}"
        )

    return {
        "check_name": check_name,
        "stat_or_skill": stat_or_skill,
        "dice_expr": dice_expr,
        "rolls": rolls,
        "raw_total": raw_total,
        "bonus": bonus,
        "bonus_label": bonus_label,
        "total": total,
        "dc": dc,
        "is_roll_under": is_roll_under,
        "passed": passed,
        "is_crit_success": is_crit_success,
        "is_crit_fail": is_crit_fail,
        "char_name": char_name,
        "user_name": safe_user_name,
        "reason": reason,
        "summary_text": summary_text,
    }
