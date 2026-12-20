"""Pending interactive card flushers (boardgames, life-sim, RPG checks) and wiki image dispatch."""

from __future__ import annotations

import asyncio
import io
import logging
import re
import sys
from pathlib import Path
from typing import Any, Optional

import discord

from core.config import truncate_embed_text
from core.llm_client import has_visible_text
from engines import boardgame_engine, game_wiki_engine, lifesim_engine


def _is_positive_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def build_safe_reply_reference(reply_to: Any, destination: Any) -> Optional[discord.MessageReference]:
    """Build a safe same-channel MessageReference (fail_if_not_exists=False) or None."""
    if reply_to is None or destination is None:
        return None
    last = getattr(reply_to, "_last", None)
    msg = last if last is not None else reply_to
    msg_id = getattr(msg, "id", None)
    msg_ch = getattr(msg, "channel", None)
    msg_cid = getattr(msg_ch, "id", None)
    dest_cid = getattr(destination, "id", None)

    if not (_is_positive_int(msg_id) and _is_positive_int(msg_cid) and _is_positive_int(dest_cid)):
        return None
    if msg_cid != dest_cid:
        return None

    raw_gid = getattr(getattr(msg, "guild", None), "id", None)
    if not _is_positive_int(raw_gid):
        raw_gid = getattr(getattr(destination, "guild", None), "id", None)
    guild_id = raw_gid if _is_positive_int(raw_gid) else None

    return discord.MessageReference(
        message_id=msg_id,
        channel_id=msg_cid,
        guild_id=guild_id,
        fail_if_not_exists=False,
    )


def build_reply_send_kwargs(reply_to: Any, destination: Any) -> dict[str, Any]:
    """Return {'reference': ref, 'mention_author': False} when safe, else {}."""
    ref = build_safe_reply_reference(reply_to, destination)
    if ref is None:
        return {}
    return {"reference": ref, "mention_author": False}


async def send_split_messages(
    destination: discord.abc.Messageable,
    text: str,
    *,
    timeout: float = 30.0,
    reply_to: Any = None,
) -> int:
    """防止超過 Discord 單則訊息 2000 字元限制，自動切分段落並濾除空白區塊送出。"""
    cleaned = (text or "").strip()
    if not has_visible_text(cleaned):
        raise ValueError("回覆內容為空白，無法發送至 Discord。")

    max_len = 1900
    if len(cleaned) <= max_len:
        reply_kw = build_reply_send_kwargs(reply_to, destination)
        await asyncio.wait_for(destination.send(cleaned, **reply_kw), timeout=timeout)
        return 1

    lines = cleaned.split("\n")
    chunk = ""
    sent_count = 0
    for line in lines:
        if len(chunk) + len(line) + 1 > max_len:
            piece = chunk.strip()
            if has_visible_text(piece):
                reply_kw = build_reply_send_kwargs(reply_to, destination) if sent_count == 0 else {}
                await asyncio.wait_for(destination.send(piece, **reply_kw), timeout=timeout)
                sent_count += 1
            chunk = ""
            while len(line) > max_len:
                sub_piece = line[:max_len].strip()
                if has_visible_text(sub_piece):
                    reply_kw = build_reply_send_kwargs(reply_to, destination) if sent_count == 0 else {}
                    await asyncio.wait_for(destination.send(sub_piece, **reply_kw), timeout=timeout)
                    sent_count += 1
                line = line[max_len:]
            chunk = line
        else:
            chunk = f"{chunk}\n{line}" if chunk else line

    tail = chunk.strip()
    if has_visible_text(tail):
        reply_kw = build_reply_send_kwargs(reply_to, destination) if sent_count == 0 else {}
        await asyncio.wait_for(destination.send(tail, **reply_kw), timeout=timeout)
        sent_count += 1

    if sent_count == 0:
        raise ValueError("切分後無可發送的非空白訊息內容。")
    return sent_count


def _strip_hallucinated_board_card_echo(text: str) -> str:
    """移除輕量模型偶爾誤複述的系統棋盤卡片文字（實際卡片與 PNG 由程式自動發送）。"""
    if not text:
        return ""
    cleaned = re.sub(r"\[棋盤卡片\][\s\S]*$", "", text).strip()
    card_line_re = re.compile(
        r"^(?:[⚫⚪♟️🔴🟡⭕👑🎲👉📌📊📜🧠]\s*)?"
        r"(?:(?:黑白棋|西洋棋|四子棋|五子棋)\s*\([^)]+\)\s*[—\-]|"
        r"(?:黑棋|白棋|紅方|黃方|白方|黑方)\s*[:：].*🆚|"
        r"目前輪到\s*[:：]|最新動態\s*[:：]|目前子數\s*[:：]|最近著法（第|"
        r"(?:LLM|我方)\s*\([^)]+\)\s*[⚫⚪♟️🔴🟡⭕:]?)"
    )
    kept_lines = [line for line in cleaned.splitlines() if not card_line_re.match(line.strip())]
    return "\n".join(kept_lines).strip()


