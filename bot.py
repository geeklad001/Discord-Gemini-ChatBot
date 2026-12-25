"""DiscordGeminiBot entrypoint: loads profile/env, initializes engines & Cogs, and runs the Discord bot."""

import logging
import os
import sys

import discord
from discord.ext import commands
from google import genai

from core.config import APP_VERSION, apply_runtime_overrides, init_runtime_env, is_bot_owner, load_settings


def _disable_windows_quickedit() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        h_stdin = kernel32.GetStdHandle(-10)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(h_stdin, ctypes.byref(mode)):
            kernel32.SetConsoleMode(h_stdin, (mode.value & ~0x0040) | 0x0080)
    except Exception:
        pass


_disable_windows_quickedit()
env_file = init_runtime_env()

from cogs.assistant_cog import AssistantCog
from cogs.boardgame_cog import BoardGameCog
from cogs.flashcard_cog import FlashcardCog
from cogs.lifesim_cog import LifeSimCog
from cogs.rpg_cog import RpgCog
from cogs.setup_cog import SetupCog
from cogs.slash import BotCommandTranslator, build_prefix_redirect_message
from cogs.slash_cog import SlashCog
from cogs.tournament_cog import TournamentCog
from cogs.tts_cog import TtsCog
from cogs.wiki_cog import WikiCog
from core import llm_profiles
from core.access_control import GuardedCommandTree, is_user_blacklisted_effective
from core.chat_pipeline import (
    build_reply_send_kwargs,
    default_turn_coordinator,
    handle_general_chat,
    handle_japanese_learning_chat,
    is_rpg_context,
    resolve_channel_policy,
    resolve_lock_channel_id,
)
from engines import (
    assistant_db,
    boardgame_engine,
    flashcard_engine,
    game_wiki_engine,
    lifesim_engine,
    rpg_engine,
    safety_guardrail,
    tournament_engine,
    tts_engine,
)

# -------------------------------------------------------------
# 1. 日誌與設定載入 (於 dotenv 載入後執行，確保多實例完全隔離)
# -------------------------------------------------------------
prelim_name = (os.getenv("BOT_INSTANCE_NAME", "DiscordGeminiBot") or "DiscordGeminiBot").strip()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(prelim_name)

try:
    settings = load_settings(env_file=env_file, logger=logger)
except ValueError as err:
    logger.error(f"❌ {err}")
    sys.exit(1)

# 初始化核心資料庫與套用 !setup SQLite 動態覆寫（於引擎建表與 Cog 載入前執行）
assistant_db.init_db()
llm_profiles.init_llm_profile_tables()
applied_overrides = apply_runtime_overrides(settings, assistant_db.get_runtime_config_overrides())
llm_profiles.set_active_settings(settings)
if applied_overrides:
    logger.info(f"⚙️ 已套用 {len(applied_overrides)} 項 /admin setup 動態覆寫: {', '.join(applied_overrides)}")

if not settings.enable_japanese_mode:
    logger.info("🌐 日語教學模式已關閉，機器人將以繁體中文日常助理與 TRPG 冒險模式運作。")
if not settings.enable_flashcard_mode:
    logger.info("🎴 單字卡與搶答測驗功能已關閉。")
if not settings.enable_game_wiki:
    logger.info("📚 遊戲與社群知識庫 (Wiki) 檢索功能已關閉。")
if not settings.enable_board_games:
    logger.info("🎲 棋盤桌遊系統已關閉。")
if not settings.enable_voice_tts:
    logger.info("🔇 語音頻道 TTS 朗讀系統已關閉。")
if not settings.enable_safety_guardrail:
    logger.info("🔓 本地安全與防濫用護欄已關閉 (暢聊不受限制)。")

# 初始化其餘引擎資料表與本地知識庫
rpg_engine.init_rpg_tables()
tournament_engine.init_tournament_tables()
if settings.enable_board_games:
    boardgame_engine.init_boardgame_tables()
    lifesim_engine.init_lifesim_tables()
if settings.enable_flashcard_mode:
    flashcard_engine.init_flashcard_tables()
if settings.enable_voice_tts:
    tts_engine.init_tts_tables()
