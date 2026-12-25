"""Tournament submission, AI vision score OCR, anti-cross-team locking, and live leaderboard engine."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import sqlite3
import threading
from datetime import datetime
from typing import Any, Optional

from google.genai import types

from core.config import BotSettings
from core.llm_client import generate_with_fallback, get_safety_settings
from engines import assistant_db

_initialized_tournament_dbs: set[str] = set()
_init_tournament_lock = threading.Lock()
_active_channel_lock = threading.RLock()
_active_channel_cache: dict[str, dict[int, Optional[dict]]] = {}

MAX_TOURNAMENT_SCORE = 10_000_000
FIXED_TEAM_SIZE = 4

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")
_NUMBER_TOKEN_RE = re.compile(r"\d[\d,]{2,9}")
_MENTION_STRIP_RE = re.compile(r"<@!?\d+>")
_URL_STRIP_RE = re.compile(r"https?://\S+")


def _db_cache_key() -> str:
    return str(assistant_db.get_db_path().resolve())


def _invalidate_channel_cache() -> None:
    db_key = _db_cache_key()
    with _active_channel_lock:
        _active_channel_cache.pop(db_key, None)


def init_tournament_tables() -> None:
    """Initialize SQLite tables for tournaments, teams, strict member locks, and submissions."""
    assistant_db.init_db()
    db_key = _db_cache_key()
    with _init_tournament_lock:
        if db_key in _initialized_tournament_dbs:
            return
        with assistant_db.get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS tournaments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    submission_channel_id INTEGER NOT NULL,
                    leaderboard_channel_id INTEGER NOT NULL DEFAULT 0,
                    leaderboard_message_id INTEGER NOT NULL DEFAULT 0,
                    baseline_score INTEGER NOT NULL DEFAULT 400000,
                    min_team_size INTEGER NOT NULL DEFAULT 4,
                    max_team_size INTEGER NOT NULL DEFAULT 4,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_by INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    closed_at TEXT DEFAULT ''
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS tournament_teams (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tournament_id INTEGER NOT NULL,
                    team_key TEXT NOT NULL,
                    team_name TEXT NOT NULL DEFAULT '',
                    member_ids_json TEXT NOT NULL,
                    member_names_json TEXT NOT NULL,
                    best_score INTEGER NOT NULL DEFAULT 0,
                    best_submission_id INTEGER NOT NULL DEFAULT 0,
                    best_achieved_at TEXT DEFAULT '',
                    is_qualified INTEGER NOT NULL DEFAULT 0,
                    is_disqualified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(tournament_id, team_key)
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS tournament_members (
                    tournament_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    team_id INTEGER NOT NULL,
                    PRIMARY KEY (tournament_id, user_id)
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS tournament_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tournament_id INTEGER NOT NULL,
                    team_id INTEGER NOT NULL DEFAULT 0,
                    team_key TEXT NOT NULL,
                    team_name TEXT NOT NULL DEFAULT '',
                    member_ids_json TEXT NOT NULL,
                    member_names_json TEXT NOT NULL,
                    submitter_id INTEGER NOT NULL,
                    submitter_name TEXT DEFAULT '',
                    message_id INTEGER UNIQUE NOT NULL,
                    channel_id INTEGER NOT NULL,
                    message_jump_url TEXT DEFAULT '',
                    image_url TEXT DEFAULT '',
                    video_evidence TEXT DEFAULT '',
                    ai_score INTEGER,
                    ai_confidence TEXT DEFAULT 'low',
                    ai_raw_note TEXT DEFAULT '',
                    final_score INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewer_id INTEGER DEFAULT 0,
                    review_note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT DEFAULT ''
                )
                """
            )
            for tbl in ("tournament_teams", "tournament_submissions"):
                cols = {r[1] for r in cursor.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "team_name" not in cols:
                    cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN team_name TEXT NOT NULL DEFAULT ''")
            conn.commit()
        _initialized_tournament_dbs.add(db_key)
        _invalidate_channel_cache()


def _now_str() -> str:
    return datetime.now(assistant_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")


def make_team_key(member_ids: list[int]) -> str:
    """Build deterministic canonical team key from unique positive member IDs."""
    clean_ids = sorted({int(uid) for uid in member_ids if int(uid) > 0})
    return ",".join(str(uid) for uid in clean_ids)


def sanitize_team_name(raw: Optional[str]) -> str:
    """Sanitize optional team name (strip mentions/URLs/brackets, collapse spaces, max 32 chars)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = _MENTION_STRIP_RE.sub("", text)
    text = _URL_STRIP_RE.sub("", text)
    text = text.replace("【", "").replace("】", "").replace("[", "").replace("]", "")
    text = " ".join(text.split()).strip()
    return text[:32]


def _decode_json_list(raw: Optional[str], default: Optional[list] = None) -> list:
    if not raw:
        return list(default or [])
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else list(default or [])
    except Exception:
        return list(default or [])


def _hydrate_team_row(row: sqlite3.Row | dict) -> dict:
    item = dict(row)
    item["member_ids"] = [int(x) for x in _decode_json_list(item.get("member_ids_json"))]
    item["member_names"] = [str(x) for x in _decode_json_list(item.get("member_names_json"))]
    item["is_qualified"] = bool(item.get("is_qualified"))
    item["is_disqualified"] = bool(item.get("is_disqualified"))
    return item


def _hydrate_submission_row(row: sqlite3.Row | dict) -> dict:
    item = dict(row)
    item["member_ids"] = [int(x) for x in _decode_json_list(item.get("member_ids_json"))]
    item["member_names"] = [str(x) for x in _decode_json_list(item.get("member_names_json"))]
    return item


def create_tournament(
    guild_id: int,
    name: str,
    submission_channel_id: int,
    *,
    baseline_score: int = 400000,
    leaderboard_channel_id: int = 0,
    min_team_size: int = FIXED_TEAM_SIZE,
    max_team_size: int = FIXED_TEAM_SIZE,
    created_by: int = 0,
) -> dict:
    """Start a new active tournament bound to a submission channel (1 active per guild/channel)."""
    init_tournament_tables()
    gid = int(guild_id or 0)
    sub_cid = int(submission_channel_id)
    if sub_cid <= 0:
        raise ValueError("投稿頻道 ID 無效。")
    clean_name = " ".join(str(name or "").split()).strip()[:120] or "社群計分賽事"
    base_score = max(0, min(MAX_TOURNAMENT_SCORE, int(baseline_score)))
    min_sz = max(1, min(10, int(min_team_size)))
    max_sz = max(min_sz, min(10, int(max_team_size)))
    lb_cid = int(leaderboard_channel_id or 0)

    with assistant_db.get_conn() as conn:
        existing_ch = conn.execute(
            "SELECT id, name FROM tournaments WHERE submission_channel_id = ? AND status = 'active'",
            (sub_cid,),
        ).fetchone()
        if existing_ch:
            raise ValueError(f"此頻道已綁定進行中的比賽（#{existing_ch['id']} {existing_ch['name']}）。")
        if gid > 0:
            existing_g = conn.execute(
                "SELECT id, name FROM tournaments WHERE guild_id = ? AND status = 'active'",
                (gid,),
            ).fetchone()
            if existing_g:
                raise ValueError(
                    f"此伺服器目前已有進行中的比賽（#{existing_g['id']} {existing_g['name']}），請先結束 (`/tourney close`) 後再開新賽。"
                )

        now = _now_str()
        cursor = conn.execute(
            """
            INSERT INTO tournaments (
                guild_id, name, submission_channel_id, leaderboard_channel_id,
                leaderboard_message_id, baseline_score, min_team_size, max_team_size,
                status, created_by, created_at, closed_at
            )
            VALUES (?, ?, ?, ?, 0, ?, ?, ?, 'active', ?, ?, '')
            """,
            (gid, clean_name, sub_cid, lb_cid, base_score, min_sz, max_sz, int(created_by or 0), now),
        )
        tid = cursor.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM tournaments WHERE id = ?", (tid,)).fetchone()
    _invalidate_channel_cache()
    return dict(row)


def get_tournament_by_id(tournament_id: int) -> Optional[dict]:
    init_tournament_tables()
    with assistant_db.get_conn() as conn:
        row = conn.execute("SELECT * FROM tournaments WHERE id = ?", (int(tournament_id),)).fetchone()
    return dict(row) if row else None


def get_active_tournament_by_submission_channel(channel_id: int) -> Optional[dict]:
    """O(1) cached lookup used in Discord on_message hook."""
    cid = int(channel_id or 0)
    if cid <= 0:
        return None
    init_tournament_tables()
    db_key = _db_cache_key()
    with _active_channel_lock:
        db_map = _active_channel_cache.get(db_key)
        if db_map is not None and cid in db_map:
            cached = db_map[cid]
            return dict(cached) if cached is not None else None

    with assistant_db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tournaments WHERE submission_channel_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (cid,),
        ).fetchone()
    result = dict(row) if row else None
    with _active_channel_lock:
        _active_channel_cache.setdefault(db_key, {})[cid] = dict(result) if result else None
    return result


def get_active_tournament_for_guild(
    guild_id: int,
    *,
    include_latest_closed: bool = False,
) -> Optional[dict]:
    init_tournament_tables()
    gid = int(guild_id or 0)
    with assistant_db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tournaments WHERE guild_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (gid,),
        ).fetchone()
        if not row and include_latest_closed:
            row = conn.execute(
                "SELECT * FROM tournaments WHERE guild_id = ? ORDER BY id DESC LIMIT 1",
                (gid,),
            ).fetchone()
    return dict(row) if row else None


def update_tournament_leaderboard_message(
    tournament_id: int,
    leaderboard_channel_id: int,
    leaderboard_message_id: int,
) -> None:
    init_tournament_tables()
    with assistant_db.get_conn() as conn:
        conn.execute(
            "UPDATE tournaments SET leaderboard_channel_id = ?, leaderboard_message_id = ? WHERE id = ?",
            (int(leaderboard_channel_id), int(leaderboard_message_id), int(tournament_id)),
        )
        conn.commit()
    _invalidate_channel_cache()


def close_tournament(tournament_id: int) -> Optional[dict]:
    init_tournament_tables()
    now = _now_str()
    with assistant_db.get_conn() as conn:
        conn.execute(
            "UPDATE tournaments SET status = 'closed', closed_at = ? WHERE id = ? AND status = 'active'",
            (now, int(tournament_id)),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM tournaments WHERE id = ?", (int(tournament_id),)).fetchone()
    _invalidate_channel_cache()
    return dict(row) if row else None


def check_member_conflicts(tournament_id: int, member_ids: list[int], team_key: str) -> list[dict]:
    """Return list of members already locked to a DIFFERENT team in this tournament."""
    init_tournament_tables()
    clean_ids = sorted({int(uid) for uid in member_ids if int(uid) > 0})
    if not clean_ids:
        return []
    placeholders = ",".join("?" for _ in clean_ids)
    with assistant_db.get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT m.user_id, m.team_id, t.team_key, t.member_names_json
            FROM tournament_members m
            JOIN tournament_teams t ON t.id = m.team_id
            WHERE m.tournament_id = ? AND m.user_id IN ({placeholders}) AND t.team_key != ?
            ORDER BY m.user_id ASC
            """,
            [int(tournament_id), *clean_ids, str(team_key)],
        ).fetchall()
    return [
        {
            "user_id": int(r["user_id"]),
            "team_id": int(r["team_id"]),
            "team_key": r["team_key"],
            "member_names": [str(x) for x in _decode_json_list(r["member_names_json"])],
        }
        for r in rows
    ]


def create_submission(
    *,
    tournament_id: int,
    member_ids: list[int],
    member_names: list[str],
    submitter_id: int,
    submitter_name: str,
    message_id: int,
    channel_id: int,
    message_jump_url: str = "",
    image_url: str = "",
    video_evidence: str = "",
    team_name: str = "",
    ai_score: Optional[int] = None,
    ai_confidence: str = "low",
    ai_raw_note: str = "",
) -> dict:
    """Create a pending tournament submission row (deduped by Discord message_id)."""
    init_tournament_tables()
    paired = sorted(
        {int(uid): str(name or f"User-{uid}") for uid, name in zip(member_ids, member_names, strict=False)}.items(),
        key=lambda kv: kv[0],
    )
    clean_ids = [uid for uid, _ in paired if uid > 0]
    clean_names = [name for uid, name in paired if uid > 0]
    team_key = make_team_key(clean_ids)
    clean_team_name = sanitize_team_name(team_name)
    now = _now_str()

    with assistant_db.get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM tournament_submissions WHERE message_id = ?",
            (int(message_id),),
        ).fetchone()
        if existing:
            item = _hydrate_submission_row(existing)
            item["already_exists"] = True
            return item

        cursor = conn.execute(
            """
            INSERT INTO tournament_submissions (
                tournament_id, team_id, team_key, team_name, member_ids_json, member_names_json,
                submitter_id, submitter_name, message_id, channel_id, message_jump_url,
                image_url, video_evidence, ai_score, ai_confidence, ai_raw_note,
                final_score, status, reviewer_id, review_note, created_at, reviewed_at
            )
            VALUES (?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'pending', 0, '', ?, '')
            """,
            (
                int(tournament_id),
                team_key,
                clean_team_name,
                json.dumps(clean_ids, ensure_ascii=False),
                json.dumps(clean_names, ensure_ascii=False),
                int(submitter_id),
                str(submitter_name or "")[:100],
                int(message_id),
                int(channel_id),
                str(message_jump_url or "")[:500],
                str(image_url or "")[:500],
                str(video_evidence or "")[:500],
                int(ai_score) if ai_score is not None else None,
                str(ai_confidence or "low")[:20],
                str(ai_raw_note or "")[:300],
                now,
            ),
        )
        sid = cursor.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM tournament_submissions WHERE id = ?", (sid,)).fetchone()
    item = _hydrate_submission_row(row)
    item["already_exists"] = False
    return item


