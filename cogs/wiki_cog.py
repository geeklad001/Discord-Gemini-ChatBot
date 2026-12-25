"""Game Wiki Cog: !wiki command for Contextual-LightRAG knowledge base."""

import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

from discord.ext import commands
from google import genai

from cogs.wiki_views import (
    WikiBrowseView,
    WikiOverviewView,
    WikiPendingReviewView,
    WikiSearchView,
    build_wiki_disambiguation_embed,
    build_wiki_empty_search_embed,
    build_wiki_import_result_embed,
    build_wiki_list_embed,
    build_wiki_overview_embed,
    build_wiki_pending_submitted_embed,
    build_wiki_replace_embed,
)
from cogs.wiki_views import _build_wiki_entry_embed as _build_wiki_entry_embed
from cogs.wiki_views import _resolve_browse_categories as _resolve_browse_categories
from cogs.wiki_views import _split_long_text_pages as _split_long_text_pages
from core.chat_pipeline import is_target_channel
from core.config import MAX_TEXT_ATTACHMENT_BYTES, BotSettings, is_bot_owner
from engines import game_wiki_engine, safety_guardrail


def _active_wiki_title() -> str:
    pack = game_wiki_engine.get_active_wiki_pack()
    return str(pack.get("display_title") or pack.get("pack_name") or "社群知識庫").strip() or "社群知識庫"


def _build_wiki_import_guide() -> str:
    title = _active_wiki_title()
    return (
        f"📥 **【{title}】補充教學**：\n"
        "1️⃣ **單筆快速補充**：\n"
        "`/wiki add keywords:關鍵字1, 關鍵字2 content:這裡填寫詳細設定、機制或攻略說明`\n\n"
        "2️⃣ **多段文本直接貼上**：\n"
        "```text\n"
        "/wiki import\n"
        "【條目一標題 / 別名】\n"
        "這裡寫條目一的詳細內容...\n\n"
        "【條目二標題 / 外文原名】\n"
        "這裡寫條目二的詳細內容...\n"
        "```\n"
        "3️⃣ **直接上傳 `.txt` / `.md` 檔案**：\n"
        "使用 `/wiki import`（選填 `topic` 主題名稱）並**選取 `.txt` 或 `.md` 檔案**發送，系統會自動分段建立索引！"
    )