def _resolve_split_fn():
    facade = sys.modules.get("core.chat_pipeline")
    if facade is not None and hasattr(facade, "send_split_messages"):
        return facade.send_split_messages
    return send_split_messages


async def _flush_pending_board_cards(
    bot: discord.Client,
    channel: discord.abc.Messageable,
    pending_updates: list,
    reply_text: str = "",
    logger: Optional[logging.Logger] = None,
    reply_to: Any = None,
) -> bool:
    """將自然語言工具呼叫產生的最新棋盤狀態與對話文字合併為單一 Discord 訊息發送。"""
    if not pending_updates:
        return False
    latest_items: dict[int, dict] = {}
    for item in pending_updates:
        if isinstance(item, dict):
            gid = item["game_id"]
            prev = latest_items.get(gid)
            latest_items[gid] = {
                "game_id": gid,
                "note": item.get("note", ""),
                "run_ai": bool(item.get("run_ai")) or (bool(prev.get("run_ai")) if prev else False),
            }
        else:
            gid, note = item
            latest_items[gid] = {"game_id": gid, "note": note, "run_ai": False}

    bg_cog = bot.get_cog("BoardGameCog") if hasattr(bot, "get_cog") else None
    if not bg_cog:
        return False

    cleaned_reply = _strip_hallucinated_board_card_echo(reply_text)
    sent_reply_with_card = False
    items_list = list(latest_items.items())
    split_fn = _resolve_split_fn()
    active_reply = reply_to

    for idx, (gid, info) in enumerate(items_list):
        try:
            game = await asyncio.to_thread(boardgame_engine.get_game_by_id, gid)
            if not game:
                continue
            card_note = info["note"]
            llm_thoughts = ""
            if info["run_ai"] and game["status"] == "active" and game["mode"] == "pve" and game["turn"] == 2:
                game, card_note, llm_thoughts = await bg_cog._run_pve_turn_if_needed(game, card_note)

            msg_parts = []
            if idx == 0 and cleaned_reply:
                msg_parts.append(cleaned_reply)
            if llm_thoughts:
                msg_parts.append(llm_thoughts)
            merged_content = "\n".join(msg_parts).strip()

            if merged_content and len(merged_content) > 1900:
                if active_reply is not None:
                    await split_fn(channel, merged_content, reply_to=active_reply)
                    active_reply = None
                else:
                    await split_fn(channel, merged_content)
                merged_content = ""

            card_kw: dict[str, Any] = {"last_note": card_note, "content_text": merged_content}
            if active_reply is not None:
                card_kw["reply_to"] = active_reply
            await bg_cog.send_game_card(channel, game, **card_kw)
            active_reply = None
            if idx == 0:
                sent_reply_with_card = True
        except Exception as e:
            if logger:
                logger.error(f"❌ 發送圖形棋盤卡失敗 (game_id={gid}): {e}", exc_info=True)
    return sent_reply_with_card