def get_submission(submission_id: int) -> Optional[dict]:
    init_tournament_tables()
    with assistant_db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tournament_submissions WHERE id = ?",
            (int(submission_id),),
        ).fetchone()
    return _hydrate_submission_row(row) if row else None


def list_pending_submissions(tournament_id: int, limit: int = 25) -> list[dict]:
    init_tournament_tables()
    safe_limit = max(1, min(100, int(limit or 25)))
    with assistant_db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM tournament_submissions
            WHERE tournament_id = ? AND status = 'pending'
            ORDER BY id ASC
            LIMIT ?
            """,
            (int(tournament_id), safe_limit),
        ).fetchall()
    return [_hydrate_submission_row(r) for r in rows]


def list_approved_submissions(tournament_id: int, limit: int = 25) -> list[dict]:
    init_tournament_tables()
    safe_limit = max(1, min(100, int(limit or 25)))
    with assistant_db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM tournament_submissions
            WHERE tournament_id = ? AND status = 'approved'
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(tournament_id), safe_limit),
        ).fetchall()
    return [_hydrate_submission_row(r) for r in rows]


def _recompute_team_best(
    conn: sqlite3.Connection,
    tournament_id: int,
    team_id: int,
    baseline_score: int,
) -> tuple[int, int, str, bool]:
    """Recompute team best score across approved submissions; release members if 0 approved remain."""
    now = _now_str()
    best_row = conn.execute(
        """
        SELECT id, final_score, reviewed_at
        FROM tournament_submissions
        WHERE tournament_id = ? AND team_id = ? AND status = 'approved'
        ORDER BY final_score DESC, reviewed_at ASC, id ASC
        LIMIT 1
        """,
        (int(tournament_id), int(team_id)),
    ).fetchone()
    if best_row:
        best_score = int(best_row["final_score"])
        best_sub_id = int(best_row["id"])
        best_at = str(best_row["reviewed_at"] or now)
        is_qual = 1 if best_score >= int(baseline_score) else 0
        conn.execute(
            """
            UPDATE tournament_teams
            SET best_score = ?, best_submission_id = ?, best_achieved_at = ?,
                is_qualified = ?, updated_at = ?
            WHERE id = ?
            """,
            (best_score, best_sub_id, best_at, is_qual, now, int(team_id)),
        )
        return best_score, best_sub_id, best_at, bool(is_qual)

    conn.execute(
        """
        UPDATE tournament_teams
        SET best_score = 0, best_submission_id = 0, best_achieved_at = '',
            is_qualified = 0, updated_at = ?
        WHERE id = ?
        """,
        (now, int(team_id)),
    )
    conn.execute(
        "DELETE FROM tournament_members WHERE tournament_id = ? AND team_id = ?",
        (int(tournament_id), int(team_id)),
    )
    return 0, 0, "", False


def approve_submission(
    submission_id: int,
    *,
    final_score: int,
    reviewer_id: int,
    review_note: str = "",
    team_name: Optional[str] = None,
) -> dict:
    """
    Atomically approve a submission, enforce fixed team size & strict per-player single-team lock,
    and update team's best score (only improving or keeping existing high score).
    """
    init_tournament_tables()
    score_val = int(final_score)
    if score_val < 0 or score_val > MAX_TOURNAMENT_SCORE:
        return {"ok": False, "error": "invalid_score"}

    now = _now_str()
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        sub_row = conn.execute(
            "SELECT * FROM tournament_submissions WHERE id = ?",
            (int(submission_id),),
        ).fetchone()
        if not sub_row:
            conn.rollback()
            return {"ok": False, "error": "not_found"}
        sub = _hydrate_submission_row(sub_row)
        if sub["status"] != "pending":
            conn.rollback()
            return {
                "ok": False,
                "error": "already_approved" if sub["status"] == "approved" else "not_pending",
            }

        tourney = conn.execute(
            "SELECT * FROM tournaments WHERE id = ?",
            (int(sub["tournament_id"]),),
        ).fetchone()
        if not tourney:
            conn.rollback()
            return {"ok": False, "error": "tournament_not_found"}

        tid = int(tourney["id"])
        baseline = int(tourney["baseline_score"])
        min_sz = int(tourney["min_team_size"] or FIXED_TEAM_SIZE)
        max_sz = int(tourney["max_team_size"] or FIXED_TEAM_SIZE)
        member_ids = sub["member_ids"]
        team_key = sub["team_key"]
        if not member_ids or not team_key:
            conn.rollback()
            return {"ok": False, "error": "empty_team"}
        if len(member_ids) < min_sz or len(member_ids) > max_sz:
            conn.rollback()
            return {
                "ok": False,
                "error": "invalid_team_size",
                "min_team_size": min_sz,
                "max_team_size": max_sz,
                "actual_size": len(member_ids),
            }

        clean_team_name = sanitize_team_name(
            team_name if team_name is not None else sub.get("team_name", "")
        )

        placeholders = ",".join("?" for _ in member_ids)
        conflicts_rows = conn.execute(
            f"""
            SELECT m.user_id, m.team_id, t.team_key, t.member_names_json
            FROM tournament_members m
            JOIN tournament_teams t ON t.id = m.team_id
            WHERE m.tournament_id = ? AND m.user_id IN ({placeholders}) AND t.team_key != ?
            """,
            [tid, *member_ids, team_key],
        ).fetchall()
        if conflicts_rows:
            conflicts = [
                {
                    "user_id": int(r["user_id"]),
                    "team_id": int(r["team_id"]),
                    "team_key": r["team_key"],
                    "member_names": [str(x) for x in _decode_json_list(r["member_names_json"])],
                }
                for r in conflicts_rows
            ]
            conn.rollback()
            return {"ok": False, "error": "cross_team_conflict", "conflicts": conflicts}

        team_row = conn.execute(
            "SELECT * FROM tournament_teams WHERE tournament_id = ? AND team_key = ?",
            (tid, team_key),
        ).fetchone()
        if team_row:
            if int(team_row["is_disqualified"] or 0):
                conn.rollback()
                return {"ok": False, "error": "team_disqualified"}
            team_id = int(team_row["id"])
            prev_best = int(team_row["best_score"] or 0)
            if clean_team_name:
                conn.execute(
                    "UPDATE tournament_teams SET team_name = ?, member_names_json = ?, updated_at = ? WHERE id = ?",
                    (clean_team_name, sub["member_names_json"], now, team_id),
                )
            else:
                conn.execute(
                    "UPDATE tournament_teams SET member_names_json = ?, updated_at = ? WHERE id = ?",
                    (sub["member_names_json"], now, team_id),
                )
        else:
            prev_best = 0
            t_cur = conn.execute(
                """
                INSERT INTO tournament_teams (
                    tournament_id, team_key, team_name, member_ids_json, member_names_json,
                    best_score, best_submission_id, best_achieved_at,
                    is_qualified, is_disqualified, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 0, 0, '', 0, 0, ?, ?)
                """,
                (tid, team_key, clean_team_name, sub["member_ids_json"], sub["member_names_json"], now, now),
            )
            team_id = int(t_cur.lastrowid)

        for uid in member_ids:
            conn.execute(
                "INSERT OR IGNORE INTO tournament_members (tournament_id, user_id, team_id) VALUES (?, ?, ?)",
                (tid, int(uid), team_id),
            )

        cursor = conn.execute(
            """
            UPDATE tournament_submissions
            SET team_id = ?, team_name = COALESCE(NULLIF(?, ''), team_name), final_score = ?, status = 'approved',
                reviewer_id = ?, review_note = ?, reviewed_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (team_id, clean_team_name, score_val, int(reviewer_id or 0), str(review_note or "")[:300], now, int(submission_id)),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return {"ok": False, "error": "not_pending"}
        best_score, _, _, is_qual = _recompute_team_best(conn, tid, team_id, baseline)
        conn.commit()

        updated_team = _hydrate_team_row(
            conn.execute("SELECT * FROM tournament_teams WHERE id = ?", (team_id,)).fetchone()
        )
        updated_sub = _hydrate_submission_row(
            conn.execute("SELECT * FROM tournament_submissions WHERE id = ?", (int(submission_id),)).fetchone()
        )
    return {
        "ok": True,
        "improved": best_score > prev_best,
        "best_score": best_score,
        "previous_best": prev_best,
        "is_qualified": is_qual,
        "team": updated_team,
        "submission": updated_sub,
    }


