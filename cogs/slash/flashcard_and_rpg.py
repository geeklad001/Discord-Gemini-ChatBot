"""Flashcards/quiz/shadowing (/card), TRPG adventure (/rpg), and Lorebook (/lore) Slash Commands."""

import asyncio
from typing import Optional

import discord
from discord import app_commands

from cogs.slash.i18n import _T
from engines import flashcard_engine, rpg_engine


class SlashFlashcardRpgMixin:
    """Slash commands for /card, /rpg, and /lore."""

    card = app_commands.Group(
        name="card",
        description=_T(
            "Japanese SRS flashcards, daily push, shadow & quiz",
            "🌸 日語單字卡 (SRS)、每日推播、跟讀與限時搶答",
        ),
    )
    rpg = app_commands.Group(
        name="rpg",
        description=_T(
            "TRPG adventure threads, sheets, party, saves & notes",
            "🗡️ TRPG 跑團、角色卡、小隊、存讀檔與手記",
        ),
    )
    lore = app_commands.Group(
        name="lore",
        description=_T("Manage world-building Lorebook entries", "📖 世界觀設定集 (Lorebook) 管理"),
    )

    # ------------------------------------------------------------------
    # 🌸 /card (12 subcommands)
    # ------------------------------------------------------------------
    async def _autocomplete_decks(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not self.settings.enable_flashcard_mode or self.bot.get_cog("FlashcardCog") is None:
            return []
        try:
            decks = await asyncio.to_thread(flashcard_engine.list_decks)
            q = (current or "").strip().lower()
            choices: list[app_commands.Choice[str]] = []
            for d in decks:
                dname = str(d.get("name") or "").strip()[:100]
                disp = f"{dname} ({int(d.get('card_count') or 0)}張)"[:100]
                if dname and (not q or q in disp.lower() or q in dname.lower()):
                    choices.append(app_commands.Choice(name=disp, value=dname))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @card.command(
        name="study",
        description=_T("Open interactive SRS flashcard study panel", "開啟互動式單字卡複習面板（支援牌組自動補全）"),
    )
    @app_commands.describe(deck=_T("Deck name or ID (blank for default deck)", "牌組名稱或編號（留空使用目前預設牌組）"))
    async def card_study(
        self,
        interaction: discord.Interaction,
        deck: Optional[str] = None,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(
                cog, ctx, subcmd=deck.strip() if deck else None, arg=None
            ),
        )

    @card.command(
        name="due",
        description=_T("Review SRS cards due today", "優先複習到期 (SRS) 的單字卡片"),
    )
    @app_commands.describe(
        deck=_T(
            "Target deck name or ID (blank for all due)",
            "指定牌組名稱或編號（留空檢視全題庫到期卡）",
        )
    )
    async def card_due(
        self,
        interaction: discord.Interaction,
        deck: Optional[str] = None,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(
                cog, ctx, subcmd="due", arg=deck.strip() if deck else None
            ),
        )

    @card.command(
        name="decks",
        description=_T("List all available flashcard decks & counts", "列出所有可用單字卡牌組與卡片數量"),
    )
    async def card_decks(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="decks", arg=None),
        )

    @card.command(
        name="set_deck",
        description=_T("Switch your default active flashcard deck", "切換個人預設收集與學習的單字牌組"),
    )
    @app_commands.describe(deck=_T("Target deck name or ID", "目標牌組名稱或編號"))
    async def card_set_deck(self, interaction: discord.Interaction, deck: str) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="deck", arg=deck),
        )

    @card.command(
        name="new_deck",
        description=_T("Create a new empty flashcard deck", "建立一個新的空白單字牌組"),
    )
    @app_commands.describe(name=_T("New deck name (optional description after space)", "新牌組名稱（空白後可接說明）"))
    async def card_new_deck(self, interaction: discord.Interaction, name: str) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="newdeck", arg=name),
        )

    @card.command(
        name="del_deck",
        description=_T("Delete a flashcard deck and its cards", "刪除指定單字牌組及其卡片"),
    )
    @app_commands.describe(deck=_T("Exact deck name or ID to delete", "要刪除的牌組完整名稱或編號"))
    async def card_del_deck(self, interaction: discord.Interaction, deck: str) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="deldeck", arg=deck),
        )

    @card.command(
        name="add",
        description=_T(
            "Add a flashcard (AI auto-fills reading/example)",
            "新增單字卡（只填單字可由 AI 自動補全讀音與例句）",
        ),
    )
    @app_commands.describe(
        content=_T(
            "e.g. '桜 さくら cherry blossom' or just '桜'",
            "例如「桜 さくら 櫻花」或只輸入「桜」",
        )
    )
    async def card_add(self, interaction: discord.Interaction, content: str) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="add", arg=content),
        )

    @card.command(
        name="generate",
        description=_T("AI-generate practical JP flashcards by topic", "請 AI 依主題自動生成一組實用的日語單字卡"),
    )
    @app_commands.describe(
        topic=_T("Study topic (e.g. 'Japanese izakaya')", "學習主題（例如「日本居酒屋必備」）"),
        count=_T("Card count 1-15 (default 5)", "題數 1～15（預設 5）"),
    )
    async def card_generate(
        self,
        interaction: discord.Interaction,
        topic: str,
        count: app_commands.Range[int, 1, 15] = 5,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.card_command.callback(
                cog, ctx, subcmd="generate", arg=f"{topic} {count}"
            ),
        )

    @card.command(
        name="import",
        description=_T(
            "Batch import from .apkg/.txt/.csv or text",
            "上傳 .apkg/.txt/.csv 檔或貼上單字內容批次匯入",
        ),
    )
    @app_commands.describe(
        deck_name=_T("Target or sub-deck name (optional)", "目標或子牌組名稱（選填）"),
        text=_T("Paste word list text (or upload a file)", "直接貼上單字清單（選填，可與檔案二擇一）"),
        file=_T("Upload .apkg / .txt / .tsv / .csv (optional)", "上傳 .apkg / .txt / .tsv / .csv 檔案（選填）"),
    )
    async def card_import(
        self,
        interaction: discord.Interaction,
        deck_name: str = "",
        text: str = "",
        file: Optional[discord.Attachment] = None,
    ) -> None:
        clean_deck = deck_name.strip()
        clean_text = text.strip()
        if file is not None:
            arg_str = clean_deck or None
        elif clean_text:
            if "\n" in clean_text:
                arg_str = f"{clean_deck}\n{clean_text}" if clean_deck else clean_text
            elif clean_text.lower().endswith((".apkg", ".txt", ".tsv", ".csv")) and not clean_deck:
                arg_str = clean_text
            else:
                arg_str = f"{clean_deck or flashcard_engine.get_default_inbox_deck_name()}\n{clean_text}"
        else:
            arg_str = clean_deck or None

        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=True,
            attachments=[file] if file is not None else (),
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="import", arg=arg_str),
        )

    @card.command(
        name="daily",
        description=_T("Configure or check daily SRS push schedule", "設定或查詢本頻道每日 SRS 複習／精選推播"),
    )
    @app_commands.describe(
        action=_T("Daily push action", "選擇每日推播操作"),
        time_hhmm=_T("24h time HH:MM when action=on (e.g. 09:00)", "僅開啟排程時可填 24 小時制時間（如 09:00）"),
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(
                name=_T("Status — Check daily push schedule & time", "📋 查詢狀態 — 查看目前排程開關與推播時間"),
                value="status",
            ),
            app_commands.Choice(
                name=_T("Enable — Turn on daily SRS card push", "✅ 開啟排程 — 每日定時推播到期／精選單字"),
                value="on",
            ),
            app_commands.Choice(
                name=_T("Disable — Pause daily push in this channel", "⛔ 關閉排程 — 暫停本頻道每日自動推播"),
                value="off",
            ),
            app_commands.Choice(
                name=_T("Push Now — Post today's cards immediately", "⚡ 立即推播 — 馬上在頻道發送一次今日精選"),
                value="now",
            ),
        ]
    )
    async def card_daily(
        self,
        interaction: discord.Interaction,
        action: str = "status",
        time_hhmm: str = "",
    ) -> None:
        arg_str = f"{action} {time_hhmm}".strip()
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=(action != "now"),
            runner=lambda cog, ctx: cog.card_command.callback(cog, ctx, subcmd="daily", arg=arg_str),
        )

    @card.command(
        name="quiz",
        description=_T("Start a timed multiplayer JP vocab quiz", "啟動 Kotoba 風格多人限時日語單字搶答測驗"),
    )
    @app_commands.describe(
        deck=_T("Deck for quiz (blank for default deck)", "指定測驗牌組（留空使用目前預設）"),
        count=_T("Question count 1-15 (default 5)", "題數 1～15（預設 5）"),
    )
    async def card_quiz(
        self,
        interaction: discord.Interaction,
        deck: Optional[str] = None,
        count: app_commands.Range[int, 1, 15] = 5,
    ) -> None:
        if deck and deck.strip():
            d_arg = deck.strip()
            c_arg = str(count)
        else:
            d_arg = str(count)
            c_arg = None
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.quiz_command.callback(
                cog, ctx, deck_or_count=d_arg, count_arg=c_arg
            ),
        )

    @card.command(
        name="shadow",
        description=_T(
            "Start 90s JP pronunciation shadowing test",
            "啟動 90 秒日語跟讀發音評測（可自訂日文句或隨機抽題）",
        ),
    )
    @app_commands.describe(
        sentence=_T("Japanese sentence to practice (blank=random)", "欲練習的日文句子（留空自動從牌組抽題）")
    )
    async def card_shadow(
        self,
        interaction: discord.Interaction,
        sentence: Optional[str] = None,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "FlashcardCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.shadow_command.callback(cog, ctx, target_text=sentence),
        )

    @card_study.autocomplete("deck")
    @card_due.autocomplete("deck")
    @card_set_deck.autocomplete("deck")
    @card_del_deck.autocomplete("deck")
    @card_quiz.autocomplete("deck")
    async def card_deck_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._autocomplete_decks(interaction, current)

    # ------------------------------------------------------------------
    # 🗡️ /rpg (18 subcommands)
    # ------------------------------------------------------------------
    async def _autocomplete_rpg_saves(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if self.bot.get_cog("RpgCog") is None:
            return []
        try:
            uid = getattr(getattr(interaction, "user", None), "id", None)
            saves = await asyncio.to_thread(rpg_engine.list_saves, uid, guild_id=interaction.guild_id or 0)
            q = (current or "").strip().lower()
            choices: list[app_commands.Choice[str]] = []
            seen: set[str] = set()
            for s in saves:
                sname = str(s.get("save_name") or "").strip()[:100]
                if not sname or sname in seen:
                    continue
                char_nm = str(s.get("char_name") or "")
                disp = f"{sname}（{char_nm}）"[:100] if char_nm else sname
                if not q or q in disp.lower() or q in sname.lower():
                    seen.add(sname)
                    choices.append(app_commands.Choice(name=disp, value=sname))
                if len(choices) >= 25:
                    break
            return choices
        except Exception:
            return []

    @rpg.command(
        name="start",
        description=_T("Create a dedicated thread & start TRPG campaign", "自動建立專屬獨立討論串並開啟全新 TRPG 冒險"),
    )
    @app_commands.describe(topic=_T("Adventure theme or scenario title (optional)", "冒險主題或劇本名稱（選填）"))
    async def rpg_start(
        self,
        interaction: discord.Interaction,
        topic: Optional[str] = None,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.handle_start_adventure(ctx, topic),
        )

    @rpg.command(
        name="status",
        description=_T("View your adventure status card in this room", "查看自己在當前頻道／討論串的冒險狀態卡"),
    )
    @app_commands.describe(private=_T("Show only to you (public by default)", "是否僅自己可見（預設公開）"))
    async def rpg_status(
        self,
        interaction: discord.Interaction,
        private: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=private,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action=None, arg=None),
        )

    @rpg.command(
        name="sheet",
        description=_T(
            "View character sheet or import text/file sheet",
            "檢視完整角色卡，或貼字／上傳角色卡檔案直接匯入參戰",
        ),
    )
    @app_commands.describe(
        sheet_text=_T(
            "Character text/filename (blank to view current)",
            "貼上角色設定文字或本機檔名（留空查看現有角色卡）",
        ),
        file=_T("Upload .txt / .md / .json sheet (optional)", "上傳 .txt / .md / .json 角色卡檔案（選填）"),
        private=_T("Show only to you (public by default)", "是否僅自己可見（預設公開）"),
    )
    async def rpg_sheet(
        self,
        interaction: discord.Interaction,
        sheet_text: Optional[str] = None,
        file: Optional[discord.Attachment] = None,
        private: bool = False,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=private,
            attachments=[file] if file is not None else (),
            runner=lambda cog, ctx: cog.sheet_command.callback(cog, ctx, sheet_text=sheet_text),
        )

    @rpg.command(
        name="party",
        description=_T("View visual dashboard of current TRPG party", "查看目前冒險小隊全員視覺化儀表板名冊"),
    )
    async def rpg_party(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.party_command.callback(cog, ctx, action=None, arg=None),
        )

    @rpg.command(
        name="join",
        description=_T("Join the TRPG party in this channel/thread", "加入當前頻道／討論串的冒險隊伍"),
    )
    async def rpg_join(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action="join", arg=None),
        )

    @rpg.command(
        name="leave",
        description=_T("Leave current party (keeps your sheet)", "暫時退出當前冒險隊伍（保留角色卡設定）"),
    )
    async def rpg_leave(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action="leave", arg=None),
        )

    @rpg.command(
        name="kick",
        description=_T("Remove a member from the current TRPG party", "將指定成員移出當前冒險小隊"),
    )
    @app_commands.describe(
        member=_T("Discord user to remove (optional)", "要移出隊伍的成員（選填，或填名稱）"),
        name=_T("Character or username if not @mentioned", "若非 @成員 可改填角色/使用者名稱"),
    )
    async def rpg_kick(
        self,
        interaction: discord.Interaction,
        member: Optional[discord.User] = None,
        name: str = "",
    ) -> None:
        target_str = f"<@{member.id}>" if member is not None else name.strip()
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            mentions=[member] if member is not None else (),
            runner=lambda cog, ctx: cog.party_command.callback(
                cog, ctx, action="kick", arg=target_str or None
            ),
        )

    @rpg.command(
        name="roll",
        description=_T("Roll polyhedral dice (e.g. 1d20, 2d6+3, 1d100)", "多面骰擲骰檢定（如 1d20、2d6+3、1d100）"),
    )
    @app_commands.describe(dice_expr=_T("Dice expression (default 1d20)", "骰子表達式（預設 1d20）"))
    async def rpg_roll(self, interaction: discord.Interaction, dice_expr: str = "1d20") -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.roll_command.callback(cog, ctx, dice_expr=dice_expr),
        )

    @rpg.command(
        name="save",
        description=_T("Save current party state and adventure notes", "保存目前冒險小隊狀態與旅程手記"),
    )
    @app_commands.describe(save_name=_T("Save slot name", "存檔名稱"))
    async def rpg_save(self, interaction: discord.Interaction, save_name: str) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.save_command.callback(cog, ctx, save_name=save_name),
        )

    @rpg.command(
        name="load",
        description=_T("Load a saved adventure into this channel", "載入既有冒險存檔至當前頻道／討論串"),
    )
    @app_commands.describe(save_name=_T("Save slot name (autocompleted)", "存檔名稱（支援自動補全）"))
    async def rpg_load(self, interaction: discord.Interaction, save_name: str) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.load_command.callback(cog, ctx, save_name=save_name),
        )

    @rpg.command(
        name="saves",
        description=_T("List all saved TRPG adventure slots", "查看所有已保存的冒險存檔清單"),
    )
    async def rpg_saves(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.saves_command.callback(cog, ctx),
        )

    @rpg.command(
        name="del_save",
        description=_T("Delete a saved TRPG adventure slot", "刪除指定的冒險存檔"),
    )
    @app_commands.describe(save_name=_T("Save slot name (autocompleted)", "存檔名稱（支援自動補全）"))
    async def rpg_del_save(self, interaction: discord.Interaction, save_name: str) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action="delsave", arg=save_name),
        )

    @rpg_load.autocomplete("save_name")
    @rpg_del_save.autocomplete("save_name")
    async def rpg_save_name_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        return await self._autocomplete_rpg_saves(interaction, current)

    @rpg.command(
        name="note",
        description=_T("Record a clue or plot note for this campaign", "為當前冒險記錄一條重要線索或劇情手記"),
    )
    @app_commands.describe(content=_T("Clue or journal note content", "手記或線索內容"))
    async def rpg_note(self, interaction: discord.Interaction, content: str) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.note_command.callback(cog, ctx, content=content),
        )

    @rpg.command(
        name="journal",
        description=_T("View the current adventure journal notes", "查看當前冒險旅程手記本"),
    )
    async def rpg_journal(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.journal_command.callback(cog, ctx),
        )

    @rpg.command(
        name="del_note",
        description=_T("Delete an adventure journal note by ID", "刪除指定編號的旅程手記"),
    )
    @app_commands.describe(note_id=_T("Journal note ID", "手記編號"))
    async def rpg_del_note(
        self,
        interaction: discord.Interaction,
        note_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.rpg_command.callback(
                cog, ctx, action="delnote", arg=str(note_id)
            ),
        )

    @rpg.command(
        name="rename",
        description=_T("Rename your current TRPG character", "修改自己目前冒險角色的名稱"),
    )
    @app_commands.describe(new_name=_T("New character name", "新的角色名稱"))
    async def rpg_rename(self, interaction: discord.Interaction, new_name: str) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action="name", arg=new_name),
        )

    @rpg.command(
        name="set_class",
        description=_T("Change your current TRPG character class/title", "修改自己目前冒險角色的職業／稱號"),
    )
    @app_commands.describe(new_class=_T("New class or title", "新的職業或稱號"))
    async def rpg_set_class(self, interaction: discord.Interaction, new_class: str) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action="class", arg=new_class),
        )

    @rpg.command(
        name="reset",
        description=_T("Reset your TRPG state in this channel/thread", "重置自己在當前頻道／討論串的冒險紀錄"),
    )
    async def rpg_reset(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.rpg_command.callback(cog, ctx, action="reset", arg=None),
        )

    # ------------------------------------------------------------------
    # 📖 /lore (5 subcommands)
    # ------------------------------------------------------------------
    @lore.command(
        name="list",
        description=_T("List all world-building Lorebook entries", "查看目前世界觀設定集 (Lorebook) 清單"),
    )
    async def lore_list(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.lore_command.callback(cog, ctx, action=None, arg=None),
        )

    @lore.command(
        name="add",
        description=_T("Add a keyword-triggered Lorebook entry", "新增一筆世界觀關鍵字觸發設定"),
    )
    @app_commands.describe(
        keywords=_T("Trigger keywords (comma-separated)", "觸發關鍵字（多組可用逗號分隔）"),
        content=_T("Detailed lore setting description", "設定詳細內容"),
    )
    async def lore_add(
        self,
        interaction: discord.Interaction,
        keywords: str,
        content: str,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            runner=lambda cog, ctx: cog.lore_command.callback(
                cog, ctx, action="add", arg=f"{keywords} | {content}"
            ),
        )

    @lore.command(
        name="import",
        description=_T("Batch import Lorebook via text or file", "貼上文本或上傳 .txt / .md 檔批次匯入世界觀設定"),
    )
    @app_commands.describe(
        text=_T(
            "Lore text ([Name] body or Name: body)",
            "設定集內容（支援【名稱】內容 或 名稱：內容，可與檔案二擇一）",
        ),
        file=_T("Upload .txt / .md / .json file (optional)", "上傳 .txt / .md / .json 純文字檔（選填）"),
    )
    async def lore_import(
        self,
        interaction: discord.Interaction,
        text: Optional[str] = None,
        file: Optional[discord.Attachment] = None,
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=False,
            attachments=[file] if file is not None else (),
            runner=lambda cog, ctx: cog.lore_command.callback(cog, ctx, action="import", arg=text),
        )

    @lore.command(
        name="del",
        description=_T("Delete a Lorebook entry by ID", "刪除指定編號的世界觀設定條目"),
    )
    @app_commands.describe(lore_id=_T("Lorebook entry ID", "設定條目編號"))
    async def lore_del(
        self,
        interaction: discord.Interaction,
        lore_id: app_commands.Range[int, 1, 1000000],
    ) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.lore_command.callback(cog, ctx, action="del", arg=str(lore_id)),
        )

    @lore.command(
        name="clear",
        description=_T("Clear all Lorebook entries (Admin in community)", "清空全部世界觀設定集（社群模式限管理員／擁有者）"),
    )
    async def lore_clear(self, interaction: discord.Interaction) -> None:
        await self._run_cog_command(
            interaction,
            "RpgCog",
            ephemeral=True,
            runner=lambda cog, ctx: cog.lore_command.callback(cog, ctx, action="clear", arg=None),
        )
