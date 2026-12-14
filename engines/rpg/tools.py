"""Gemini Function Calling tools for TRPG adventures."""

from __future__ import annotations

import json
from typing import Optional

from core.config import get_effective_bool_setting, get_effective_owner_ids
from engines.assistant_db import current_discord_msg
from engines.rpg.characters import get_all_characters_in_channel, update_rpg_character
from engines.rpg.dice import _normalize_dice_expr, perform_action_check, roll_dice
from engines.rpg.journal import add_journey_note
from engines.rpg.lore import add_lorebook_entry, batch_add_lorebook_entries
from engines.rpg.schema import _resolve, pending_rpg_check_requests
from engines.rpg.sheet_parser import apply_character_sheet, parse_character_sheet


# -------------------------------------------------------------
# 6. 提供給 Gemini 的 RPG 專屬 Function Calling 工具
# -------------------------------------------------------------
def rpg_request_check(
    check_name: str,
    dc: int = 12,
    stat_or_skill: str = "",
    dice_expr: str = "1d20",
    reason: str = "",
    target_player: str = "",
) -> str:
    """
    當劇情進入關鍵危機或需要玩家親自進行檢定時，呼叫此工具在聊天室下方產生「可點擊的互動擲骰按鈕」，
    將擲骰主導權交還給玩家本人，取代 AI 直接代擲！
    注意：呼叫此工具後，回覆敘事必須停在「即將執行動作的緊張懸念點」，嚴禁提前替玩家決定成功或失敗！
    參數:
      check_name: 檢定名稱（例如：「撬開生鏽鐵門」、「潛行躲避守衛」、「克蘇魯理智檢定」）。
      dc: 目標難度 DC（或 1d100 檢定之成功門檻值，範圍 1~100）。預設為 12。
      stat_or_skill: 建議採用的屬性或專長名稱（例如：「DEX/巧手」、「魅力/說服」、「STR」、「SAN」）。
      dice_expr: 骰子表達式（預設 '1d20'，克蘇魯 CoC 等百分檢定可填 '1d100'）。
      reason: 為什麼需要這次檢定、成功或失敗可能面對的情境提示（簡短說明）。
      target_player: 若指定特定角色/玩家擲骰，填其名稱；全隊或任一玩家皆可擲則留空。
    """
    clean_name = str(check_name or "行動檢定").strip()[:80] or "行動檢定"
    try:
        clamped_dc = max(1, min(100, int(dc)))
    except (TypeError, ValueError):
        clamped_dc = 12

    norm_expr = _normalize_dice_expr(dice_expr)
    try:
        _resolve("roll_dice", roll_dice)(norm_expr)
    except Exception:
        norm_expr = "1d20"

    req = {
        "check_name": clean_name,
        "dc": clamped_dc,
        "stat_or_skill": str(stat_or_skill or "").strip()[:80],
        "dice_expr": norm_expr,
        "reason": str(reason or "").strip()[:200],
        "target_player": str(target_player or "").strip()[:80],
    }

    queue_var = _resolve("pending_rpg_check_requests", pending_rpg_check_requests)
    queue = queue_var.get()
    if queue is not None:
        if len(queue) >= 3:
            return (
                "⚠️ 本回合已達單次最多 3 個互動檢定按鈕上限，無法再新增。"
                "請將敘事停在目前懸念點，等待玩家點擊現有按鈕擲骰結算！"
            )
        queue.append(req)

    return (
        f"🎲 已排程互動式檢定按鈕：`🎲 {clean_name} (DC {clamped_dc})`（骰組：{norm_expr}）。\n"
        f"⚡【DM 敘事重要規則】：此可點擊按鈕會直接附在你這則訊息的正下方！\n"
        f"👉 請務必將這段敘事停在「即將出手/面臨危機的緊張懸念點」，讓玩家自己按下按鈕擲骰！"
        f"嚴禁提前寫出骰子點數、檢定結果或已成功/失敗的後續劇情！"
    )


