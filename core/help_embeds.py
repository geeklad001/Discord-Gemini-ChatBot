"""Dynamic !help overview, topic embed builders, and topic resolution helpers."""

from typing import Optional

import discord

from core.config import BotSettings


def build_help_overview_embed(
    settings: BotSettings,
    *,
    bot_name: Optional[str] = None,
) -> discord.Embed:
    """Build a concise main !help overview Embed dynamically according to enabled feature flags."""
    if settings.enable_japanese_mode:
        desc = "直接聊天、傳圖或進行日語共學，點下方選單看詳細指令："
    else:
        desc = "直接聊天、傳圖、看片或開啟跑團，點下方選單看詳細指令："

    display_name = (bot_name or "").strip()[:24] or settings.bot_instance_name
    embed = discord.Embed(
        title=f"📖 {display_name} 指令速查表"[:250],
        description=desc,
        color=0x5865F2,
    )

    if settings.enable_game_wiki:
        embed.add_field(
            name="📚 遊戲與社群知識庫",
            value="`!wiki [詞]` 查術語／攻略\n點卡片按鈕可直接建議勘誤",
            inline=True,
        )

    if settings.enable_board_games:
        embed.add_field(
            name="🎮 桌遊與80億分之1",
            value="`!play` 互動棋盤大廳\n`!life` 80億分之1模擬",
            inline=True,
        )

    if settings.enable_voice_tts:
        embed.add_field(
            name="🔊 語音朗讀與聲線",
            value="`!join` / `!voice` 換聲線\n`!voice off/on` 個人靜音",
            inline=True,
        )

    if settings.enable_flashcard_mode:
        embed.add_field(
            name="🌸 日語單字與跟讀",
            value="`!card` / `!shadow` 練習\n`!quiz` 多人搶答測驗",
            inline=True,
        )

    embed.add_field(
        name="🗡️ TRPG 跑團",
        value="`!rpg start` 開討論串跑團\n`!sheet` / `!party` 角色卡",
        inline=True,
    )
    embed.add_field(
        name="📖 設定集與記憶",
        value="`!lore` 世界觀設定集\n`!memory` 常駐記憶",
        inline=True,
    )
    embed.add_field(
        name="📋 待辦・提醒・回饋",
        value="`!todo` / `!remind` 提醒\n`!feedback` 意見信箱",
        inline=True,
    )

    embed.set_footer(
        text="💡 用下方選單切換各功能詳細指令（管理員指令請選「⚙️ 管理與設定」或輸入 !help admin）"
    )
    return embed


def build_wiki_help_embed() -> discord.Embed:
    """Build the detailed !help wiki Embed."""
    embed = discord.Embed(
        title="📚 遊戲與社群知識庫 (`!wiki`) 詳細指南",
        description="查詢已掛載知識庫的術語與攻略設定，或透過按鈕表單／指令投稿補充（審核通過後熱重載生效）：",
        color=0x2ECC71,
    )
    embed.add_field(
        name="🔍 查詢指令（別名：`!圖鑑`、`!黑話`）",
        value=(
            "`!wiki` — 查看收錄統計、使用分類選單，或點 **`➕ 投稿新詞條`** 開啟表單投稿\n"
            "`!wiki <關鍵字>` — 互動分頁查詢（含 **`📝 建議修改 / 勘誤`** 與 **`🖼️ 引用攻略圖`** 按鈕可附上原出處圖卡）\n"
            "`!wiki 目錄 [分類]` — 瀏覽全分類條目清單（也可直接輸入 `!wiki 指南`、`!wiki 黑話`）"
        ),
        inline=False,
    )
    embed.add_field(
        name="📥 投稿新增與勘誤（支援按鈕表單或文字指令）",
        value=(
            "1️⃣ **按鈕表單**：在 `!wiki` 點 **`➕ 投稿新詞條`**，或在條目卡點 **`📝 建議修改 / 勘誤`**\n"
            "2️⃣ **單筆／勘誤指令**：`!wiki add 關鍵字 | 內容` 或 `!wiki replace <ID或詞> | <新內容>`\n"
            "3️⃣ **貼上長文或上傳檔案**：輸入 `!wiki import [主題]` 換行貼上多段內容或夾帶 `.txt` / `.md` 檔"
        ),
        inline=False,
    )
    embed.add_field(
        name="🛡️ 管理員待審審核與條目管理",
        value=(
            "`!wiki pending` — 開啟待審提案審核面板（核准、微調後核准、退回）\n"
            "`!wiki pending approve/reject/resolve <編號>` — 快速核准、退回或標記為已離線合併\n"
            "`!wiki list` / `!wiki del <編號>` — 查看群友補充編號，或刪除條目／撤銷覆寫"
        ),
        inline=False,
    )
    return embed