if settings.enable_game_wiki:
    game_wiki_engine.init_wiki_staging_tables()
    game_wiki_engine.load_wiki_entries()

logger.info(
    f"🚀 已成功載入設定檔: {settings.env_file} "
    f"(v{APP_VERSION} | 實例: {settings.bot_instance_name} | 資料庫: {assistant_db.get_db_path().name})"
)
if settings.tts_channel_id:
    logger.info(f"📻 已設定第二頻道 (TTS 專用日語朗讀頻道) ID: {settings.tts_channel_id}")
if settings.general_channel_id:
    logger.info(f"💬 已設定一般日常群聊頻道 ID: {settings.general_channel_id}")

# -------------------------------------------------------------
# 2. 初始化 Gemini Client（或 OpenAI-Compat 純相容後端）與 Discord Bot
# -------------------------------------------------------------
gemini_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
if gemini_client is None:
    logger.info(f"🔌 未設定 GEMINI_API_KEY，目前以 OpenAI 相容後端模式運作（首選模型: {settings.primary_model}）。")
elif settings.openai_base_url:
    logger.info(f"🔌 已啟用 Gemini ＋ OpenAI 相容混合後端支援（首選模型: {settings.primary_model}）。")

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.voice_states = True

# 資安防護：禁止機器人觸發 @everyone 或 @here 群體提及轟炸
SAFE_ALLOWED_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True)


class GeminiBot(commands.Bot):
    """Modular Discord Bot hosting Assistant, RPG, optional Flashcard, TTS & Wiki Cogs."""

    async def close(self) -> None:
        from core.video_qos import video_queue

        await video_queue().close()
        await super().close()

    async def setup_hook(self) -> None:
        from core.chat.evidence_view import ExpiredDetailsView

        self.add_view(ExpiredDetailsView())
        await self.add_cog(AssistantCog(self, settings, logger, gemini_client=gemini_client))
        await self.add_cog(SetupCog(self, settings, logger, gemini_client=gemini_client))
        await self.add_cog(RpgCog(self, settings, logger, gemini_client=gemini_client))
        await self.add_cog(TournamentCog(self, gemini_client, settings, logger))
        await self.tree.set_translator(BotCommandTranslator())
        await self.add_cog(SlashCog(self, settings, logger))
        if settings.enable_board_games:
            await self.add_cog(BoardGameCog(self, gemini_client, settings, logger))
            await self.add_cog(LifeSimCog(self, gemini_client, settings, logger))
        if settings.enable_flashcard_mode:
            await self.add_cog(FlashcardCog(self, gemini_client, settings, logger))
        if settings.enable_game_wiki:
            await self.add_cog(WikiCog(self, gemini_client, settings, logger))
        if settings.enable_voice_tts:
            await self.add_cog(TtsCog(self, settings, logger))


bot = GeminiBot(
    command_prefix="!",
    intents=intents,
    help_command=None,
    tree_cls=GuardedCommandTree,
    allowed_mentions=SAFE_ALLOWED_MENTIONS,
)
bot.settings = settings


@bot.tree.error
async def _on_app_command_error(
    interaction: discord.Interaction,
    error: discord.app_commands.AppCommandError,
):
    """靜默忽略斜線指令權限/黑名單檢查失敗，其餘錯誤安全記錄並給予私密提示。"""
    if isinstance(error, discord.app_commands.CheckFailure):
        return
    logger.error(f"❌ 斜線指令執行錯誤 ({getattr(interaction.command, 'qualified_name', '?')}): {error}", exc_info=error)
    msg = "❌ 執行斜線指令時發生錯誤，請稍後再試。"
    try:
        resp = getattr(interaction, "response", None)
        if resp is not None and not resp.is_done():
            await resp.send_message(msg, ephemeral=True)
        else:
            await interaction.followup.send(msg, ephemeral=True)
    except Exception:
        pass