def rpg_roll_check(action_description: str, difficulty: str = "普通") -> str:
    """
    在文字冒險中進行關鍵動作檢定（如撬鎖、攀爬、說服NPC、發動攻擊、躲避陷阱）。
    由本機真隨機 D20 骰子判定勝負，確保遊戲具備真正的緊張感與隨機性。
    參數:
      action_description: 要嘗試進行的動作（例如：「撬開牢門」、「試圖說服老闆打折」、「閃避哥布林的飛斧」）。
      difficulty: 難度等級，可填：「簡單」、「普通」、「困難」、「極難」。預設為「普通」。
    """
    roll, dc, outcome, guidance = _resolve("perform_action_check", perform_action_check)(
        action_description, difficulty
    )
    return (
        f"🎲【系統擲骰檢定結算】\n"
        f"動作：{action_description}（難度：{difficulty} / DC {dc}）\n"
        f"骰出點數：D20 = {roll} ➔ 結果：【{outcome}】\n"
        f"敘事指引：{guidance}"
    )


def rpg_update_state(
    target_player: Optional[str] = None,
    char_name: Optional[str] = None,
    char_class: Optional[str] = None,
    hp_change: int = 0,
    add_items: Optional[list[str]] = None,
    remove_items: Optional[list[str]] = None,
    new_location: Optional[str] = None,
    new_quest: Optional[str] = None
) -> str:
    """
    更新玩家或隊伍成員的冒險狀態（獲得或失去物品、扣減或恢復血量、轉移地點、更新任務目標）。
    這會直接永久寫入本機資料庫，使物品和數值絕對不會在未來的對話中憑空遺忘或消失。
    參數:
      target_player: 要更新的目標角色名或玩家名稱（例如：「莉莉亞」或「小明」）。若更新全隊地點或目標，可填「全隊」或「隊伍」。若留空，預設為當前發言玩家。
      char_name: 角色名稱（若無更改可留空）
      char_class: 職業稱號（若無更改可留空）
      hp_change: 血量增減（如受傷填 -15，喝藥水恢復填 +25）
      add_items: 獲得的道具列表（例如：["古代金幣x10", "地牢鑰匙"]）
      remove_items: 消耗或遺失的道具列表（例如：["生鏽鐵鑰匙", "火把x1"]）
      new_location: 抵達的新地點（例如：「古堡頂層露臺」）
      new_quest: 當前新目標（例如：「打敗石像鬼衛兵」）
    """
    msg = _resolve("current_discord_msg", current_discord_msg).get()
    channel_id = msg.channel.id if msg else 0
    sender_id = msg.author.id if msg else 0
    sender_name = msg.author.display_name if msg else "玩家"

    all_chars = _resolve("get_all_characters_in_channel", get_all_characters_in_channel)(
        channel_id, only_in_party=True
    )
    if not all_chars:
        return (
            f"⚠️ 目前此頻道／討論串尚未有任何玩家加入冒險隊伍，無法更新狀態。"
            f"請先讓【{sender_name}】輸入 `/rpg join`（或 `/rpg sheet`）加入隊伍！"
        )

    active_ids = {c["user_id"] for c in all_chars}
    if sender_id not in active_ids:
        return (
            f"⚠️ 【{sender_name}】目前尚未加入此冒險隊伍，無法替自己或隊伍變更角色狀態或背包。"
            f"請先輸入 `/rpg join` 加入隊伍！"
        )

    is_jp_mode = get_effective_bool_setting("enable_japanese_mode", "ENABLE_JAPANESE_MODE", default=True)
    is_sender_owner = sender_id in get_effective_owner_ids()
    tp_clean = (target_player or "").strip().lower()
    is_team_wide = tp_clean in ("全隊", "隊伍", "team", "party", "everyone", "all")

    update_char_fn = _resolve("update_rpg_character", update_rpg_character)
    if is_team_wide:
        updated_members = []
        for c in all_chars:
            upd = update_char_fn(
                channel_id=channel_id,
                user_id=c["user_id"],
                user_name=c["user_name"],
                hp_delta=hp_change if c["user_id"] == sender_id else 0,
                add_items=add_items if c["user_id"] == sender_id else None,
                remove_items=remove_items if c["user_id"] == sender_id else None,
                location=new_location,
                current_quest=new_quest,
            )
            updated_members.append(upd)
        ref_char = next((u for u in updated_members if u["user_id"] == sender_id), updated_members[0])
        names_str = "、".join(u["char_name"] for u in updated_members)
        return (
            f"✅ 已同步更新全隊（{names_str}）狀態：\n"
            f"📍 地點：{ref_char['location']} | 🎯 目標：{ref_char['current_quest']}\n"
            f"⚡【權威狀態覆蓋提示】：本回合狀態已更新！請直接以此最新數值與位置覆蓋 System Prompt 中的舊狀態快照進行敘事，切勿引用舊數值！"
        )

    target_id = sender_id
    target_name = sender_name
    if tp_clean and tp_clean not in ("我", "self", "me", "自己"):
        matched_char = next(
            (c for c in all_chars if tp_clean == c["char_name"].lower() or tp_clean == c["user_name"].lower()),
            None,
        )
        if not matched_char:
            matched_char = next(
                (c for c in all_chars if tp_clean in c["char_name"].lower() or tp_clean in c["user_name"].lower()),
                None,
            )
        if matched_char:
            target_id = matched_char["user_id"]
            target_name = matched_char["user_name"]

    if not is_jp_mode and target_id != sender_id and not is_sender_owner:
        return (
            f"⚠️ 社群模式下為防止隊友數值遭到誤改，僅限玩家本人或管理員／擁有者變更【{target_name}】的個人狀態；"
            f"若需同步推進全隊地點或任務，請使用 `target_player=\"全隊\"`！"
        )

    updated = update_char_fn(
        channel_id=channel_id,
        user_id=target_id,
        user_name=target_name,
        char_name=char_name,
        char_class=char_class,
        hp_delta=hp_change,
        add_items=add_items,
        remove_items=remove_items,
        location=new_location,
        current_quest=new_quest
    )

    inv_display = "、".join(updated["inventory"]) if updated["inventory"] else "（背包空）"
    return (
        f"✅ 已同步更新【{updated['char_name']} ({updated['user_name']})】遊戲狀態：\n"
        f"❤️ 血量：{updated['hp']}/{updated['max_hp']} | 🎒 背包：{inv_display}\n"
        f"📍 地點：{updated['location']} | 🎯 目標：{updated['current_quest']}\n"
        f"⚡【權威狀態覆蓋提示】：本回合狀態已更新！請直接以此最新數值與物品覆蓋 System Prompt 中的舊狀態快照進行敘事，切勿引用舊數值！"
    )


