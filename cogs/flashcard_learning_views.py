"""Discord controls for the opt-in Japanese daily learning track."""

import asyncio
import json
from datetime import datetime, timedelta

import discord

from cogs.flashcard_views import build_daily_lesson_embed
from core.access_control import GuardedView, reject_if_blacklisted_interaction
from engines import flashcard_learning as learning
from engines.jp_romaji import kana_to_romaji

_CATEGORIES = {"new": "新詞", "review": "回顧", "grammar": "文法"}


def build_learning_post(day, lessons):
    embed = discord.Embed(title="日語主動學習", description=f"{day}（台灣時間）", color=0xFF77A9)
    for lesson in lessons:
        name = f"{_CATEGORIES[lesson['category']]} · {lesson['level']} · {lesson['front']}"
        reading = lesson.get("reading") or ""
        romaji = kana_to_romaji(reading)
        reading_disp = f"**{reading}** `{romaji}`" if romaji else f"**{reading}**"
        details = [f"{reading_disp}　{lesson['meaning']}"]
        if lesson.get("example_jp"):
            details.append(lesson["example_jp"])
        if lesson.get("example_zh"):
            details.append(lesson["example_zh"])
        if lesson.get("ai_word"):
            details.append("*AI 生成單字*")
        elif lesson.get("ai_example"):
            details.append("*AI 例句*")
        embed.add_field(name=name[:256], value="\n".join(details)[:800], inline=False)
    return embed


async def send_report(interaction, *, previous):
    today = datetime.now(learning.TZ_TAIPEI).date()
    start = today - timedelta(days=today.weekday() + (7 if previous else 0))
    stats = await asyncio.to_thread(learning.get_summary, interaction.channel_id, interaction.user.id, start)
    correct_rate = f'{stats["correct"] / stats["reviews"]:.0%}' if stats["reviews"] else "—"
    weak = "、".join(discord.utils.escape_markdown(word[:70]) for word in stats["weak"]) or "—"
    description = (
        f"{start} ～ {start + timedelta(days=6)}（台灣時間）\n\n"
        f"**頻道推播**　新詞 {stats['first_posts']} ｜ 回顧 {stats['repeats']} ｜ 文法 {stats['grammar']}\n"
        f"**個人學習**　初次評分 {stats['new_learned']} ｜ 新收藏 {stats['saved_this_week']}\n"
        f"**評分合計**　{stats['reviews']} 次 ｜ 選擇「記得」{correct_rate}\n"
        f"**弱項**　{weak}\n"
        f"**個人累計**　已學 {stats['learned']} 詞 ｜ 收藏 {stats['saved']} 詞"
    )
    await interaction.response.send_message(
        embed=discord.Embed(title="日語學習週報", description=description), ephemeral=True
    )


class LearningModal(discord.ui.Modal):
    async def interaction_check(self, interaction):
        return not await reject_if_blacklisted_interaction(interaction)


class LearningScheduleModal(LearningModal, title="日語主動學習設定"):
    enabled = discord.ui.TextInput(label="啟用每日單字（是／否）", max_length=1)
    push_time = discord.ui.TextInput(label="推播時間（台灣 HH:MM）", max_length=5)
    level = discord.ui.TextInput(label="單字級別（全部／N1 至 N5）", max_length=2)
    repeat_days = discord.ui.TextInput(label="同一單字相隔幾天才可再出現", max_length=3)
    ai_enabled = discord.ui.TextInput(label="允許背景 AI 預先生成單字（是／否）", max_length=1)

    def __init__(self, cog, cfg):
        super().__init__()
        self.cog = cog
        self.enabled.default = "是" if cfg["enabled"] else "否"
        self.push_time.default = cfg["push_time"]
        self.level.default = cfg["level"]
        self.repeat_days.default = str(cfg["repeat_days"])
        self.ai_enabled.default = "是" if cfg["ai_enabled"] else "否"

    async def on_submit(self, interaction):
        if not interaction.guild or not await self.cog._can_manage_daily(interaction.user):
            await interaction.response.send_message("你沒有調整頻道排程的權限。", ephemeral=True)
            return
        try:
            if self.enabled.value not in ("是", "否") or self.ai_enabled.value not in ("是", "否"):
                raise ValueError
            await asyncio.to_thread(
                learning.save_schedule,
                interaction.channel_id,
                enabled=self.enabled.value == "是",
                push_time=self.push_time.value.strip(),
                level=self.level.value.strip().upper(),
                repeat_days=int(self.repeat_days.value),
                ai_enabled=self.ai_enabled.value == "是",
            )
        except ValueError:
            await interaction.response.send_message(
                "請使用「是／否」、有效的 HH:MM、全部／N1 至 N5 與 2 至 365 天。", ephemeral=True
            )
            return
        await interaction.response.send_message("頻道設定已儲存。重新使用 `/card daily` 查看狀態。", ephemeral=True)