def reject_submission(
    submission_id: int,
    *,
    reviewer_id: int,
    review_note: str = "",
) -> dict:
    init_tournament_tables()
    now = _now_str()
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        sub_row = conn.execute(
            "SELECT * FROM tournament_submissions WHERE id = ?",
            (int(submission_id),),
        ).fetchone()
        if not sub_row:
            conn.rollback()
            return {"ok": False, "error": "not_found"}
        if sub_row["status"] != "pending":
            conn.rollback()
            return {
                "ok": False,
                "error": "already_approved" if sub_row["status"] == "approved" else "not_pending",
            }
        cursor = conn.execute(
            """
            UPDATE tournament_submissions
            SET status = 'rejected', reviewer_id = ?, review_note = ?, reviewed_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (int(reviewer_id or 0), str(review_note or "")[:300], now, int(submission_id)),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return {"ok": False, "error": "not_pending"}
        conn.commit()
        updated = _hydrate_submission_row(
            conn.execute("SELECT * FROM tournament_submissions WHERE id = ?", (int(submission_id),)).fetchone()
        )
    return {"ok": True, "submission": updated}


def revoke_submission(
    submission_id: int,
    *,
    reviewer_id: int,
    review_note: str = "",
) -> dict:
    """Revoke an approved submission, recompute team best score, and unlock members if 0 remain."""
    init_tournament_tables()
    now = _now_str()
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        sub_row = conn.execute(
            "SELECT * FROM tournament_submissions WHERE id = ?",
            (int(submission_id),),
        ).fetchone()
        if not sub_row:
            conn.rollback()
            return {"ok": False, "error": "not_found"}
        sub = _hydrate_submission_row(sub_row)
        if sub["status"] != "approved":
            conn.rollback()
            return {"ok": False, "error": "not_approved"}

        tid = int(sub["tournament_id"])
        team_id = int(sub["team_id"])
        tourney = conn.execute("SELECT baseline_score FROM tournaments WHERE id = ?", (tid,)).fetchone()
        baseline = int(tourney["baseline_score"]) if tourney else 400000

        conn.execute(
            """
            UPDATE tournament_submissions
            SET status = 'revoked', reviewer_id = ?, review_note = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (int(reviewer_id or 0), str(review_note or "")[:300], now, int(submission_id)),
        )
        best_score, _, _, is_qual = _recompute_team_best(conn, tid, team_id, baseline)
        conn.commit()
        updated = _hydrate_submission_row(
            conn.execute("SELECT * FROM tournament_submissions WHERE id = ?", (int(submission_id),)).fetchone()
        )
    return {
        "ok": True,
        "best_score": best_score,
        "is_qualified": is_qual,
        "submission": updated,
    }