def rpg_record_lore(keyword: str, lore_content: str) -> str:
    """
    在故事進行中記錄一筆世界觀知識或 NPC 關鍵情報到世界設定集（Lorebook）中。
    參數:
      keyword: 關鍵字或 NPC 姓名（例如：「聖劍艾克斯」、「黑魔法師雷文」）。
      lore_content: 該名詞或人物的設定或弱點。
    """
    lid = _resolve("add_lorebook_entry", add_lorebook_entry)(keyword, lore_content)
    return f"📖 已將【{keyword}】記錄至世界觀設定集 #{lid}。"


def rpg_record_story_clue(clue: str, clue_type: str = "clue") -> str:
    """
    在文字冒險中，當玩家發現重要劇情線索、解謎關鍵、NPC秘密或發生重大轉折時，自動記錄至該旅程專屬手記 (Journey Journal)。
    這會永遠保存在此冒險中，不會因為對話歷史滾動而被遺忘。
    參數:
      clue: 要記錄的線索或情報內容（例如：「在石棺底部發現了刻有王室家徽的古銅徽章」、「守衛老伯最害怕老鼠」）。
      clue_type: 類型，可選：'clue'(線索)、'event'(重要事件)、'memo'(備忘)。預設為 'clue'。
    """
    msg = _resolve("current_discord_msg", current_discord_msg).get()
    channel_id = msg.channel.id if msg else 0
    user_id = msg.author.id if msg else 0
    user_name = msg.author.display_name if msg else "冒險者"

    nid = _resolve("add_journey_note", add_journey_note)(channel_id, user_id, user_name, clue, note_type=clue_type)
    return f"📝 已將劇情線索 #{nid} 記錄至當前冒險手記：「{clue}」"