class LearningContentModal(LearningModal, title="日語每日內容設定"):
    new_count = discord.ui.TextInput(label="每日新詞上限（1–3）", max_length=1)
    review_count = discord.ui.TextInput(label="每日回顧上限（0–2）", max_length=1)
    grammar = discord.ui.TextInput(label="包含一則文法（是／否）", max_length=1)
    topic = discord.ui.TextInput(label="單字主題（全部／生活／人際）", max_length=2)

    def __init__(self, cog, cfg):
        super().__init__()
        self.cog = cog
        self.new_count.default = str(cfg["new_count"])
        self.review_count.default = str(cfg["review_count"])
        self.grammar.default = "是" if cfg["grammar"] else "否"
        self.topic.default = cfg["topic"]

    async def on_submit(self, interaction):
        if not interaction.guild or not await self.cog._can_manage_daily(interaction.user):
            await interaction.response.send_message("你沒有調整頻道排程的權限。", ephemeral=True)
            return
        try:
            if self.grammar.value not in ("是", "否"):
                raise ValueError
            await asyncio.to_thread(
                learning.save_content_settings,
                interaction.channel_id,
                new_count=int(self.new_count.value),
                review_count=int(self.review_count.value),
                grammar=self.grammar.value == "是",
                topic=self.topic.value.strip(),
            )
        except ValueError:
            await interaction.response.send_message(
                "請輸入 1–3 個新詞、0–2 個回顧、文法是／否，以及全部／生活／人際。", ephemeral=True
            )
            return
        await interaction.response.send_message("每日內容設定已儲存。", ephemeral=True)


class LearningPreferencesModal(LearningModal, title="日語個人學習偏好"):
    level = discord.ui.TextInput(label="偏好級別（全部／N1 至 N5）", max_length=2)
    topic = discord.ui.TextInput(label="偏好主題（全部／生活／人際）", max_length=2)

    def __init__(self, preferences):
        super().__init__()
        self.level.default = preferences["level"]
        self.topic.default = preferences["topic"]

    async def on_submit(self, interaction):
        try:
            changed = await asyncio.to_thread(
                learning.set_preferences, interaction.channel_id, interaction.user.id,
                self.level.value.strip().upper(), self.topic.value.strip(),
            )
        except ValueError:
            await interaction.response.send_message(
                "級別須為 N1–N5 或全部，主題須為全部、生活或人際。", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "已儲存個人偏好。" if changed else "請先加入個人學習。", ephemeral=True
        )