def disqualify_team(
    tournament_id: int,
    team_id: int,
    *,
    reviewer_id: int,
    reason: str = "",
) -> dict:
    """Disqualify a team, revoke its approved submissions, and unlock its members."""
    init_tournament_tables()
    now = _now_str()
    with assistant_db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        team_row = conn.execute(
            "SELECT * FROM tournament_teams WHERE id = ? AND tournament_id = ?",
            (int(team_id), int(tournament_id)),
        ).fetchone()
        if not team_row:
            conn.rollback()
            return {"ok": False, "error": "not_found"}
        conn.execute(
            """
            UPDATE tournament_teams
            SET is_disqualified = 1, is_qualified = 0, best_score = 0,
                best_submission_id = 0, best_achieved_at = '', updated_at = ?
            WHERE id = ?
            """,
            (now, int(team_id)),
        )
        conn.execute(
            """
            UPDATE tournament_submissions
            SET status = 'revoked', reviewer_id = ?, review_note = ?, reviewed_at = ?
            WHERE tournament_id = ? AND team_id = ? AND status = 'approved'
            """,
            (int(reviewer_id or 0), str(reason or "取消隊伍資格")[:300], now, int(tournament_id), int(team_id)),
        )
        conn.execute(
            "DELETE FROM tournament_members WHERE tournament_id = ? AND team_id = ?",
            (int(tournament_id), int(team_id)),
        )
        conn.commit()
        updated_team = _hydrate_team_row(
            conn.execute("SELECT * FROM tournament_teams WHERE id = ?", (int(team_id),)).fetchone()
        )
    return {"ok": True, "team": updated_team}


