"""SQLite state for the opt-in Japanese daily learning track."""

import json
import re
import unicodedata
from datetime import date, datetime, timedelta

from engines.assistant_db import TZ_TAIPEI as TZ_TAIPEI
from engines.assistant_db import get_conn
from engines.flashcard_daily import ADVANCED_JP_WORDS, DAILY_JP_LESSONS

LEVELS = ("全部", "N5", "N4", "N3", "N2", "N1")
INTERVALS = (1, 3, 7, 14, 30)
TOPICS = {
    "全部": None,
    "生活": frozenset("木漏れ日 気分転換 のんびり もったいない そろそろ お気に入り 桜 猫 勉強 天気 朝ご飯 時計 買い物 音楽 散歩 電車".split()),
    "人際": frozenset("お疲れ様 お大事に 約束 相変わらず 懐かしい ほっとする 友達 ありがとう 乾杯 笑顔 好き 幸せ 家族 おやすみ".split()),
}


def init_learning_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS jp_learning_channels (
            channel_id INTEGER PRIMARY KEY,
            enabled INTEGER NOT NULL,
            push_time TEXT NOT NULL,
            level TEXT NOT NULL,
            repeat_days INTEGER NOT NULL,
            ai_enabled INTEGER NOT NULL,
            revision INTEGER NOT NULL,
            new_count INTEGER NOT NULL DEFAULT 1,
            review_count INTEGER NOT NULL DEFAULT 1,
            grammar INTEGER NOT NULL DEFAULT 0,
            topic TEXT NOT NULL DEFAULT '全部'
        );
        CREATE TABLE IF NOT EXISTS jp_learning_daily (
            channel_id INTEGER NOT NULL,
            day TEXT NOT NULL,
            state TEXT NOT NULL,
            message_id INTEGER UNIQUE,
            PRIMARY KEY (channel_id, day)
        );
        CREATE TABLE IF NOT EXISTS jp_learning_words (
            channel_id INTEGER NOT NULL,
            day TEXT NOT NULL,
            word_key TEXT NOT NULL,
            lesson TEXT NOT NULL,
            category TEXT NOT NULL,
            PRIMARY KEY (channel_id, day, word_key),
            FOREIGN KEY (channel_id, day) REFERENCES jp_learning_daily(channel_id, day) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS jp_learning_words_word
            ON jp_learning_words(channel_id, word_key, day);
        CREATE TABLE IF NOT EXISTS jp_learning_members (
            channel_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            active INTEGER NOT NULL,
            level TEXT NOT NULL DEFAULT '全部',
            topic TEXT NOT NULL DEFAULT '全部',
            PRIMARY KEY (channel_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS jp_learning_progress (
            channel_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            word_key TEXT NOT NULL,
            lesson TEXT NOT NULL,
            saved_at TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            box INTEGER NOT NULL DEFAULT 1,
            due_day TEXT,
            PRIMARY KEY (channel_id, user_id, word_key)
        );
        CREATE TABLE IF NOT EXISTS jp_learning_reviews (
            channel_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            word_key TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            reviewed_at TEXT NOT NULL,
            remembered INTEGER NOT NULL,
            PRIMARY KEY (channel_id, user_id, word_key, attempt)
        );
        CREATE INDEX IF NOT EXISTS jp_learning_reviews_by_time
            ON jp_learning_reviews(channel_id, user_id, reviewed_at);
        CREATE TABLE IF NOT EXISTS jp_learning_ai_words (
            channel_id INTEGER NOT NULL,
            word_key TEXT NOT NULL,
            lesson TEXT NOT NULL,
            PRIMARY KEY (channel_id, word_key)
        );
    """)


def get_schedule(channel_id):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM jp_learning_channels WHERE channel_id = ?", (channel_id,)
        ).fetchone()
    return dict(row) if row else {
        "channel_id": channel_id, "enabled": 0, "push_time": "09:00",
        "level": "全部", "repeat_days": 7, "ai_enabled": 0, "revision": 0,
        "new_count": 1, "review_count": 1, "grammar": 0, "topic": "全部",
    }


def save_schedule(channel_id, *, enabled, push_time, level, repeat_days, ai_enabled):
    normalized_time = datetime.strptime(push_time, "%H:%M").strftime("%H:%M")
    if level not in LEVELS or not 2 <= repeat_days <= 365:
        raise ValueError("請輸入全部或 N1 至 N5，重現間隔須介於 2 至 365 天。")
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO jp_learning_channels
                (channel_id, enabled, push_time, level, repeat_days, ai_enabled, revision)
            VALUES (?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(channel_id) DO UPDATE SET enabled=excluded.enabled,
                push_time=excluded.push_time, level=excluded.level, repeat_days=excluded.repeat_days,
                ai_enabled=excluded.ai_enabled, revision=jp_learning_channels.revision + 1
        """, (channel_id, int(enabled), normalized_time, level, repeat_days, int(ai_enabled)))
        conn.execute(
            "DELETE FROM jp_learning_daily WHERE channel_id=? AND state='planned'", (channel_id,)
        )


def save_content_settings(channel_id, *, new_count, review_count, grammar, topic):
    if not 1 <= new_count <= 3 or not 0 <= review_count <= 2 or topic not in TOPICS:
        raise ValueError("新詞需 1–3、回顧需 0–2，主題需全部、生活或人際。")
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO jp_learning_channels
                (channel_id, enabled, push_time, level, repeat_days, ai_enabled,
                 revision, new_count, review_count, grammar, topic)
            VALUES (?, 0, '09:00', '全部', 7, 0, 1, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET new_count=excluded.new_count,
                review_count=excluded.review_count, grammar=excluded.grammar, topic=excluded.topic,
                revision=jp_learning_channels.revision + 1
        """, (channel_id, new_count, review_count, int(grammar), topic))
        conn.execute("DELETE FROM jp_learning_daily WHERE channel_id=? AND state='planned'", (channel_id,))


def list_schedules():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM jp_learning_channels WHERE enabled=1 ORDER BY channel_id")
        return [dict(row) for row in rows]


def _word_key(lesson):
    return unicodedata.normalize("NFKC", lesson["front"]).strip()


def _curated_candidates(conn):
    candidates = {
        _word_key(lesson): lesson for lesson in DAILY_JP_LESSONS
    }
    candidates.update({_word_key(lesson): lesson for lesson in ADVANCED_JP_WORDS})
    # The curated N5 starter deck provides additional candidates at beginner level.
    rows = conn.execute("""
        SELECT c.front, c.reading, c.back AS meaning, c.example_jp, c.example_zh, c.notes AS tip
        FROM flashcard_cards c JOIN flashcard_decks d ON d.id=c.deck_id
        WHERE d.name='🌸 JLPT N5 基礎高頻生活單字' AND d.created_by='System'
        ORDER BY c.id LIMIT 25
    """)
    for row in rows:
        lesson = dict(row, kind="單字", level="N5")
        candidates.setdefault(_word_key(lesson), lesson)
    return candidates


def _topic_matches(lesson, topic):
    return topic == "全部" or lesson.get("topic") == topic or _word_key(lesson) in TOPICS[topic]


def _select_lessons(conn, cfg, day, reservations, recent_messages=()):
    level = cfg["level"]
    channel_id = cfg["channel_id"]
    candidates = _curated_candidates(conn)
    recent_text = unicodedata.normalize("NFKC", "\n".join(recent_messages))
    recent_matches = {key for key in candidates if len(key) >= 2 and key in recent_text}
    if cfg["ai_enabled"]:
        rows = conn.execute("SELECT word_key, lesson FROM jp_learning_ai_words WHERE channel_id=?", (channel_id,))
        for row in rows:
            candidates.setdefault(row["word_key"], json.loads(row["lesson"]))
    preferences = conn.execute("""
        SELECT level, topic, COUNT(*) AS weight FROM jp_learning_members
        WHERE channel_id=? AND active=1 GROUP BY level, topic
    """, (channel_id,)).fetchall()
    weak_items = {
        row["word_key"]: row["missed"] for row in conn.execute("""
            SELECT r.word_key, COUNT(*) AS missed FROM jp_learning_reviews r
            JOIN jp_learning_members m USING (channel_id, user_id)
            WHERE r.channel_id=? AND m.active=1 AND r.remembered=0 AND r.reviewed_at>=?
            GROUP BY r.word_key
        """, (channel_id, (day - timedelta(days=28)).isoformat()))
    }
    history = {}
    blocked = set()
    for when, word_key in reservations:
        if abs((when - day).days) < cfg["repeat_days"]:
            blocked.add(word_key)
        if when < day:
            history[word_key] = max(when, history.get(word_key, date.min))
    words, grammar = [], []
    def priority(key):
        lesson = candidates[key]
        preference = sum(
            row["weight"] for row in preferences
            if (row["level"] == "全部" or row["level"] == lesson["level"])
            and _topic_matches(lesson, row["topic"])
        )
        return (
            -min(weak_items.get(key, 0), 5), key not in recent_matches, -preference,
            bool(lesson.get("ai_word")), history.get(key, date.min), key,
        )

    for key in sorted(candidates.keys() - blocked, key=priority):
        lesson = candidates[key]
        if level != "全部" and lesson["level"] != level:
            continue
        if lesson["kind"] == "文法":
            grammar.append(lesson)
        elif _topic_matches(lesson, cfg["topic"]):
            words.append(lesson)
    new = [word for word in words if _word_key(word) not in history][:cfg["new_count"]]
    review = [word for word in words if _word_key(word) in history][:cfg["review_count"]]
    valid = [dict(word, category="new") for word in new]
    valid.extend(dict(word, category="review") for word in review)
    if cfg["grammar"]:
        valid.extend(dict(rule, category="grammar") for rule in grammar[:1])
    return valid


def needs_daily(channel_id, day):
    with get_conn() as conn:
        return conn.execute("""
            SELECT 1 FROM jp_learning_daily WHERE channel_id=? AND day=? AND state<>'planned'
        """, (channel_id, day.isoformat())).fetchone() is None


def generation_seed(cfg):
    """Supply a bounded exclusion list composed of dictionary entries only."""
    channel_id = cfg["channel_id"]
    with get_conn() as conn:
        known = _curated_candidates(conn)
        rows = conn.execute("""
            SELECT w.word_key FROM jp_learning_words w JOIN jp_learning_daily d USING (channel_id, day)
            WHERE w.channel_id=? AND d.state='sent' ORDER BY w.day DESC LIMIT 32
        """, (channel_id,))
        recently_used = {row["word_key"] for row in rows}
        rows = conn.execute("SELECT word_key, lesson FROM jp_learning_ai_words WHERE channel_id=?", (channel_id,))
        generated = {row["word_key"]: json.loads(row["lesson"]) for row in rows}
        never_published = {
            key for key, item in generated.items()
            if (cfg["level"] == "全部" or cfg["level"] == item["level"])
            and _topic_matches(item, cfg["topic"])
        } - {row[0] for row in conn.execute(
            "SELECT DISTINCT word_key FROM jp_learning_words WHERE channel_id=?", (channel_id,)
        )}
    return len(never_published), sorted(recently_used | set(generated) | set(known))[-100:]


def _reservations(conn, channel_id, since=None):
    rows = conn.execute("""
        SELECT w.day, w.word_key FROM jp_learning_words w
        JOIN jp_learning_daily d USING (channel_id, day)
        WHERE w.channel_id=? AND (d.state<>'planned' OR w.day>=?)
    """, (channel_id, (since or date.min).isoformat()))
    return [(date.fromisoformat(row["day"]), row["word_key"]) for row in rows]


def get_missing_plans(cfg, today):
    """Choose up to three future lessons, including today's fallback in the rotation."""
    channel_id = cfg["channel_id"]
    with get_conn() as conn:
        reservations = _reservations(conn, channel_id, today)
        planned_days = {when for when, _ in reservations}
        result = {}
        for offset in range(4):
            day = today + timedelta(days=offset)
            if day in planned_days:
                continue
            lessons = _select_lessons(conn, cfg, day, reservations)
            if lessons:
                reservations.extend((day, _word_key(lesson)) for lesson in lessons)
                if offset:
                    result[day] = lessons
        return result


def _insert_day(conn, channel_id, day, state, lessons):
    day_text = day.isoformat()
    conn.execute("INSERT INTO jp_learning_daily VALUES (?, ?, ?, NULL)", (channel_id, day_text, state))
    conn.executemany("INSERT INTO jp_learning_words VALUES (?, ?, ?, ?, ?)", [
        (channel_id, day_text, _word_key(lesson), json.dumps(lesson, ensure_ascii=False), lesson["category"])
        for lesson in lessons
    ])


def apply_example_response(plans, raw):
    """Replace only examples whose shape and target word match the curated lesson."""
    try:
        results = json.loads(raw)
    except (TypeError, ValueError):
        results = []
    if not isinstance(results, list):
        results = []
    by_id = {row["id"]: row for row in results if isinstance(row, dict) and isinstance(row.get("id"), str)}
    prepared = {}
    for day, lessons in plans.items():
        prepared[day] = []
        for index, lesson in enumerate(lessons):
            row = by_id.get(f"{day}:{index}", {})
            jp, zh = row.get("example_jp"), row.get("example_zh")
            if (
                lesson["category"] != "grammar"
                and isinstance(jp, str) and isinstance(zh, str)
                and 2 <= len(jp) <= 160 and 2 <= len(zh) <= 160
                and lesson["front"] in jp and re.search(r"[\u3041-\u30ff]", jp)
                and re.search(r"[\u3400-\u9fff]", zh)
                and all(not re.search(r"[<>@/\\`\r\n]", sentence) for sentence in (jp, zh))
            ):
                lesson = dict(lesson, example_jp=jp, example_zh=zh, ai_example=True)
            prepared[day].append(lesson)
    return prepared


def store_generated_words(cfg, raw):
    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        return
    if not isinstance(rows, list):
        return
    normalized = []
    for row in rows[:32]:
        if not isinstance(row, dict) or row.get("kind") != "word":
            continue
        limits = {"front": 24, "reading": 30, "meaning": 80, "example_jp": 160, "example_zh": 160}
        if any(not isinstance(row.get(key), str) or not 1 <= len(row[key].strip()) <= limit
               for key, limit in limits.items()):
            continue
        item = {key: unicodedata.normalize("NFKC", row[key]).strip() for key in limits}
        level, topic = row.get("level"), row.get("topic")
        if level not in LEVELS[1:] or (cfg["level"] != "全部" and cfg["level"] != level):
            continue
        if not isinstance(topic, str) or topic not in ("生活", "人際") or cfg["topic"] not in ("全部", topic):
            continue
        if not re.fullmatch(r"[ぁ-ヿ一-龯々〆ー]+", item["front"]) or not re.fullmatch(r"[ぁ-ゖー]+", item["reading"]):
            continue
        if not all(re.search(r"[\u3400-\u9fff]", item[key]) for key in ("meaning", "example_zh")):
            continue
        if item["front"] not in item["example_jp"] or not re.search(r"[ぁ-ヿ]", item["example_jp"]):
            continue
        if any(re.search(r"[<>@/\\`\r\n]", value) for value in item.values()):
            continue
        normalized.append(dict(item, kind="單字", level=level, topic=topic, ai_word=True))
        if len(normalized) == 5:
            break
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute("""
            SELECT 1 FROM jp_learning_channels
            WHERE channel_id=? AND enabled=1 AND ai_enabled=1 AND revision=?
        """, (cfg["channel_id"], cfg["revision"])).fetchone()
        if active:
            curated = _curated_candidates(conn)
            conn.executemany("INSERT OR IGNORE INTO jp_learning_ai_words VALUES (?, ?, ?)", [
                (cfg["channel_id"], _word_key(item), json.dumps(item, ensure_ascii=False))
                for item in normalized if _word_key(item) not in curated
            ])


def store_plans(cfg, plans, today):
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute("""
            SELECT 1 FROM jp_learning_channels
            WHERE channel_id=? AND enabled=1 AND ai_enabled=1 AND revision=?
        """, (cfg["channel_id"], cfg["revision"])).fetchone()
        if not active:
            return
        conn.execute(
            "DELETE FROM jp_learning_daily WHERE channel_id=? AND state='planned' AND day<?",
            (cfg["channel_id"], today.isoformat()),
        )
        reservations = _reservations(conn, cfg["channel_id"])
        for day, lessons in plans.items():
            if day < today or any(when == day for when, _ in reservations):
                continue
            blocked = {key for when, key in reservations if abs((when - day).days) < cfg["repeat_days"]}
            if any(_word_key(lesson) in blocked for lesson in lessons):
                continue
            _insert_day(conn, cfg["channel_id"], day, "planned", lessons)
            reservations.extend((day, _word_key(lesson)) for lesson in lessons)


def _load_day(conn, channel_id, day):
    rows = conn.execute(
        "SELECT lesson FROM jp_learning_words WHERE channel_id=? AND day=? ORDER BY rowid",
        (channel_id, day.isoformat()),
    )
    return [json.loads(row["lesson"]) for row in rows]


def claim_daily_lesson(channel_id, day, recent_messages=()):
    """Reserve at most one Discord publication for the day across scheduler instances."""
    day_text = day.isoformat()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cfg = conn.execute(
            "SELECT * FROM jp_learning_channels WHERE channel_id=? AND enabled=1", (channel_id,)
        ).fetchone()
        if not cfg:
            return None
        conn.execute("DELETE FROM jp_learning_daily WHERE channel_id=? AND state='planned' AND day<?",
                     (channel_id, day_text))
        row = conn.execute(
            "SELECT state FROM jp_learning_daily WHERE channel_id=? AND day=?", (channel_id, day_text)
        ).fetchone()
        if row:
            if row["state"] != "planned":
                return None
            prepared = {_word_key(lesson): lesson for lesson in _load_day(conn, channel_id, day)}
            conn.execute("DELETE FROM jp_learning_daily WHERE channel_id=? AND day=?", (channel_id, day_text))
        else:
            prepared = {}
        reservations = _reservations(conn, channel_id)
        # Retain the prepared order and examples when the planned category still fits today's history.
        chosen = _select_lessons(conn, cfg, day, reservations, recent_messages)
        lessons = [dict(prepared.get(_word_key(lesson), lesson), category=lesson["category"]) for lesson in chosen]
        if lessons:
            _insert_day(conn, channel_id, day, "claimed", lessons)
        return lessons


def finish_daily(channel_id, day, message_id):
    with get_conn() as conn:
        conn.execute("""
            UPDATE jp_learning_daily SET state='sent', message_id=?
            WHERE channel_id=? AND day=? AND state='claimed'
        """, (message_id, channel_id, day.isoformat()))


def release_daily(channel_id, day):
    with get_conn() as conn:
        conn.execute("UPDATE jp_learning_daily SET state='planned' WHERE channel_id=? AND day=? AND state='claimed'",
                     (channel_id, day.isoformat()))


def set_membership(channel_id, user_id, active):
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO jp_learning_members(channel_id, user_id, active) VALUES (?, ?, ?)
            ON CONFLICT(channel_id, user_id) DO UPDATE SET active=excluded.active
        """, (channel_id, user_id, int(active)))


def get_preferences(channel_id, user_id):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT level, topic FROM jp_learning_members WHERE channel_id=? AND user_id=?",
            (channel_id, user_id),
        ).fetchone()
    return dict(row) if row else {"level": "全部", "topic": "全部"}


def set_preferences(channel_id, user_id, level, topic):
    if level not in LEVELS or topic not in TOPICS:
        raise ValueError("偏好須為 N1–N5 或全部，主題須為全部、生活或人際。")
    with get_conn() as conn:
        updated = conn.execute("""
            UPDATE jp_learning_members SET level=?, topic=?
            WHERE channel_id=? AND user_id=? AND active=1
        """, (level, topic, channel_id, user_id))
        return bool(updated.rowcount)


def _active(conn, channel_id, user_id):
    return bool(conn.execute("""
        SELECT 1 FROM jp_learning_members WHERE channel_id=? AND user_id=? AND active=1
    """, (channel_id, user_id)).fetchone())


def is_member(channel_id, user_id):
    with get_conn() as conn:
        return _active(conn, channel_id, user_id)


def get_publication_cards(channel_id, user_id, message_id):
    with get_conn() as conn:
        if not _active(conn, channel_id, user_id):
            return []
        rows = conn.execute("""
            SELECT w.word_key, w.lesson, COALESCE(p.attempts, 0) AS attempts, p.due_day, p.saved_at
            FROM jp_learning_daily d JOIN jp_learning_words w USING (channel_id, day)
            LEFT JOIN jp_learning_progress p
            ON p.channel_id=d.channel_id AND p.word_key=w.word_key AND p.user_id=?
            WHERE d.channel_id=? AND d.message_id=? AND d.state='sent'
            ORDER BY w.rowid
        """, (user_id, channel_id, message_id))
        return [dict(row, lesson=json.loads(row["lesson"])) for row in rows]


def get_study_card(channel_id, user_id, today):
    with get_conn() as conn:
        if not _active(conn, channel_id, user_id):
            return None
        row = conn.execute("""
            SELECT word_key, lesson, attempts, due_day, saved_at FROM jp_learning_progress
            WHERE channel_id=? AND user_id=? AND due_day<=?
            ORDER BY due_day, box, word_key LIMIT 1
        """, (channel_id, user_id, today.isoformat())).fetchone()
        if row:
            return dict(row, lesson=json.loads(row["lesson"]))
    return None


def save_word(channel_id, user_id, card, now):
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not _active(conn, channel_id, user_id):
            return False
        conn.execute("""
            INSERT INTO jp_learning_progress(channel_id, user_id, word_key, lesson, saved_at, due_day)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id, user_id, word_key)
            DO UPDATE SET saved_at=COALESCE(jp_learning_progress.saved_at, excluded.saved_at)
        """, (channel_id, user_id, card["word_key"], json.dumps(card["lesson"], ensure_ascii=False),
              now.isoformat(timespec="seconds"), now.date().isoformat()))
        return True


def record_rating(channel_id, user_id, card, remembered, now):
    day = now.date()
    key = card["word_key"]
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not _active(conn, channel_id, user_id):
            return None
        row = conn.execute("""
            SELECT attempts, box, due_day FROM jp_learning_progress
            WHERE channel_id=? AND user_id=? AND word_key=?
        """, (channel_id, user_id, key)).fetchone()
        attempts = row["attempts"] if row else 0
        if attempts != card["attempts"] or (row and row["due_day"] > day.isoformat()):
            return None
        box = row["box"] if row else 1
        box = min(5, box + 1) if remembered else max(1, box - 1)
        due = (day + timedelta(days=INTERVALS[box - 1])).isoformat()
        conn.execute("""
            INSERT INTO jp_learning_progress(channel_id, user_id, word_key, lesson, attempts, box, due_day)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id, user_id, word_key) DO UPDATE SET
                attempts=excluded.attempts, box=excluded.box, due_day=excluded.due_day
        """, (channel_id, user_id, key, json.dumps(card["lesson"], ensure_ascii=False), attempts + 1, box, due))
        conn.execute("INSERT INTO jp_learning_reviews VALUES (?, ?, ?, ?, ?, ?)",
                     (channel_id, user_id, key, attempts + 1, now.isoformat(timespec="seconds"), int(remembered)))
        return due


def get_summary(channel_id, user_id, week_start):
    end = week_start + timedelta(days=7)
    bounds = (week_start.isoformat(), end.isoformat())
    with get_conn() as conn:
        public = conn.execute("""
            SELECT COUNT(DISTINCT d.day) AS posts,
                   COUNT(CASE WHEN w.category='new' THEN 1 END) AS first_posts,
                   COUNT(CASE WHEN w.category='review' THEN 1 END) AS repeats,
                   COUNT(CASE WHEN w.category='grammar' THEN 1 END) AS grammar
            FROM jp_learning_daily d JOIN jp_learning_words w USING (channel_id, day)
            WHERE d.channel_id=? AND d.state='sent' AND d.day>=? AND d.day<?
        """, (channel_id, *bounds)).fetchone()
        progress = conn.execute("""
            SELECT COUNT(CASE WHEN attempts>0 THEN 1 END) AS learned,
                   COUNT(CASE WHEN saved_at IS NOT NULL THEN 1 END) AS saved,
                   COUNT(CASE WHEN saved_at>=? AND saved_at<? THEN 1 END) AS saved_this_week
            FROM jp_learning_progress WHERE channel_id=? AND user_id=?
        """, (*bounds, channel_id, user_id)).fetchone()
        reviews = conn.execute("""
            SELECT COUNT(*) AS reviews, COALESCE(SUM(remembered), 0) AS correct,
                   COUNT(CASE WHEN attempt=1 THEN 1 END) AS new_learned
            FROM jp_learning_reviews WHERE channel_id=? AND user_id=?
            AND reviewed_at>=? AND reviewed_at<?
        """, (channel_id, user_id, *bounds)).fetchone()
        weak = conn.execute("""
            SELECT p.lesson, SUM(1-r.remembered) AS missed
            FROM jp_learning_reviews r JOIN jp_learning_progress p USING (channel_id, user_id, word_key)
            WHERE r.channel_id=? AND r.user_id=? AND r.reviewed_at>=? AND r.reviewed_at<?
            GROUP BY r.word_key HAVING missed>0 ORDER BY missed DESC, r.word_key LIMIT 3
        """, (channel_id, user_id, *bounds))
        return dict(public) | dict(progress) | dict(reviews) | {
            "weak": [json.loads(row["lesson"])["front"] for row in weak],
        }


def get_history(channel_id, user_id):
    with get_conn() as conn:
        posts = conn.execute("""
            SELECT d.day, w.lesson FROM jp_learning_daily d JOIN jp_learning_words w USING (channel_id, day)
            WHERE d.channel_id=? AND d.state='sent' ORDER BY d.day DESC, w.rowid LIMIT 8
        """, (channel_id,)).fetchall()
        saved = conn.execute("""
            SELECT saved_at, lesson FROM jp_learning_progress WHERE channel_id=? AND user_id=?
            AND saved_at IS NOT NULL ORDER BY saved_at DESC, word_key LIMIT 8
        """, (channel_id, user_id)).fetchall()
        reviews = conn.execute("""
            SELECT r.reviewed_at, r.remembered, p.lesson FROM jp_learning_reviews r
            JOIN jp_learning_progress p USING (channel_id, user_id, word_key)
            WHERE r.channel_id=? AND r.user_id=? ORDER BY r.reviewed_at DESC, r.word_key LIMIT 8
        """, (channel_id, user_id)).fetchall()
    return posts, saved, reviews
