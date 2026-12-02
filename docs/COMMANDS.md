# 🌸 GeminiBot 全功能指令手冊

無表格可直接貼 Discord（< 2000 字）。口語聊天支援看圖、貼圖、網址、短片/YT（3分鐘內）與語音，亦可吩咐記住、提醒、待辦或回報建議／錯誤。

---

📋 **待辦、提醒與回饋 (!todo / !remind / !feedback)**
• `!todo` / `add <事項>` / `done <編號>` / `del <編號>` / `all`
• `!remind 10m 關火` / `!remind 18:30 倒垃圾` / `!reminds` / `!remind del <編號>`
• `!feedback [分類] <內容>`（`!fb`/`!回報`/`!建議`）：提交回饋或建議（回覆訊息可帶脈絡）
• `!feedback list` / `view <編號>`（公開看板）｜ **管理員**：`done`/`triage`/`close`/`export`

🧠 **長期記憶 (!memory)**
• `!memory`：查看記憶 ｜ `!remember <事實>`：新增 ｜ `!forget <編號>`：刪除

🗡️ **RPG 跑團與組隊 (!rpg / !party / !sheet / !roll)**
• `!rpg start [主題]`：開討論串跑團（附 **🎲 檢定按鈕**，點擊即擲骰續寫）
• `!rpg join` / `leave` / `!party kick @隊友`：入退隊 ｜ `!party`：小隊儀表板
• `!sheet [文字/檔]`：視覺角色卡（依題材換色）｜ `!rpg`：個人狀態
• `!roll [骰子]`：手動擲骰（`!roll 2d6`） ｜ `!rpg reset`：重置本局

💾 **存讀檔與設定集 (!save / !load / !note / !lore)**
• `!save <名>` / `!load <名>` / `!saves` / `!rpg delsave <名>`：全隊進度
• `!note <線索>` / `!journal` / `!rpg delnote <編號>`：冒險手記
• `!lore` / `!lore add 詞 | 內容` / `!lore import` / `!lore del <編號>` / `!lore clear`

🌸 **日語單字、跟讀與搶答 (!card / !shadow / !quiz)**
• `!card [牌組]`：互動字卡（原音/TTS、圖卡、AI 解說、`🎙️ 跟讀`、複習）
• `!shadow [日文]`：口說評測（日語頻道可直接發語音練習）
• `!card add <詞>` / `!card decks`（`!decks`）/ `import` / `generate` ｜ `!quiz [牌組] [數]`

🔊 **語音朗讀與聲線 (!join / !voice / !botvoice / !tts)**
• `!join` / `!leave` (`!dc`) / `!say <文字>` / `!skip`：進出語音房、代說與跳過
• `!voice`（`off/on` 不讀字）｜ `!voice bot [jp]` (`!botvoice`) ｜ `!voiceclone`：克隆說明
• `!tts status` / `channels` / `mute` ｜ **管理員**：`channel`、`bind`、`ai`、`proxy`、`vconly`
• **擁有者**：`!tts preload` / `keepalive` / `unload` / `reloadvoices`

🎮 **桌遊大廳與 80 億分之 1 (!play / !life)**
• `!play`：黑白棋/西洋棋/四子棋/五子棋（`!m <座標>`）｜ `!life [top|atlas]`：80億分之1

🧟 **知識庫與系統指令 (!wiki / !help / !setup / !reload / !models / !reset)**
• `!wiki [詞]`（`!圖鑑`）：查黑話設定，支援按鈕、`目錄`/`add`/`import`/`replace`/`list`/`del`、`!wiki pending`
• `!help [分類]`：互動選單（`wiki`/`game`/`tts`/`jp`/`rpg`/`lore`/`tools`/`admin`）
• `!setup` / `check`（擁有者）：設定面板 ｜ `!reload` / `!models` / `!reset`