class WikiCog(commands.Cog):
    """遊戲／社群知識庫查詢與補充管理指令。"""

    def __init__(
        self,
        bot: commands.Bot,
        gemini_client: genai.Client,
        settings: BotSettings,
        logger: logging.Logger,
    ):
        self.bot = bot
        self.gemini_client = gemini_client
        self.settings = settings
        self.logger = logger

    async def _is_reviewer_user(self, user: Any) -> bool:
        if await is_bot_owner(self.bot, self.settings, user):
            return True
        perms = getattr(user, "guild_permissions", None)
        return bool(
            perms
            and (
                getattr(perms, "administrator", False)
                or getattr(perms, "manage_guild", False)
                or getattr(perms, "manage_messages", False)
            )
        )

    async def _has_community_mod_or_owner(self, ctx: commands.Context) -> bool:
        return await self._is_reviewer_user(ctx.author)

    async def _handle_wiki_overview(self, ctx: commands.Context) -> None:
        stats = await asyncio.to_thread(game_wiki_engine.get_wiki_stats)
        embed = build_wiki_overview_embed(stats)
        overview_view = await WikiOverviewView.create(
            enable_safety_guardrail=self.settings.enable_safety_guardrail,
            enable_japanese_mode=self.settings.enable_japanese_mode,
        )
        sent_msg = await ctx.send(embed=embed, view=overview_view)
        overview_view.message = sent_msg

    async def _handle_wiki_browse(self, ctx: commands.Context, rest: str) -> None:
        cat_labels = await asyncio.to_thread(game_wiki_engine.get_category_labels)
        cat_aliases = await asyncio.to_thread(game_wiki_engine.get_category_aliases)
        target_cat = next(iter(cat_labels), "")
        if rest:
            rest_compact = "".join(rest.lower().split())
            alias_hit = cat_aliases.get(rest_compact)
            if alias_hit:
                target_cat = alias_hit
            else:
                for ck, clabel in cat_labels.items():
                    if rest_compact in ck.lower() or rest_compact in "".join(clabel.lower().split()):
                        target_cat = ck
                        break
        browse_view = await WikiBrowseView.create(
            category_key=target_cat,
            page=0,
            enable_safety_guardrail=self.settings.enable_safety_guardrail,
            enable_japanese_mode=self.settings.enable_japanese_mode,
        )
        sent_msg = await ctx.send(embed=browse_view.build_embed(), view=browse_view)
        browse_view.message = sent_msg

    async def _handle_wiki_list(self, ctx: commands.Context) -> None:
        contribs = await asyncio.to_thread(game_wiki_engine.list_community_wiki_entries)
        if not contribs:
            await ctx.reply(
                "📭 目前還沒有群友透過指令補充的條目！\n"
                "💡 歡迎使用 `/wiki add` 或 `/wiki import`（可選填貼文或夾帶 `.txt`/`.md` 檔）來擴充資料庫！",
                mention_author=False,
            )
            return
        await ctx.send(embed=build_wiki_list_embed(contribs))

    async def _handle_wiki_del(self, ctx: commands.Context, rest: str) -> None:
        if not await self._has_community_mod_or_owner(ctx):
            await ctx.reply(
                "🔒 僅限具備管理訊息或管理伺服器權限的管理員或 Bot 擁有者可刪除知識庫條目！",
                mention_author=False,
            )
            return
        if not rest:
            await ctx.reply(
                "⚠️ 請指定要刪除的補充條目編號，例如：`/wiki del entry_id:1`（可先用 `/wiki list` 查看編號）。",
                mention_author=False,
            )
            return
        ok = await asyncio.to_thread(game_wiki_engine.delete_community_wiki_entry, rest)
        if ok:
            await ctx.reply(
                f"🗑️ 已從【{_active_wiki_title()}】刪除群友補充條目 **`{rest}`**，並即時更新檢索索引！",
                mention_author=False,
            )
        else:
            await ctx.reply(
                f"⚠️ 找不到編號為 `{rest}` 的群友補充條目（僅限刪除透過 `/wiki add` / `/wiki import` 新增的 `contrib_N` 條目）。",
                mention_author=False,
            )

    async def _handle_wiki_replace(self, ctx: commands.Context, rest: str) -> None:
        require_approval = getattr(self.settings, "wiki_require_approval", True)
        if not require_approval and not await self._has_community_mod_or_owner(ctx):
            await ctx.reply(
                "🔒 目前設定為直接覆寫模式，僅限具備管理訊息或管理伺服器權限的管理員或 Bot 擁有者可執行知識庫勘誤更新！",
                mention_author=False,
            )
            return
        if not rest or ("|" not in rest and "｜" not in rest):
            await ctx.reply(
                f"🔄 **【{_active_wiki_title()}】條目勘誤更新用法**：\n"
                "• `/wiki replace target:<舊條目ID或關鍵字> new_content:<更新後的內容>`\n"
                "• 範例：`/wiki replace target:example_slang_gg new_content:最新補充與說明...`\n"
                "💡 若不確定舊條目 ID，可先輸入 `/wiki search` 查看該條目底部的 `ID: ...`（或直接點條目卡片上的 **`📝 建議修改 / 勘誤`** 按鈕）。",
                mention_author=False,
            )
            return

        pipe_idx = rest.find("|")
        full_pipe_idx = rest.find("｜")
        sep = "|" if (pipe_idx != -1 and (full_pipe_idx == -1 or pipe_idx < full_pipe_idx)) else "｜"
        target_key, new_content = rest.split(sep, 1)
        target_key = target_key.strip()
        new_content = new_content.strip()
        if not target_key or not new_content:
            await ctx.reply(
                "⚠️ 請同時提供「舊條目 ID（或關鍵字）」與「更新後的內容」，例如：\n"
                "`/wiki replace target:example_slang_gg new_content:最新改版說明...`",
                mention_author=False,
            )
            return

        if self.settings.enable_safety_guardrail:
            guard_res = safety_guardrail.check_prompt_injection(
                new_content,
                enable_japanese_mode=self.settings.enable_japanese_mode,
            )
            if not guard_res.allowed:
                await ctx.reply(
                    guard_res.reply or "⚠️ 內容包含不允許的系統指令語法，無法寫入知識庫。",
                    mention_author=False,
                )
                return

        author_display = getattr(ctx.author, "display_name", str(ctx.author))
        if require_approval:
            author_id = getattr(ctx.author, "id", 0) or 0
            jump_url = getattr(ctx.message, "jump_url", "") or ""
            try:
                sub = await asyncio.to_thread(
                    game_wiki_engine.create_wiki_pending_submission,
                    action_type="replace",
                    target_query=target_key,
                    proposed_body=new_content,
                    submitter_id=author_id,
                    submitter_name=author_display,
                    channel_id=ctx.channel.id,
                    message_jump_url=jump_url,
                )
            except ValueError as exc:
                await ctx.reply(f"⚠️ {exc}", mention_author=False)
                return
            await ctx.reply(
                embed=build_wiki_pending_submitted_embed(sub),
                mention_author=False,
            )
            return

        res = await asyncio.to_thread(
            game_wiki_engine.replace_wiki_entry_with_community_hotfix,
            target_key,
            new_content,
            author_name=author_display,
        )
        if not res.get("success"):
            await ctx.reply(f"⚠️ {res.get('error', '勘誤更新失敗。')}", mention_author=False)
            return

        embed = build_wiki_replace_embed(res["replaced_entry"], res["new_entry"])
        await ctx.reply(embed=embed, mention_author=False)

    async def _collect_wiki_submission_text(
        self,
        ctx: commands.Context,
        rest: str,
    ) -> Optional[tuple[str, str]]:
        """Read `.txt`/`.md` attachments and inline text; returns None if validation/read failed."""
        raw_text_sources: list[str] = []
        default_title = ""

        text_atts = [att for att in ctx.message.attachments if att.filename.lower().endswith((".txt", ".md"))]
        declared_total_bytes = sum((att.size or 0) for att in text_atts)
        if declared_total_bytes > MAX_TEXT_ATTACHMENT_BYTES:
            await ctx.reply(
                f"⚠️ 附件總大小超過 {MAX_TEXT_ATTACHMENT_BYTES // (1024 * 1024)}MB 上限，請分批匯入。",
                mention_author=False,
            )
            return None

        total_read_bytes = 0
        for att in text_atts:
            try:
                file_bytes = await att.read()
            except Exception as e:
                self.logger.warning(f"⚠️ 讀取知識庫附件 {att.filename} 失敗: {e}")
                await ctx.reply(f"⚠️ 讀取附件 `{att.filename}` 失敗，請確認檔案為有效的 UTF-8 純文字檔。", mention_author=False)
                return None

            total_read_bytes += len(file_bytes)
            if total_read_bytes > MAX_TEXT_ATTACHMENT_BYTES:
                await ctx.reply(
                    f"⚠️ 附件總大小超過 {MAX_TEXT_ATTACHMENT_BYTES // (1024 * 1024)}MB 上限，請分批匯入。",
                    mention_author=False,
                )
                return None

            file_str = file_bytes.decode("utf-8", errors="replace").strip()
            if file_str:
                raw_text_sources.append(file_str)
                if not default_title:
                    default_title = Path(att.filename).stem

        if rest:
            if raw_text_sources and "\n" not in rest and "|" not in rest and "｜" not in rest and "【" not in rest:
                default_title = rest.strip()
            else:
                raw_text_sources.insert(0, rest)

        return "\n\n".join(raw_text_sources).strip(), default_title

    async def _commit_wiki_entries(
        self,
        ctx: commands.Context,
        combined_text: str,
        default_title: str = "",
        action_type: str = "add",
    ) -> None:
        if self.settings.enable_safety_guardrail:
            guard_res = safety_guardrail.check_prompt_injection(
                combined_text,
                enable_japanese_mode=self.settings.enable_japanese_mode,
            )
            if not guard_res.allowed:
                await ctx.reply(
                    guard_res.reply or "⚠️ 內容包含不允許的系統指令語法，無法寫入知識庫。",
                    mention_author=False,
                )
                return

        parsed_entries = await asyncio.to_thread(
            game_wiki_engine.parse_community_wiki_blocks,
            combined_text,
            default_title=default_title,
        )
        if not parsed_entries:
            await ctx.reply("⚠️ 無法從輸入內容解析出有效條目，請確認文本不為空。", mention_author=False)
            return

        if len(parsed_entries) > game_wiki_engine.MAX_COMMUNITY_IMPORT_BATCH:
            await ctx.reply(
                f"⚠️ 單次最多僅限新增或匯入 {game_wiki_engine.MAX_COMMUNITY_IMPORT_BATCH} 筆群友條目"
                f"（本次解析出 {len(parsed_entries)} 筆），請分段貼上或分批匯入！",
                mention_author=False,
            )
            return

        author_display = getattr(ctx.author, "display_name", str(ctx.author))
        require_approval = getattr(self.settings, "wiki_require_approval", True)
        if require_approval:
            author_id = getattr(ctx.author, "id", 0) or 0
            jump_url = getattr(ctx.message, "jump_url", "") or ""
            if len(parsed_entries) == 1:
                first = parsed_entries[0]
                proposed_title = str(first.get("name_zh") or "")
                proposed_keywords = ", ".join(first.get("keywords") or [])
                proposed_body = str(first.get("body") or combined_text)
                reason = f"檔案匯入：{default_title}" if default_title else ""
            else:
                proposed_title = ""
                proposed_keywords = ""
                proposed_body = combined_text
                reason = (
                    f"批次匯入 {len(parsed_entries)} 筆（{default_title}）"
                    if default_title
                    else f"批次匯入 {len(parsed_entries)} 筆"
                )
            try:
                sub = await asyncio.to_thread(
                    game_wiki_engine.create_wiki_pending_submission,
                    action_type=action_type,
                    proposed_title=proposed_title,
                    proposed_keywords=proposed_keywords,
                    proposed_body=proposed_body,
                    reason_or_source=reason,
                    submitter_id=author_id,
                    submitter_name=author_display,
                    channel_id=ctx.channel.id,
                    message_jump_url=jump_url,
                )
            except ValueError as e:
                await ctx.reply(f"⚠️ {e}", mention_author=False)
                return
            await ctx.reply(embed=build_wiki_pending_submitted_embed(sub), mention_author=False)
            return

        if not await self._has_community_mod_or_owner(ctx):
            await ctx.reply(
                "🔒 目前設定為直接寫入模式，僅限具備管理訊息或管理伺服器權限的管理員或 Bot 擁有者可直接新增或匯入知識庫條目！",
                mention_author=False,
            )
            return

        parsed_entries = await game_wiki_engine.enrich_community_entries_with_ai(
            self.gemini_client,
            self.settings.models_to_try,
            parsed_entries,
            disable_safety_settings=self.settings.disable_safety_settings,
            final_fallback_model=self.settings.final_fallback_model,
        )

        try:
            added = await asyncio.to_thread(
                game_wiki_engine.add_community_wiki_entries,
                parsed_entries,
                author_name=author_display,
            )
        except ValueError as e:
            await ctx.reply(f"⚠️ {e}", mention_author=False)
            return
        stats = await asyncio.to_thread(game_wiki_engine.get_wiki_stats)

        embed = build_wiki_import_result_embed(added, stats["total"])
        await ctx.reply(embed=embed, mention_author=False)

    async def _handle_wiki_add(self, ctx: commands.Context, rest: str) -> None:
        if ctx.message.attachments:
            await self._handle_wiki_import(ctx, rest)
            return
        if not rest.strip():
            await ctx.reply(_build_wiki_import_guide(), mention_author=False)
            return
        await self._commit_wiki_entries(ctx, rest.strip(), action_type="add")

    async def _handle_wiki_import(self, ctx: commands.Context, rest: str) -> None:
        collected = await self._collect_wiki_submission_text(ctx, rest)
        if collected is None:
            return
        combined_text, default_title = collected
        if not combined_text:
            await ctx.reply(_build_wiki_import_guide(), mention_author=False)
            return
        await self._commit_wiki_entries(ctx, combined_text, default_title=default_title, action_type="import")

    async def _handle_wiki_pending(self, ctx: commands.Context, rest: str) -> None:
        if not await self._has_community_mod_or_owner(ctx):
            await ctx.reply(
                f"🔒 僅限具備管理訊息或管理伺服器權限的伺服器管理員或 Bot 擁有者可審核【{_active_wiki_title()}】待審提案！",
                mention_author=False,
            )
            return

        tokens = rest.split(maxsplit=2) if rest else []
        sub_action = tokens[0].lower() if tokens else ""

        if not sub_action or sub_action in ("list", "清單"):
            subs = await asyncio.to_thread(game_wiki_engine.list_wiki_pending_submissions, "pending", 25)
            view = WikiPendingReviewView(
                submissions=subs,
                is_reviewer_fn=lambda inter: self._is_reviewer_user(inter.user),
                bot=self.bot,
                settings=self.settings,
            )
            sent_msg = await ctx.send(embed=view.build_embed(), view=view)
            view.message = sent_msg
            return

        if len(tokens) < 2 or not tokens[1].lstrip("#").isdigit():
            await ctx.reply(
                "📋 **Wiki 待審提案管理用法**：\n"
                "• `/wiki pending` — 開啟互動式 Git Diff 審核面板\n"
                "• `/wiki pending action:approve submission_id:<編號>` — 核准並熱重載生效\n"
                "• `/wiki pending action:reject submission_id:<編號>` — 退回提案\n"
                "• `/wiki pending action:resolve submission_id:<編號>` — 標記為已離線合併 (`applied_externally`)",
                mention_author=False,
            )
            return

        sub_id = int(tokens[1].lstrip("#"))
        note = tokens[2].strip() if len(tokens) > 2 else ""
        reviewer_name = getattr(ctx.author, "display_name", str(ctx.author))
        reviewer_id = getattr(ctx.author, "id", 0) or 0

        if sub_action in ("approve", "核准", "通過"):
            try:
                res = await asyncio.to_thread(
                    game_wiki_engine.approve_wiki_pending_submission,
                    sub_id,
                    reviewer_id=reviewer_id,
                    reviewer_name=reviewer_name,
                    review_note=note,
                )
            except Exception as exc:
                self.logger.error(f"❌ 核准 Wiki 提案 #{sub_id} 寫入失敗: {exc}", exc_info=True)
                await ctx.reply(f"⚠️ 核准提案 **`#{sub_id}`** 時寫入失敗，狀態已保留為待審，請稍後再試。", mention_author=False)
                return
            if not res.get("success"):
                await ctx.reply(f"⚠️ {res.get('error', '核准失敗。')}", mention_author=False)
                return
            applied = res.get("applied_entries") or []
            ids_text = "、".join(f"`{e['id']}`" for e in applied[:6]) or "`(已寫入)`"
            await ctx.reply(
                f"✅ 已核准提案 **`#{sub_id}`**，已寫入並熱重載生效：{ids_text}",
                mention_author=False,
            )
            return

        if sub_action in ("reject", "退回", "拒絕"):
            updated = await asyncio.to_thread(
                game_wiki_engine.update_wiki_pending_status,
                sub_id,
                "rejected",
                reviewer_id=reviewer_id,
                reviewer_name=reviewer_name,
                review_note=note,
            )
            if updated is None:
                await ctx.reply(f"⚠️ 找不到待審提案 `#{sub_id}`。", mention_author=False)
                return
            note_suffix = f"（備註：{note}）" if note else ""
            await ctx.reply(f"❌ 已退回提案 **`#{sub_id}`**{note_suffix}", mention_author=False)
            return

        if sub_action in ("resolve", "applied", "合併", "已合併"):
            updated = await asyncio.to_thread(
                game_wiki_engine.update_wiki_pending_status,
                sub_id,
                "applied_externally",
                reviewer_id=reviewer_id,
                reviewer_name=reviewer_name,
                review_note=note,
            )
            if updated is None:
                await ctx.reply(f"⚠️ 找不到待審提案 `#{sub_id}`。", mention_author=False)
                return
            note_suffix = f"（備註：{note}）" if note else ""
            await ctx.reply(
                f"📦 已將提案 **`#{sub_id}`** 標記為 `applied_externally`（已離線合併）{note_suffix}",
                mention_author=False,
            )
            return

        await ctx.reply(
            "⚠️ 未知的子指令，請使用 `/wiki pending`（`panel`、`approve`、`reject` 或 `resolve`）。",
            mention_author=False,
        )

    async def _handle_wiki_search(self, ctx: commands.Context, raw_arg: str) -> None:
        search_res = await asyncio.to_thread(game_wiki_engine.search_wiki_interactive, raw_arg)
        mode = search_res["mode"]

        if mode == "category":
            browse_view = await WikiBrowseView.create(
                category_key=search_res["category_key"],
                page=0,
                enable_safety_guardrail=self.settings.enable_safety_guardrail,
                enable_japanese_mode=self.settings.enable_japanese_mode,
            )
            sent_msg = await ctx.send(embed=browse_view.build_embed(), view=browse_view)
            browse_view.message = sent_msg
            return

        if mode in ("results", "suggestions"):
            results = search_res["results"]
            related_entries = search_res["related_entries"]
            dynamic_notes = search_res["dynamic_notes"]

            if results:
                display_entries = (results + related_entries)[:25]
                related_ids = {r["id"] for r in related_entries}
                search_view = WikiSearchView(
                    query=raw_arg,
                    entries=display_entries,
                    focused_snippets=search_res["focused_snippets"],
                    dynamic_notes=dynamic_notes,
                    related_ids=related_ids,
                    is_suggestion_mode=(mode == "suggestions"),
                    enable_safety_guardrail=self.settings.enable_safety_guardrail,
                    enable_japanese_mode=self.settings.enable_japanese_mode,
                )
                sent_msg = await ctx.send(embed=search_view.build_embed(), view=search_view)
                search_view.message = sent_msg
                return

            if dynamic_notes:
                await ctx.send(embed=build_wiki_disambiguation_embed(raw_arg, dynamic_notes))
                return

        overview_view = await WikiOverviewView.create(
            enable_safety_guardrail=self.settings.enable_safety_guardrail,
            enable_japanese_mode=self.settings.enable_japanese_mode,
        )
        sent_msg = await ctx.send(embed=build_wiki_empty_search_embed(raw_arg), view=overview_view)
        overview_view.message = sent_msg

    @commands.command(name="wiki", aliases=["圖鑑", "黑話"])
    async def wiki_command(self, ctx: commands.Context, *, query: Optional[str] = None):
        """查詢與擴充遊戲／社群知識庫。"""
        if not is_target_channel(ctx.channel, self.settings):
            return

        if not self.settings.enable_game_wiki:
            await ctx.send("ℹ️ 此伺服器目前未啟用社群知識庫功能。")
            return

        raw_arg = (query or "").strip()
        has_text_attachment = any(
            att.filename.lower().endswith((".txt", ".md")) for att in ctx.message.attachments
        )
        if not raw_arg and has_text_attachment:
            raw_arg = "import"

        if not raw_arg:
            await self._handle_wiki_overview(ctx)
            return

        parts = raw_arg.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""

        if sub in ("browse", "dir", "cat", "category", "目錄", "分類", "瀏覽"):
            await self._handle_wiki_browse(ctx, rest)
        elif sub in ("list", "contrib", "清單", "補充清單"):
            await self._handle_wiki_list(ctx)
        elif sub in ("pending", "queue", "review", "待審", "審核"):
            await self._handle_wiki_pending(ctx, rest)
        elif sub in ("del", "delete", "remove", "rm", "刪除"):
            await self._handle_wiki_del(ctx, rest)
        elif sub in ("replace", "hotfix", "override", "update", "替換", "覆寫", "勘誤"):
            await self._handle_wiki_replace(ctx, rest)
        elif sub in ("add", "新增", "補充"):
            await self._handle_wiki_add(ctx, rest)
        elif sub in ("import", "匯入"):
            await self._handle_wiki_import(ctx, rest)
        else:
            await self._handle_wiki_search(ctx, raw_arg)
