"""Top-level chat turn orchestrators (general chat, JP dual-channel, RPG dice continuation)."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from types import SimpleNamespace
from typing import Any, Optional

import discord
from discord.ext import commands
from google import genai
from google.genai import types

from core import context_summary
from core.chat.cards import (
    _flush_all_pending_cards,
    _flush_pending_rpg_checks,
    _strip_hallucinated_board_card_echo,
    build_reply_send_kwargs,
    dispatch_wiki_images,
    send_split_messages,
)
from core.chat.history import build_chat_history_contents, get_effective_reset_timestamp
from core.chat.prompts import (
    get_current_general_prompt,
    get_current_system_prompt,
    prepare_and_generate_chat_response,
    resolve_channel_policy,
)
from core.config import BotSettings, truncate_embed_text
from core.llm_client import has_visible_text
from core.media import is_audio_attachment
from engines import (
    boardgame_engine,
    game_wiki_engine,
    lifesim_engine,
    rpg_engine,
    video_engine,
)


def _resolve_facade(name: str, fallback):
    facade = sys.modules.get("core.chat_pipeline")
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return fallback


def _get_tts_cog(bot: discord.Client, settings: BotSettings):
    if not settings.enable_voice_tts:
        return None
    get_cog = getattr(bot, "get_cog", None)
    if not callable(get_cog):
        return None
    cog = get_cog("TtsCog")
    if isinstance(cog, commands.Cog):
        return cog
    return None


async def send_synchronized_response(
    bot: discord.Client,
    settings: BotSettings,
    origin_channel: discord.abc.Messageable,
    text: str,
    logger: Optional[logging.Logger] = None,
    view: Optional[discord.ui.View] = None,
    reply_to: Any = None,
) -> None:
    """雙頻道智能回覆：主頻道發送日語 + 中文解說小卡（可選附掛互動視圖）；TTS 頻道僅發送純日語正文。"""
    if "[ZH]" in text:
        parts = text.split("[ZH]", 1)
        jp_part = parts[0].replace("[JP]", "").strip()
        zh_part = parts[1].strip()
    else:
        raw_clean = text.replace("[JP]", "").strip()
        has_kana = bool(re.search(r"[\u3040-\u309F\u30A0-\u30FF]", raw_clean))
        if not has_kana and "[JP]" not in text:
            jp_part = ""
            zh_part = raw_clean
        else:
            jp_part = raw_clean
            zh_part = None

    embed = None
    if has_visible_text(zh_part):
        embed = discord.Embed(
            description=truncate_embed_text(zh_part),
            color=0xFFB6C1,
        )
        embed.set_footer(text="🌸 繁體中文對照與單字註記")

    if not has_visible_text(jp_part) and not embed:
        raise ValueError("日語共學回覆內容為空白，無法發送至 Discord。")

    main_channel = bot.get_channel(settings.target_channel_id)
    tts_channel = bot.get_channel(settings.tts_channel_id) if settings.tts_channel_id else None
    split_fn = _resolve_facade("send_split_messages", send_split_messages)
    tts_cog_fn = _resolve_facade("_get_tts_cog", _get_tts_cog)

    if isinstance(origin_channel, discord.Thread):
        if len(jp_part) <= 1900:
            send_kw: dict = {"content": jp_part or None, "embed": embed}
            if view is not None:
                send_kw["view"] = view
            send_kw.update(build_reply_send_kwargs(reply_to, origin_channel))
            sent_msg = await origin_channel.send(**send_kw)
        else:
            if reply_to is not None:
                await split_fn(origin_channel, jp_part, reply_to=reply_to)
            else:
                await split_fn(origin_channel, jp_part)
            sent_msg = None
            if embed or view is not None:
                tail_kw: dict = {}
                if embed:
                    tail_kw["embed"] = embed
                if view is not None:
                    tail_kw["view"] = view
                sent_msg = await origin_channel.send(**tail_kw)
        if view is not None and sent_msg is not None:
            view.message = sent_msg
        if has_visible_text(jp_part) and tts_channel and tts_channel.id != origin_channel.id:
            if len(jp_part) <= 1900:
                await tts_channel.send(content=jp_part)
            else:
                await split_fn(tts_channel, jp_part)
        if has_visible_text(jp_part):
            tts_cog = tts_cog_fn(bot, settings)
            guild = getattr(origin_channel, "guild", None)
            if tts_cog and guild:
                await tts_cog.enqueue_ai_speech(guild, jp_part, is_japanese=True, channel=origin_channel)
        return

    target_main = main_channel or origin_channel
    if len(jp_part) <= 1900:
        send_kw = {"content": jp_part or None, "embed": embed}
        if view is not None:
            send_kw["view"] = view
        send_kw.update(build_reply_send_kwargs(reply_to, target_main))
        sent_msg = await target_main.send(**send_kw)
    else:
        if reply_to is not None:
            await split_fn(target_main, jp_part, reply_to=reply_to)
        else:
            await split_fn(target_main, jp_part)
        sent_msg = None
        if embed or view is not None:
            tail_kw = {}
            if embed:
                tail_kw["embed"] = embed
            if view is not None:
                tail_kw["view"] = view
            sent_msg = await target_main.send(**tail_kw)
    if view is not None and sent_msg is not None:
        view.message = sent_msg

    if has_visible_text(jp_part) and tts_channel and tts_channel.id != target_main.id:
        if len(jp_part) <= 1900:
            await tts_channel.send(content=jp_part)
        else:
            await split_fn(tts_channel, jp_part)
        if logger:
            logger.info(f"📻 已同步推播純日語至朗讀頻道 (ID: {settings.tts_channel_id})")
    if has_visible_text(jp_part):
        tts_cog = tts_cog_fn(bot, settings)
        guild = getattr(target_main, "guild", None) or getattr(origin_channel, "guild", None)
        if tts_cog and guild:
            await tts_cog.enqueue_ai_speech(guild, jp_part, is_japanese=True, channel=target_main)


async def handle_general_chat(
    bot: discord.Client,
    gemini_client: genai.Client,
    settings: BotSettings,
    message: discord.Message,
    logger: Optional[logging.Logger] = None,
) -> None:
    """處理日常群聊（支援多模態、按需 RAG 與動態工具瘦身）。"""
    author_name = message.author.display_name
    if logger:
        logger.info(f"💬 收到來自 [{author_name}] 的日常閒聊: {message.clean_content}")

    get_reset_fn = _resolve_facade("get_effective_reset_timestamp", get_effective_reset_timestamp)
    build_hist_fn = _resolve_facade("build_chat_history_contents", build_chat_history_contents)
    prep_gen_fn = _resolve_facade("prepare_and_generate_chat_response", prepare_and_generate_chat_response)
    prompt_fn = _resolve_facade("get_current_general_prompt", get_current_general_prompt)
    flush_fn = _resolve_facade("_flush_all_pending_cards", _flush_all_pending_cards)
    split_fn = _resolve_facade("send_split_messages", send_split_messages)
    dispatch_img_fn = _resolve_facade("dispatch_wiki_images", dispatch_wiki_images)
    tts_cog_fn = _resolve_facade("_get_tts_cog", _get_tts_cog)

    async with message.channel.typing():
        pending_cards: list = []
        pending_life: list = []
        pending_rpg_checks: list = []
        pending_images: list[dict] = []
        bg_token = boardgame_engine.pending_board_card_updates.set(pending_cards)
        ls_token = lifesim_engine.pending_lifesim_card_updates.set(pending_life)
        rpg_token = rpg_engine.pending_rpg_check_requests.set(pending_rpg_checks)
        img_token = game_wiki_engine.pending_wiki_images.set(pending_images)
        try:
            source_cid = getattr(message.channel, "id", 0)
            reset_after = await asyncio.to_thread(get_reset_fn, source_cid)
            active_summary = None
            summary_block = ""
            if getattr(settings, "enable_rolling_summary", True) and source_cid:
                active_summary = await asyncio.to_thread(
                    context_summary.get_valid_channel_summary, source_cid, reset_after
                )
                summary_block = context_summary.format_channel_summary_for_prompt(active_summary)

            overflow_msgs: list = []
            gen_policy = resolve_channel_policy(message.channel, settings)
            contents = await build_hist_fn(
                bot=bot,
                settings=settings,
                channel=message.channel,
                current_message=message,
                is_japanese_dual_mode=False,
                logger=logger,
                overflow_out=overflow_msgs,
                active_summary=active_summary,
                enable_audio=gen_policy["enable_voice_input"],
            )
            if not contents:
                return

            reply_text, _ = await prep_gen_fn(
                gemini_client=gemini_client,
                settings=settings,
                message=message,
                contents=contents,
                system_prompt_fn=prompt_fn,
                base_temperature=0.75,
                context_label="日常群聊",
                logger=logger,
                channel_summary_text=summary_block,
                bot=bot,
            )
            if getattr(settings, "enable_rolling_summary", True) and overflow_msgs and source_cid:
                context_summary.schedule_channel_summary_refresh(
                    gemini_client,
                    settings,
                    source_cid,
                    overflow_msgs,
                    existing_summary=active_summary,
                    logger=logger,
                )
            sent_with_any = await flush_fn(
                bot,
                message.channel,
                pending_cards,
                pending_life,
                reply_text=reply_text,
                logger=logger,
                pending_rpg_checks=pending_rpg_checks,
                reply_to=message,
            )
            if not sent_with_any:
                stripped_reply = _strip_hallucinated_board_card_echo(reply_text).strip()
                final_reply = stripped_reply if has_visible_text(stripped_reply) else reply_text.strip()
                await split_fn(message.channel, final_reply, reply_to=message)
                if logger:
                    logger.info(f"✅ (日常群聊) 已送出回覆 ({len(final_reply)} 字)")
            elif logger:
                logger.info("✅ (日常群聊) 已隨互動卡片一併送出回覆")

            if pending_images:
                await dispatch_img_fn(message.channel, pending_images, logger=logger)

            tts_cog = tts_cog_fn(bot, settings)
            if tts_cog and message.guild:
                spoken_text = _strip_hallucinated_board_card_echo(reply_text).strip() or reply_text.strip()
                if has_visible_text(spoken_text):
                    await tts_cog.enqueue_ai_speech(
                        message.guild,
                        spoken_text,
                        is_japanese=False,
                        channel=message.channel,
                    )

        except Exception as e:
            if logger:
                logger.error(f"❌ 日常群聊呼叫或送出回覆失敗: {e}", exc_info=True)
            try:
                await message.channel.send(
                    "抱歉，我剛才斷線了一下，請再說一次。",
                    **build_reply_send_kwargs(message, message.channel),
                )
            except Exception as send_err:
                if logger:
                    logger.error(f"❌ 日常群聊錯誤提示發送失敗: {send_err}", exc_info=True)
        finally:
            boardgame_engine.pending_board_card_updates.reset(bg_token)
            lifesim_engine.pending_lifesim_card_updates.reset(ls_token)
            rpg_engine.pending_rpg_check_requests.reset(rpg_token)
            game_wiki_engine.pending_wiki_images.reset(img_token)


async def handle_japanese_learning_chat(
    bot: discord.Client,
    gemini_client: genai.Client,
    settings: BotSettings,
    message: discord.Message,
    logger: Optional[logging.Logger] = None,
) -> None:
    """處理日語共學雙頻道對話（音字分離、小卡鏡像同步、HornBot 朗讀）。"""
    author_name = message.author.display_name
    if logger:
        logger.info(f"🌸 收到來自 [{author_name}] 的日語學習訊息: {message.clean_content}")

    main_channel = bot.get_channel(settings.target_channel_id)
    tts_channel = bot.get_channel(settings.tts_channel_id) if settings.tts_channel_id else None

    get_reset_fn = _resolve_facade("get_effective_reset_timestamp", get_effective_reset_timestamp)
    build_hist_fn = _resolve_facade("build_chat_history_contents", build_chat_history_contents)
    prep_gen_fn = _resolve_facade("prepare_and_generate_chat_response", prepare_and_generate_chat_response)
    prompt_fn = _resolve_facade("get_current_system_prompt", get_current_system_prompt)
    flush_fn = _resolve_facade("_flush_all_pending_cards", _flush_all_pending_cards)
    split_fn = _resolve_facade("send_split_messages", send_split_messages)
    sync_send_fn = _resolve_facade("send_synchronized_response", send_synchronized_response)
    dispatch_img_fn = _resolve_facade("dispatch_wiki_images", dispatch_wiki_images)
    tts_cog_fn = _resolve_facade("_get_tts_cog", _get_tts_cog)

    mirror_msg = None
    if tts_channel and main_channel:
        author_avatar = message.author.display_avatar.url if message.author.display_avatar else None
        if not message.clean_content.strip() and message.attachments:
            has_vid = any(video_engine.is_video_attachment(a) for a in message.attachments)
            has_audio = any(is_audio_attachment(a) for a in message.attachments)
            if has_vid:
                embed_desc = "🎬 [分享了一段短影片]"
            elif has_audio:
                embed_desc = "🎙️ [傳送了一段語音訊息]"
            else:
                embed_desc = "🖼️ [分享了一張圖片]"
        else:
            embed_desc = message.clean_content.strip() or "🖼️ [分享了一張圖片]"

        if message.channel.id == settings.target_channel_id:
            mirror_embed = discord.Embed(description=embed_desc, color=0xA0C4FF)
            mirror_embed.set_author(name=f"{author_name} (來自綜合頻道)", icon_url=author_avatar)
            if message.attachments and message.attachments[0].content_type and message.attachments[0].content_type.startswith("image/"):
                mirror_embed.set_image(url=message.attachments[0].url)
            try:
                await tts_channel.send(embed=mirror_embed)
            except Exception as e:
                if logger:
                    logger.error(f"❌ 鏡像小卡發送至日文頻道失敗: {e}")

        elif message.channel.id == settings.tts_channel_id:
            mirror_embed = discord.Embed(description=embed_desc, color=0xBDB2FF)
            mirror_embed.set_author(name=f"{author_name} (來自日文頻道)", icon_url=author_avatar)
            if message.attachments and message.attachments[0].content_type and message.attachments[0].content_type.startswith("image/"):
                mirror_embed.set_image(url=message.attachments[0].url)
            try:
                mirror_msg = await main_channel.send(embed=mirror_embed)
            except Exception as e:
                if logger:
                    logger.error(f"❌ 鏡像小卡發送至綜合頻道失敗: {e}")

    async with message.channel.typing():
        pending_cards: list = []
        pending_life: list = []
        pending_rpg_checks: list = []
        pending_images: list[dict] = []
        bg_token = boardgame_engine.pending_board_card_updates.set(pending_cards)
        ls_token = lifesim_engine.pending_lifesim_card_updates.set(pending_life)
        rpg_token = rpg_engine.pending_rpg_check_requests.set(pending_rpg_checks)
        img_token = game_wiki_engine.pending_wiki_images.set(pending_images)
        try:
            source_cid = (
                settings.target_channel_id
                if not isinstance(message.channel, discord.Thread)
                else getattr(message.channel, "id", 0)
            )
            reset_after = await asyncio.to_thread(get_reset_fn, source_cid)
            active_summary = None
            summary_block = ""
            if getattr(settings, "enable_rolling_summary", True) and source_cid:
                active_summary = await asyncio.to_thread(
                    context_summary.get_valid_channel_summary, source_cid, reset_after
                )
                summary_block = context_summary.format_channel_summary_for_prompt(active_summary)

            overflow_msgs: list = []
            contents = await build_hist_fn(
                bot=bot,
                settings=settings,
                channel=message.channel,
                current_message=message,
                is_japanese_dual_mode=True,
                logger=logger,
                anchor_message_id=getattr(mirror_msg, "id", None),
                overflow_out=overflow_msgs,
                active_summary=active_summary,
            )
            if not contents:
                return

            reply_text, _ = await prep_gen_fn(
                gemini_client=gemini_client,
                settings=settings,
                message=message,
                contents=contents,
                system_prompt_fn=prompt_fn,
                base_temperature=0.7,
                context_label="日語共學",
                logger=logger,
                channel_summary_text=summary_block,
                bot=bot,
            )
            if getattr(settings, "enable_rolling_summary", True) and overflow_msgs and source_cid:
                context_summary.schedule_channel_summary_refresh(
                    gemini_client,
                    settings,
                    source_cid,
                    overflow_msgs,
                    existing_summary=active_summary,
                    logger=logger,
                )
            jp_policy = resolve_channel_policy(message.channel, settings)
            save_view = None
            if jp_policy["enable_flashcard"] and "[ZH]" in reply_text:
                jp_raw_s, zh_raw_s = reply_text.split("[ZH]", 1)
                jp_clean_s = _strip_hallucinated_board_card_echo(jp_raw_s.replace("[JP]", "").strip())
                zh_clean_s = _strip_hallucinated_board_card_echo(zh_raw_s.strip())
                if has_visible_text(jp_clean_s) or has_visible_text(zh_clean_s):
                    try:
                        from cogs.flashcard_views import JpQuickSaveCardView

                        save_view = JpQuickSaveCardView(jp_text=jp_clean_s, zh_text=zh_clean_s)
                    except Exception:
                        save_view = None

            is_tts_origin = bool(
                settings.tts_channel_id and getattr(message.channel, "id", None) == settings.tts_channel_id
            )
            main_reply_target = mirror_msg if is_tts_origin else message
            flush_reply_target = None if is_tts_origin else message

            if pending_cards or pending_life or pending_rpg_checks:
                if "[ZH]" in reply_text:
                    jp_raw, zh_raw = reply_text.split("[ZH]", 1)
                    jp_clean = _strip_hallucinated_board_card_echo(jp_raw.replace("[JP]", "").strip())
                    zh_clean = _strip_hallucinated_board_card_echo(zh_raw.strip())
                    if jp_clean and tts_channel and tts_channel.id != message.channel.id:
                        try:
                            if len(jp_clean) <= 1900:
                                await tts_channel.send(content=jp_clean)
                            else:
                                await split_fn(tts_channel, jp_clean)
                        except (discord.HTTPException, ValueError):
                            pass
                    if jp_clean:
                        tts_cog = tts_cog_fn(bot, settings)
                        if tts_cog and message.guild:
                            await tts_cog.enqueue_ai_speech(
                                message.guild,
                                jp_clean,
                                is_japanese=True,
                                channel=message.channel,
                            )
                    merged_reply = "\n".join(p for p in (jp_clean, zh_clean) if p)
                else:
                    merged_reply = _strip_hallucinated_board_card_echo(reply_text.replace("[JP]", "").strip())
                sent_with_any = await flush_fn(
                    bot,
                    message.channel,
                    pending_cards,
                    pending_life,
                    reply_text=merged_reply,
                    logger=logger,
                    pending_rpg_checks=pending_rpg_checks,
                    reply_to=flush_reply_target,
                )
                if not sent_with_any:
                    await sync_send_fn(
                        bot,
                        settings,
                        message.channel,
                        reply_text,
                        logger=logger,
                        view=save_view,
                        reply_to=main_reply_target,
                    )
            else:
                await sync_send_fn(
                    bot,
                    settings,
                    message.channel,
                    reply_text,
                    logger=logger,
                    view=save_view,
                    reply_to=main_reply_target,
                )
            if pending_images:
                target_img_channel = (
                    message.channel
                    if isinstance(message.channel, discord.Thread)
                    else (main_channel or message.channel)
                )
                await dispatch_img_fn(target_img_channel, pending_images, logger=logger)
            if logger:
                logger.info(f"✅ (日語共學) 已送出回覆 ({len(reply_text.strip())} 字)")

        except Exception as e:
            if logger:
                logger.error(f"❌ 日語共學呼叫或送出回覆失敗: {e}", exc_info=True)
            try:
                is_tts_origin = bool(
                    settings.tts_channel_id and getattr(message.channel, "id", None) == settings.tts_channel_id
                )
                err_kw = {} if is_tts_origin else build_reply_send_kwargs(message, message.channel)
                await message.channel.send("すみません、剛才稍微斷線了一下，請再傳一次試試看。", **err_kw)
            except Exception as send_err:
                if logger:
                    logger.error(f"❌ 日語共學錯誤提示發送失敗: {send_err}", exc_info=True)
        finally:
            boardgame_engine.pending_board_card_updates.reset(bg_token)
            lifesim_engine.pending_lifesim_card_updates.reset(ls_token)
            rpg_engine.pending_rpg_check_requests.reset(rpg_token)
            game_wiki_engine.pending_wiki_images.reset(img_token)


async def continue_rpg_after_dice_roll(
    bot: discord.Client,
    gemini_client: genai.Client,
    settings: BotSettings,
    channel: discord.abc.Messageable,
    user: discord.abc.User,
    result_dict: dict,
    logger: Optional[logging.Logger] = None,
) -> None:
    """Option A：玩家點擊 TRPG 擲骰檢定按鈕完成本地真隨機判定後，自動喚醒 DM 續寫後續劇情。"""
    if gemini_client is None or channel is None:
        return

    get_reset_fn = _resolve_facade("get_effective_reset_timestamp", get_effective_reset_timestamp)
    prep_gen_fn = _resolve_facade("prepare_and_generate_chat_response", prepare_and_generate_chat_response)
    jp_prompt_fn = _resolve_facade("get_current_system_prompt", get_current_system_prompt)
    gen_prompt_fn = _resolve_facade("get_current_general_prompt", get_current_general_prompt)
    flush_rpg_fn = _resolve_facade("_flush_pending_rpg_checks", _flush_pending_rpg_checks)
    split_fn = _resolve_facade("send_split_messages", send_split_messages)
    sync_send_fn = _resolve_facade("send_synchronized_response", send_synchronized_response)
    tts_cog_fn = _resolve_facade("_get_tts_cog", _get_tts_cog)

    channel_id = getattr(channel, "id", 0)
    is_general_ch = bool(
        settings.general_channel_id
        and (
            channel_id == settings.general_channel_id
            or getattr(channel, "parent_id", None) == settings.general_channel_id
        )
    )
    is_jp_channel = bool(settings.enable_japanese_mode and not is_general_ch)
    prompt_fn = jp_prompt_fn if is_jp_channel else gen_prompt_fn

    user_name = getattr(user, "display_name", None) or result_dict.get("user_name") or "冒險者"
    summary_text = str(result_dict.get("summary_text") or "").strip()
    if not summary_text:
        passed_txt = "成功" if result_dict.get("passed") else "失敗"
        summary_text = f"{user_name} 進行「{result_dict.get('check_name', '檢定')}」擲出 {result_dict.get('total', '?')}（{passed_txt}）"

    synth_text = (
        f"[{user_name}]: ⚡【玩家已完成本地真實擲骰檢定，請以此權威結果直接接續劇情演出與世界變化，嚴禁重骰】：\n"
        f"{summary_text}"
    )
    pseudo_msg = SimpleNamespace(
        channel=channel,
        author=user,
        clean_content=synth_text,
        content=synth_text,
        attachments=[],
        stickers=[],
    )

    reset_after = await asyncio.to_thread(get_reset_fn, channel_id)
    raw_messages: list[discord.Message] = []
    history_fn = getattr(channel, "history", None)
    if callable(history_fn):
        try:
            async for msg in history_fn(limit=12, oldest_first=False):
                if reset_after and msg.created_at <= reset_after:
                    break
                if (msg.content or "").strip().startswith("!"):
                    continue
                if msg.author == bot.user and not (msg.clean_content or "").strip():
                    continue
                if msg.author != bot.user and not (msg.clean_content or "").strip():
                    continue
                raw_messages.append(msg)
        except Exception as e:
            if logger:
                logger.debug(f"⚠️ 抓取 TRPG 擲骰前歷史紀錄略過: {e}")

    raw_messages.reverse()
    contents: list[types.Content] = []
    bot_user = getattr(bot, "user", None)
    for msg in raw_messages:
        txt = (getattr(msg, "clean_content", "") or "").strip()
        if not txt:
            continue
        if bot_user is not None and msg.author == bot_user:
            contents.append(types.Content(role="model", parts=[types.Part.from_text(text=txt)]))
        else:
            author_lbl = getattr(msg.author, "display_name", "冒險者")
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=f"[{author_lbl}]: {txt}")]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=synth_text)]))

    pending_rpg_checks: list = []
    rpg_token = rpg_engine.pending_rpg_check_requests.set(pending_rpg_checks)
    try:
        typing_fn = getattr(channel, "typing", None)
        typing_cm = typing_fn() if callable(typing_fn) else None
        if typing_cm is not None and hasattr(typing_cm, "__aenter__"):
            async with typing_cm:
                reply_text, _ = await prep_gen_fn(
                    gemini_client=gemini_client,
                    settings=settings,
                    message=pseudo_msg,
                    contents=contents,
                    system_prompt_fn=prompt_fn,
                    base_temperature=0.75,
                    context_label="TRPG擲骰後DM續寫",
                    logger=logger,
                    bot=bot,
                )
        else:
            reply_text, _ = await prep_gen_fn(
                gemini_client=gemini_client,
                settings=settings,
                message=pseudo_msg,
                contents=contents,
                system_prompt_fn=prompt_fn,
                base_temperature=0.75,
                context_label="TRPG擲骰後DM續寫",
                logger=logger,
                bot=bot,
            )

        if pending_rpg_checks:
            if is_jp_channel and "[ZH]" in reply_text:
                jp_raw, zh_raw = reply_text.split("[ZH]", 1)
                jp_clean = _strip_hallucinated_board_card_echo(jp_raw.replace("[JP]", "").strip())
                zh_clean = _strip_hallucinated_board_card_echo(zh_raw.strip())
                tts_channel = bot.get_channel(settings.tts_channel_id) if settings.tts_channel_id else None
                if jp_clean and tts_channel and tts_channel.id != channel_id:
                    try:
                        if len(jp_clean) <= 1900:
                            await tts_channel.send(content=jp_clean)
                        else:
                            await split_fn(tts_channel, jp_clean)
                    except (discord.HTTPException, ValueError):
                        pass
                if jp_clean:
                    tts_cog = tts_cog_fn(bot, settings)
                    guild = getattr(channel, "guild", None)
                    if tts_cog and guild:
                        await tts_cog.enqueue_ai_speech(guild, jp_clean, is_japanese=True, channel=channel)
                merged_reply = "\n".join(p for p in (jp_clean, zh_clean) if p)
            else:
                merged_reply = _strip_hallucinated_board_card_echo(reply_text.replace("[JP]", "").strip()) if is_jp_channel else reply_text
            sent_check = await flush_rpg_fn(
                bot, channel, pending_rpg_checks, reply_text=merged_reply, logger=logger
            )
            if sent_check:
                return

        if is_jp_channel:
            await sync_send_fn(bot, settings, channel, reply_text, logger=logger)
        else:
            stripped_reply = _strip_hallucinated_board_card_echo(reply_text).strip()
            final_reply = stripped_reply if has_visible_text(stripped_reply) else reply_text.strip()
            await split_fn(channel, final_reply)
            tts_cog = tts_cog_fn(bot, settings)
            guild = getattr(channel, "guild", None)
            if tts_cog and guild and has_visible_text(final_reply):
                await tts_cog.enqueue_ai_speech(guild, final_reply, is_japanese=False, channel=channel)
    finally:
        rpg_engine.pending_rpg_check_requests.reset(rpg_token)
