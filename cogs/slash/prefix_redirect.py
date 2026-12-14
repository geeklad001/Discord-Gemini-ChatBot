"""Prefix-to-slash migration redirect helpers for `!` commands."""

from __future__ import annotations

from typing import Any, Optional

from discord.ext import commands

from core.chat_pipeline import is_target_channel
from core.config import BotSettings

_IGNORED_LEADING_PUNCT: frozenset[str] = frozenset({"!", "?", ".", "！", "？", "。", ",", "，", "~", "～"})

PREFIX_TO_SLASH_HINT: dict[str, tuple[str, str]] = {
    "help": ("/help", "互動式主題選單與各模組完整說明"),
    "wiki": ("/wiki search / /wiki browse / /wiki add", "知識庫條目自動補全與快速投稿"),
    "tourney": ("/tourney start / status / pending / manual / close", "表單式開賽、補登與比賽管理"),
    "rank": ("/rank", "可直接勾選僅看自己隊伍或切換頁碼"),
    "voice": ("/voice panel / set / rate / pitch / mute / reset / list", "個人聲線設定已改為僅您自己可見，更保護隱私"),
    "botvoice": ("/voice bot", "透過選單設定機器人一般／日語 AI 聲線"),
    "voiceclone": (
        "/voice clone_guide（教學）／/voice clone_submit（私密上傳音檔，其他人看不見）",
        "專屬語音克隆已升級為私密上傳與槽位管理面板",
    ),
    "join": ("/tts join", "快速讓機器人加入語音頻道"),
    "leave": ("/tts leave", "讓機器人離開語音頻道並清空佇列"),
    "say": ("/tts say", "於語音頻道私密輸入並代為朗讀"),
    "skip": ("/tts skip", "跳過目前正在播放的語音段落"),
    "tts": ("/tts status / channels / channel / bind / toggle / owner", "語音狀態與頻道權限已整合至選單"),
    "feedback": ("/feedback submit / list / view", "匿名表單分類提交回饋，嚴格隱藏回報者身分"),
    "remind": ("/remind add / every / list / del", "提供時間與週期排程選項"),
    "reminds": ("/remind list", "私密查看預約中的定時提醒清單"),
    "reminded": ("/remind list", "私密查看預約中的定時提醒清單"),
    "todo": ("/todo list / add / done / del", "待辦清單查閱、新增與完成操作更直覺"),
    "todos": ("/todo list", "私密查看待辦事項清單"),
    "memory": ("/memory list / add / edit / del", "可透過選單切換共用或個人專屬記憶庫"),
    "remember": ("/memory add", "直接選擇寫入共用或個人長期記憶"),
    "forget": ("/memory del", "依編號安全刪除長期記憶"),
    "delmemory": ("/memory del", "依編號安全刪除長期記憶"),
    "play": ("/play", "直接選擇棋盤遊戲、對手難度與邀請對象"),
    "m": ("/move", "快速輸入棋盤落子座標"),
    "move": ("/move", "快速輸入棋盤落子座標"),
    "life": ("/life", "選擇 80 億分之 1 人生模擬開局、排行榜或世界圖鑑"),
    "card": ("/card study / due / decks / add / generate / import / daily", "單字卡複習與牌組管理支援自動補全"),
    "decks": ("/card decks", "私密列出所有單字卡牌組與卡片數量"),
    "quiz": ("/card quiz", "指定牌組與題數開啟限時日語單字搶答"),
    "shadow": ("/card shadow", "啟動 90 秒日語跟讀發音評測"),
    "rpg": ("/rpg start / status / join / leave / rename / set_class / reset", "跑團冒險與角色狀態管理已整合至斜線指令"),
    "adventure": ("/rpg start", "自動建立獨立討論串並開啟 TRPG 冒險"),
    "sheet": ("/rpg sheet", "檢視或上傳角色卡檔案參戰"),
    "party": ("/rpg party / /rpg kick", "查看冒險小隊名冊或管理隊員"),
    "roll": ("/rpg roll", "多面骰擲骰檢定"),
    "save": ("/rpg save", "保存目前冒險小隊狀態與旅程手記"),
    "load": ("/rpg load", "支援存檔名稱自動補全快速讀檔"),
    "saves": ("/rpg saves", "私密查看已保存的冒險存檔清單"),
    "note": ("/rpg note", "為當前冒險記錄重要線索或劇情手記"),
    "journal": ("/rpg journal", "查看當前冒險旅程手記本"),
    "lore": ("/lore list / add / import / del / clear", "世界觀設定集管理已整合至 /lore"),
    "channel": ("/channel list / bind / unbind / flag / style", "直接下拉選擇頻道與互動模式開關"),
    "blacklist": ("/blacklist list / add / remove", "管理員可直接選擇成員管理黑名單"),
    "setup": ("/admin setup", "僅限擁有者開啟互動設定與環境健檢面板"),
    "reload": ("/admin reload", "免重啟重新載入設定與知識庫"),
    "reset": ("/admin reset", "封存當前頻道對話上下文或勾選復原"),
    "unreset": ("/admin reset undo:True", "撤銷先前的重設並恢復對話上下文"),
    "context": ("/admin context", "私密查看對話視窗與滾動摘要狀態"),
    "models": ("/admin models / /admin model_use / /admin model_profile", "模型輪替與參數設定檔支援自動補全"),
    "stats": ("/admin stats", "私密檢視模型呼叫統計與 Wiki 未命中熱詞"),
    "sync": ("/admin sync", "將斜線指令同步至本伺服器或全域"),
}

CHANNEL_SCOPED_PREFIX_COMMANDS: frozenset[str] = frozenset({
    "wiki",
    "play",
    "m",
    "move",
    "life",
    "card",
    "decks",
    "quiz",
    "shadow",
    "rpg",
    "adventure",
    "sheet",
    "party",
    "roll",
    "save",
    "load",
    "saves",
    "note",
    "journal",
    "lore",
    "todo",
    "memory",
    "remember",
    "forget",
    "remind",
    "reminds",
    "feedback",
    "reset",
    "unreset",
    "context",
    "reload",
    "channel",
})


def build_prefix_redirect_message(
    bot: commands.Bot,
    raw_content: str,
    *,
    channel: Any = None,
    settings: Optional[BotSettings] = None,
    is_owner: bool = False,
) -> Optional[str]:
    """Build a friendly Slash Command migration hint for legacy `!` commands, or None to ignore."""
    if not isinstance(raw_content, str) or not raw_content.startswith("!"):
        return None

    body = raw_content[1:]
    if not body or body[0].isspace() or body[0] in _IGNORED_LEADING_PUNCT:
        return None

    token = body.split(None, 1)[0].strip()
    if not token:
        return None

    cmd = bot.get_command(token) or bot.get_command(token.lower())
    if cmd is None:
        return None

    if (
        cmd.name in CHANNEL_SCOPED_PREFIX_COMMANDS
        and settings is not None
        and channel is not None
        and not is_owner
        and not is_target_channel(channel, settings)
    ):
        return None

    slash_hint, short_reason = PREFIX_TO_SLASH_HINT.get(
        cmd.name,
        ("/help", "機器人功能已全面整合至斜線指令選單"),
    )
    return (
        f"💡 `!{token}` 已全面改版為斜線指令！請改用 **{slash_hint}**（{short_reason}）。\n"
        "👉 在輸入框打 `/` 即可瀏覽指令選單與自動補全，或輸入 `/help` 查看完整功能指南。"
    )