@bot.check
async def _global_blacklist_check(ctx: commands.Context) -> bool:
    """全域指令黑名單攔截（機器人擁有者永遠免疫）。"""
    return not await is_user_blacklisted_effective(
        bot,
        settings,
        ctx.author,
        guild_id=getattr(getattr(ctx, "guild", None), "id", 0) or 0,
    )


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    """靜默忽略權限檢查失敗與未知指令，其餘未由 Cog 攔截的錯誤則記錄日誌。"""
    if isinstance(error, (commands.CheckFailure, commands.CommandNotFound)):
        return
    if getattr(ctx.command, "on_error", None) is not None:
        return
    cog = getattr(ctx, "cog", None)
    if cog is not None:
        overridden = getattr(cog, "_get_overridden_method", None)
        if callable(overridden) and overridden(getattr(cog, "cog_command_error", None)) is not None:
            return
    logger.error(f"❌ 指令執行錯誤 ({ctx.command}): {error}", exc_info=error)


@bot.event
async def on_ready():
    logger.info(f"🚀 {settings.bot_instance_name} 登入成功！已連線身分: {bot.user} (ID: {bot.user.id})")
    logger.info(
        f"👀 監聽頻道: TARGET={settings.target_channel_id}, "
        f"TTS={settings.tts_channel_id}, GENERAL={settings.general_channel_id} "
        f"| 首選模型: {settings.primary_model}"
    )
    if getattr(settings, "auto_sync_slash_commands", True):
        slash_cog = bot.get_cog("SlashCog")
        if isinstance(slash_cog, SlashCog):
            try:
                synced_n, skipped_n = await slash_cog.auto_sync_all_guilds()
                logger.info(
                    f"⚡ 斜線指令自動同步完成：本次更新 {synced_n} 個伺服器，略過 {skipped_n} 個無變動伺服器"
                )
            except Exception as exc:
                logger.warning(f"⚠️ 啟動自動同步斜線指令失敗: {exc}", exc_info=exc)
    else:
        logger.info("⚡ 已載入 `/` 斜線指令（AUTO_SYNC_SLASH_COMMANDS 已關閉，管理員可使用 `/admin sync` 同步）")


@bot.event
async def on_guild_join(guild: discord.Guild):
    """加入新伺服器時自動同步斜線指令。"""
    if not getattr(settings, "auto_sync_slash_commands", True):
        return
    slash_cog = bot.get_cog("SlashCog")
    if isinstance(slash_cog, SlashCog):
        try:
            await slash_cog.auto_sync_guild(guild)
        except Exception as exc:
            logger.warning(
                f"⚠️ 加入伺服器 {getattr(guild, 'name', guild.id)} 自動同步斜線指令失敗: {exc}",
                exc_info=exc,
            )


@bot.event
async def on_thread_delete(thread: discord.Thread):
    """邊界保護：當使用者在 Discord 刪除討論串時，安全記錄日誌。"""
    logger.info(f"🗑️ 偵測到討論串已被刪除: #{thread.name} (ID: {thread.id})")