def rename_team(tournament_id: int, team_id: int, team_name: str = "") -> dict:
    """Set or clear the optional display name for an existing team."""
    init_tournament_tables()
    clean_name = sanitize_team_name(team_name)
    now = _now_str()
    with assistant_db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tournament_teams WHERE id = ? AND tournament_id = ?",
            (int(team_id), int(tournament_id)),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        conn.execute(
            "UPDATE tournament_teams SET team_name = ?, updated_at = ? WHERE id = ?",
            (clean_name, now, int(team_id)),
        )
        conn.commit()
        updated_team = _hydrate_team_row(
            conn.execute("SELECT * FROM tournament_teams WHERE id = ?", (int(team_id),)).fetchone()
        )
    return {"ok": True, "team": updated_team}


def get_leaderboard(tournament_id: int) -> list[dict]:
    """Return ordered leaderboard rows (best_score DESC, best_achieved_at ASC, id ASC)."""
    init_tournament_tables()
    with assistant_db.get_conn() as conn:
        t_row = conn.execute("SELECT baseline_score FROM tournaments WHERE id = ?", (int(tournament_id),)).fetchone()
        baseline = int(t_row["baseline_score"]) if t_row else 400000
        rows = conn.execute(
            """
            SELECT t.*, COALESCE(s.message_jump_url, '') AS best_jump_url
            FROM tournament_teams t
            LEFT JOIN tournament_submissions s ON s.id = t.best_submission_id
            WHERE t.tournament_id = ? AND t.is_disqualified = 0 AND t.best_score > 0
            ORDER BY t.best_score DESC, t.best_achieved_at ASC, t.id ASC
            """,
            (int(tournament_id),),
        ).fetchall()
    ranked: list[dict] = []
    for idx, r in enumerate(rows, start=1):
        item = _hydrate_team_row(r)
        item["rank"] = idx
        item["best_jump_url"] = str(r["best_jump_url"] or "")
        item["is_qualified"] = int(item["best_score"]) >= baseline
        item["delta_to_baseline"] = int(item["best_score"]) - baseline
        ranked.append(item)
    return ranked


