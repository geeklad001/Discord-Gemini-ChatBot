"""Admin, reset, reload, models, and context inspection Mixin for AssistantCog."""

import asyncio
import json
import shlex
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import discord
from discord.ext import commands

from core import context_summary
from core.config import (
    BASE_DIR,
    apply_runtime_overrides,
    init_runtime_env,
    is_bot_owner,
    load_settings,
    resolve_prompt_path,
    truncate_embed_text,
)
from core.llm_client import get_active_model_cooldowns, reset_model_cooldowns
from core.llm_profiles import (
    delete_db_profile,
    get_db_profile,
    load_all_profiles,
    redact_llm_secrets,
    resolve_model_profile,
    resolve_profile_api_key,
    set_active_settings,
    upsert_db_profile,
)
from core.openai_adapter import list_openai_models
from core.owner_views import send_with_owner_details

from ._deps import get_assistant_db, get_chat_pipeline, get_game_wiki_engine


class AssistantAdminMixin:
    """Mixin implementing !reset, !reload, !models, and !context commands."""

    async def _handle_reset_context(self, ctx: commands.Context, action: Optional[str] = None):
        """手動重設（或復原）當前頻道或討論串的上下文記憶（並持久化至 SQLite）。"""
        chat_pipeline = get_chat_pipeline()
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
            self.bot, self.settings, ctx.author
        ):
            return

        if not self.settings.enable_japanese_mode and not await self._has_community_mod_or_owner(ctx):
            await ctx.send("🔒 社群模式下僅限管理員（管理訊息權限）或機器人擁有者可重設對話記憶。")
            return

        cid = ctx.channel.id
        act = (action or "").strip().lower()
        if act in ("undo", "restore", "cancel", "revert", "復原", "撤銷", "取消"):
            if (
                self.settings.enable_japanese_mode
                and not isinstance(ctx.channel, discord.Thread)
                and cid in (self.settings.target_channel_id, self.settings.tts_channel_id)
            ):
                cleared_main = await asyncio.to_thread(
                    chat_pipeline.clear_channel_reset_timestamp, self.settings.target_channel_id
                )
                cleared_tts = False
                if self.settings.tts_channel_id and self.settings.tts_channel_id != self.settings.target_channel_id:
                    cleared_tts = await asyncio.to_thread(
                        chat_pipeline.clear_channel_reset_timestamp, self.settings.tts_channel_id
                    )
                if cleared_main or cleared_tts:
                    await ctx.send("🔄 **對話記憶已復原！** 已撤銷先前的重設標記，接下來會重新接續重設前的頻道上下文。")
                    self.logger.info("已復原日語學習雙頻道上下文記憶。")
                else:
                    await ctx.send("ℹ️ 目前此頻道並沒有生效中的重設標記，本來就會讀取先前對話歷史。")
                return

            cleared = await asyncio.to_thread(chat_pipeline.clear_channel_reset_timestamp, cid)
            if cleared:
                await ctx.send("🔄 **對話記憶已復原！** 已撤銷先前的重設標記，接下來會重新接續重設前的頻道上下文。")
                self.logger.info(f"頻道/討論串 {cid} 已復原上下文記憶。")
            else:
                await ctx.send("ℹ️ 目前此頻道並沒有生效中的重設標記，本來就會讀取先前對話歷史。")
            return

        now = datetime.now(timezone.utc)

        if isinstance(ctx.channel, discord.Thread):
            await asyncio.to_thread(chat_pipeline.record_channel_reset_timestamp, cid, now)
            await ctx.send("🧹 **當前討論串的對話記憶已重設。** 隨時可以開啟新話題。")
            self.logger.info(f"討論串 {cid} 已重設上下文。")
            return

        if not self.settings.enable_japanese_mode or cid not in (
            self.settings.target_channel_id,
            self.settings.tts_channel_id,
        ):
            await asyncio.to_thread(chat_pipeline.record_channel_reset_timestamp, cid, now)
            await ctx.send("🧹 **對話記憶已重設。** 過去的上下文已清除，隨時可以開啟新話題。")
            self.logger.info(f"頻道 {cid} 已重設上下文。")
            return

        await asyncio.to_thread(
            chat_pipeline.record_channel_reset_timestamp, self.settings.target_channel_id, now
        )
        main_ch = self.bot.get_channel(self.settings.target_channel_id)
        if main_ch:
            await main_ch.send("🧹 **日語共學記憶已重設！** 過去的對話已清除，可以隨時開啟新話題。")
        elif cid == self.settings.target_channel_id:
            await ctx.send("🧹 **日語共學記憶已重設！** 過去的對話已清除，可以隨時開啟新話題。")

        if self.settings.tts_channel_id and self.settings.tts_channel_id != self.settings.target_channel_id:
            await asyncio.to_thread(
                chat_pipeline.record_channel_reset_timestamp, self.settings.tts_channel_id, now
            )
            tts_ch = self.bot.get_channel(self.settings.tts_channel_id)
            if tts_ch:
                await tts_ch.send("🧹 **日語共學記憶已重設！**")
            elif cid == self.settings.tts_channel_id:
                await ctx.send("🧹 **日語共學記憶已重設！**")

        self.logger.info("已重設日語學習雙頻道上下文記憶。")

    async def _handle_reload_command(self, ctx: commands.Context):
        """熱重載人設提示詞檔案與知識庫索引（修改 .txt / wiki 後可立即檢查生效）。"""
        chat_pipeline = get_chat_pipeline()
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings) and not await is_bot_owner(
            self.bot, self.settings, ctx.author
        ):
            return

        if not await self._has_admin_or_owner(ctx):
            await ctx.send("🔒 僅限機器人擁有者或伺服器管理員可使用 `/admin reload`。")
            return

        checked: list[str] = []
        prompt_files = [self.settings.general_prompt_file]
        if self.settings.enable_japanese_mode:
            prompt_files.append(self.settings.system_prompt_file)

        def _read_prompt_sync(path: Path) -> Optional[str]:
            if not path.is_file():
                return None
            return path.read_text(encoding="utf-8").strip()

        for fname in prompt_files:
            p_path = resolve_prompt_path(fname)
            try:
                content = await asyncio.to_thread(_read_prompt_sync, p_path)
            except Exception as e:
                self.logger.error(f"❌ 讀取提示詞檔案 {p_path} 失敗: {e}", exc_info=True)
                await ctx.send("⚠️ 部分設定重新載入失敗，請稍後再試或聯絡擁有者。")
                return
            if content is not None:
                checked.append(f"`{p_path.name}`（{len(content)} 字）")
            else:
                checked.append(f"`{p_path.name}`（未找到，將使用內建預設人設）")

        wiki_detail = ""
        if self.settings.enable_game_wiki:
            game_wiki_engine = get_game_wiki_engine()
            entries = await asyncio.to_thread(game_wiki_engine.load_wiki_entries, force_reload=True)
            wiki_detail = f"已重新載入（共 {len(entries)} 筆條目）"

        env_detail = ""
        env_path = BASE_DIR / self.settings.env_file
        has_env_file = await asyncio.to_thread(env_path.is_file)
        if self.settings.discord_bot_token != "tok" and has_env_file:
            try:
                def _reload_env_sync():
                    init_runtime_env(argv=[f"--env={self.settings.env_file}"], override=True)
                    return load_settings(self.settings.env_file)

                refreshed = await asyncio.to_thread(_reload_env_sync)
                self.settings.primary_model = refreshed.primary_model
                self.settings.fallback_models = refreshed.fallback_models
                self.settings.final_fallback_model = refreshed.final_fallback_model
                self.settings.openai_base_url = refreshed.openai_base_url
                self.settings.openai_api_key = refreshed.openai_api_key
                self.settings.openai_default_model = refreshed.openai_default_model
                self.settings.llm_profiles_file = refreshed.llm_profiles_file
                self.settings.enable_user_voice_clone = refreshed.enable_user_voice_clone
                self.settings.tts_clone_approval_mode = refreshed.tts_clone_approval_mode
                self.settings.tts_max_chars = refreshed.tts_max_chars
                self.settings.tts_f5_max_chars = refreshed.tts_f5_max_chars
                self.settings.bot_owner_ids = refreshed.bot_owner_ids
                set_active_settings(self.settings)
                reset_model_cooldowns()
                clone_state = "開啟" if self.settings.enable_user_voice_clone else "關閉"
                env_detail = (
                    f"已同步（首選模型：`{self.settings.primary_model}`"
                    f"｜語音克隆：**{clone_state}**）"
                )
            except Exception as e:
                self.logger.warning(f"⚠️ 重新載入 .env 動態設定失敗: {e}")
                env_detail = "⚠️ 重新載入 .env 動態設定失敗（詳情見後台日誌）"

        assistant_db = get_assistant_db()
        overrides = await asyncio.to_thread(assistant_db.get_runtime_config_overrides)
        applied_overrides = apply_runtime_overrides(self.settings, overrides)
        set_active_settings(self.settings)
        setup_cog = self.bot.get_cog("SetupCog")
        if setup_cog and hasattr(setup_cog, "sync_feature_cogs"):
            try:
                await setup_cog.sync_feature_cogs()
            except Exception as e:
                self.logger.warning(f"⚠️ !setup 模組狀態同步失敗: {e}")
        override_detail = (
            f"已保留 {len(applied_overrides)} 項 `/admin setup` 互動面板動態覆寫"
            if applied_overrides
            else "無（0 項）"
        )

        owner_embed = discord.Embed(title="🔄 重載系統詳情（僅擁有者可見）", color=0x38BDF8)
        owner_embed.add_field(
            name="📝 提示詞檔案",
            value=truncate_embed_text("\n".join(f"• {c}" for c in checked), max_len=950),
            inline=False,
        )
        if wiki_detail:
            owner_embed.add_field(name="📚 遊戲知識庫", value=wiki_detail, inline=False)
        if env_detail:
            owner_embed.add_field(name="⚙️ .env 動態設定", value=env_detail, inline=False)
        owner_embed.add_field(name="🧩 /admin setup 動態覆寫", value=override_detail, inline=False)

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔄 **設定與資料已重新載入完成！**",
            owner_embed=owner_embed,
            button_label="🔒 檢視重載詳情（僅擁有者）",
        )

    @staticmethod
    def _format_profile_summary(prof) -> str:
        opts: list[str] = []
        if prof.temperature is not None:
            opts.append(f"temp={prof.temperature}")
        if prof.top_p is not None:
            opts.append(f"top_p={prof.top_p}")
        if prof.max_tokens is not None:
            opts.append(f"max_tok={prof.max_tokens}")
        if prof.reasoning_effort:
            opts.append(f"reasoning={prof.reasoning_effort}")
        if prof.backend == "openai_compat":
            opts.append(f"think_strip={'on' if prof.strip_think_tags else 'off'}")
        opt_str = f" | {', '.join(opts)}" if opts else ""
        ep_str = f" @ `{prof.base_url}`" if prof.base_url else ""
        return f"• `{prof.profile_id}` [{prof.backend}] → `{prof.model}`{ep_str}{opt_str}"

    @staticmethod
    def _split_profile_tokens(raw_arg: str) -> list[str]:
        try:
            return shlex.split(raw_arg)
        except ValueError:
            return raw_arg.split()

    async def _handle_models_command(
        self,
        ctx: commands.Context,
        action: Optional[str] = None,
        arg: Optional[str] = None,
    ):
        """擁有者專用：檢視或熱切換模型輪替鏈、管理每模型設定檔 (`use` / `profile`) 與端點探測。"""
        chat_pipeline = get_chat_pipeline()
        is_owner = await is_bot_owner(self.bot, self.settings, ctx.author)
        if not is_owner:
            if chat_pipeline.is_target_channel(ctx.channel, self.settings):
                await ctx.send("🔒 此指令僅限機器人擁有者使用。")
            return

        if action is None and arg is None:
            raw_content = getattr(getattr(ctx, "message", None), "content", None)
            if isinstance(raw_content, str):
                stripped = raw_content.strip()
                lower_s = stripped.lower()
                for prefix in ("!models", "!模型"):
                    if lower_s.startswith(prefix) and (len(stripped) == len(prefix) or stripped[len(prefix)].isspace()):
                        tail = stripped[len(prefix):].strip()
                        if tail:
                            parts = tail.split(None, 1)
                            action = parts[0]
                            arg = parts[1] if len(parts) > 1 else None
                        break

        act = (action or "").strip().lower()
        assistant_db = get_assistant_db()

        if act in ("use", "switch", "切換"):
            target_ref = (arg or "").strip()
            if not target_ref:
                err_embed = discord.Embed(
                    title="❓ 請指定要切換的模型或設定檔名稱",
                    description="用法：`/admin model_use <profile_id 或模型名稱>`\n例如：`/admin model_use qwen4-35b`、`/admin model_use openai:qwen3-8b`、`/admin model_use gemini-flash-lite-latest`",
                    color=0xF59E0B,
                )
                await send_with_owner_details(
                    ctx,
                    bot=self.bot,
                    settings=self.settings,
                    public_content="🔐 **模型切換說明已就緒**，請點擊下方按鈕檢視。",
                    owner_embed=err_embed,
                    button_label="🔒 檢視說明（僅擁有者）",
                    owner_only_command=True,
                )
                return

            prof = resolve_model_profile(target_ref, settings=self.settings)
            if prof.backend == "openai_compat" and not (prof.base_url or self.settings.openai_base_url):
                err_embed = discord.Embed(
                    title="❌ 尚未設定 OpenAI 相容端點網址",
                    description=(
                        f"設定檔 `{target_ref}` 使用 `openai_compat` 後端，但尚未設定 `base_url` 或 `OPENAI_BASE_URL`。\n"
                        "請先使用 `/admin model_profile action:add profile_id:<id> model:<model> base_url:<http://...>` 建立設定檔，或在 `.env` 設定 `OPENAI_BASE_URL`。"
                    ),
                    color=0xEF4444,
                )
                await send_with_owner_details(
                    ctx,
                    bot=self.bot,
                    settings=self.settings,
                    public_content="🔐 **模型切換失敗**，請點擊下方按鈕檢視原因。",
                    owner_embed=err_embed,
                    button_label="🔒 檢視錯誤詳情（僅擁有者）",
                    owner_only_command=True,
                )
                return

            await asyncio.to_thread(assistant_db.set_runtime_config_override, "primary_model", target_ref)
            apply_runtime_overrides(self.settings, {"primary_model": target_ref})
            set_active_settings(self.settings)
            reset_model_cooldowns()

            ep_val = prof.base_url or self.settings.openai_base_url or "（Google AI Studio）"
            ok_embed = discord.Embed(
                title="🤖 首選模型已熱切換（免重啟生效）",
                description=(
                    f"**首選 (`PRIMARY_MODEL`)**：`{self.settings.primary_model}`\n"
                    f"**後端引擎**：`{prof.backend}`｜**實際模型名**：`{prof.model}`\n"
                    f"**目標端點**：`{ep_val if prof.backend == 'openai_compat' else 'Google Gemini API'}`\n"
                    f"**目前備援鏈**：`{', '.join(self.settings.fallback_models) or '無'}`"
                ),
                color=0x22C55E,
            )
            await send_with_owner_details(
                ctx,
                bot=self.bot,
                settings=self.settings,
                public_content="🔐 **首選模型設定已更新**，請點擊下方按鈕以私人卡片檢視。",
                owner_embed=ok_embed,
                button_label="🔒 檢視切換結果（僅擁有者）",
                owner_only_command=True,
            )
            return

        if act in ("profile", "profiles", "p"):
            tokens = self._split_profile_tokens((arg or "").strip())
            sub = tokens[0].lower() if tokens else "list"
            rest = tokens[1:]

            if sub in ("list", "ls", "show"):
                profiles = load_all_profiles(self.settings)
                lines = [self._format_profile_summary(p) for p in profiles.values()]
                emb = discord.Embed(
                    title="📋 已註冊模型設定檔 (Profiles)",
                    description=truncate_embed_text(
                        "\n".join(lines) if lines else "目前尚無自訂模型設定檔（僅使用預設 Gemini 名稱）。",
                        max_len=3800,
                    ),
                    color=0x38BDF8,
                )
                emb.set_footer(text="新增：/admin model_profile action:add｜修改：action:set｜刪除：action:del")
                await send_with_owner_details(
                    ctx,
                    bot=self.bot,
                    settings=self.settings,
                    public_content="🔐 **模型設定檔清單已就緒**，請點擊下方按鈕以私人卡片檢視。",
                    owner_embed=emb,
                    button_label="🔒 檢視設定檔（僅擁有者）",
                    owner_only_command=True,
                )
                return

            if sub in ("del", "delete", "rm", "remove"):
                pid = rest[0].strip() if rest else ""
                deleted = await asyncio.to_thread(delete_db_profile, pid) if pid else False
                emb = discord.Embed(
                    title="🗑️ 模型設定檔刪除結果",
                    description=(
                        f"✅ 已從資料庫移除模型設定檔 `{pid}`。"
                        if deleted
                        else f"ℹ️ 資料庫中找不到模型設定檔 `{pid or '（未指定）'}`（JSON 檔案定義之設定檔請直接編輯 JSON）。"
                    ),
                    color=0x22C55E if deleted else 0xF59E0B,
                )
                await send_with_owner_details(
                    ctx,
                    bot=self.bot,
                    settings=self.settings,
                    public_content="🔐 **模型設定檔操作完成**，請點擊下方按鈕檢視。",
                    owner_embed=emb,
                    button_label="🔒 檢視結果（僅擁有者）",
                    owner_only_command=True,
                )
                return

            if sub in ("add", "set", "upsert", "edit"):
                if not rest:
                    err_embed = discord.Embed(
                        title="❓ 缺少設定檔 ID",
                        description=(
                            "用法：\n"
                            "• `/admin model_profile action:add profile_id:<id> model:<model> [base_url:http://url] [temperature:0.6 top_p:0.9 ...]`\n"
                            "• `/admin model_profile action:set profile_id:<id> temperature:0.5 reasoning_effort:low strip_think_tags:True`"
                        ),
                        color=0xF59E0B,
                    )
                    await send_with_owner_details(
                        ctx,
                        bot=self.bot,
                        settings=self.settings,
                        public_content="🔐 **模型設定檔語法說明**，請點擊下方按鈕檢視。",
                        owner_embed=err_embed,
                        button_label="🔒 檢視說明（僅擁有者）",
                        owner_only_command=True,
                    )
                    return

                pid = rest[0].strip()
                positional: list[str] = []
                kv_updates: dict[str, Any] = {}
                for tok in rest[1:]:
                    if "=" in tok:
                        k, v = tok.split("=", 1)
                        k_clean = k.strip()
                        v_clean = v.strip()
                        if k_clean == "extra_body":
                            kv_updates[k_clean] = v_clean
                        else:
                            kv_updates[k_clean] = None if v_clean.lower() in ("none", "null") else v_clean
                    else:
                        positional.append(tok)

                base_dict: dict[str, Any] = {"profile_id": pid, "backend": "openai_compat"}
                existing_db = await asyncio.to_thread(get_db_profile, pid)
                if existing_db is not None:
                    base_dict = asdict(existing_db)
                elif sub in ("set", "edit"):
                    existing_all = load_all_profiles(self.settings).get(pid)
                    if existing_all is not None:
                        base_dict = asdict(existing_all)

                if positional:
                    if not base_dict.get("model") or sub in ("add", "upsert"):
                        base_dict["model"] = positional[0]
                    elif len(positional) >= 1 and not positional[0].startswith(("http://", "https://")):
                        base_dict["model"] = positional[0]
                    for extra_pos in positional[1:]:
                        if extra_pos.startswith(("http://", "https://")):
                            base_dict["base_url"] = extra_pos

                base_dict.update(kv_updates)
                if base_dict.get("backend", "openai_compat") == "openai_compat" and not base_dict.get("base_url") and self.settings.openai_base_url:
                    base_dict["base_url"] = self.settings.openai_base_url

                try:
                    saved = await asyncio.to_thread(upsert_db_profile, base_dict)
                    emb = discord.Embed(
                        title="✅ 模型設定檔已儲存",
                        description=self._format_profile_summary(saved),
                        color=0x22C55E,
                    )
                except ValueError as exc:
                    emb = discord.Embed(
                        title="❌ 模型設定檔驗證失敗",
                        description=redact_llm_secrets(str(exc), self.settings),
                        color=0xEF4444,
                    )

                await send_with_owner_details(
                    ctx,
                    bot=self.bot,
                    settings=self.settings,
                    public_content="🔐 **模型設定檔已處理**，請點擊下方按鈕檢視。",
                    owner_embed=emb,
                    button_label="🔒 檢視設定檔結果（僅擁有者）",
                    owner_only_command=True,
                )
                return

            unknown_emb = discord.Embed(
                title="❓ 未知的 profile 子指令",
                description="可用子指令：`list`、`add`、`set`、`del`",
                color=0xF59E0B,
            )
            await send_with_owner_details(
                ctx,
                bot=self.bot,
                settings=self.settings,
                public_content="🔐 **模型設定檔指令說明**，請點擊下方按鈕檢視。",
                owner_embed=unknown_emb,
                button_label="🔒 檢視說明（僅擁有者）",
                owner_only_command=True,
            )
            return

        # 預設檢視：模型輪替鏈、設定檔清單、冷卻與端點可用模型
        cooldowns = get_active_model_cooldowns()
        cd_text = (
            "\n".join(f"• `{m}`：剩餘 {sec} 秒" for m, sec in cooldowns.items())
            if cooldowns
            else "無（全部模型皆處於就緒狀態）"
        )
        active_prof = resolve_model_profile(self.settings.primary_model, settings=self.settings)
        backend_tag = (
            f"OpenAI 相容 (`{active_prof.model}` @ `{active_prof.base_url or self.settings.openai_base_url or '未設URL'}`)"
            if active_prof.backend == "openai_compat"
            else f"Google Gemini (`{active_prof.model}`)"
        )
        embed = discord.Embed(
            title="🤖 模型輪替、後端設定檔與可用狀態",
            color=0x38BDF8,
        )
        embed.add_field(
            name="📌 目前設定的模型順序",
            value=truncate_embed_text(
                f"**首選 (`PRIMARY_MODEL`)**：`{self.settings.primary_model}`（{backend_tag}）\n"
                f"**備援 (`FALLBACK_MODELS`)**：`{', '.join(self.settings.fallback_models) or '無'}`\n"
                f"**最終保底 (`FINAL_FALLBACK_MODEL`)**：`{self.settings.final_fallback_model or '已停用'}`",
                max_len=950,
            ),
            inline=False,
        )

        profiles = load_all_profiles(self.settings)
        if profiles:
            prof_lines = [self._format_profile_summary(p) for p in list(profiles.values())[:15]]
            embed.add_field(
                name=f"📋 已註冊模型設定檔（共 {len(profiles)} 筆）",
                value=truncate_embed_text("\n".join(prof_lines), max_len=950),
                inline=False,
            )

        embed.add_field(name="⏳ 目前 429 冷卻中模型", value=truncate_embed_text(cd_text, 900), inline=False)

        if self.gemini_client and hasattr(getattr(self.gemini_client, "aio", None), "models"):
            try:
                lite_models: list[str] = []
                other_flash: list[str] = []
                pager = await asyncio.wait_for(self.gemini_client.aio.models.list(), timeout=10.0)
                async for item in pager:
                    raw_name = str(getattr(item, "name", "") or "")
                    short_name = raw_name.removeprefix("models/")
                    actions = [str(a) for a in (getattr(item, "supported_actions", None) or [])]
                    if actions and "generateContent" not in actions:
                        continue
                    low = short_name.lower()
                    if "flash-lite" in low:
                        lite_models.append(short_name)
                    elif "flash" in low or "hydrogen" in low or "gemma" in low:
                        other_flash.append(short_name)
                    if len(lite_models) + len(other_flash) >= 35:
                        break
                api_lines = []
                if lite_models:
                    api_lines.append("**Flash-Lite 系列**：\n" + "\n".join(f"• `{m}`" for m in lite_models[:12]))
                if other_flash:
                    api_lines.append("**Flash / Hydrogen / Gemma 備援系列**：\n" + "\n".join(f"• `{m}`" for m in other_flash[:12]))
                embed.add_field(
                    name="🌐 AI Studio 即時可用模型（節錄）",
                    value=truncate_embed_text("\n".join(api_lines) if api_lines else "查無支援文字生成的模型", 950),
                    inline=False,
                )
            except Exception as exc:
                self.logger.warning(f"⚠️ 查詢 AI Studio 模型清單失敗: {exc}")
                embed.add_field(
                    name="🌐 AI Studio 即時可用模型",
                    value="⚠️ 暫時無法連線取得模型清單，請稍後再試。",
                    inline=False,
                )

        probe_url = (
            active_prof.base_url
            if (active_prof.backend == "openai_compat" and active_prof.base_url)
            else self.settings.openai_base_url
        )
        if probe_url:
            try:
                probe_key = resolve_profile_api_key(active_prof, self.settings) if active_prof.backend == "openai_compat" else self.settings.openai_api_key
                oa_models = await list_openai_models(probe_url, api_key=probe_key, timeout=5.0)
                oa_text = (
                    "\n".join(f"• `{m}`" for m in oa_models[:15])
                    if oa_models
                    else "端點已回應，但未回傳模型清單。"
                )
                embed.add_field(
                    name=f"🔌 OpenAI 相容端點模型（`{probe_url}`）",
                    value=truncate_embed_text(oa_text, 950),
                    inline=False,
                )
            except Exception as exc:
                err_safe = redact_llm_secrets(str(exc), self.settings)
                embed.add_field(
                    name=f"🔌 OpenAI 相容端點模型（`{probe_url}`）",
                    value=truncate_embed_text(f"⚠️ 暫時無法連線：{err_safe[:200]}", 950),
                    inline=False,
                )

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="🔐 **系統運行狀態報告已就緒**，請點擊下方按鈕以私人卡片檢視。",
            owner_embed=embed,
            button_label="🔒 檢視系統詳情（僅擁有者）",
            owner_only_command=True,
        )

    async def _handle_context_command(self, ctx: commands.Context, action: Optional[str] = None):
        """檢視或清除當前頻道的視窗記憶、!reset 狀態與滾動對話摘要。"""
        chat_pipeline = get_chat_pipeline()
        assistant_db = get_assistant_db()
        if not chat_pipeline.is_target_channel(ctx.channel, self.settings):
            return

        no_mention = discord.AllowedMentions.none()
        is_thread = isinstance(ctx.channel, discord.Thread)
        source_cid = (
            self.settings.target_channel_id
            if (
                self.settings.enable_japanese_mode
                and not is_thread
                and ctx.channel.id == self.settings.tts_channel_id
            )
            else ctx.channel.id
        )

        act = (action or "").strip().lower()
        if act in ("clear", "reset", "del", "清除"):
            if not self.settings.enable_japanese_mode and not await self._has_community_mod_or_owner(ctx):
                await ctx.send(
                    "🔒 社群模式下僅限管理員（管理訊息權限）或機器人擁有者可清除滾動對話摘要。",
                    allowed_mentions=no_mention,
                )
                return
            deleted = await asyncio.to_thread(assistant_db.delete_channel_summary, source_cid)
            if deleted:
                await ctx.send(
                    "🧹 已清除此頻道的滾動對話摘要快取（不會影響既有的近期原文視窗與長期記憶）。",
                    allowed_mentions=no_mention,
                )
            else:
                await ctx.send("ℹ️ 此頻道目前沒有已儲存的滾動對話摘要。", allowed_mentions=no_mention)
            return

        reset_after = await asyncio.to_thread(chat_pipeline.get_effective_reset_timestamp, source_cid)
        summary_row = await asyncio.to_thread(
            context_summary.get_valid_channel_summary,
            source_cid,
            reset_after,
        )
        personal_mems = await asyncio.to_thread(
            assistant_db.get_all_memories,
            scope=assistant_db.MEMORY_SCOPE_PERSONAL,
            user_id=ctx.author.id,
        )
        shared_mems = await asyncio.to_thread(
            assistant_db.get_all_memories,
            scope=assistant_db.MEMORY_SCOPE_SHARED,
        )

        base_limit = (
            self.settings.thread_window_limit
            if is_thread
            else self.settings.sliding_window_limit
        )
        summary_active = bool(self.settings.enable_rolling_summary and summary_row)
        effective_recent_limit = (
            min(base_limit, self.settings.rolling_summary_recent_limit)
            if summary_active
            else base_limit
        )
        window_label = "討論串視窗 (`THREAD_WINDOW_LIMIT`)" if is_thread else "頻道視窗 (`SLIDING_WINDOW_LIMIT`)"
        window_val = (
            f"• 類型：{window_label}\n"
            f"• 原始上限：**{base_limit}** 則｜目前實際載入近期原文上限：**{effective_recent_limit}** 則\n"
            f"• 回覆鏈追蹤深度：`{self.settings.reply_chain_max_depth}` 層"
        )

        if reset_after is not None:
            reset_taipei = (
                reset_after.astimezone(assistant_db.TZ_TAIPEI)
                if reset_after.tzinfo is not None
                else reset_after
            )
            reset_val = f"⛔ 生效中（`{reset_taipei.strftime('%Y-%m-%d %H:%M:%S')}` 起，可用 `/admin reset undo:True` 復原）"
        else:
            reset_val = "✅ 無生效中的重設標記（正常接續對話歷史）"

        if not self.settings.enable_rolling_summary:
            summary_val = "⚪ 目前未啟用較早對話摘要"
            owner_summary_val = "⚪ 已停用（`ENABLE_ROLLING_SUMMARY=false`）"
        elif summary_row:
            covered_count = int(summary_row.get("covered_msg_count") or 0)
            updated_at = str(summary_row.get("updated_at") or "").strip() or "未知"
            raw_sum = str(summary_row.get("summary_text") or "").strip()
            preview = truncate_embed_text(raw_sum, max_len=min(context_summary.SUMMARY_MAX_CHARS, 700))
            quoted_preview = "\n".join(f"> {line}" for line in preview.splitlines()) if preview else "> （空白）"
            summary_val = f"🟢 生效中（更新於 `{updated_at}`）\n{quoted_preview}"
            owner_summary_val = (
                f"🟢 生效中（已壓縮 **{covered_count}** 則較早訊息｜"
                f"觸發閾值：`{self.settings.rolling_summary_trigger_messages}` 則｜"
                f"摘要啟用後近期原文上限：`{self.settings.rolling_summary_recent_limit}` 則）"
            )
        else:
            summary_val = "🟡 尚未產生摘要（累積較多對話後會自動整理）"
            owner_summary_val = (
                f"🟡 尚未產生（觸發閾值：`{self.settings.rolling_summary_trigger_messages}` 則溢出舊訊息｜"
                f"摘要啟用後近期原文上限：`{self.settings.rolling_summary_recent_limit}` 則）"
            )

        quota_val = (
            f"• 個人記憶（{ctx.author.display_name}）：**{len(personal_mems)} / {assistant_db.MAX_PERSONAL_MEMORIES_PER_USER}** 筆\n"
            f"• 共用記憶：**{len(shared_mems)} / {assistant_db.MAX_SHARED_MEMORIES_TOTAL}** 筆"
        )

        embed = discord.Embed(title="🧭 頻道記憶與上下文狀態", color=0x60A5FA)
        embed.add_field(name="🔄 /admin reset 重設狀態", value=truncate_embed_text(reset_val, max_len=950), inline=False)
        embed.add_field(name="🗜️ 滾動對話摘要", value=truncate_embed_text(summary_val, max_len=950), inline=False)
        embed.add_field(name="🧠 長期記憶配額", value=truncate_embed_text(quota_val, max_len=950), inline=False)
        embed.set_footer(text="💡 復原重設：/admin reset undo:True｜清除摘要：/admin context clear:True｜管理記憶：/memory list")

        owner_embed = discord.Embed(title="🔍 上下文視窗與摘要參數（僅擁有者可見）", color=0x38BDF8)
        owner_embed.add_field(name="🪟 滑動視窗設定", value=truncate_embed_text(window_val, max_len=950), inline=False)
        owner_embed.add_field(name="🗜️ 滾動摘要參數", value=truncate_embed_text(owner_summary_val, max_len=950), inline=False)

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_embed=embed,
            owner_embed=owner_embed,
            button_label="🔒 檢視視窗參數（僅擁有者）",
            allowed_mentions=no_mention,
        )

    async def _handle_stats_command(self, ctx: commands.Context, arg: Optional[str] = None):
        """擁有者專用：檢視（或清除）LLM 模型呼叫、Fallback、Token 與 Wiki 未命中遙測報表。"""
        chat_pipeline = get_chat_pipeline()
        is_owner = await is_bot_owner(self.bot, self.settings, ctx.author)
        if not is_owner:
            if chat_pipeline.is_target_channel(ctx.channel, self.settings):
                await ctx.send(
                    "🔒 `/admin stats` 運行與模型遙測面板僅限機器人擁有者使用。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            return

        _db = get_assistant_db()
        no_mention = discord.AllowedMentions.none()
        raw_arg = (arg or "").strip()
        if raw_arg.lower() in ("reset", "clear", "清除"):
            llm_deleted, wiki_deleted = await asyncio.to_thread(_db.clear_telemetry_stats)
            await send_with_owner_details(
                ctx,
                bot=self.bot,
                settings=self.settings,
                public_content="🧹 系統遙測統計資料已清除。",
                owner_content=(
                    f"🧹 已清除所有系統遙測統計資料"
                    f"（LLM 每日紀錄：{llm_deleted} 筆、Wiki 未命中紀錄：{wiki_deleted} 筆）。"
                ),
                owner_only_command=True,
                allowed_mentions=no_mention,
            )
            return

        days = 7
        if raw_arg:
            try:
                days = max(1, min(90, int(raw_arg)))
            except ValueError:
                days = 7

        summary = await asyncio.to_thread(_db.get_llm_telemetry_summary, days)
        misses = await asyncio.to_thread(_db.get_wiki_miss_top, 10)

        safe_days = int(summary.get("days") or days)
        calls = int(summary.get("calls") or 0)
        successes = int(summary.get("successes") or 0)
        fallbacks = int(summary.get("fallbacks") or 0)
        err_429 = int(summary.get("err_429") or 0)
        err_503 = int(summary.get("err_503") or 0)
        err_timeout = int(summary.get("err_timeout") or 0)
        err_404 = int(summary.get("err_404") or 0)
        err_other = int(summary.get("err_other") or 0)
        prompt_tok = int(summary.get("prompt_tokens") or 0)
        output_tok = int(summary.get("output_tokens") or 0)
        total_tok = int(summary.get("total_tokens") or 0)
        avg_lat = float(summary.get("avg_latency_ms") or 0.0)

        success_rate = (successes / calls * 100.0) if calls else 0.0
        fallback_rate = (fallbacks / calls * 100.0) if calls else 0.0

        embed = discord.Embed(
            title=f"📊 系統運行與模型遙測統計（近 {safe_days} 天）",
            description=truncate_embed_text(
                f"統計過去 **{safe_days}** 天內的 Gemini API 呼叫效能、備援切換與 Wiki 知識庫未命中熱點。",
                max_len=4000,
            ),
            color=0x38BDF8,
        )

        overview_val = (
            f"• 總呼叫次數：**{calls:,}** 次｜成功率：**{success_rate:.1f}%**（{successes:,} 次）\n"
            f"• 備援切換 (Fallback)：**{fallbacks:,}** 次（{fallback_rate:.1f}%）\n"
            f"• 錯誤分佈：`429`={err_429}｜`503/Timeout`={err_503 + err_timeout}"
            f"（503:{err_503} / Timeout:{err_timeout}）｜`404`={err_404}｜`其他`={err_other}\n"
            f"• Token 用量：Prompt `{prompt_tok:,}` + Output `{output_tok:,}`（合計 `{total_tok:,}`）\n"
            f"• 平均延遲：`{avg_lat:.1f} ms`"
        )
        embed.add_field(
            name="📈 總覽指標",
            value=truncate_embed_text(overview_val, max_len=1000),
            inline=False,
        )

        by_model = (summary.get("by_model") or [])[:8]
        if by_model:
            model_lines: list[str] = []
            for m in by_model:
                m_name = str(m.get("model_name") or "unknown")
                m_calls = int(m.get("calls") or 0)
                m_succ = int(m.get("successes") or 0)
                m_rate = (m_succ / m_calls * 100.0) if m_calls else 0.0
                m_429 = int(m.get("err_429") or 0)
                m_503_to = int(m.get("err_503") or 0) + int(m.get("err_timeout") or 0)
                m_lat = float(m.get("avg_latency_ms") or 0.0)
                m_tok = int(m.get("total_tokens") or 0)
                model_lines.append(
                    f"• `{m_name}`：{m_calls:,} 次（成功率 {m_rate:.0f}%｜429:{m_429} / 503·TO:{m_503_to}｜"
                    f"{m_lat:.0f} ms｜{m_tok:,} tok）"
                )
            model_val = "\n".join(model_lines)
        else:
            model_val = "尚無模型呼叫紀錄。"
        embed.add_field(
            name="🤖 模型呼叫分佈（Top 8）",
            value=truncate_embed_text(model_val, max_len=1000),
            inline=False,
        )

        if misses:
            miss_lines = [
                f"• `{str(item.get('sample_query') or item.get('query_norm') or '').strip()}`"
                f" — **{int(item.get('miss_count') or 0)}** 次（來源：`{str(item.get('source') or 'auto_rag').strip()}`）"
                for item in misses[:10]
            ]
            embed.add_field(
                name="🔍 Wiki 知識庫高頻未命中詞條（Top 10）",
                value=truncate_embed_text("\n".join(miss_lines), max_len=1000),
                inline=False,
            )

        embed.set_footer(text="💡 用法：/admin stats [days:1~90]｜清除紀錄：/admin stats reset:True")

        await send_with_owner_details(
            ctx,
            bot=self.bot,
            settings=self.settings,
            public_content="📊 系統遙測統計報表已備妥。",
            owner_embed=embed,
            button_label="🔒 檢視遙測報表（僅擁有者）",
            owner_only_command=True,
            allowed_mentions=no_mention,
        )