class LearningPanel(GuardedView):
    def __init__(self, cog, user_id, active, can_configure=False):
        super().__init__(timeout=300)
        self.cog = cog
        self.user_id = user_id
        self.active = active
        self.membership.label = "退出個人學習" if active else "加入個人學習"
        self.membership.style = discord.ButtonStyle.secondary if active else discord.ButtonStyle.success
        if not can_configure:
            self.remove_item(self.configure)
            self.remove_item(self.configure_content)
        self.due.disabled = not active
        self.preferences.disabled = not active

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return await super().interaction_check(interaction)
        await interaction.response.send_message("請使用自己的 `/card daily` 面板。", ephemeral=True)
        return False

    @discord.ui.button(label="頻道設定", style=discord.ButtonStyle.primary, row=0)
    async def configure(self, interaction, button):
        cfg = await asyncio.to_thread(learning.get_schedule, interaction.channel_id)
        await interaction.response.send_modal(LearningScheduleModal(self.cog, cfg))

    @discord.ui.button(label="每日內容", style=discord.ButtonStyle.primary, row=0)
    async def configure_content(self, interaction, button):
        cfg = await asyncio.to_thread(learning.get_schedule, interaction.channel_id)
        await interaction.response.send_modal(LearningContentModal(self.cog, cfg))

    @discord.ui.button(label="加入個人學習", row=0)
    async def membership(self, interaction, button):
        active = not self.active
        await asyncio.to_thread(learning.set_membership, interaction.channel_id, self.user_id, active)
        self.active = active
        button.label = "退出個人學習" if active else "加入個人學習"
        button.style = discord.ButtonStyle.secondary if active else discord.ButtonStyle.success
        self.due.disabled = not active
        self.preferences.disabled = not active
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(
            "已加入。收藏與評分會更新此頻道的個人學習紀錄。" if active
            else "已退出並保留原有紀錄。重新加入後可繼續複習。",
            ephemeral=True,
        )

    @discord.ui.button(label="到期複習", style=discord.ButtonStyle.primary, row=0)
    async def due(self, interaction, button):
        card = await asyncio.to_thread(
            learning.get_study_card, interaction.channel_id, self.user_id, datetime.now(learning.TZ_TAIPEI).date()
        )
        if not card:
            await interaction.response.send_message("目前沒有到期單字。", ephemeral=True)
            return
        await send_study_card(interaction, card)

    @discord.ui.button(label="本週進度", row=1)
    async def current_report(self, interaction, button):
        await send_report(interaction, previous=False)

    @discord.ui.button(label="上週週報", row=1)
    async def previous_report(self, interaction, button):
        await send_report(interaction, previous=True)

    @discord.ui.button(label="個人偏好", row=1)
    async def preferences(self, interaction, button):
        preferences = await asyncio.to_thread(learning.get_preferences, interaction.channel_id, self.user_id)
        await interaction.response.send_modal(LearningPreferencesModal(preferences))

    @discord.ui.button(label="學習紀錄", row=1)
    async def history(self, interaction, button):
        posts, saved, reviews = await asyncio.to_thread(learning.get_history, interaction.channel_id, self.user_id)
        embed = discord.Embed(title="最近的日語學習紀錄")
        for name, rows, time_column in (("頻道推播", posts, "day"), ("個人收藏", saved, "saved_at"), ("個人評分", reviews, "reviewed_at")):
            lines = []
            for row in rows:
                word = discord.utils.escape_markdown(json.loads(row["lesson"])["front"][:70])
                rating = ""
                if time_column == "reviewed_at":
                    rating = " · 記得" if row["remembered"] else " · 再練"
                lines.append(f"{row[time_column][:10]} · {word}{rating}")
            embed.add_field(name=name, value=("\n".join(lines) or "尚無紀錄")[:1024], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class DailyLearningView(GuardedView):
    """Resolve the word from the Discord message so previously posted buttons survive restarts."""

    def __init__(self):
        super().__init__(timeout=None)

    async def _choose_card(self, interaction, *, save):
        cards = await asyncio.to_thread(
            learning.get_publication_cards, interaction.channel_id, interaction.user.id, interaction.message.id,
        )
        if not cards:
            await interaction.response.send_message(
                "請先在 `/card daily` 選擇「加入個人學習」。若已加入，這則推播可能尚未完成登記。",
                ephemeral=True,
            )
            return
        if len(cards) == 1:
            await select_card(interaction, cards[0], save=save)
            return
        await interaction.response.send_message(
            "選擇要收藏的項目。" if save else "選擇要練習的項目。",
            view=LearningChoiceView(cards, save=save), ephemeral=True,
        )

    @discord.ui.button(label="練習", style=discord.ButtonStyle.primary, custom_id="jp_learning:study")
    async def study(self, interaction, button):
        await self._choose_card(interaction, save=False)

    @discord.ui.button(label="收藏", style=discord.ButtonStyle.secondary, custom_id="jp_learning:save")
    async def save(self, interaction, button):
        await self._choose_card(interaction, save=True)

    @discord.ui.button(label="本週進度", style=discord.ButtonStyle.secondary, custom_id="jp_learning:report")
    async def report(self, interaction, button):
        await send_report(interaction, previous=False)


class LearningChoiceView(GuardedView):
    def __init__(self, cards, *, save):
        super().__init__(timeout=300)
        self.cards = cards
        self.save = save
        self.choice.options = [
            discord.SelectOption(
                label=card["lesson"]["front"][:100], value=str(index),
                description=_CATEGORIES[card["lesson"]["category"]],
            )
            for index, card in enumerate(cards)
        ]

    @discord.ui.select(placeholder="選擇項目")
    async def choice(self, interaction, select):
        await select_card(interaction, self.cards[int(select.values[0])], save=self.save)


async def select_card(interaction, card, *, save):
    if not save:
        await send_study_card(interaction, card)
        return
    saved = await asyncio.to_thread(
        learning.save_word, interaction.channel_id, interaction.user.id,
        card, datetime.now(learning.TZ_TAIPEI),
    )
    await interaction.response.send_message(
        "已收藏，可由 `/card daily` 複習與查看。"
        if saved else "加入個人學習後才可收藏。", ephemeral=True,
    )


class LearningRatingView(GuardedView):
    def __init__(self, card):
        super().__init__(timeout=300)
        self.card = card
        self.again.disabled = True
        self.remembered.disabled = True

    @discord.ui.button(label="顯示答案", style=discord.ButtonStyle.secondary)
    async def reveal(self, interaction, button):
        can_rate = not self.card["due_day"] or self.card["due_day"] <= datetime.now(learning.TZ_TAIPEI).date().isoformat()
        self.again.disabled = not can_rate
        self.remembered.disabled = not can_rate
        self.remove_item(button)
        await interaction.response.edit_message(
            content=None if can_rate else f"下次評分日期為 {self.card['due_day']}。",
            embed=build_daily_lesson_embed(self.card["lesson"], title="日語單字解答"),
            view=self,
        )

    @discord.ui.button(label="再練", style=discord.ButtonStyle.secondary)
    async def again(self, interaction, button):
        await self._rate(interaction, False)

    @discord.ui.button(label="記得", style=discord.ButtonStyle.success)
    async def remembered(self, interaction, button):
        await self._rate(interaction, True)

    async def _rate(self, interaction, remembered):
        if self.again.disabled:
            await interaction.response.send_message("請先顯示答案，再進行評分。", ephemeral=True)
            return
        due = await asyncio.to_thread(
            learning.record_rating, interaction.channel_id, interaction.user.id,
            self.card, remembered, datetime.now(learning.TZ_TAIPEI),
        )
        await interaction.response.edit_message(
            content=f"已記錄。下次複習為 {due}。用 `/card daily` 練習下一個到期單字。"
            if due else "此題已評分，或你已退出個人學習。",
            view=None,
        )


async def send_study_card(interaction, card):
    front = discord.utils.escape_markdown(card["lesson"]["front"][:120])
    embed = discord.Embed(title="回想讀音與意思", description=f"**{front}**")
    await interaction.response.send_message(embed=embed, view=LearningRatingView(card), ephemeral=True)