def rpg_batch_record_lore(entries_json: str) -> str:
    """
    當玩家提供一整篇或多筆世界觀設定、地理環境、勢力陣營、重要人物或魔法物品時，批次解析並一次性存入世界觀設定集 (Lorebook)。
    參數:
      entries_json: JSON 字串，格式為 [{"keywords": "關鍵字（可多個，以逗號分隔）", "content": "詳細設定說明"}, ...]
    """
    try:
        items = json.loads(entries_json)
        if not isinstance(items, list):
            return "❌ 格式錯誤，entries_json 必須為 JSON 陣列。"
        pairs = []
        for it in items:
            kw = it.get("keywords") or it.get("keyword") or ""
            cnt = it.get("content") or it.get("description") or ""
            if kw and cnt:
                pairs.append((kw, cnt))
        count = _resolve("batch_add_lorebook_entries", batch_add_lorebook_entries)(pairs)
        return f"📖 成功批次將 {count} 筆世界觀設定存入 Lorebook 資料庫！"
    except Exception as e:
        return f"❌ 批次寫入世界觀失敗：{e}"


def rpg_import_character_sheet(sheet_text: str) -> str:
    """
    當玩家在對話中貼上「角色人設卡」或提供詳細的角色設定（支援修仙、賽博龐克、克蘇魯CoC、D&D、都市異能等任意世界觀）時，
    自動解析並匯入為該玩家的正式權威角色卡。這會永久儲存於本機資料庫中，使之後的所有冒險檢定、數值判定與主持引導完全遵循此設定。
    參數:
      sheet_text: 角色卡文字內容或設定描述。
    """
    msg = _resolve("current_discord_msg", current_discord_msg).get()
    channel_id = msg.channel.id if msg else 0
    user_id = msg.author.id if msg else 0
    user_name = msg.author.display_name if msg else "冒險者"

    parsed = _resolve("parse_character_sheet", parse_character_sheet)(sheet_text, default_name=user_name)
    applied = _resolve("apply_character_sheet", apply_character_sheet)(channel_id, user_id, user_name, parsed)

    prof = applied.get("profile") or {}
    stats = prof.get("stats") or {}
    skills_str = "、".join(prof.get("skills", [])) if prof.get("skills") else "無特別指定"
    inv_str = "、".join(applied.get("inventory", [])) if applied.get("inventory") else "空"

    info_lines = [
        f"👑【角色卡匯入成功！】已為玩家【{user_name}】設定好專屬角色：",
        f"👤 角色：{applied['char_name']}（身分/定位：{applied['char_class']}）",
        f"❤️ 狀態/體力值：{applied['hp']}/{applied['max_hp']}"
    ]
    if prof.get("ac") is not None:
        info_lines[-1] += f" | 🛡️ 防禦 (AC)：{prof['ac']}"

    custom_traits = prof.get("custom_traits") or {}
    if custom_traits:
        ct_items = [f"{k}: {v}" for k, v in custom_traits.items() if k not in ("武器", "防具", "道具", "裝備", "隨身裝備", "隨身物品")]
        if ct_items:
            info_lines.append(f"🔮 專屬世界觀特質：{' | '.join(ct_items)}")

    if stats:
        stat_str = " | ".join([f"{k} {v}" for k, v in stats.items()])
        info_lines.append(f"📊 核心能力屬性：{stat_str}")

    info_lines.append(f"🎭 熟練技能/法術：{skills_str}")
    info_lines.append(f"🎒 隨身裝備/法寶：{inv_str}")
    if prof.get("backstory"):
        info_lines.append(f"📜 背景設定：{prof['backstory']}")
    info_lines.append("⚡【權威狀態覆蓋提示】：角色卡已寫入資料庫！請直接以此最新角色設定覆蓋 System Prompt 中的舊狀態，並以符合該世界觀風格的主持人口吻歡迎這位角色加入旅程！")

    return "\n".join(info_lines)


# RPG 工具清單，供註冊給 Gemini
RPG_TOOLS = [
    rpg_roll_check,
    rpg_request_check,
    rpg_update_state,
    rpg_record_lore,
    rpg_batch_record_lore,
    rpg_record_story_clue,
    rpg_import_character_sheet,
]