async def _flush_pending_lifesim_cards(
    bot: discord.Client,
    channel: discord.abc.Messageable,
    pending_updates: list[dict],
    reply_text: str = "",
    logger: Optional[logging.Logger] = None,
    reply_to: Any = None,
) -> bool:
    """將自然語言觸發的《80億分之1》人生卡片（含非同步 LLM 劇情/自訂判定）與回覆合併發送。"""
    if not pending_updates:
        return False
    life_cog = bot.get_cog("LifeSimCog") if hasattr(bot, "get_cog") else None
    if not life_cog:
        return False

    latest_by_run: dict[int, dict] = {}
    for item in pending_updates:
        rid = item.get("run_id")
        if not rid:
            continue
        prev = latest_by_run.get(rid) or {}
        latest_by_run[rid] = {
            "run_id": rid,
            "note": item.get("note") or prev.get("note", ""),
            "include_birth_cert": bool(item.get("include_birth_cert")) or bool(prev.get("include_birth_cert")),
            "custom_decision": item.get("custom_decision") or prev.get("custom_decision", ""),
            "needs_llm_next": bool(item.get("needs_llm_next")) or bool(prev.get("needs_llm_next")),
        }

    cleaned_reply = _strip_hallucinated_board_card_echo(reply_text)
    sent_reply_with_card = False
    items_list = list(latest_by_run.items())
    split_fn = _resolve_split_fn()
    active_reply = reply_to

    for idx, (rid, info) in enumerate(items_list):
        try:
            run = await asyncio.to_thread(lifesim_engine.get_life_run_by_id, rid)
            if not run:
                continue
            note = info["note"]
            if info["custom_decision"] and run["status"] == "active":
                outcome, deltas = await life_cog.evaluate_llm_custom_choice(run, info["custom_decision"])
                run, note = await asyncio.to_thread(
                    lifesim_engine.resolve_life_step,
                    rid,
                    run["user_id"],
                    custom_deltas=deltas,
                    custom_outcome_text=outcome,
                )
            if info["needs_llm_next"] and lifesim_engine.should_use_llm_for_stage(run):
                run = await life_cog.populate_llm_next_event(run)

            merged_content = cleaned_reply if (idx == 0 and cleaned_reply) else ""
            if merged_content and len(merged_content) > 1900:
                if active_reply is not None:
                    await split_fn(channel, merged_content, reply_to=active_reply)
                    active_reply = None
                else:
                    await split_fn(channel, merged_content)
                merged_content = ""

            life_kw: dict[str, Any] = {
                "note": note,
                "include_birth_cert": info["include_birth_cert"],
                "content_text": merged_content,
            }
            if active_reply is not None:
                life_kw["reply_to"] = active_reply
            await life_cog.send_life_card(channel, run, **life_kw)
            active_reply = None
            if idx == 0:
                sent_reply_with_card = True
        except Exception as e:
            if logger:
                logger.error(f"❌ 發送《80億分之1》人生卡片失敗 (run_id={rid}): {e}", exc_info=True)
    return sent_reply_with_card


async def _flush_pending_rpg_checks(
    bot: discord.Client,
    channel: discord.abc.Messageable,
    pending_checks: Optional[list],
    reply_text: str = "",
    logger: Optional[logging.Logger] = None,
    reply_to: Any = None,
) -> bool:
    """將 AI DM 透過 `rpg_request_check` 排程的互動擲骰檢定按鈕與敘事文字合併送出。"""
    if not pending_checks:
        return False
    rpg_cog = bot.get_cog("RpgCog") if hasattr(bot, "get_cog") else None
    if not rpg_cog or not hasattr(rpg_cog, "send_check_prompt_view"):
        return False
    cleaned_reply = _strip_hallucinated_board_card_echo(reply_text)
    try:
        rpg_kw: dict[str, Any] = {"content_text": cleaned_reply}
        if reply_to is not None:
            rpg_kw["reply_to"] = reply_to
        sent = await rpg_cog.send_check_prompt_view(
            channel,
            list(pending_checks)[:3],
            **rpg_kw,
        )
        return sent is not None
    except Exception as e:
        if logger:
            logger.error(f"❌ 發送 TRPG 互動擲骰檢定按鈕失敗: {e}", exc_info=True)
        return False


async def _flush_all_pending_cards(
    bot: discord.Client,
    channel: discord.abc.Messageable,
    pending_cards: list,
    pending_life: list,
    reply_text: str,
    logger: Optional[logging.Logger] = None,
    pending_rpg_checks: Optional[list] = None,
    reply_to: Any = None,
) -> bool:
    """統一派送排程中的棋盤卡、《80億分之1》人生卡與 TRPG 互動檢定按鈕，避免重複發送回覆文字。"""
    active_reply = reply_to
    sent_with_card = await _flush_pending_board_cards(
        bot, channel, pending_cards, reply_text=reply_text, logger=logger, reply_to=active_reply
    )
    if sent_with_card:
        active_reply = None
    sent_with_life = await _flush_pending_lifesim_cards(
        bot,
        channel,
        pending_life,
        reply_text="" if sent_with_card else reply_text,
        logger=logger,
        reply_to=active_reply,
    )
    if sent_with_life:
        active_reply = None
    sent_with_rpg = await _flush_pending_rpg_checks(
        bot,
        channel,
        pending_rpg_checks,
        reply_text="" if (sent_with_card or sent_with_life) else reply_text,
        logger=logger,
        reply_to=active_reply,
    )
    return sent_with_card or sent_with_life or sent_with_rpg


