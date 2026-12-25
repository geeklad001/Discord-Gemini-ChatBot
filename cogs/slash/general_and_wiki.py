"""General utility, Wiki knowledge base, and Board Game / LifeSim Slash Commands."""

import asyncio
import inspect
from typing import Optional

import discord
from discord import app_commands

from cogs.slash.i18n import _T
from engines import game_wiki_engine


class SlashGeneralWikiMixin:
    """Slash commands for /wiki, /help, /remind, /todo, /memory, /feedback, /play, /move, /life."""

    wiki = app_commands.Group(
        name="wiki",
        description=_T(
            "Search guides, browse & submit wiki entries",
            "📚 遊戲／社群知識庫查詢、目錄瀏覽與投稿勘誤",
        ),
    )
    remind = app_commands.Group(
        name="remind",
        description=_T("Schedule one-time and recurring reminders", "⏰ 定時與週期提醒"),
    )
    todo = app_commands.Group(
        name="todo",
        description=_T("Manage your personal to-do checklist", "✅ 待辦清單"),
    )
    memory = app_commands.Group(
        name="memory",
        description=_T("View and manage shared or personal memories", "🧠 長期記憶庫"),
    )
    feedback = app_commands.Group(
        name="feedback",
        description=_T(
            "Submit anonymous feedback, bug reports & ideas",
            "📮 非即時意見回饋與建議信箱",
        ),
    )

    async def _autocomplete_wiki_entries(
        self,
        interaction: discord.Interaction,
        current: str,
        *,
        include_dir_hint: bool = True,
    ) -> list[app_commands.Choice[str]]:
        if not self.settings.enable_game_wiki or self.bot.get_cog("WikiCog") is None:
            return []
        try:
            q = (current or "").strip()
            choices: list[app_commands.Choice[str]] = []
            seen: set[str] = set()
            if q:
                suggestions = await asyncio.to_thread(
                    game_wiki_engine.suggest_wiki_entries,
                    q,
                    12,
                )
                for item in suggestions:
                    title = str(item.get("name_zh") or item.get("title") or item.get("id") or "").strip()[:100]
                    if title and title not in seen:
                        seen.add(title)
                        choices.append(app_commands.Choice(name=title, value=title))
            else:
                if include_dir_hint:
                    choices.append(app_commands.Choice(name="目錄（開啟完整分類瀏覽）", value="目錄"))
                    seen.add("目錄")
                entries = await asyncio.to_thread(game_wiki_engine.load_wiki_entries)
                for entry in entries:
                    title = str(entry.get("name_zh") or entry.get("title") or entry.get("id") or "").strip()[:100]
                    if title and title not in seen:
                        seen.add(title)
                        choices.append(app_commands.Choice(name=title, value=title))
                        if len(choices) >= 12:
                            break
            return choices[:25]
        except Exception:
            return []

    # Compatibility alias preserving existing test helper name `wiki_query_autocomplete`
    async def wiki_query_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._autocomplete_wiki_entries(interaction, current, include_dir_hint=True)

    # ------------------------------------------------------------------
    # 📚 /wiki (8 subcommands)
    # ------------------------------------------------------------------
    @wiki.command(
        name="search",
        description=_T(
            "Search wiki entries, slang, or open overview",
            "查詢知識庫條目、黑話或開啟總覽（支援關鍵字自動補全）",
        ),
    )
    @app_commands.describe(
        query=_T(
            "Keyword, alias, or '目錄' (blank for overview)",
            "條目關鍵字、縮寫或「目錄」（留空看總覽）",
        ),
        private=_T("Show only to you (public by default)", "是否僅自己可見（預設公開）"),
    )
    async def wiki_search(
        self,
        interaction: discord.Interaction,
        query: Optional[str] = None,
        private: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=private,
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query=query),
        )

    @wiki_search.autocomplete("query")
    async def wiki_search_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._autocomplete_wiki_entries(interaction, current, include_dir_hint=True)

    @wiki.command(
        name="browse",
        description=_T("Browse all wiki categories and entries", "瀏覽知識庫全部分類與條目目錄"),
    )
    @app_commands.describe(
        category=_T(
            "Category name or keyword (blank for first)",
            "分類關鍵字或名稱（留空顯示第一個分類）",
        ),
        private=_T("Show only to you (public by default)", "是否僅自己可見（預設公開）"),
    )
    async def wiki_browse(
        self,
        interaction: discord.Interaction,
        category: Optional[str] = None,
        private: bool = False,
    ) -> None:
        q = f"browse {category}".strip() if category else "browse"
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=private,
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query=q),
        )

    @wiki.command(
        name="add",
        description=_T("Submit a new wiki entry or guide tip", "提交一筆新的知識庫詞條或攻略補充"),
    )
    @app_commands.describe(
        keywords=_T("Keywords or aliases (comma-separated)", "詞條關鍵字或別名（可用逗號分隔）"),
        content=_T("Detailed explanation or guide content", "詳細說明或攻略內容"),
    )
    async def wiki_add(
        self,
        interaction: discord.Interaction,
        keywords: str,
        content: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.wiki_command.callback(
                cog, ctx, query=f"add {keywords} | {content}"
            ),
        )

    @wiki.command(
        name="replace",
        description=_T(
            "Propose a fix or update to an existing entry",
            "提交知識庫既有條目的修正或勘誤覆寫提案",
        ),
    )
    @app_commands.describe(
        target=_T("Existing entry title or ID (autocompleted)", "既有條目名稱或 ID（支援自動補全）"),
        new_content=_T("Updated or corrected entry content", "修正後的新說明內容"),
    )
    async def wiki_replace(
        self,
        interaction: discord.Interaction,
        target: str,
        new_content: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.wiki_command.callback(
                cog, ctx, query=f"replace {target} | {new_content}"
            ),
        )

    @wiki_replace.autocomplete("target")
    async def wiki_replace_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._autocomplete_wiki_entries(interaction, current, include_dir_hint=False)

    @wiki.command(
        name="import",
        description=_T(
            "Batch import wiki notes via text or .txt/.md",
            "批次貼上或上傳 .txt / .md 檔匯入知識庫補充",
        ),
    )
    @app_commands.describe(
        topic=_T("Default topic title (optional)", "主題預設標題（選填）"),
        text=_T("Multi-paragraph notes (or upload a file)", "多段知識文本（選填，可與檔案二擇一）"),
        file=_T("Upload a .txt or .md text file (optional)", "上傳 .txt 或 .md 純文字檔（選填）"),
    )
    async def wiki_import(
        self,
        interaction: discord.Interaction,
        topic: str = "",
        text: str = "",
        file: Optional[discord.Attachment] = None,
    ) -> None:
        parts = [p for p in (topic.strip(), text.strip()) if p]
        rest = "\n".join(parts)
        q = f"import {rest}".strip() if rest else "import"
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            attachments=[file] if file is not None else (),
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query=q),
        )

    @wiki.command(
        name="list",
        description=_T("List community-contributed wiki entries", "查看目前群友補充知識庫清單"),
    )
    async def wiki_list(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query="list"),
        )

    @wiki.command(
        name="del",
        description=_T(
            "Delete a community entry or override (Admin)",
            "刪除群友補充條目或撤銷覆寫（管理員／擁有者）",
        ),
    )
    @app_commands.describe(entry_id=_T("Community entry ID", "補充條目編號"))
    async def wiki_del(
        self,
        interaction: discord.Interaction,
        entry_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query=f"del {entry_id}"),
        )

    @wiki.command(
        name="pending",
        description=_T(
            "Open wiki review panel or process a submission",
            "開啟知識庫待審提案審核面板或快速審核（管理員／擁有者）",
        ),
    )
    @app_commands.describe(
        action=_T("Review action to perform", "選擇審核操作"),
        submission_id=_T(
            "Submission ID (required except for panel)",
            "提案編號（執行核准／退回／結案時必填）",
        ),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("Panel — Open interactive review UI", "📋 審核面板 — 開啟互動式待審清單"),
                value="panel",
            ),
            app_commands.Choice(
                name=_T("Approve — Accept and publish submission", "✅ 核准通過 — 接受並套用至知識庫"),
                value="approve",
            ),
            app_commands.Choice(
                name=_T("Reject — Decline submission", "❌ 退回駁回 — 拒絕此筆待審提案"),
                value="reject",
            ),
            app_commands.Choice(
                name=_T("Resolve — Mark as merged manually", "☑️ 標記已合併 — 手動整理後結案"),
                value="resolve",
            ),
        ]
    )
    async def wiki_pending(
        self,
        interaction: discord.Interaction,
        action: str = "panel",
        submission_id: Optional[app_commands.Range[int, 1, 1000000]] = None,
    ) -> None:
        if action == "panel":
            q = "pending"
        elif submission_id is None:
            await interaction.response.send_message(
                f"❓ 執行 `pending {action}` 請填入 `submission_id`（提案編號）。",
                ephemeral=True,
            )
            return
        else:
            q = f"pending {action} {submission_id}"
        await self._run_cog_command(
            interaction,
            "WikiCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.wiki_command.callback(cog, ctx, query=q),
        )

    # ------------------------------------------------------------------
    # ❓ /help
    # ------------------------------------------------------------------
    @app_commands.command(
        name="help",
        description=_T(
            "Show bot command overview or topic guide",
            "❓ 顯示機器人指令總覽或指定主題詳細指南",
        ),
    )
    @app_commands.describe(
        topic=_T(
            "Feature category to inspect (blank for index)",
            "想查看的功能分類（留空顯示總覽）",
        ),
        detailed=_T(
            "Show full commands & admin options",
            "顯示完整子指令與管理員設定（預設為精簡常用版）",
        ),
        private=_T(
            "Show only to you (public by default)",
            "是否僅自己可見（預設公開方便大家認識指令）",
        ),
    )
    @app_commands.choices(
        topic=[
            app_commands.Choice(
                name=_T("Overview — Quick feature index", "📖 總覽 — 各功能重點速查"),
                value="overview",
            ),
            app_commands.Choice(
                name=_T("Wiki — Search guides, browse & submit", "📚 知識庫 — 查詢攻略、目錄與投稿"),
                value="wiki",
            ),
            app_commands.Choice(
                name=_T("Games — Board games & 1-in-8B life sim", "🎮 桌遊模擬 — 棋盤對戰與 80 億分之 1"),
                value="game",
            ),
            app_commands.Choice(
                name=_T("Voice & TTS — Playback, voices & cloning", "🔊 語音聲線 — 進房朗讀、換聲線與克隆"),
                value="tts",
            ),
            app_commands.Choice(
                name=_T("Japanese — Flashcards, shadowing & quiz", "🌸 日語學習 — 單字卡、推播、跟讀與搶答"),
                value="jp",
            ),
            app_commands.Choice(
                name=_T("TRPG — Adventures, sheets, rolls & saves", "🗡️ TRPG 跑團 — 開團、角色卡、擲骰與存檔"),
                value="rpg",
            ),
            app_commands.Choice(
                name=_T("Lore & Memory — Lorebook & memories", "📖 設定與記憶 — 世界觀設定集與長期記憶"),
                value="lore",
            ),
            app_commands.Choice(
                name=_T("Tools — Todos, reminders & feedback", "📋 實用工具 — 待辦、提醒與意見回饋"),
                value="tools",
            ),
            app_commands.Choice(
                name=_T("Tournament — Leaderboard & event admin", "🏆 比賽活動 — 排行榜與賽事管理"),
                value="tourney",
            ),
            app_commands.Choice(
                name=_T("Admin — Setup, channels, blacklist & models", "⚙️ 系統管理 — 設定、頻道、黑名單與模型"),
                value="admin",
            ),
        ]
    )
    async def help_slash(
        self,
        interaction: discord.Interaction,
        topic: Optional[str] = None,
        detailed: bool = False,
        private: bool = False,
    ) -> None:
        def _invoke_help(cog, ctx):
            sender = getattr(cog, "send_help_menu", None)
            if inspect.iscoroutinefunction(sender):
                return sender(ctx, topic=topic, detailed=detailed)
            return cog.help_command.callback(cog, ctx, topic=topic)

        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=private,
            runner=_invoke_help,
        )

    # ------------------------------------------------------------------
    # ⏰ /remind
    # ------------------------------------------------------------------
    @remind.command(
        name="add",
        description=_T(
            "Add a one-time reminder (10m, 18:30, date)",
            "新增單次定時提醒（支援 10m、2h、18:30、YYYY-MM-DD HH:MM）",
        ),
    )
    @app_commands.describe(
        time_spec=_T("Trigger time (e.g. 10m, 2h, 18:30)", "提醒時間（如 10m、18:30）"),
        content=_T("Reminder message content", "提醒事項內容"),
    )
    async def remind_add(
        self,
        interaction: discord.Interaction,
        time_spec: str,
        content: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.remind_command.callback(
                cog, ctx, time_spec=time_spec, content=content
            ),
        )

    @remind.command(
        name="every",
        description=_T("Add a recurring scheduled reminder", "新增週期重複提醒"),
    )
    @app_commands.describe(
        schedule=_T("Recurrence frequency", "重複週期類型"),
        time_spec=_T(
            "Time (e.g. 09:00; optional for 2h)",
            "觸發時間（如 09:00；選 2h 時可填 09:00 或直接留空）",
        ),
        content=_T("Reminder message content", "提醒事項內容"),
    )
    @app_commands.choices(
        schedule=[
            app_commands.Choice(
                name=_T("Daily — Repeat every day at time", "📅 每天 — 每日固定時間重複提醒"),
                value="daily",
            ),
            app_commands.Choice(
                name=_T("Weekdays — Repeat Mon to Fri at time", "💼 工作日 — 每週一至週五固定時間提醒"),
                value="weekdays",
            ),
            app_commands.Choice(
                name=_T("Weekly — Repeat once a week at time", "🗓️ 每週 — 每週同一天固定時間提醒"),
                value="weekly",
            ),
            app_commands.Choice(
                name=_T("Monthly — Repeat once a month at time", "🌙 每月 — 每月同一日固定時間提醒"),
                value="monthly",
            ),
            app_commands.Choice(
                name=_T("Every 2h — Repeat every 2 hours", "⏱️ 每 2 小時 — 每隔 2 小時定時提醒"),
                value="2h",
            ),
        ]
    )
    async def remind_every(
        self,
        interaction: discord.Interaction,
        schedule: str,
        content: str,
        time_spec: str = "",
    ) -> None:
        rest = f"{schedule} {time_spec} {content}".strip()
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.remind_command.callback(
                cog, ctx, time_spec="every", content=rest
            ),
        )

    @remind.command(
        name="list",
        description=_T("List your active scheduled reminders", "查看目前預約中的定時提醒清單"),
    )
    async def remind_list(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.list_reminds_shortcut.callback(cog, ctx),
        )

    @remind.command(
        name="del",
        description=_T("Cancel a scheduled reminder by ID", "取消指定編號的定時提醒"),
    )
    @app_commands.describe(remind_id=_T("Reminder ID", "提醒編號"))
    async def remind_del(
        self,
        interaction: discord.Interaction,
        remind_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.remind_command.callback(
                cog, ctx, time_spec="del", content=str(remind_id)
            ),
        )

    # ------------------------------------------------------------------
    # ✅ /todo
    # ------------------------------------------------------------------
    @todo.command(
        name="list",
        description=_T("View your to-do checklist", "查看待辦事項清單"),
    )
    @app_commands.describe(show_all=_T("Include completed history items", "是否顯示包含已完成的歷史待辦"))
    async def todo_list(
        self,
        interaction: discord.Interaction,
        show_all: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.todo_command.callback(
                cog, ctx, action="all" if show_all else None, arg=None
            ),
        )

    @todo.command(
        name="add",
        description=_T("Add a new to-do item", "新增一筆待辦事項"),
    )
    @app_commands.describe(item=_T("To-do description", "待辦內容"))
    async def todo_add(self, interaction: discord.Interaction, item: str) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.todo_command.callback(cog, ctx, action="add", arg=item),
        )

    @todo.command(
        name="done",
        description=_T("Mark a to-do item as completed", "將指定待辦標記為已完成"),
    )
    @app_commands.describe(todo_id=_T("To-do ID", "待辦編號"))
    async def todo_done(
        self,
        interaction: discord.Interaction,
        todo_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.todo_command.callback(
                cog, ctx, action="done", arg=str(todo_id)
            ),
        )

    @todo.command(
        name="del",
        description=_T("Delete a to-do item by ID", "刪除指定編號的待辦事項"),
    )
    @app_commands.describe(todo_id=_T("To-do ID", "待辦編號"))
    async def todo_del(
        self,
        interaction: discord.Interaction,
        todo_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.todo_command.callback(
                cog, ctx, action="del", arg=str(todo_id)
            ),
        )

    # ------------------------------------------------------------------
    # 🧠 /memory
    # ------------------------------------------------------------------
    @memory.command(
        name="list",
        description=_T("View personal or shared long-term memories", "查看個人或共用長期記憶庫"),
    )
    @app_commands.describe(scope=_T("Memory scope to display", "選擇檢視的記憶庫範圍"))
    @app_commands.choices(
        scope=[
            app_commands.Choice(
                name=_T("All — Show both shared and personal", "📚 全部 — 同時列出共用與個人記憶"),
                value="all",
            ),
            app_commands.Choice(
                name=_T("Personal — Only your private memories", "👤 個人專屬 — 僅顯示你自己的記憶"),
                value="me",
            ),
            app_commands.Choice(
                name=_T("Shared — Channel/group shared memories", "🌐 共用記憶 — 顯示頻道共用長期記憶"),
                value="shared",
            ),
        ]
    )
    async def memory_list(
        self,
        interaction: discord.Interaction,
        scope: str = "all",
    ) -> None:
        act = None if scope == "all" else scope
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.memory_command.callback(cog, ctx, action=act, arg=None),
        )

    @memory.command(
        name="add",
        description=_T("Save a long-term memory (shared or personal)", "寫入一筆長期記憶（共用或個人專屬）"),
    )
    @app_commands.describe(
        content=_T("Memory content to remember", "記憶內容"),
        scope=_T("Target memory scope", "選擇寫入的記憶庫層級"),
    )
    @app_commands.choices(
        scope=[
            app_commands.Choice(
                name=_T("Shared — Visible to channel & bot", "🌐 共用記憶 — 頻道共用、對話共享參考"),
                value="shared",
            ),
            app_commands.Choice(
                name=_T("Personal — Private to your user", "👤 個人專屬 — 僅綁定你個人的長期記憶"),
                value="me",
            ),
        ]
    )
    async def memory_add(
        self,
        interaction: discord.Interaction,
        content: str,
        scope: str = "shared",
    ) -> None:
        arg_str = f"{scope} {content}".strip()
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.memory_command.callback(cog, ctx, action="add", arg=arg_str),
        )

    @memory.command(
        name="edit",
        description=_T("Edit an existing long-term memory", "修改既有的長期記憶內容"),
    )
    @app_commands.describe(
        memory_id=_T("Memory ID", "記憶編號"),
        content=_T("Updated memory content", "新的記憶內容"),
    )
    async def memory_edit(
        self,
        interaction: discord.Interaction,
        memory_id: app_commands.Range[int, 1, 1000000],
        content: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.memory_command.callback(
                cog, ctx, action="edit", arg=f"{memory_id} {content}"
            ),
        )

    @memory.command(
        name="del",
        description=_T("Delete a long-term memory by ID", "刪除指定編號的長期記憶"),
    )
    @app_commands.describe(memory_id=_T("Memory ID", "記憶編號"))
    async def memory_del(
        self,
        interaction: discord.Interaction,
        memory_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.memory_command.callback(
                cog, ctx, action="del", arg=str(memory_id)
            ),
        )

    # ------------------------------------------------------------------
    # 📮 /feedback
    # ------------------------------------------------------------------
    @feedback.command(
        name="submit",
        description=_T(
            "Submit anonymous feedback, bug, or wiki fix",
            "匿名提交意見回饋、Wiki 勘誤或 Bug 回報",
        ),
    )
    @app_commands.describe(
        category=_T("Feedback category", "回饋分類"),
        content=_T("Detailed description", "詳細說明內容"),
    )
    @app_commands.choices(
        category=[
            app_commands.Choice(
                name=_T("Wiki Fix — Missing or wrong guide info", "📚 知識庫勘誤 — 條目缺漏或攻略錯誤"),
                value="wiki",
            ),
            app_commands.Choice(
                name=_T("Bug Report — Broken command or error", "🐛 異常回報 — 指令故障或程式錯誤"),
                value="bug",
            ),
            app_commands.Choice(
                name=_T("Feature Idea — New feature suggestion", "💡 功能許願 — 新增功能或玩法建議"),
                value="feature",
            ),
            app_commands.Choice(
                name=_T("UX / Tone — UI, reply style, usability", "🎨 體驗與語氣 — 介面操作或回覆品質建議"),
                value="ux",
            ),
        ]
    )
    async def feedback_submit(
        self,
        interaction: discord.Interaction,
        category: str,
        content: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            invoked_with="feedback",
            runner=lambda cog, ctx: cog.feedback_command.callback(
                cog, ctx, action=category, arg=content
            ),
        )

    @feedback.command(
        name="list",
        description=_T(
            "View feedback board (submitter stays hidden)",
            "查看意見回饋處理看板（不顯示回報者身分）",
        ),
    )
    @app_commands.describe(filter_by=_T("Filter by status or category", "依處理狀態或回饋分類篩選"))
    @app_commands.choices(
        filter_by=[
            app_commands.Choice(
                name=_T("Open — Pending and triaged items", "📬 待處理 — 僅顯示尚未結案的回饋"),
                value="open",
            ),
            app_commands.Choice(
                name=_T("All — Include resolved & closed items", "📋 全部紀錄 — 包含已處理與結案"),
                value="all",
            ),
            app_commands.Choice(
                name=_T("Wiki Fix — Guide/lore corrections", "📚 知識庫勘誤 — 僅看知識庫相關"),
                value="wiki",
            ),
            app_commands.Choice(
                name=_T("Bug Report — Errors and bugs", "🐛 異常回報 — 僅看程式錯誤回報"),
                value="bug",
            ),
            app_commands.Choice(
                name=_T("Feature Idea — New feature requests", "💡 功能許願 — 僅看新功能建議"),
                value="feature",
            ),
            app_commands.Choice(
                name=_T("UX / Tone — Usability & reply feedback", "🎨 體驗與語氣 — 僅看操作與體驗建議"),
                value="ux",
            ),
        ]
    )
    async def feedback_list(
        self,
        interaction: discord.Interaction,
        filter_by: str = "open",
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.feedback_command.callback(
                cog, ctx, action="list", arg=filter_by
            ),
        )

    @feedback.command(
        name="view",
        description=_T("View details for a single feedback item", "查看單筆回饋詳情"),
    )
    @app_commands.describe(feedback_id=_T("Feedback ID", "回饋編號"))
    async def feedback_view(
        self,
        interaction: discord.Interaction,
        feedback_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "AssistantCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.feedback_command.callback(
                cog, ctx, action="view", arg=str(feedback_id)
            ),
        )

    # ------------------------------------------------------------------
    # 🎮 /play, /move, /life
    # ------------------------------------------------------------------
    @app_commands.command(
        name="play",
        description=_T(
            "Open board game lobby, start, or manage game",
            "🎮 開啟桌遊大廳、開局、重貼棋盤、悔棋、認輸或查戰績",
        ),
    )
    @app_commands.describe(
        game=_T("Game to play or in-game action", "選擇遊戲項目或局內操作"),
        opponent=_T("Opponent type or AI difficulty (optional)", "選擇對手類型或 AI 難度（選填）"),
        invite=_T("Challenge a specific user in PvP", "指定 PvP 對戰對象（選填）"),
    )
    @app_commands.choices(
        game=[
            app_commands.Choice(
                name=_T("Lobby — Open interactive game launcher", "🎮 遊戲大廳 — 開啟互動式桌遊選單"),
                value="lobby",
            ),
            app_commands.Choice(
                name=_T("Othello — Classic 8x8 Reversi flip game", "⚫ 黑白棋 — 經典 8×8 翻轉佔格對戰"),
                value="othello",
            ),
            app_commands.Choice(
                name=_T("Chess — International chess match", "♟️ 西洋棋 — 標準國際象棋對弈"),
                value="chess",
            ),
            app_commands.Choice(
                name=_T("Connect 4 — Four-in-a-row drop game", "🔴 四子棋 — 直落式連線對戰"),
                value="connect4",
            ),
            app_commands.Choice(
                name=_T("Gomoku — Five-in-a-row on 15x15 board", "⚪ 五子棋 — 15×15 先連五子勝出"),
                value="gomoku",
            ),
            app_commands.Choice(
                name=_T("1 in 8 Billion — Global life simulator", "🌍 80 億分之 1 — 隨機出生全球人生模擬"),
                value="1in8b",
            ),
            app_commands.Choice(
                name=_T("Board — Repost current match board", "🖼️ 重貼棋盤 — 重新顯示目前進行中棋盤"),
                value="board",
            ),
            app_commands.Choice(
                name=_T("Undo — Request move undo (vs AI)", "↩️ 悔棋 — 撤回上一手（限單人對 AI）"),
                value="undo",
            ),
            app_commands.Choice(
                name=_T("Resign — Forfeit the current match", "🏳️ 認輸 — 放棄目前進行中的棋局"),
                value="resign",
            ),
            app_commands.Choice(
                name=_T("Stats — View your board game record", "📊 戰績統計 — 查看個人桌遊勝敗紀錄"),
                value="stats",
            ),
        ],
        opponent=[
            app_commands.Choice(
                name=_T("Default — Standard AI or open PvP invite", "✨ 預設 — 依遊戲自動選擇 AI 或對戰"),
                value="default",
            ),
            app_commands.Choice(
                name=_T("PvP — Player vs player match", "👥 玩家對戰 (PvP) — 與群友同台對弈"),
                value="pvp",
            ),
            app_commands.Choice(
                name=_T("AI (Standard) — Local engine opponent", "🤖 本地 AI（標準）— 電腦標準難度"),
                value="ai",
            ),
            app_commands.Choice(
                name=_T("AI (Gemini) — Play against Gemini AI", "🧠 Gemini AI — 由大模型思考出招"),
                value="llm",
            ),
            app_commands.Choice(
                name=_T("AI (Easy) — Casual beginner difficulty", "🌱 簡單 AI — 輕鬆練習入門難度"),
                value="easy",
            ),
            app_commands.Choice(
                name=_T("AI (Hard) — Strongest engine search", "🔥 困難 AI — 高深度搜尋挑戰"),
                value="hard",
            ),
        ],
    )
    async def play_slash(
        self,
        interaction: discord.Interaction,
        game: str = "lobby",
        opponent: str = "default",
        invite: Optional[discord.User] = None,
    ) -> None:
        tokens: list[str] = []
        if game != "lobby":
            tokens.append(game)
        if opponent != "default" and game not in ("board", "undo", "resign", "stats", "1in8b"):
            tokens.append(opponent)
        args_str = " ".join(tokens) if tokens else None
        mentions = [invite] if invite is not None else ()
        await self._run_cog_command(
            interaction,
            "BoardGameCog",
            ephemeral=False,
            mentions=mentions,
            runner=lambda cog, ctx: cog.play_command.callback(cog, ctx, args=args_str),
        )

    @app_commands.command(
        name="move",
        description=_T(
            "Submit a board game move (e.g. d3, e2e4, 4)",
            "♟️ 桌遊座標落子（例如 /move d3 / e2e4 / 4）",
        ),
    )
    @app_commands.describe(coord=_T("Coordinate or column (e.g. d3, e2e4, 4)", "落子座標或行號（例如 d3、e2e4、4）"))
    async def move_slash(self, interaction: discord.Interaction, coord: str) -> None:
        await self._run_cog_command(
            interaction,
            "BoardGameCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.move_command.callback(cog, ctx, move_text=coord),
        )

    @app_commands.command(
        name="life",
        description=_T(
            "1 in 8 Billion life sim (start, top, atlas)",
            "🌍 80 億分之 1 人生模擬（開局、排行榜、世界圖鑑）",
        ),
    )
    @app_commands.describe(action=_T("Life simulator action", "選擇人生模擬操作"))
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("Start Life — Roll a random birth & live", "🎲 開始人生 — 隨機投胎並體驗完整一生"),
                value="start",
            ),
            app_commands.Choice(
                name=_T("Leaderboard — Top lives & achievements", "🏆 排行榜 — 查看最高分與傳奇人生"),
                value="top",
            ),
            app_commands.Choice(
                name=_T("World Atlas — Country & trait collection", "🗺️ 世界圖鑑 — 瀏覽已解鎖國家與圖鑑"),
                value="atlas",
            ),
        ]
    )
    async def life_slash(
        self,
        interaction: discord.Interaction,
        action: str = "start",
    ) -> None:
        args_str = None if action == "start" else action
        await self._run_cog_command(
            interaction,
            "LifeSimCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.life_command.callback(cog, ctx, args=args_str),
        )
