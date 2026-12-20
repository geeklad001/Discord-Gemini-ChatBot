# 🌸 GeminiBot 全功能指令手冊

無表格（<2000字）。全面使用 19 組 `/` 斜線指令（開機自動同步；輸入舊 `!` 前綴會提示改用 `/`；部分指令採私密回覆僅自己可見）。可看圖/貼圖/網址/3分短片/YT與語音。

---

📋 **待辦、提醒與回饋 (`/todo` / `/remind` / `/feedback`)**
• `/todo list|add|done|del`（私密）｜`/remind add|every|list|del`（公開）
• `/feedback submit|list|view`（私密）｜**管**：`/admin feedback_manage`（`done`/`triage`/`close`/`export`）

🧠 **長期記憶 (`/memory`)**
• `/memory list [scope]` / `add [scope]` / `edit` / `del`（公開，支援共用共識與個人專屬）

🗡️ **RPG 跑團與組隊 (`/rpg`)**
• `/rpg start [topic]`（附🎲按鈕）｜`join`/`leave`/`kick`/`party`｜`sheet`｜`status`｜`roll`｜`rename`/`set_class`/`reset`

💾 **存讀檔與設定集 (`/rpg` / `/lore`)**
• `/rpg save`/`load`/`saves`/`del_save`｜`/rpg note`/`journal`/`del_note`｜`/lore list|add|import|del|clear`

🌸 **日語單字、每日推播與跟讀 (`/card`)**
• `/card study|due [deck]`（含`⭐ 存成單字卡`）｜`/card daily [status|on|off|now]`
• `/card shadow`（口說評測）｜`/card add`/`decks`/`set_deck`/`new_deck`/`del_deck`/`import`/`generate`｜`/card quiz`

🔊 **語音朗讀與聲線 (`/tts` / `/voice`)**
• `/tts join`/`leave`/`say`/`skip`/`status`/`channels`｜`/voice panel|set|rate|pitch|mute|reset|list|bot`
• `/voice clone_guide`（公開教學）/`/voice clone_submit`（私密上傳）/`clone_manage`｜**管**：`/tts channel|bind|unbind|ignore|toggle|clear`｜**主**：`/tts owner`

🎮 **桌遊大廳與 80 億分之 1 (`/play` / `/move` / `/life`)**
• `/play`：黑白/西洋/四子/五子棋（`/move <座標>`）｜`/life [start|top|atlas]`：80億分之1

📚 **知識庫、賽事、頻道與系統 (`/wiki` / `/rank` / `/tourney` / `/channel` / `/admin`)**
• `/wiki search|browse|add|replace|import|list|del|pending`｜`/help [topic] [detailed]`
• `/rank [me] [page]`：查排行｜**管** `/tourney start|status|pending|scan|manual|rename|revoke|dq|awards|close`
• `/channel list|bind|unbind|flag|style`｜`/blacklist list|add|remove`
• `/admin setup|reload|reset|context|models|model_use|model_profile|stats|wiki_pending|sync`
