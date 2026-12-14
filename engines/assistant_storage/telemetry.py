"""Telemetry CRUD for LLM usage/fallbacks/tokens and Wiki query misses."""

from datetime import datetime, timedelta
from typing import Optional


def record_llm_telemetry(
    *,
    model_name: str,
    context_label: str = "AI",
    outcome: str = "success",
    fallback_triggered: bool = False,
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    latency_ms: int = 0,
) -> None:
    """Best-effort daily aggregate telemetry for Gemini calls; never raises into caller."""
    try:
        import engines.assistant_db as _db

        _db.init_db()
        date_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d")
        clean_model = str(model_name or "unknown").strip()[:100] or "unknown"
        clean_ctx = str(context_label or "AI").strip()[:60] or "AI"
        out_l = str(outcome or "").strip().lower()

        is_success = 1 if out_l == "success" else 0
        is_fallback = 1 if fallback_triggered else 0
        e429 = 1 if out_l == "429" else 0
        e503 = 1 if out_l == "503" else 0
        e404 = 1 if out_l == "404" else 0
        etimeout = 1 if out_l == "timeout" else 0
        eother = 1 if out_l not in ("success", "429", "503", "404", "timeout") else 0

        p_tok = max(0, int(prompt_tokens or 0))
        o_tok = max(0, int(output_tokens or 0))
        t_tok = max(0, int(total_tokens or 0))
        lat = max(0, int(latency_ms or 0))

        with _db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO llm_telemetry_daily (
                    date_str, model_name, context_label,
                    calls, successes, fallbacks,
                    err_429, err_503, err_404, err_timeout, err_other,
                    prompt_tokens, output_tokens, total_tokens, total_latency_ms
                )
                VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date_str, model_name, context_label) DO UPDATE SET
                    calls = calls + 1,
                    successes = successes + excluded.successes,
                    fallbacks = fallbacks + excluded.fallbacks,
                    err_429 = err_429 + excluded.err_429,
                    err_503 = err_503 + excluded.err_503,
                    err_404 = err_404 + excluded.err_404,
                    err_timeout = err_timeout + excluded.err_timeout,
                    err_other = err_other + excluded.err_other,
                    prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                    output_tokens = output_tokens + excluded.output_tokens,
                    total_tokens = total_tokens + excluded.total_tokens,
                    total_latency_ms = total_latency_ms + excluded.total_latency_ms
                """,
                (
                    date_str,
                    clean_model,
                    clean_ctx,
                    is_success,
                    is_fallback,
                    e429,
                    e503,
                    e404,
                    etimeout,
                    eother,
                    p_tok,
                    o_tok,
                    t_tok,
                    lat,
                ),
            )
            conn.commit()
    except Exception:
        return


def record_wiki_miss(query_text: str, source: str = "auto_rag") -> None:
    """Best-effort recorder for domain/interactive Wiki misses (capped query length)."""
    try:
        clean = " ".join(str(query_text or "").split()).strip()
        if not clean or len(clean) > 200:
            clean = clean[:200]
        if len(clean) < 2:
            return
        query_norm = clean.lower()[:120]
        import engines.assistant_db as _db

        _db.init_db()
        now_str = datetime.now(_db.TZ_TAIPEI).strftime("%Y-%m-%d %H:%M:%S")
        clean_src = str(source or "auto_rag").strip()[:32] or "auto_rag"
        with _db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO wiki_miss_telemetry (query_norm, sample_query, source, miss_count, last_seen)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(query_norm) DO UPDATE SET
                    miss_count = miss_count + 1,
                    sample_query = excluded.sample_query,
                    source = excluded.source,
                    last_seen = excluded.last_seen
                """,
                (query_norm, clean[:120], clean_src, now_str),
            )
            conn.commit()
    except Exception:
        return


def get_llm_telemetry_summary(days: int = 7) -> dict:
    """Return aggregated LLM call/fallback/error/token/latency summary over recent days."""
    import engines.assistant_db as _db

    _db.init_db()
    safe_days = max(1, min(90, int(days or 7)))
    cutoff_date = (datetime.now(_db.TZ_TAIPEI) - timedelta(days=safe_days - 1)).strftime("%Y-%m-%d")

    with _db.get_conn() as conn:
        totals_row = conn.execute(
            """
            SELECT
                COALESCE(SUM(calls), 0) AS calls,
                COALESCE(SUM(successes), 0) AS successes,
                COALESCE(SUM(fallbacks), 0) AS fallbacks,
                COALESCE(SUM(err_429), 0) AS err_429,
                COALESCE(SUM(err_503), 0) AS err_503,
                COALESCE(SUM(err_404), 0) AS err_404,
                COALESCE(SUM(err_timeout), 0) AS err_timeout,
                COALESCE(SUM(err_other), 0) AS err_other,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(total_latency_ms), 0) AS total_latency_ms
            FROM llm_telemetry_daily
            WHERE date_str >= ?
            """,
            (cutoff_date,),
        ).fetchone()
        by_model_rows = conn.execute(
            """
            SELECT
                model_name,
                SUM(calls) AS calls,
                SUM(successes) AS successes,
                SUM(fallbacks) AS fallbacks,
                SUM(err_429) AS err_429,
                SUM(err_503) AS err_503,
                SUM(err_404) AS err_404,
                SUM(err_timeout) AS err_timeout,
                SUM(err_other) AS err_other,
                SUM(total_tokens) AS total_tokens,
                SUM(total_latency_ms) AS total_latency_ms
            FROM llm_telemetry_daily
            WHERE date_str >= ?
            GROUP BY model_name
            ORDER BY calls DESC, model_name ASC
            """,
            (cutoff_date,),
        ).fetchall()

    totals = dict(totals_row) if totals_row else {}
    by_model = []
    for row in by_model_rows:
        item = dict(row)
        calls = int(item.get("calls") or 0)
        item["avg_latency_ms"] = round((int(item.get("total_latency_ms") or 0) / calls), 1) if calls else 0.0
        by_model.append(item)

    total_calls = int(totals.get("calls") or 0)
    totals["avg_latency_ms"] = (
        round((int(totals.get("total_latency_ms") or 0) / total_calls), 1) if total_calls else 0.0
    )
    totals["days"] = safe_days
    totals["by_model"] = by_model
    return totals


def get_wiki_miss_top(limit: int = 10) -> list[dict]:
    """Return top missed Wiki query strings sorted by frequency."""
    import engines.assistant_db as _db

    _db.init_db()
    safe_limit = max(1, min(50, int(limit or 10)))
    with _db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT query_norm, sample_query, source, miss_count, last_seen
            FROM wiki_miss_telemetry
            ORDER BY miss_count DESC, last_seen DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_telemetry_stats() -> tuple[int, int]:
    """Clear both LLM telemetry and Wiki miss telemetry tables."""
    import engines.assistant_db as _db

    _db.init_db()
    with _db.get_conn() as conn:
        c1 = conn.execute("DELETE FROM llm_telemetry_daily")
        c2 = conn.execute("DELETE FROM wiki_miss_telemetry")
        conn.commit()
        return max(0, int(c1.rowcount or 0)), max(0, int(c2.rowcount or 0))