def get_member_standing(tournament_id: int, user_id: int) -> Optional[dict]:
    """Find a member's team standing and rank in the tournament."""
    init_tournament_tables()
    uid = int(user_id or 0)
    if uid <= 0:
        return None
    ranked = get_leaderboard(tournament_id)
    for item in ranked:
        if uid in item["member_ids"]:
            return item
    return None


def get_tournament_awards(tournament_id: int) -> dict:
    """Compute final award cohorts: #1 champion + all teams >= baseline_score."""
    init_tournament_tables()
    tourney = get_tournament_by_id(tournament_id)
    baseline = int(tourney["baseline_score"]) if tourney else 400000
    ranked = get_leaderboard(tournament_id)
    champion = ranked[0] if ranked else None
    qualified = [t for t in ranked if t["is_qualified"]]
    with assistant_db.get_conn() as conn:
        pending_cnt = int(
            conn.execute(
                "SELECT COUNT(*) AS cnt FROM tournament_submissions WHERE tournament_id = ? AND status = 'pending'",
                (int(tournament_id),),
            ).fetchone()["cnt"]
        )
    return {
        "champion": champion,
        "qualified_teams": qualified,
        "all_ranked": ranked,
        "pending_count": pending_cnt,
        "total_teams": len(ranked),
        "baseline_score": baseline,
    }


