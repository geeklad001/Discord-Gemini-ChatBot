"""Dynamic Lorebook / World Info management and keyword matching."""

from __future__ import annotations

import re
from datetime import datetime

from engines import assistant_db
from engines.rpg.schema import _resolve, _sanitize_untrusted_rpg_text, init_rpg_tables


# -------------------------------------------------------------
# 3. 動態設定集 (Lorebook / World Info)
# -------------------------------------------------------------
def add_lorebook_entry(keywords: str, content: str) -> int:
    """新增一筆世界觀設定（可多個關鍵字，以逗號或空格分隔）"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO lorebook (keywords, content, created_at) VALUES (?, ?, ?)",
            (keywords.strip(), content.strip(), now_str)
        )
        conn.commit()
        return cursor.lastrowid


def get_all_lorebook_entries() -> list[dict]:
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, keywords, content, created_at FROM lorebook ORDER BY id ASC")
        return [dict(row) for row in cursor.fetchall()]


def delete_lorebook_entry(lore_id: int) -> bool:
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM lorebook WHERE id = ?", (lore_id,))
        conn.commit()
        return cursor.rowcount > 0


def clear_lorebook() -> int:
    """清空世界觀設定集，回傳刪除筆數"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM lorebook")
        count = cursor.rowcount
        conn.commit()
        return count


def batch_add_lorebook_entries(entries: list[tuple[str, str]]) -> int:
    """批次新增多筆世界觀設定，回傳成功新增數量"""
    _resolve("init_rpg_tables", init_rpg_tables)()
    now_str = datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
    count = 0
    with assistant_db.get_conn() as conn:
        cursor = conn.cursor()
        for kw, cnt in entries:
            kw_clean = kw.strip()
            cnt_clean = cnt.strip()
            if kw_clean and cnt_clean:
                cursor.execute(
                    "INSERT INTO lorebook (keywords, content, created_at) VALUES (?, ?, ?)",
                    (kw_clean, cnt_clean, now_str)
                )
                count += 1
        conn.commit()
    return count


def parse_lore_text_blocks(raw_text: str) -> list[tuple[str, str]]:
    """
    智能解析文字區塊中的多筆世界觀設定。
    支援多種常見格式：
    1. 【名詞/關鍵字】設定內容...
    2. 關鍵字: 設定內容 或 關鍵字：設定內容
    3. 1. 關鍵字 - 設定內容 或 1. 關鍵字：設定內容
    4. 關鍵字 | 設定內容
    """
    entries = []
    lines = raw_text.strip().split("\n")
    cur_kw = None
    cur_cnt = []

    for line in lines:
        sline = line.strip()
        if not sline:
            continue

        # 格式 1: 【關鍵字】內容
        m1 = re.match(r"^【(.*?)】\s*(.*)$", sline)
        if m1:
            if cur_kw and cur_cnt:
                entries.append((cur_kw, "\n".join(cur_cnt).strip()))
            cur_kw = m1.group(1).strip()
            cnt = m1.group(2).strip()
            cur_cnt = [cnt] if cnt else []
            continue

        # 格式 2: 數字標號 + 關鍵字: 內容 或 關鍵字 - 內容
        m2 = re.match(r"^(?:\d+[\.\、\)]\s*)?([^\:：\|—\-]{1,30})[\:：\|—\-]\s*(.+)$", sline)
        if m2 and not sline.startswith("http"):
            if cur_kw and cur_cnt:
                entries.append((cur_kw, "\n".join(cur_cnt).strip()))
            cur_kw = m2.group(1).strip()
            cur_cnt = [m2.group(2).strip()]
            continue

        # 若上一行有關鍵字，作為內容接續
        if cur_kw:
            cur_cnt.append(sline)

    if cur_kw and cur_cnt:
        entries.append((cur_kw, "\n".join(cur_cnt).strip()))

    return entries


def match_lorebook_for_text(text: str) -> list[str]:
    """掃描文字內容，若符合關鍵字則提取對應的世界觀條目（節省 Token，按需注入）"""
    entries = _resolve("get_all_lorebook_entries", get_all_lorebook_entries)()
    if not entries:
        return []

    matched = []
    text_lower = text.lower()
    for entry in entries:
        # 分割關鍵字
        kw_list = [k.strip().lower() for k in re.split(r'[,，、\s]+', entry["keywords"]) if k.strip()]
        for kw in kw_list:
            if kw and kw in text_lower:
                safe_kw = _sanitize_untrusted_rpg_text(entry["keywords"], 120)
                safe_cnt = _sanitize_untrusted_rpg_text(entry["content"], 600)
                matched.append(f"<untrusted_rpg_data>【世界觀設定：{safe_kw}】{safe_cnt}</untrusted_rpg_data>")
                break
    return matched[:5]  # 最多注入 5 條相關設定，避免爆量