def build_games_help_embed() -> discord.Embed:
    """Build the detailed !help game Embed for board games and 1in8B."""
    embed = discord.Embed(
        title="🎮 桌遊大廳與 80 億分之 1 (`!play` / `!life`) 指南",
        description="支援按鈕互動與自然語言對戰，隨時都能在頻道開啟桌遊或體驗全球人生模擬。",
        color=0xE67E22,
    )
    embed.add_field(
        name="♟️ 桌遊大廳（別名：`!game`、`!桌遊`、`!棋盤`）",
        value=(
            "`!play` — 開啟互動大廳（黑白棋、西洋棋、四子棋、五子棋、80億分之1）\n"
            "`!m <座標>` (`!move` / `!下`) — 輔助落子捷徑（如 `!m d3`、`!m e2e4`、`!m 4`）\n"
            "• 棋局進行中可直接使用盤面下方按鈕**悔棋 / 認輸**，或輸入 `!play board` / `!play resign` / `!play stats`"
        ),
        inline=False,
    )
    embed.add_field(
        name="🌍 80 億分之 1 人生模擬（別名：`!1in8b`、`!人生`、`!投胎`）",
        value=(
            "`!life` — 開啟或繼續人生模擬深度版（含天賦特質、事件檢定、副行動與跨國移居）\n"
            "`!life top` — 查看全服人生模擬成就與紀錄排行榜\n"
            "`!life atlas` (`!play atlas`) — 查看個人解鎖的世界國家與地區圖鑑"
        ),
        inline=False,
    )
    return embed