def format_awards_markdown(tournament: dict, awards: dict) -> str:
    baseline = int(awards.get("baseline_score") or tournament.get("baseline_score") or 400000)
    lines = [
        f"# 🏆 {tournament.get('name', '社群比賽')} — 頒獎與結算名單",
        "",
        f"- 比賽 ID: `#{tournament.get('id')}` ｜ 狀態: `{tournament.get('status')}`",
        f"- 達標基線: **{baseline:,} 分** ｜ 總計分隊伍: **{awards.get('total_teams', 0)}** 隊 ｜ 達標隊伍: **{len(awards.get('qualified_teams', []))}** 隊",
        "",
        "## 🥇 第一名冠軍",
    ]
    champ = awards.get("champion")
    if champ:
        names = "、".join(champ["member_names"])
        ids = ", ".join(str(x) for x in champ["member_ids"])
        tname = f"【{champ['team_name']}】" if champ.get("team_name") else ""
        lines.append(f"- 隊伍 `#{champ['id']}`{tname}：**{champ['best_score']:,} 分**｜成員：{names} (`{ids}`)｜證據：{champ.get('best_jump_url') or '無'}")
    else:
        lines.append("- （尚無入榜隊伍）")

    lines.extend(["", f"## 🎖️ 達標基線隊伍（≥ {baseline:,} 分）"])
    qualified = awards.get("qualified_teams") or []
    if qualified:
        for t in qualified:
            names = "、".join(t["member_names"])
            ids = ", ".join(str(x) for x in t["member_ids"])
            tname = f"【{t['team_name']}】" if t.get("team_name") else ""
            lines.append(f"{t['rank']}. 隊伍 `#{t['id']}`{tname} — **{t['best_score']:,} 分**｜{names} (`{ids}`)｜{t.get('best_jump_url') or '無'}")
    else:
        lines.append("- （尚無達標隊伍）")
    return "\n".join(lines) + "\n"


