"""Dynamic /help overview, topic embed builders, and topic resolution helpers."""

from typing import Optional

import discord

from core.config import BotSettings

_TOPIC_FOOTER = "💡 🔒 僅自己可見 · 👁️ 可加 private:True 切換私密 · 下方選單可切換分類"
_CONCISE_TOPIC_FOOTER = "💡 精簡常用版 · 點下方「📖 展開詳細指令」看完整參數與管理員指令"
_DETAILED_TOPIC_FOOTER = "💡 完整詳細版 · 🔒 僅自己可見 · 👁️ 可加 private:True · 點下方可切回精簡版"


def build_help_overview_embed(
    settings: BotSettings,
    *,
    bot_name: Optional[str] = None,
) -> discord.Embed:
    """Build a concise main /help overview Embed dynamically according to enabled feature flags."""
    if settings.enable_japanese_mode:
        desc = "直接聊天、傳圖或進行日語共學，請使用 `/` 斜線指令，點下方選單看詳情："
    else:
        desc = "直接聊天、傳圖、看片或開啟跑團，請使用 `/` 斜線指令，點下方選單看詳情："

    display_name = (bot_name or "").strip()[:24] or settings.bot_instance_name
    embed = discord.Embed(
        title=f"📖 {display_name} 指令速查表"[:250],
        description=desc,
        color=0x5865F2,
    )

    if settings.enable_game_wiki:
        embed.add_field(
            name="📚 遊戲與社群知識庫",
            value="• `/wiki search` 查攻略 · `/wiki browse` 看目錄 · 點「查看依據」私密翻頁查來源 🔒",
            inline=False,
        )

    if settings.enable_board_games:
        embed.add_field(
            name="🎮 桌遊與 80 億分之 1",
            value="• `/play` 棋盤大廳 · `/life` 人生模擬",
            inline=False,
        )

    if settings.enable_voice_tts:
        embed.add_field(
            name="🔊 語音朗讀與聲線",
            value=(
                "• `/tts join` 進房朗讀 · `/voice panel` 選聲線、調語速與音高 🔒\n"
                "• `/voice clone_guide` 語音克隆"
            ),
            inline=False,
        )

    if settings.enable_flashcard_mode:
        embed.add_field(
            name="🌸 日語單字與跟讀",
            value=(
                "• `/card study` 複習 🔒 · `/card shadow` 跟讀\n"
                "• `/card quiz` 多人搶答 · `/card daily` 設定與週報 🔒"
            ),
            inline=False,
        )

    embed.add_field(
        name="🗡️ TRPG 跑團",
        value=(
            "• `/rpg start` 開團 · `/rpg sheet` 角色卡\n"
            "• `/rpg party` 小隊名冊 · 存檔限同服原隊伍"
        ),
        inline=False,
    )
    embed.add_field(
        name="📖 設定集與長期記憶",
        value="• `/lore list` 世界觀 🔒 · `/memory list` 長期記憶",
        inline=False,
    )
    embed.add_field(
        name="📋 待辦・提醒・回饋",
        value=(
            "• `/todo list` 待辦 🔒 · `/remind add` 提醒\n"
            "• `/feedback submit` 回報問題，附近期問答供本機診斷 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🏆 社群比賽活動",
        value="• `/rank` 查排行與隊伍 · `/tourney status` 賽事狀態 🔒",
        inline=False,
    )

    embed.add_field(name="管理與背景任務", value="本服管理員 `/channel inspect` · 擁有者 `/admin background` · 影片可點「查看進度」🔒", inline=False)
    embed.set_footer(
        text="💡 🔒 僅自己可見 · 點下方選單切換各分類完整教學"
    )
    return embed


def build_wiki_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help wiki Embed."""
    if not detailed:
        embed = discord.Embed(
            title="📚 遊戲與社群知識庫 (`/wiki`) 常用指南",
            description="快速查詢已掛載知識庫的攻略與術語，也能直接投稿新詞條或勘誤。",
            color=0x2ECC71,
        )
        embed.add_field(
            name="🔍 查攻略與看目錄",
            value=(
                "• `/wiki search` — 看收錄統計、分類選單與 **`➕ 投稿新詞條`** 按鈕 🔒\n"
                "• `/wiki search query:<關鍵字>` — 查詢詞條與攻略（支援自動補全），聊天回答按「查看依據」翻頁看原文連結 👁️\n"
                "• `/wiki browse [category]` — 瀏覽全部分類與條目清單 👁️"
            ),
            inline=False,
        )
        embed.add_field(
            name="📝 投稿與勘誤入口",
            value=(
                "• 在 `/wiki search` 點 **`➕ 投稿新詞條`**，或於條目卡點 **`📝 建議修改 / 勘誤`** 🔒\n"
                "• `/wiki add` / `/wiki replace` — 直接新增詞條或提出勘誤 🔒"
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="📚 遊戲與社群知識庫 (`/wiki`) 詳細指南",
        description="查詢已掛載知識庫的術語與攻略設定，支援自動補全、表單投稿與待審審核。",
        color=0x2ECC71,
    )
    embed.add_field(
        name="🔍 查詢指令（支援關鍵字自動補全）",
        value=(
            "• `/wiki search` — 看收錄統計、分類選單與 **`➕ 投稿新詞條`** 按鈕 🔒\n"
            "• `/wiki search query:<關鍵字>` — 互動分頁查攻略，附勘誤與原出處圖卡，聊天可點「查看依據」私密翻頁看原文 👁️\n"
            "• `/wiki browse [category]` — 瀏覽全部分類與條目清單 👁️"
        ),
        inline=False,
    )
    embed.add_field(
        name="📥 投稿新增與勘誤（支援按鈕表單或斜線指令）",
        value=(
            "• **按鈕表單** — 在 `/wiki search` 點 **`➕ 投稿新詞條`** 或於條目卡點 **`📝 建議修改 / 勘誤`** 🔒\n"
            "• `/wiki add` / `/wiki replace` — 新增詞條或提出勘誤（支援 `target` 自動補全） 🔒\n"
            "• `/wiki import` — 貼上長文或上傳 `.txt` / `.md` 檔批次匯入 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🛡️ 管理員待審審核與條目管理",
        value=(
            "• `/wiki pending`（或 `/admin wiki_pending`）— 開啟待審提案審核面板 🔒\n"
            "• `/wiki pending action:<approve|reject|resolve> submission_id:<編號>` — 快速核准、退回或結案 🔒\n"
            "• `/wiki list` / `/wiki del entry_id:<編號>` — 查看群友補充或刪除條目／覆寫 🔒"
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_games_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help game Embed for board games and 1in8B."""
    if not detailed:
        embed = discord.Embed(
            title="🎮 桌遊大廳與 80 億分之 1 (`/play` / `/move` / `/life`) 常用指南",
            description="隨時在頻道開局棋盤對戰，或遊玩 80 億分之 1 人生模擬。",
            color=0xE67E22,
        )
        embed.add_field(
            name="♟️ 常用指令",
            value=(
                "• `/play` — 開啟桌遊互動大廳（黑白棋、西洋棋、四子棋、五子棋等）\n"
                "• `/move coord:<座標>` — 輔助落子捷徑（如 `d3`、`e2e4`、`4`）\n"
                "• `/life` — 開啟或繼續 80 億分之 1 人生模擬"
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="🎮 桌遊大廳與 80 億分之 1 (`/play` / `/move` / `/life`) 指南",
        description="支援按鈕互動、`/` 斜線指令與自然語言對戰，隨時在頻道開局或模擬人生。",
        color=0xE67E22,
    )
    embed.add_field(
        name="♟️ 桌遊大廳",
        value=(
            "• `/play` — 開啟互動大廳（黑白棋、西洋棋、四子棋、五子棋、80億分之1，可選 `opponent`）\n"
            "• `/move coord:<座標>` — 輔助落子捷徑（如 `d3`、`e2e4`、`4`）\n"
            "• 棋局進行中可使用盤面下方按鈕**悔棋 / 認輸**，或用 `/play game:board|undo|resign|stats`"
        ),
        inline=False,
    )
    embed.add_field(
        name="🌍 80 億分之 1 人生模擬",
        value=(
            "• `/life` — 開啟或繼續人生模擬深度版（天賦特質、事件檢定、副行動與跨國移居）\n"
            "• `/life action:top` — 查看全服人生模擬成就與紀錄排行榜\n"
            "• `/life action:atlas` — 查看個人解鎖的世界國家與地區圖鑑"
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_jp_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help jp Embed for flashcards, shadowing, and quiz."""
    if not detailed:
        embed = discord.Embed(
            title="🌸 日語單字、跟讀與搶答 (`/card`) 常用指南",
            description="快速複習單字卡、練習口說跟讀或開一場多人搶答。",
            color=0xEC4899,
        )
        embed.add_field(
            name="🗂️ 常用練習",
            value=(
                "• `/card study [deck]` — 互動單字卡學習與複習 🔒\n"
                "• `/card decks` — 查看牌組進度與切換牌組 🔒\n"
                "• `/card shadow [sentence]` — 口說跟讀與發音評測\n"
                "• `/card quiz [deck] [count]` — 開啟多人日語單字搶答\n"
                "• `/card daily` — 管理主動學習、週報與 SRS 推播 🔒"
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="🌸 日語單字、跟讀與搶答 (`/card`) 指南",
        description="結合記憶曲線單字卡、口說發音評測與多人搶答測驗（支援牌組自動補全）。",
        color=0xEC4899,
    )
    embed.add_field(
        name="🗂️ 互動單字卡（支援牌組自動補全）",
        value=(
            "• `/card study [deck]` / `/card due [deck]` — 互動單字卡學習與到期 SRS 複習 🔒\n"
            "• `/card daily [action:status|on|off|now] [time_hhmm]` — 設定新詞、回顧、文法與個人週報（`now` 公開，其餘 🔒）\n"
            "• `/card add content:<單字>` — 新增自訂單字卡 🔒\n"
            "• `/card decks` / `set_deck` / `new_deck` / `del_deck` — 查看進度、切換或管理牌組 🔒\n"
            "• `/card import` — 上傳 `.apkg` / `.txt` / `.tsv` / `.csv` 或貼上單字匯入 🔒\n"
            "• `/card generate topic:<主題> [count]` — 由 AI 自動生成單字卡 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎙️ 口說跟讀與多人搶答",
        value=(
            "• `/card shadow [sentence]` — 口說跟讀與發音評測（也可直接在日語頻道傳語音訊息）\n"
            "• `/card quiz [deck] [count]` — 開啟多人日語單字搶答測驗"
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_rpg_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help rpg Embed."""
    if not detailed:
        embed = discord.Embed(
            title="🗡️ TRPG 跑團與角色卡 (`/rpg`) 常用指南",
            description="開局冒險、查看角色卡、擲骰檢定與隊伍存讀檔常用指令。",
            color=0xF15BB5,
        )
        embed.add_field(
            name="🎲 常用冒險指令",
            value=(
                "• `/rpg start [topic]` — 建立專屬討論串開局\n"
                "• `/rpg sheet` — 查看視覺化角色卡（也可貼文字／傳檔匯入） 👁️\n"
                "• `/rpg roll [dice_expr]` — 手動擲骰檢定（如 `1d20`、`2d6+3`）\n"
                "• `/rpg party` — 查看小隊視覺儀表板與成員狀態\n"
                "• `/rpg save` / `/rpg load` — 保存或載入同服原隊伍進度"
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="🗡️ TRPG 跑團與角色卡 (`/rpg`) 詳細指南",
        description="整合開團、互動擲骰檢定、視覺化角色卡、小隊管理與存讀檔（支援自動補全）。",
        color=0xF15BB5,
    )
    embed.add_field(
        name="🎲 開局與互動檢定",
        value=(
            "• `/rpg start [topic]` — 建立專屬討論串開局\n"
            "• 關鍵行動會出現 **🎲 互動檢定按鈕**，點擊即自動加值擲骰並由 DM 續寫\n"
            "• `/rpg roll [dice_expr]` — 手動擲骰檢定（如 `1d20`、`2d6+3`）\n"
            "• `/rpg reset` — 重置當前頻道的冒險狀態"
        ),
        inline=False,
    )
    embed.add_field(
        name="👤 角色卡與視覺面板",
        value=(
            "• `/rpg status` — 查看個人簡要狀態卡（HP、地點、背包） 👁️\n"
            "• `/rpg sheet` — 查看**視覺化角色狀態圖卡**（修仙/賽博/CoC/奇幻配色） 👁️\n"
            "• `/rpg sheet [sheet_text|file]` — 貼上文字或上傳 `.txt`/`.md`/`.json` 匯入角色卡\n"
            "• `/rpg rename` / `/rpg set_class` — 修改角色名稱或職業稱號\n"
            "• `/rpg party` / `join` / `leave` / `kick` — 查看**小隊視覺儀表板**與管理組隊"
        ),
        inline=False,
    )
    embed.add_field(
        name="💾 存讀檔與手記",
        value=(
            "• `/rpg save` / `/rpg load` — 保存或載入同服原隊伍進度（支援存檔自動補全）\n"
            "• `/rpg saves` / `/rpg del_save` — 查看或刪除存檔 🔒\n"
            "• `/rpg note` / `/rpg journal` — 新增或查看冒險手記\n"
            "• `/rpg del_note` — 刪除指定冒險手記 🔒"
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_lore_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help lore / memory Embed."""
    if not detailed:
        embed = discord.Embed(
            title="📖 設定集 (`/lore`) 與長期記憶 (`/memory`) 常用指南",
            description="快速查閱或新增世界觀設定與個人／共用記憶。",
            color=0x00BBF9,
        )
        embed.add_field(
            name="🌍 世界觀設定集",
            value=(
                "• `/lore list` — 查看所有世界觀設定 🔒\n"
                "• `/lore add keywords:<關鍵字> content:<內容>` — 新增單筆設定"
            ),
            inline=False,
        )
        embed.add_field(
            name="🧠 個人與共用記憶",
            value=(
                "• `/memory list [scope:all|me|shared]` — 查看個人與共用記憶\n"
                "• `/memory add content:<內容> [scope:shared|me]` — 新增記憶（預設寫入共用記憶）"
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="📖 通用設定集 (`/lore`) 與常駐記憶 (`/memory`) 指南",
        description="管理觸發式世界觀設定集與個人／共用長期記憶庫，支援批次匯入與原地更新。",
        color=0x00BBF9,
    )
    embed.add_field(
        name="🌍 通用／跑團設定集（提及關鍵字時自動喚醒）",
        value=(
            "• `/lore list` — 查看所有世界觀設定 🔒\n"
            "• `/lore add keywords:<關鍵字> content:<內容>` — 新增單筆設定\n"
            "• `/lore import` — 貼上多段 `【標題】內容` 或上傳 `.txt`/`.md`/`.json` 批次匯入\n"
            "• `/lore del lore_id:<編號>` / `/lore clear` — 刪除單筆設定或清空設定集 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🧠 長期記憶庫（個人專屬＋共用共識，支援衝突原地更新）",
        value=(
            "• `/memory list [scope:all|me|shared]` — 查看個人與共用長期記憶清單\n"
            "• `/memory add content:<內容> [scope:shared|me]` — 新增記憶（預設寫入共用共識，可切 `me` 寫入個人）\n"
            "• `/memory edit memory_id:<編號> content:<新內容>` — 原地更新指定記憶\n"
            "• `/memory del memory_id:<編號>` — 刪除指定編號記憶\n"
            "• 💡 一般成員可自由維護、編輯與刪除共用記憶；個人記憶僅限本人或管理員管理"
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_tts_help_embed(settings: BotSettings, *, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help tts Embed."""
    if not detailed:
        embed = discord.Embed(
            title="🔊 語音朗讀與換聲線 (`/tts` / `/voice`) 常用指南",
            description="快速進出語音頻道並切換個人或機器人朗讀聲線（內建 16 種標準聲線）。",
            color=0x38BDF8,
        )
        clone_concise_line = (
            "• `/voice clone_submit` — 上傳 3～15 秒音檔申請私人語音克隆 🔒"
            if settings.enable_user_voice_clone
            else "• `/voice clone_guide` — 查看專屬語音克隆申請說明"
        )
        embed.add_field(
            name="🎧 語音進出",
            value=(
                "• `/tts join` / `/tts leave` — 加入或離開你所在的語音頻道\n"
                "• `/tts say text:<文字>` / `/tts skip` — 立即朗讀文字 ／ 跳過目前語音 🔒"
            ),
            inline=False,
        )
        embed.add_field(
            name="🗣️ 切換個人聲線與靜音",
            value=(
                "• **`/voice panel` — 一鍵下拉切選聲線、調語速與音高 🔒**\n"
                "• `/voice mute` — 開關「不要自動朗讀我打的字」 🔒\n"
                "• `/voice bot` — 切換機器人 AI 說話聲線（一般／日語） 🔒\n"
                + clone_concise_line
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="🔊 語音朗讀與多聲線 (`/tts` / `/voice`) 指南",
        description="內建多國標準聲線，支援語音頻道代說朗讀、聲線調整與專屬語音克隆。",
        color=0x38BDF8,
    )
    if settings.enable_user_voice_clone:
        if settings.tts_clone_approval_mode != "manual":
            clone_help_line = "• `/voice clone_submit` — 上傳 3～15 秒音檔建立私人克隆（安檢通過立即啟用；`/voice clone_manage` 管理） 🔒"
        else:
            clone_help_line = "• `/voice clone_submit` — 上傳 3～15 秒音檔申請專屬克隆（安全檢查 + 擁有者審核；`/voice clone_manage` 管理） 🔒"
    else:
        clone_help_line = "• `/voice clone_guide` — 查看專屬語音克隆申請說明（需聯絡機器人擁有者設定）"

    embed.add_field(
        name="🎧 語音頻道控制 (`/tts`)",
        value=(
            "• `/tts join` / `/tts leave` — 加入或退出你所在的語音頻道\n"
            "• `/tts say text:<文字>` / `/tts skip` — 立即朗讀指定文字 ／ 跳過目前語音 🔒\n"
            "• `/tts status` / `/tts channels` — 查看朗讀狀態與目前代說對象頻道 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🗣️ 個人與機器人聲線 (`/voice`)",
        value=(
            "• `/voice panel` / `/voice set` / `/voice list` — 切換個人聲線。面板可另選音效、調強度、試聽後儲存 🔒\n"
            "• `/voice panel` 按「語速 / 音高 / 強度」微調，試聽後儲存。`/voice reset` 恢復預設 🔒\n"
            "• `/voice mute [state:off|on|toggle]` — 開關「不要自動朗讀我打的字」 🔒\n"
            "• `/voice bot [mode:general|jp]` — 分別設定一般與日語的聲線及音效 🔒\n"
            + clone_help_line
        ),
        inline=False,
    )
    embed.add_field(
        name="🛡️ 伺服器管理員專用",
        value=(
            "• `/tts channel action:<list|add|remove|clear> [target]` — 檢視、增減或清空代說對象頻道 🔒\n"
            "• `/tts bind [target]` / `/tts unbind [target|clear_all]` — 單頻道綁定 ／ 恢復語音內建文字區 🔒\n"
            "• `/tts ignore action:<ignore|unignore> [target]` — 忽略或解除忽略指定頻道 🔒\n"
            "• `/tts toggle target:<ai|proxy|vconly> [state] [ai_scope]` / `/tts clear` — 切換朗讀策略與清佇列 🔒"
        ),
        inline=False,
    )
    owner_clone_line = (
        "• `/voice clone_manage action:<pending|approve|reject|revoke|ban|unban|on|off>` — 審核、撤銷或封鎖克隆申請 🔒"
        if settings.enable_user_voice_clone
        else "• 私人語音克隆目前僅限機器人擁有者設定，不開放線上申請。"
    )
    embed.add_field(
        name="👑 機器人擁有者專用",
        value=(
            "• `/tts owner action:<preload|unload|reloadvoices|keepalive>` — 語音服務預載、卸載、重載聲線與常駐設定 🔒\n"
            + owner_clone_line
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_tools_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help tools Embed for everyday user utilities."""
    if not detailed:
        embed = discord.Embed(
            title="📋 待辦、提醒與回饋 (`/todo` / `/remind` / `/feedback`) 常用指南",
            description="日常個人待辦、定時提醒、意見回饋與查榜常用指令。",
            color=0x57F287,
        )
        embed.add_field(
            name="🧰 常用個人工具",
            value=(
                "• `/todo list` / `/todo add item:<事項>` — 查看或新增待辦 🔒\n"
                "• `/remind add time_spec:<時間> content:<事項>` — 設定原頻道單次提醒\n"
                "• `/remind every schedule:<週期> content:<事項>` — 設定原頻道週期提醒\n"
                "• `/feedback submit category:<分類> content:<內容>` — 回報時附同頻道近期問答供本機診斷 🔒\n"
                "• `/rank` — 查看社群比賽成績排行榜 👁️"
            ),
            inline=False,
        )
        embed.set_footer(text=_CONCISE_TOPIC_FOOTER)
        return embed

    embed = discord.Embed(
        title="📋 待辦、提醒與回饋信箱 (`/todo` / `/remind` / `/feedback`) 指南",
        description="整合個人待辦清單、一次性／週期定時提醒與匿名意見回饋信箱。",
        color=0x57F287,
    )
    embed.add_field(
        name="✅ 待辦清單（全體可用）",
        value=(
            "• `/todo list [show_all]` — 查看目前未完成待辦（勾選 `show_all:True` 看歷史清單） 🔒\n"
            "• `/todo add item:<事項>` — 新增一筆待辦 🔒\n"
            "• `/todo done todo_id:<編號>` / `/todo del todo_id:<編號>` — 完成或刪除指定項目 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="⏰ 定時提醒（全體可用）",
        value=(
            "• `/remind add time_spec:<時間> content:<事項>` — 設定提醒（支援 `10m`、`2h`、`18:30`、`2026-10-31 15:00`）\n"
            "• `/remind every schedule:<daily|weekdays|weekly|monthly|2h> content:<事項>` — 設定原頻道週期提醒（附完成／延後／停止按鈕）\n"
            "• `/remind list` / `/remind del remind_id:<編號>` — 查看或取消預約中的提醒"
        ),
        inline=False,
    )
    embed.add_field(
        name="📮 非即時回饋與建議信箱 (`/feedback`)",
        value=(
            "• **口語自然回饋** — 聊天時說「建議...」、「希望能新增...」或回報 Wiki／功能錯誤即自動收錄\n"
            "• `/feedback submit category:<wiki|bug|feature|ux> content:<內容>` — 回報時附同頻道近期問答供本機診斷 🔒\n"
            "• `/feedback list [filter_by]` / `/feedback view feedback_id:<編號>` — 查看匿名處理看板與詳情 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🏆 社群比賽排行 (`/rank`)",
        value=(
            "• `/rank` — 輸出比賽成績排行榜（可勾選 `me:True` 查看個人／隊伍戰績） 👁️\n"
            "• 完整投稿規範、審核按鈕與管理員操作請由下方選單切換 **`🏆 社群比賽活動`** 或輸入 `/help topic:tourney`"
        ),
        inline=False,
    )
    embed.set_footer(text=_DETAILED_TOPIC_FOOTER)
    return embed


def build_tournament_help_embed(*, detailed: bool = True) -> discord.Embed:
    """Build the concise or detailed /help tourney Embed for tournament rules, submissions, and admin commands."""
    if not detailed:
        embed = discord.Embed(
            title="🏆 社群比賽活動 (`/rank` / `/tourney`) 常用指南",
            description="4 人一組投稿通關影片與結算截圖即可入榜，免預先登記隊伍。",
            color=0xFFD166,
        )
        embed.add_field(
            name="🏁 選手投稿 3 要素與查榜",
            value=(
                "• 在投稿頻道**同則訊息**附上（固定 **4 人**隊伍，禁跨隊）：\n"
                "  1️⃣ **`@3位隊友`** · 2️⃣ **通關影片**（附件或連結） · 3️⃣ **結算分數截圖**\n"
                "• `/rank [page]` — 輸出比賽排行榜 👁️\n"
                "• `/rank me:True` — 查看自己隊伍目前名次與差距 🔒"
            ),
            inline=False,
        )
        embed.set_footer(
            text="💡 精簡常用版 · 固定 4 人隊伍 · 點下方「📖 展開詳細指令」看管理員指令"
        )
        return embed

    embed = discord.Embed(
        title="🏆 社群比賽活動 (`/rank` / `/tourney`) 指南",
        description="免預先組隊登記！4 人一組投稿通關影片與結算截圖即可自動入榜查排名。",
        color=0xFFD166,
    )
    embed.add_field(
        name="🏁 選手投稿與查榜（全員可用）",
        value=(
            "• **投稿方式**（需在管理員綁定的投稿頻道同則訊息一次附上）：\n"
            "  1️⃣ **`@3位隊友`**（含發文者固定 4 人隊伍，嚴禁跨隊參賽）\n"
            "  2️⃣ **通關影片**（Discord 影片附件 或 YouTube / Drive 等影片連結）\n"
            "  3️⃣ **結算分數截圖**（圖片附件，將由 AI 自動判讀分數）\n"
            "  4️⃣ *可選*：另行標註 `隊名：XXX`（不填則直接以 4 位成員顯示）\n"
            "• `/rank [page]` — 輸出目前比賽排行榜（含 40 萬達標基線分隔線） 👁️\n"
            "• `/rank me:True` — 查看自己所屬隊伍目前名次、最高分與距離冠軍／基線差距 🔒\n"
            "• `/tourney status` — 查看目前賽事投稿頻道、基線與待審筆數 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🛡️ 管理員開賽、審核與頒獎結算 (`/tourney`)",
        value=(
            "• `/tourney start channel:<#投稿頻道> [baseline] [name]` — 建立新賽事並綁定投稿頻道 🔒\n"
            "• **審核卡按鈕** — 系統自動附 **`✅ 核准入榜`**、**`✏️ 修正分數並核准`**、**`❌ 退回投稿`**、**`🗑️ 撤銷此筆成績`**\n"
            "• `/tourney pending` / `/tourney scan message_ref:<ID或連結>` — 待審清單與補掃描歷史投稿 🔒\n"
            "• `/tourney manual score:<分數> member1..4` — 手動補登一組 4 人隊伍成績 🔒\n"
            "• `/tourney rename team_id:<編號> [team_name]` — 設定或清除可選隊名 🔒\n"
            "• `/tourney revoke submission_id:<編號>` / `/tourney dq team_id:<編號> [reason]` — 撤銷成績或取消資格 🔒\n"
            "• `/tourney awards` / `/tourney close` — 產出頒獎名單（含 `.md` / `.csv` 附件）或正式封榜結算 🔒"
        ),
        inline=False,
    )
    embed.set_footer(
        text="💡 完整詳細版 · 固定 4 人隊伍 · 同隊取最高分 · 點下方可切回精簡版"
    )
    return embed


def build_admin_help_embed(settings: BotSettings) -> discord.Embed:
    """Build the detailed /help admin Embed for server admins and bot owners."""
    embed = discord.Embed(
        title="⚙️ 管理員與擁有者設定 (`/admin` / `/channel` / `/blacklist`) 指南",
        description="管理頻道對話上下文、黑名單封鎖、多頻道風格、指令同步與系統面板。",
        color=0x95A5A6,
    )
    embed.add_field(
        name="🛡️ 伺服器管理員指令",
        value=(
            "• `/admin reset [undo:True]` — 清除當前頻道或討論串對話上下文，或 `undo` 復原\n"
            "• `/admin context [clear:True]` — 查看對話視窗與滾動摘要，或清除較早摘要\n"
            "• 擁有者 `/admin reload` 重載可變設定與知識庫 · `/admin background` 控制背景推論\n"
            "• `/blacklist list|add|remove` — 設定黑名單封鎖（擁有者可設 `global_scope:True`） 🔒\n"
            "• `/channel list|inspect|bind|unbind|flag|style` — 多頻道綁定與單頻道功能開關／風格設定 🔒\n"
            "• `/admin feedback_manage` — 管理與匯出使用者回饋（`done`/`triage`/`close`/`reopen`/`del`/`export`） 🔒\n"
            "• `/tourney start|pending|scan|manual|rename|revoke|dq|awards|close` — 社群比賽建賽、補掃描與開獎匯出 🔒\n"
            "• `/admin sync [scope:guild|global|clear]` — 同步 `/` 斜線指令至本服（全域限擁有者） 🔒"
        ),
        inline=False,
    )
    embed.add_field(
        name="👑 機器人擁有者專用",
        value=(
            "• `/admin setup [check:True]` — 開啟系統設定與狀態健檢面板 🔒\n"
            "• `/admin models` / `/admin model_use` / `/admin model_profile` — 檢視、熱切換模型與參數檔 🔒\n"
            "• `/admin stats [days] [reset]` — 檢視模型呼叫與知識庫未命中遙測統計 🔒"
        ),
        inline=False,
    )
    if settings.enable_game_wiki:
        embed.add_field(
            name="📚 知識庫審核與管理",
            value=(
                "• `/wiki pending`（或 `/admin wiki_pending`）— 開啟待審提案審核面板 🔒\n"
                "• `/wiki pending action:<approve|reject|resolve> submission_id:<編號>` — 快速處理待審提案 🔒\n"
                "• `/wiki list` / `/wiki del entry_id:<編號>` — 查看群友補充清單或刪除條目／覆寫 🔒"
            ),
            inline=False,
        )
    if settings.enable_voice_tts:
        embed.add_field(
            name="🔊 語音頻道與聲線管理",
            value=(
                "• `/tts channel action:<list|add|remove|clear> [target]` — 設定代說對象頻道 🔒\n"
                "• `/tts bind [target]` / `/tts unbind [target|clear_all]` — 單頻道綁定 ／ 恢復語音內建文字區 🔒\n"
                "• `/tts ignore action:<ignore|unignore> [target]` — 忽略或解除忽略頻道 🔒\n"
                "• `/tts toggle target:<ai|proxy|vconly>` / `/tts clear` — 切換朗讀策略與清佇列 🔒\n"
                "• `/tts owner action:<preload|unload|reloadvoices|keepalive>` — **擁有者專用**：語音服務進階控制 🔒"
            ),
            inline=False,
        )
    embed.set_footer(text=_TOPIC_FOOTER)
    return embed


def build_system_help_embed(settings: Optional[BotSettings] = None) -> discord.Embed:
    """Build the combined tools + admin Embed for direct callers."""
    embed = discord.Embed(
        title="🛠️ 待辦、提醒、回饋信箱與系統管理 (`/todo` / `/feedback` / `/admin`) 指南",
        description="整合日常個人工具與伺服器系統管理指令。",
        color=0x95A5A6,
    )
    tools_embed = build_tools_help_embed()
    for field in tools_embed.fields:
        embed.add_field(name=field.name, value=field.value, inline=False)

    if settings is not None:
        admin_embed = build_admin_help_embed(settings)
        for field in admin_embed.fields:
            embed.add_field(name=field.name, value=field.value, inline=False)
    else:
        embed.add_field(
            name="🛡️ 伺服器管理員指令",
            value=(
                "• `/admin reset [undo:True]` — 清除當前頻道或討論串對話上下文，或 `undo` 復原\n"
                "• `/admin context [clear:True]` — 查看對話視窗或清除較早摘要\n"
                "• 擁有者 `/admin reload` 重載可變設定與知識庫 · `/admin background` 控制背景推論\n"
                "• `/blacklist list|add|remove` — 設定黑名單使該成員無法使用機器人 🔒\n"
                "• `/channel list|inspect|bind|unbind|flag|style` — 多頻道綁定與單頻道功能開關設定 🔒\n"
                "• `/admin feedback_manage` — 管理與匯出使用者回饋 🔒\n"
                "• `/tourney start|pending|scan|manual|rename|revoke|dq|awards|close` — 管理比賽與結算 🔒\n"
                "• `/admin sync [scope]` — 同步 `/` 斜線指令至本服或全域（全域限擁有者） 🔒"
            ),
            inline=False,
        )
        embed.add_field(
            name="👑 機器人擁有者專用",
            value=(
                "• `/admin setup [check:True]` — 開啟系統設定與狀態健檢面板 🔒\n"
                "• `/admin models` / `/admin model_use` / `/admin model_profile` / `/admin stats` — 管理模型與遙測統計 🔒"
            ),
            inline=False,
        )
    embed.set_footer(text=_TOPIC_FOOTER)
    return embed


def get_available_help_topics(settings: BotSettings) -> list[dict[str, str]]:
    """Return ordered list of enabled help topics for interactive /help menus."""
    topics: list[dict[str, str]] = [
        {
            "key": "overview",
            "label": "🏠 功能總覽",
            "description": "所有已啟用模組與常用 / 斜線指令一覽",
        }
    ]
    if settings.enable_game_wiki:
        topics.append(
            {
                "key": "wiki",
                "label": "📚 遊戲與社群知識庫",
                "description": "/wiki 查詢術語、攻略、投稿與勘誤",
            }
        )
    if settings.enable_board_games:
        topics.append(
            {
                "key": "game",
                "label": "🎮 桌遊與80億分之1",
                "description": "/play 棋盤大廳與 /life 人生模擬",
            }
        )
    if settings.enable_voice_tts:
        topics.append(
            {
                "key": "tts",
                "label": "🔊 語音朗讀與聲線",
                "description": "/tts join、/voice 與聲線設定",
            }
        )
    if settings.enable_flashcard_mode:
        topics.append(
            {
                "key": "jp",
                "label": "🌸 日語單字與跟讀",
                "description": "/card study、shadow 與 quiz 練習",
            }
        )
    topics.extend(
        [
            {
                "key": "rpg",
                "label": "🗡️ TRPG 跑團",
                "description": "/rpg start、sheet、party、存讀檔與擲骰",
            },
            {
                "key": "lore",
                "label": "📖 設定集與記憶",
                "description": "/lore 世界觀設定與 /memory 常駐記憶",
            },
            {
                "key": "tools",
                "label": "📋 待辦・提醒・回饋",
                "description": "/todo、/remind 與 /feedback 意見信箱",
            },
            {
                "key": "tourney",
                "label": "🏆 社群比賽活動",
                "description": "/rank 查榜、投稿規則與 /tourney 管理",
            },
            {
                "key": "admin",
                "label": "⚙️ 管理與設定",
                "description": "管理員與擁有者指令（/blacklist / /admin setup / reload）",
            },
        ]
    )
    return topics


_HELP_TOPIC_ALIASES: dict[str, tuple[str, ...]] = {
    "wiki": ("wiki", "圖鑑", "黑話", "知識庫", "補充", "import", "replace", "勘誤", "pending", "待審", "審核"),
    "game": ("game", "games", "play", "bg", "boardgame", "life", "1in8b", "桌遊", "棋盤", "80億分之1", "人生", "投胎"),
    "tts": ("tts", "voice", "botvoice", "aivoice", "voiceclone", "clone", "克隆", "語音", "聲音", "朗讀", "聲線"),
    "jp": ("jp", "japanese", "card", "flashcard", "decks", "shadow", "quiz", "kotoba", "due", "daily", "日語", "單字", "跟讀", "搶答", "測驗"),
    "rpg": ("rpg", "trpg", "adv", "adventure", "sheet", "party", "roll", "save", "load", "跑團", "冒險", "角色卡", "小隊", "存檔"),
    "lore": ("lore", "memory", "mem", "remember", "world", "設定", "世界觀", "記憶"),
    "tools": ("tools", "tool", "todo", "todos", "remind", "reminds", "reminder", "feedback", "fb", "回報", "建議", "意見", "待辦", "提醒"),
    "tourney": ("tourney", "tournament", "rank", "ranking", "leaderboard", "比賽", "賽事", "排行", "排行榜", "成績", "競賽"),
    "admin": ("admin", "system", "sys", "owner", "models", "model", "setup", "config", "reload", "reset", "blacklist", "bl", "channel", "ch", "stats", "telemetry", "sync", "slash", "黑名單", "封鎖", "頻道", "統計", "健檢", "面板", "系統", "擁有者", "模型", "管理", "同步", "斜線"),
}

_DISABLED_TOPIC_NOTICES: dict[str, str] = {
    "wiki": "ℹ️ 此伺服器目前未啟用知識庫模組。",
    "game": "ℹ️ 此伺服器目前未啟用桌遊與 80 億分之 1 模組。",
    "tts": "ℹ️ 此伺服器目前未啟用語音朗讀模組。",
    "jp": "ℹ️ 此伺服器目前未啟用日語單字與跟讀模組。",
}


def resolve_help_topic_key(
    settings: BotSettings,
    topic: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """Map user-supplied `/help <topic>` text to `(topic_key, disabled_notice)`."""
    sub = (topic or "").strip().lower()
    if not sub:
        return "overview", None

    matched_key = "overview"
    for key, aliases in _HELP_TOPIC_ALIASES.items():
        if sub in aliases:
            matched_key = key
            break

    if matched_key == "wiki" and not settings.enable_game_wiki:
        return matched_key, _DISABLED_TOPIC_NOTICES["wiki"]
    if matched_key == "game" and not settings.enable_board_games:
        return matched_key, _DISABLED_TOPIC_NOTICES["game"]
    if matched_key == "tts" and not settings.enable_voice_tts:
        return matched_key, _DISABLED_TOPIC_NOTICES["tts"]
    if matched_key == "jp" and not settings.enable_flashcard_mode:
        return matched_key, _DISABLED_TOPIC_NOTICES["jp"]

    return matched_key, None


def build_help_topic_embed(
    settings: BotSettings,
    topic: Optional[str] = None,
    *,
    bot_name: Optional[str] = None,
    detailed: bool = False,
) -> tuple[Optional[discord.Embed], Optional[str]]:
    """Return `(embed, disabled_notice)` for `/help [topic]`."""
    topic_key, notice = resolve_help_topic_key(settings, topic)
    if notice:
        return None, notice

    if topic_key == "wiki":
        return build_wiki_help_embed(detailed=detailed), None
    if topic_key == "game":
        return build_games_help_embed(detailed=detailed), None
    if topic_key == "tts":
        return build_tts_help_embed(settings, detailed=detailed), None
    if topic_key == "jp":
        return build_jp_help_embed(detailed=detailed), None
    if topic_key == "rpg":
        return build_rpg_help_embed(detailed=detailed), None
    if topic_key == "lore":
        return build_lore_help_embed(detailed=detailed), None
    if topic_key == "tools":
        return build_tools_help_embed(detailed=detailed), None
    if topic_key == "tourney":
        return build_tournament_help_embed(detailed=detailed), None
    if topic_key == "admin":
        return build_admin_help_embed(settings), None
    return build_help_overview_embed(settings, bot_name=bot_name), None