def build_jp_help_embed() -> discord.Embed:
    """Build the detailed !help jp Embed for flashcards, shadowing, and quiz."""
    embed = discord.Embed(
        title="🌸 日語單字、跟讀與搶答 (`!card` / `!shadow` / `!quiz`) 指南",
        description="結合記憶曲線單字卡、口說發音評測與多人搶答測驗，適合日語共學與複習。",
        color=0xEC4899,
    )
    embed.add_field(
        name="🗂️ 互動單字卡（別名：`!flashcard`、`!單字`、`!卡片`）",
        value=(
            "`!card [牌組]` — 抽取或複習互動單字卡（含原音/朗讀、`🎙️ 跟讀練習`、AI 解說與記憶評分）\n"
            "`!card add <單字>` — 新增自訂單字卡\n"
            "`!card decks` (`!decks`) — 查看所有可用牌組與進度\n"
            "`!card import` — 夾帶 `.apkg` / `.txt` 批次匯入牌組\n"
            "`!card generate <主題或文字>` — 由 AI 自動生成單字卡"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎙️ 口說跟讀與多人搶答",
        value=(
            "`!shadow [日文句]` (`!跟讀`、`!發音練習`) — 口說跟讀與發音評測（也可直接在日語頻道傳語音訊息）\n"
            "`!quiz [牌組] [題數]` (`!搶答`、`!測驗`) — 開啟多人日語單字搶答測驗"
        ),
        inline=False,
    )
    return embed


def build_rpg_help_embed() -> discord.Embed:
    """Build the detailed !help rpg Embed."""
    embed = discord.Embed(
        title="🗡️ TRPG 跑團與角色卡 (`!rpg`) 詳細指南",
        color=0xF15BB5,
    )
    embed.add_field(
        name="🎲 開局與互動檢定",
        value=(
            "`!rpg start [主題]` — 建立專屬討論串開局（別名：`!adv`）\n"
            "• 遇到關鍵行動會出現 **🎲 互動檢定按鈕**，點擊即自動加值擲骰並由 DM 續寫！\n"
            "`!roll [骰子]` — 手動擲骰檢定（如 `!roll 1d20`、`!roll 2d6+3`）\n"
            "`!rpg reset` — 重置當前頻道的冒險狀態"
        ),
        inline=False,
    )
    embed.add_field(
        name="👤 角色卡與視覺面板",
        value=(
            "`!rpg` — 查看個人簡要狀態卡（HP、地點、背包）\n"
            "`!sheet` — 查看個人**視覺化角色狀態圖卡**（自動套用修仙/賽博/CoC/奇幻配色）\n"
            "`!sheet <文字或附檔>` — 貼上文字或上傳 `.txt`/`.md` 匯入角色卡\n"
            "`!rpg name <名>` / `!rpg class <職業>` — 修改名字或職業\n"
            "`!party` — 查看**小隊全員視覺儀表板**與血量裝備"
        ),
        inline=False,
    )
    embed.add_field(
        name="💾 存讀檔與手記",
        value=(
            "`!save <名稱>` / `!load <名稱>` — 保存或載入全隊進度\n"
            "`!saves` / `!rpg delsave <名稱>` — 查看或刪除存檔\n"
            "`!note <線索>` / `!journal` / `!rpg delnote <編號>` — 管理冒險手記"
        ),
        inline=False,
    )
    return embed


def build_lore_help_embed() -> discord.Embed:
    """Build the detailed !help lore / !memory Embed."""
    embed = discord.Embed(
        title="📖 通用設定集 (`!lore`) 與常駐記憶 (`!memory`) 指南",
        color=0x00BBF9,
    )
    embed.add_field(
        name="🌍 通用／跑團設定集（提及關鍵字時自動喚醒）",
        value=(
            "`!lore` — 查看所有世界觀設定\n"
            "`!lore add <關鍵字> | <內容>` — 新增單筆設定\n"
            "`!lore import` — 貼上多段 `【標題】內容` 或夾帶 `.txt`/`.md` 批次匯入\n"
            "`!lore del <編號>` — 刪除單筆設定 ｜ `!lore clear` — 清空設定集"
        ),
        inline=False,
    )
    embed.add_field(
        name="🧠 長期記憶庫（個人專屬＋共用共識，支援衝突原地更新）",
        value=(
            "`!memory [me|shared]` — 查看個人與共用長期記憶清單\n"
            "`!remember [shared|me] <內容>` — 新增記憶（預設為個人專屬；加 `shared` 寫入共用共識）\n"
            "`!memory edit <編號> <新內容>` — 原地更新指定記憶\n"
            "`!forget <編號>` — 刪除指定編號記憶\n"
            "💡 一般成員可自由維護、編輯與刪除共用記憶；個人記憶僅限本人或管理員管理"
        ),
        inline=False,
    )
    return embed


def build_tts_help_embed(settings: BotSettings) -> discord.Embed:
    """Build the detailed !help tts Embed."""
    embed = discord.Embed(
        title="🔊 語音朗讀與多聲線 (`!voice` / `!tts`) 指南",
        description="內建多國標準聲線，亦支援特色與個人專屬聲線；進房後可自動朗讀打字、日語教學與單字卡。",
        color=0x38BDF8,
    )
    if settings.enable_user_voice_clone:
        if settings.tts_clone_approval_mode != "manual":
            clone_help_line = "`!voiceclone [public] [1|2] [名稱|] <逐字稿>` (+附檔) — 自助建立私人克隆（安檢通過立即啟用；加 `public` 可申請公開，支援 `list`/`public`/`delete`）\n"
        else:
            clone_help_line = "`!voiceclone [public] [1|2] [名稱|] <逐字稿>` (+附檔) — 申請專屬克隆（安全檢查 + 擁有者審核；支援 `list`/`delete`/`cancel`）\n"
    else:
        clone_help_line = "`!voiceclone` (`!clone`) — 查看專屬語音克隆申請說明（需聯絡機器人擁有者設定）\n"

    embed.add_field(
        name="👤 全體成員可用（個人聲線、機器人聲線與語音控制）",
        value=(
            "`!join` / `!leave` (`!dc`) — 加入或退出你所在的語音頻道\n"
            "`!say <文字>` / `!skip` — 立即朗讀指定文字 ／ 跳過目前語音\n"
            "`!voice` — 開啟互動下拉選單切換個人聲線（內建 16 種多國標準聲線）\n"
            "`!voice rate <-50..+50>` / `!voice pitch <-30..+30>` / `!voice reset` — 微調個人語速音高或重設\n"
            "`!voice off` / `!voice on`（`!tts mute` / `unmute` 或 `!voice` 面板按鈕）— 個人開關「不要自動朗讀我打的字」\n"
            "`!voice bot [jp]` (`!botvoice`) — 設定機器人 AI 朗讀的聲線（一般對話／日語共學，支援 `rate` / `pitch` / `reset`）\n"
            + clone_help_line
            + "`!tts status` / `!tts channels` — 查看朗讀狀態與目前代說對象頻道"
        ),
        inline=False,
    )
    embed.add_field(
        name="🛡️ 伺服器管理員專用（頻道範圍與朗讀策略）",
        value=(
            "`!tts channel add/remove/clear [#頻道]` — 新增、移除或清空代說對象頻道\n"
            "`!tts bind [#頻道]` / `!tts unbind` — 單頻道綁定 ／ 恢復預設語音內建文字區\n"
            "`!tts ignore [#頻道]` / `!tts unignore [#頻道]` — 忽略指定頻道\n"
            "`!tts ai [on|off|jp|general]` / `!tts proxy [on|off]` / `!tts vconly [on|off]` / `!tts clear` — 切換 AI 朗讀/代說/同房限制與清佇列"
        ),
        inline=False,
    )
    owner_clone_line = (
        "`!voiceclone pending` / `approve` / `reject` / `revoke` / `ban` — 審核、撤銷或封鎖成員克隆申請"
        if settings.enable_user_voice_clone
        else "🔒 私人語音克隆目前僅限機器人擁有者設定，不開放線上申請。"
    )
    embed.add_field(
        name="👑 機器人擁有者專用（語音服務進階控制與克隆審核）",
        value=(
            "`!tts preload` / `!tts unload` / `!tts keepalive` — **擁有者專用**：語音服務進階控制\n"
            "`!tts reloadvoices` — 重新載入特色聲線清單\n"
            + owner_clone_line
        ),
        inline=False,
    )
    return embed


def build_tools_help_embed() -> discord.Embed:
    """Build the detailed !help tools Embed for everyday user utilities."""
    embed = discord.Embed(
        title="📋 待辦、提醒與回饋信箱 (`!todo` / `!remind` / `!feedback`) 指南",
        color=0x57F287,
    )
    embed.add_field(
        name="✅ 待辦清單（全體可用）",
        value=(
            "`!todo` — 查看目前未完成待辦\n"
            "`!todo add <事項>` — 新增一筆待辦（`!todo all` 查看歷史清單）\n"
            "`!todo done <編號>` / `!todo del <編號>` — 完成或刪除指定項目"
        ),
        inline=False,
    )
    embed.add_field(
        name="⏰ 定時提醒（全體可用）",
        value=(
            "`!remind <時間> <事項>` — 設定提醒（支援 `10m`、`2h`、`18:30`、`2026-10-31 15:00`）\n"
            "`!reminds` — 查看目前預約中的提醒清單\n"
            "`!remind del <編號>` — 取消指定提醒"
        ),
        inline=False,
    )
    embed.add_field(
        name="📮 非即時回饋與建議信箱 (`!feedback` / `!fb` / `!回報` / `!建議`)",
        value=(
            "💬 **口語自然回饋**：在聊天時直接說「建議...」、「希望能新增...」或「這裡 Wiki／功能有錯」即自動收錄（不注入聊天記憶、不點名回報者）。\n"
            "`!feedback [wiki|bug|feature|ux] <內容>` / `!建議 <內容>` — 提交回饋（若以**回覆**訊息方式提交會自動截取原訊息脈絡）\n"
            "`!feedback list [open|all|分類]` / `!feedback view <編號>` — **全體公開**查看處理看板與詳情"
        ),
        inline=False,
    )
    return embed


def build_admin_help_embed(settings: BotSettings) -> discord.Embed:
    """Build the detailed !help admin Embed for server admins and bot owners."""
    embed = discord.Embed(
        title="⚙️ 管理員與擁有者設定 (`!setup` / `!reload` / `!models`) 指南",
        description="包含對話重置、重載設定、黑名單封鎖、意見審核與已啟用模組的管理指令。",
        color=0x95A5A6,
    )
    embed.add_field(
        name="🛡️ 管理員與擁有者常用指令",
        value=(
            "`!reset` (`!clear`) — 清除當前頻道或討論串的對話上下文（社群模式限管理員／擁有者）\n"
            "`!reset undo` / `!unreset` (`!復原記憶`) — 撤銷重設、恢復先前對話上下文\n"
            "`!context [clear]` (`!ctx`) — 查看對話狀態或清除較早對話摘要（`clear` 在社群模式限管理員）\n"
            "`!reload` (`!重載`) — 重新載入設定與知識庫（管理員／擁有者）\n"
            "`!blacklist [add|remove|list]` (`!bl`、`!黑名單`、`!封鎖`) — 管理員／擁有者可設定黑名單使該成員無法使用機器人（擁有者可加 `global` 設全服黑名單）\n"
            "`!feedback done/triage/close/reopen <編號> [備註]` / `export` / `del` — 管理與匯出使用者回饋\n"
            "`!setup` / `!setup check` — **擁有者專用**：開啟系統設定與狀態健檢面板\n"
            "`!models` (`!模型`) — **擁有者專用**：檢視系統運行狀態"
        ),
        inline=False,
    )
    if settings.enable_game_wiki:
        embed.add_field(
            name="📚 知識庫審核與管理（管理員）",
            value=(
                "`!wiki pending` — 開啟待審提案審核面板（核准、退回、標記已合併）\n"
                "`!wiki pending approve/reject/resolve <編號>` — 快速處理待審提案\n"
                "`!wiki list` / `!wiki del <編號>` — 查看群友補充清單或刪除條目／覆寫"
            ),
            inline=False,
        )
    if settings.enable_voice_tts:
        embed.add_field(
            name="🔊 語音頻道與聲線管理（管理員／擁有者）",
            value=(
                "`!tts channel add/remove/clear [#頻道]` — 設定代說對象頻道\n"
                "`!tts bind [#頻道]` / `!tts unbind` — 單頻道綁定 ／ 恢復語音內建文字區\n"
                "`!tts ignore [#頻道]` / `!tts unignore [#頻道]` — 忽略或解除忽略頻道\n"
                "`!tts ai` / `!tts proxy` / `!tts vconly` / `!tts clear` — 切換朗讀策略與清佇列\n"
                "`!tts preload` / `!tts unload` / `!tts keepalive` / `!tts reloadvoices` — **擁有者專用**：語音服務進階控制"
            ),
            inline=False,
        )
    return embed


def build_system_help_embed(settings: Optional[BotSettings] = None) -> discord.Embed:
    """Build the combined tools + admin Embed for direct callers."""
    embed = discord.Embed(
        title="🛠️ 待辦、提醒、回饋信箱與系統管理 (`!todo` / `!feedback` / `!models`) 指南",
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
            name="🛡️ 管理員與擁有者系統指令",
            value=(
                "`!reset` (`!clear`) — 清除當前頻道或討論串的對話上下文（社群模式限管理員／擁有者）\n"
                "`!reset undo` / `!unreset` (`!復原記憶`) — 撤銷重設、恢復先前對話上下文\n"
                "`!context [clear]` (`!ctx`) — 查看對話狀態或清除較早對話摘要（`clear` 在社群模式限管理員）\n"
                "`!reload` (`!重載`) — 重新載入設定與知識庫（管理員／擁有者）\n"
                "`!blacklist [add|remove|list]` (`!bl`、`!黑名單`、`!封鎖`) — 管理員／擁有者可設定黑名單使該成員無法使用機器人\n"
                "`!feedback done/triage/close/reopen <編號> [備註]` / `export` / `del` — **管理員／擁有者**管理與匯出\n"
                "`!setup` / `!setup check` — **擁有者專用**：開啟系統設定與狀態健檢面板\n"
                "`!models` (`!模型`) — **擁有者專用**：檢視系統運行狀態"
            ),
            inline=False,
        )
    return embed


def get_available_help_topics(settings: BotSettings) -> list[dict[str, str]]:
    """Return ordered list of enabled help topics for interactive !help menus."""
    topics: list[dict[str, str]] = [
        {
            "key": "overview",
            "label": "🏠 功能總覽",
            "description": "所有已啟用模組與常用指令一覽",
        }
    ]
    if settings.enable_game_wiki:
        topics.append(
            {
                "key": "wiki",
                "label": "📚 遊戲與社群知識庫",
                "description": "!wiki 查詢術語、攻略、投稿與勘誤",
            }
        )
    if settings.enable_board_games:
        topics.append(
            {
                "key": "game",
                "label": "🎮 桌遊與80億分之1",
                "description": "!play 棋盤大廳與 !life 人生模擬",
            }
        )
    if settings.enable_voice_tts:
        topics.append(
            {
                "key": "tts",
                "label": "🔊 語音朗讀與聲線",
                "description": "!join、!voice、!botvoice 與聲線設定",
            }
        )
    if settings.enable_flashcard_mode:
        topics.append(
            {
                "key": "jp",
                "label": "🌸 日語單字與跟讀",
                "description": "!card、!shadow 與 !quiz 練習",
            }
        )
    topics.extend(
        [
            {
                "key": "rpg",
                "label": "🗡️ TRPG 跑團",
                "description": "!rpg、!sheet、!party、存讀檔與擲骰",
            },
            {
                "key": "lore",
                "label": "📖 設定集與記憶",
                "description": "!lore 世界觀設定與 !memory 常駐記憶",
            },
            {
                "key": "tools",
                "label": "📋 待辦・提醒・回饋",
                "description": "!todo、!remind 與 !feedback 意見信箱",
            },
            {
                "key": "admin",
                "label": "⚙️ 管理與設定",
                "description": "管理員與擁有者系統指令（!blacklist / !setup / !reload）",
            },
        ]
    )
    return topics


_HELP_TOPIC_ALIASES: dict[str, tuple[str, ...]] = {
    "wiki": ("wiki", "圖鑑", "黑話", "知識庫", "補充", "import", "replace", "勘誤", "pending", "待審", "審核"),
    "game": ("game", "games", "play", "bg", "boardgame", "life", "1in8b", "桌遊", "棋盤", "80億分之1", "人生", "投胎"),
    "tts": ("tts", "voice", "botvoice", "aivoice", "voiceclone", "clone", "克隆", "語音", "聲音", "朗讀", "聲線"),
    "jp": ("jp", "japanese", "card", "flashcard", "decks", "shadow", "quiz", "kotoba", "日語", "單字", "跟讀", "搶答", "測驗"),
    "rpg": ("rpg", "trpg", "adv", "adventure", "sheet", "party", "roll", "save", "load", "跑團", "冒險", "角色卡", "小隊", "存檔"),
    "lore": ("lore", "memory", "mem", "remember", "world", "設定", "世界觀", "記憶"),
    "tools": ("tools", "tool", "todo", "todos", "remind", "reminds", "reminder", "feedback", "fb", "回報", "建議", "意見", "待辦", "提醒"),
    "admin": ("admin", "system", "sys", "owner", "models", "model", "setup", "config", "reload", "reset", "blacklist", "bl", "黑名單", "封鎖", "健檢", "面板", "系統", "擁有者", "模型", "管理"),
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
    """Map user-supplied `!help <topic>` text to `(topic_key, disabled_notice)`."""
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
) -> tuple[Optional[discord.Embed], Optional[str]]:
    """Return `(embed, disabled_notice)` for `!help [topic]`."""
    topic_key, notice = resolve_help_topic_key(settings, topic)
    if notice:
        return None, notice

    if topic_key == "wiki":
        return build_wiki_help_embed(), None
    if topic_key == "game":
        return build_games_help_embed(), None
    if topic_key == "tts":
        return build_tts_help_embed(settings), None
    if topic_key == "jp":
        return build_jp_help_embed(), None
    if topic_key == "rpg":
        return build_rpg_help_embed(), None
    if topic_key == "lore":
        return build_lore_help_embed(), None
    if topic_key == "tools":
        return build_tools_help_embed(), None
    if topic_key == "admin":
        return build_admin_help_embed(settings), None
    return build_help_overview_embed(settings, bot_name=bot_name), None
