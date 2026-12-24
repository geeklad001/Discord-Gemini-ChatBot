# 🌸 GeminiBot 全功能指令手冊

使用 `/` 指令。影片按「查看進度」，Wiki 回答按「查看依據」翻頁看原文連結，只有你看得到詳情。

---

📋 **待辦、提醒與回饋 (`/todo` / `/remind` / `/feedback`)**
• `/todo list|add|done|del`（私密）｜`/remind add|every|list|del`（原頻道）
• `/feedback submit|list|view`（私密，回報附本人同頻道近期問答供本機診斷）｜**管**：`/admin feedback_manage`（`done`/`triage`/`close`/`export`）

🧠 **長期記憶 (`/memory`)**
• `/memory list [scope]` / `add [scope]` / `edit` / `del`（公開，支援共用共識與個人專屬）

🗡️ **RPG 跑團與組隊 (`/rpg`)**
• `/rpg start [topic]`（附🎲按鈕）｜`join`/`leave`/`kick`/`party`｜`sheet`｜`status`｜`roll`｜`rename`/`set_class`/`reset`

💾 **存讀檔與設定集 (`/rpg` / `/lore`)**
• `/rpg save`/`load`/`saves`/`del_save`（同服隊伍）｜`/rpg note`/`journal`/`del_note`｜`/lore list|add|import|del|clear`

🌸 **日語單字、每日推播與跟讀 (`/card`)**
• `/card study|due [deck]`（含`⭐ 存成單字卡`）｜`/card daily [status|on|off|now]`（主動學習、週報）
• `/card shadow`（口說評測）｜`/card add`/`decks`/`set_deck`/`new_deck`/`del_deck`/`import`/`generate`｜`/card quiz`

🔊 **語音朗讀與聲線 (`/tts` / `/voice`)**
• `/tts join`/`leave`/`say`/`skip`/`status`/`channels`｜`/voice panel|set|mute|reset|list|bot`
• `/voice panel` 選聲線與音效，按「語速 / 音高 / 強度」微調，試聽後儲存。選原聲或強度 0 可關閉音效。
• `/voice clone_guide`（公開教學）/`/voice clone_submit`（私密上傳）/`clone_manage`｜**管**：`/tts channel|bind|unbind|ignore|toggle|clear`｜**主**：`/tts owner`

🎮 **桌遊大廳與 80 億分之 1 (`/play` / `/move` / `/life`)**
• `/play`：黑白/西洋/四子/五子棋（`/move <座標>`）｜`/life [start|top|atlas]`：80億分之1

📚 **知識庫、賽事、頻道與系統 (`/wiki` / `/rank` / `/tourney` / `/channel` / `/admin`)**
• `/wiki search|browse|add|replace|import|list|del|pending`｜`/help [topic] [detailed]`
• `/rank [me] [page]`：查排行｜**管** `/tourney start|status|pending|scan|manual|rename|revoke|dq|awards|close`
• **管** `/channel list|inspect|bind|unbind|flag|style`｜`/blacklist list|add|remove`
• `/admin setup|background|reload|reset|context|models|model_use|model_profile|stats|wiki_pending|sync`