def build_wiki_image_attribution_embed(
    item: dict,
    *,
    cross_server: bool = False,
    forward_failed: bool = False,
) -> discord.Embed:
    """Build the source-attribution Embed required for all Route A/C wiki image citations."""
    is_spoiler = bool(item.get("spoiler"))
    base_title = str(item.get("title") or "攻略參考圖").strip()
    raw_title = f"⚠️【劇透防雷】{base_title}" if is_spoiler else f"🖼️ {base_title}"
    title = raw_title if len(raw_title) <= 250 else raw_title[:247] + "..."

    source_channel_name = str(item.get("source_channel_name") or "").strip()
    source_label = str(item.get("source_label") or "").strip()
    if source_channel_name:
        source_display = f"#{source_channel_name}"
        if source_label and source_label not in source_channel_name:
            source_display = f"#{source_channel_name}（{source_label}）"
    else:
        source_display = source_label or "社群精選資料"

    source_author = str(item.get("source_author") or "").strip()
    source_url = str(item.get("source_url") or "").strip()
    note = str(item.get("note") or "").strip()

    lines: list[str] = []
    if is_spoiler:
        lines.append("🙈 **防雷提醒**：本圖含劇情劇透，請點擊下方模糊遮罩圖片展開檢視。")
    if note:
        lines.append(note)
    lines.append(f"📌 **來源出處**：{source_display}")
    if source_author:
        lines.append(f"✍️ **原作者／整理**：{source_author}")
    if source_url:
        lines.append(f"🔗 **原始訊息／出處連結**：{source_url}")
    if cross_server:
        lines.append("🔒 為尊重原伺服器社群來源邊界，跨伺服器僅提供出處連結引用，不轉傳原圖檔。")
    if forward_failed:
        lines.append("⚠️ 無法直接轉發原訊息（可能缺少權限或原訊息已被移除），請點擊上方原始連結查看。")

    return discord.Embed(
        title=title,
        description=truncate_embed_text("\n".join(lines)),
        color=0x3498DB,
    )


async def dispatch_wiki_images(
    channel: discord.abc.Messageable,
    items: list[dict],
    logger: Optional[logging.Logger] = None,
) -> int:
    """Dispatch validated wiki images with mandatory source credit and cross-server privacy guards."""
    if not items or channel is None:
        return 0

    dedup_items: list[dict] = []
    seen_ids: set[str] = set()
    for raw in items:
        if not game_wiki_engine.validate_image_item(raw):
            continue
        iid = str(raw.get("id") or "").strip()
        if not iid or iid in seen_ids:
            continue
        seen_ids.add(iid)
        dedup_items.append(raw)
        if len(dedup_items) >= 3:
            break

    dispatched = 0
    dest_guild_id = getattr(getattr(channel, "guild", None), "id", None)

    for item in dedup_items:
        kind = str(item.get("kind") or "").strip().lower()
        source_type = str(item.get("source_type") or "").strip().lower()
        is_spoiler = bool(item.get("spoiler"))

        if kind == "png_bytes":
            fname = Path(str(item.get("filename") or "chart.png")).name or "chart.png"
            file = discord.File(io.BytesIO(bytes(item["png_bytes"])), filename=fname, spoiler=is_spoiler)
            embed = build_wiki_image_attribution_embed(item)
            if not is_spoiler:
                embed.set_image(url=f"attachment://{fname}")
            await channel.send(embed=embed, file=file)
            dispatched += 1
            continue

        if source_type == "discord_message":
            src_guild_id = int(item["source_guild_id"])
            if dest_guild_id == src_guild_id:
                await channel.send(embed=build_wiki_image_attribution_embed(item))
                try:
                    ref = discord.MessageReference(
                        message_id=int(item["source_message_id"]),
                        channel_id=int(item["source_channel_id"]),
                        guild_id=src_guild_id,
                        type=discord.MessageReferenceType.forward,
                        fail_if_not_exists=True,
                    )
                    await channel.send(reference=ref)
                except (discord.HTTPException, discord.Forbidden, ValueError, TypeError) as exc:
                    if logger:
                        logger.warning(f"⚠️ 原生轉發 Wiki 攻略圖失敗 (id={item.get('id')}): {exc}")
                    await channel.send(
                        embed=build_wiki_image_attribution_embed(item, forward_failed=True)
                    )
                dispatched += 1
            else:
                await channel.send(
                    embed=build_wiki_image_attribution_embed(item, cross_server=True)
                )
                dispatched += 1
            continue

        if source_type == "local_file":
            safe_path = game_wiki_engine._safe_wiki_image_path(str(item.get("local_path") or ""))
            if safe_path is None:
                if logger:
                    logger.warning(
                        f"⚠️ 本地 Wiki 攻略圖路徑無效或越權，已略過 (id={item.get('id')}, path={item.get('local_path')})"
                    )
                continue
            img_bytes, fname = await asyncio.to_thread(
                game_wiki_engine.prepare_local_image_bytes,
                safe_path,
            )
            file = discord.File(io.BytesIO(img_bytes), filename=fname, spoiler=is_spoiler)
            embed = build_wiki_image_attribution_embed(item)
            if not is_spoiler:
                embed.set_image(url=f"attachment://{fname}")
            await channel.send(embed=embed, file=file)
            dispatched += 1

    return dispatched