def format_awards_csv(tournament: dict, awards: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["rank", "team_id", "team_name", "best_score", "is_qualified", "is_champion", "member_ids", "member_names", "achieved_at", "jump_url"])
    for t in awards.get("all_ranked") or []:
        writer.writerow(
            [
                t["rank"],
                t["id"],
                t.get("team_name", ""),
                t["best_score"],
                "yes" if t["is_qualified"] else "no",
                "yes" if t["rank"] == 1 else "no",
                ";".join(str(x) for x in t["member_ids"]),
                "、".join(t["member_names"]),
                t.get("best_achieved_at", ""),
                t.get("best_jump_url", ""),
            ]
        )
    return buf.getvalue()


def parse_vision_score_json(raw_text: str) -> dict:
    """Parse AI vision JSON response cleanly, returning validated score + confidence metadata."""
    text = (raw_text or "").strip()
    if not text:
        return {"score": None, "confidence": "low", "stage_hint": "", "note": "無法取得視覺模型回覆"}

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    m = _JSON_BLOCK_RE.search(cleaned)
    data: Optional[dict[str, Any]] = None
    if m:
        try:
            loaded = json.loads(m.group(0))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = None

    if data is not None:
        raw_score = data.get("score")
        parsed_score: Optional[int] = None
        if isinstance(raw_score, bool):
            parsed_score = None
        elif isinstance(raw_score, (int, float)):
            parsed_score = int(raw_score)
        elif isinstance(raw_score, str):
            digits = re.sub(r"[^\d]", "", raw_score)
            if digits:
                parsed_score = int(digits)
        if parsed_score is not None and not (0 <= parsed_score <= MAX_TOURNAMENT_SCORE):
            parsed_score = None
        conf = str(data.get("confidence") or "low").strip().lower()
        if conf not in ("high", "medium", "low"):
            conf = "low"
        return {
            "score": parsed_score,
            "confidence": conf if parsed_score is not None else "low",
            "stage_hint": str(data.get("stage_hint") or "").strip()[:120],
            "note": str(data.get("note") or "").strip()[:240],
        }

    nums = _NUMBER_TOKEN_RE.findall(cleaned)
    if nums:
        try:
            val = int(nums[0].replace(",", ""))
            if 0 <= val <= MAX_TOURNAMENT_SCORE:
                return {
                    "score": val,
                    "confidence": "medium",
                    "stage_hint": "",
                    "note": cleaned[:200],
                }
        except ValueError:
            pass
    return {"score": None, "confidence": "low", "stage_hint": "", "note": cleaned[:200]}


_SCORE_OCR_PROMPT = (
    "你是一個嚴謹的遊戲結算截圖讀分員。請觀察這張《殭屍學園》或遊戲結算截圖，"
    "找出最終總結算分數（Total Score / SCORE / 最終分數，通常為數萬到數百萬的整數），"
    "並辨識畫面是否像是進擊的殭屍 EP2 結算或通關畫面。\n"
    "只輸出單一純 JSON 物件，不要輸出多餘解說：\n"
    '{"score": 412580, "confidence": "high", "stage_hint": "進擊的殭屍 EP2 結算", "note": "畫面清晰"}\n'
    "規則：score 若無法辨識或非結算圖請填 null；confidence 僅限 high / medium / low。"
)


async def extract_score_from_image_bytes(
    gemini_client,
    settings: BotSettings,
    image_bytes: bytes,
    mime_type: str = "image/png",
    *,
    logger: Optional[logging.Logger] = None,
) -> dict:
    """Call Gemini Vision (no tools, low temp) to read tournament score from a result screenshot."""
    if not gemini_client or not image_bytes:
        return {"score": None, "confidence": "low", "stage_hint": "", "note": "缺少圖片或 AI 客戶端"}

    safe_mime = mime_type if (mime_type or "").startswith("image/") else "image/png"
    contents = [
        types.Content(
            role="user",
            parts=[
                types.Part.from_text(text=_SCORE_OCR_PROMPT),
                types.Part.from_bytes(data=bytes(image_bytes), mime_type=safe_mime),
            ],
        )
    ]
    config = types.GenerateContentConfig(
        temperature=0.1,
        thinking_config=types.ThinkingConfig(thinking_level="low"),
        safety_settings=get_safety_settings(settings.disable_safety_settings),
    )
    try:
        resp, _ = await generate_with_fallback(
            client=gemini_client,
            models_to_try=settings.models_to_try,
            contents=contents,
            config=config,
            timeout=30.0,
            context_label="比賽結算圖辨識",
            logger=logger,
            final_fallback_model=settings.final_fallback_model,
        )
        return parse_vision_score_json(getattr(resp, "text", "") or "")
    except Exception as exc:
        if logger:
            logger.warning(f"⚠️ 比賽結算圖 AI 辨識失敗（將轉為人工核分）：{exc}")
        return {"score": None, "confidence": "low", "stage_hint": "", "note": "AI 讀圖暫時無法辨識，請管理員手動輸入分數"}