def _is_bot_mentioned_or_replied(bot_client: discord.Client, message: discord.Message) -> bool:
    bot_user = getattr(bot_client, "user", None)
    if bot_user is None:
        return False
    bot_id = getattr(bot_user, "id", None)
    for u in getattr(message, "mentions", None) or ():
        if u == bot_user or (bot_id and getattr(u, "id", None) == bot_id):
            return True
    ref = getattr(message, "reference", None)
    ref_msg = getattr(ref, "resolved", None) if ref is not None else None
    if ref_msg is not None:
        ref_author = getattr(ref_msg, "author", None)
        if ref_author == bot_user or (bot_id and getattr(ref_author, "id", None) == bot_id):
            return True
    return False


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if await is_user_blacklisted_effective(
        bot,
        settings,
        message.author,
        guild_id=getattr(getattr(message, "guild", None), "id", 0) or 0,
    ):
        return

    if message.content.startswith("!"):
        if getattr(settings, "disable_prefix_commands", True):
            owner_flag = await is_bot_owner(bot, settings, message.author)
            redirect_msg = build_prefix_redirect_message(
                bot,
                message.content,
                channel=message.channel,
                settings=settings,
                is_owner=owner_flag,
            )
            if redirect_msg:
                await message.channel.send(
                    redirect_msg,
                    allowed_mentions=discord.AllowedMentions.none(),
                    **build_reply_send_kwargs(message, message.channel),
                )
            return
        await bot.process_commands(message)
        return

    tourney_cog = bot.get_cog("TournamentCog")
    if isinstance(tourney_cog, TournamentCog):
        try:
            if await tourney_cog.handle_submission_message(message):
                return
        except Exception as exc:
            logger.error(f"❌ 比賽投稿處理失敗: {exc}", exc_info=True)

    flashcard_cog = bot.get_cog("FlashcardCog")
    if flashcard_cog and message.channel.id in getattr(flashcard_cog, "active_quiz_channels", ()):
        return

    policy = resolve_channel_policy(message.channel, settings)
    if policy["mode"] == "disabled":
        return

    async def _run_safety_check(target_msg: discord.Message, *, send_reply: bool = True) -> bool:
        if not settings.enable_safety_guardrail:
            return True
        in_rpg = is_rpg_context(target_msg.channel, target_msg.clean_content)
        safety_res = safety_guardrail.check_message_safety(
            text=target_msg.clean_content,
            user_id=target_msg.author.id,
            enable_japanese_mode=settings.enable_japanese_mode,
            is_rpg_session=in_rpg,
        )
        if not safety_res.allowed:
            logger.warning(
                f"🛡️ [SafetyGuardrail] 攔截來自 [{target_msg.author.display_name}] 的請求 "
                f"(類別: {safety_res.category}): {target_msg.clean_content[:100]}"
            )
            if send_reply and safety_res.should_send_reply and safety_res.reply:
                await target_msg.channel.send(safety_res.reply)
            return False
        return True

    will_route_to_chat = bool(
        policy["is_target"]
        and (policy["auto_reply"] or _is_bot_mentioned_or_replied(bot, message))
    )
    safety_checked_ok = None
    if settings.enable_voice_tts:
        tts_cog = bot.get_cog("TtsCog")
        if tts_cog:
            if settings.enable_safety_guardrail:
                safety_checked_ok = await _run_safety_check(message, send_reply=will_route_to_chat)
            if safety_checked_ok is not False:
                try:
                    await tts_cog.handle_proxy_message(message)
                except Exception as exc:
                    logger.error(f"❌ 語音代說處理失敗: {exc}", exc_info=True)

    if safety_checked_ok is False:
        return
    if not will_route_to_chat:
        return

    if flashcard_cog and message.attachments:
        try:
            if await flashcard_cog.handle_shadowing_audio_message(message):
                return
        except Exception as exc:
            logger.error(f"❌ 日語跟讀音訊處理失敗: {exc}", exc_info=True)

    if not message.content.strip() and not message.attachments and not getattr(message, "stickers", None):
        return

    if safety_checked_ok is None and not await _run_safety_check(message):
        return

    lock_cid = resolve_lock_channel_id(message.channel, settings)
    debounce_sec = getattr(settings, "chat_debounce_seconds", 1.2)

    async def _dispatch_chat(effective_msg: discord.Message) -> None:
        eff_policy = resolve_channel_policy(effective_msg.channel, settings)
        if settings.enable_japanese_mode and eff_policy["mode"] == "japanese":
            await handle_japanese_learning_chat(bot, gemini_client, settings, effective_msg, logger=logger)
        else:
            await handle_general_chat(bot, gemini_client, settings, effective_msg, logger=logger)

    await default_turn_coordinator.submit_and_run(
        lock_cid,
        message,
        debounce_seconds=debounce_sec,
        on_merged_check=_run_safety_check,
        dispatch_fn=_dispatch_chat,
    )


if __name__ == "__main__":
    try:
        bot.run(settings.discord_bot_token)
    except discord.errors.PrivilegedIntentsRequired:
        logger.error(
            "\n" + "=" * 65 + "\n"
            "❌ 啟動失敗：尚未在 Discord 開發者後台開啟「Message Content Intent」！\n"
            "👉 請前往：https://discord.com/developers/applications/\n"
            "👉 點選你的 Bot 應用程式 -> 左側點擊「Bot」頁籤\n"
            "👉 往下滑找到「Privileged Gateway Intents」區塊\n"
            "👉 將【Message Content Intent】切換為開啟 (ON)，並按下「Save Changes」！\n"
            "👉 儲存後重新執行啟動腳本即可順利啟動。\n"
            + "=" * 65
        )
        sys.exit(1)
