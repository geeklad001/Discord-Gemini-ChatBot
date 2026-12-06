# 🌸 GeminiBot 全功能指令手冊

無表格（<2000字）。支援看圖/貼圖/網址/3分內短片/YT與語音，可記住/提醒/待辦/回報。

---

📋 **待辦、提醒與回饋 (!todo / !remind / !feedback)**
• `!todo` / `add <項>` / `done <#>` / `del <#>` / `all`
• `!remind 10m 關火` / `18:30 倒垃圾` / `!reminds` / `!remind del <#>`
• `!feedback [分類] <內容>`（`!fb`/`!回報`/`!建議`）：提建議（回覆可帶脈絡）
• `!feedback list` / `view <#>`（公開）｜ **管理**：`done`/`triage`/`close`/`export`

🧠 **長期記憶 (!memory)**
• `!memory [me|shared]`：查記憶 ｜ `!remember [shared|me] <內容>` ｜ `!memory edit <#> <新內容>` ｜ `!forget <#>`（共用可共管）

🗡️ **RPG 跑團與組隊 (!rpg / !party / !sheet / !roll)**
• `!rpg start [主題]`：開串跑團（附 **🎲 檢定按鈕**，點擊續寫）
• `!rpg join`/`leave` / `!party kick @隊友`：入退隊 ｜ `!party`：小隊面板
• `!sheet [文字/檔]`：視覺角色卡（依題材換色）｜ `!rpg`：個人狀態
• `!roll [骰子]`：擲骰（`!roll 2d6`）｜ `!rpg reset`：重置本局

💾 **存讀檔與設定集 (!save / !load / !note / !lore)**
• `!save <名>`/`!load <名>`/`!saves`/`!rpg delsave <名>`：全隊進度
• `!note <線索>`/`!journal`/`!rpg delnote <#>`：冒險手記
• `!lore` / `add 詞|內容` / `import` / `del <#>` / `clear`

🌸 **日語單字、跟讀與搶答 (!card / !shadow / !quiz)**
• `!card [牌組]`：互動字卡（原音/TTS/圖卡/解說/`🎙️ 跟讀`/複習）
• `!shadow [日文]`：口說評測（日語頻可傳語音）
• `!card add <詞>`/`decks`(`!decks`)/`import`/`generate`｜`!quiz [組] [數]`

🔊 **語音朗讀與聲線 (!join / !voice / !botvoice / !tts)**
• `!join`/`!leave`(`!dc`)/`!say <字>`/`!skip`：進出房與代說
• `!voice`（`off/on`不讀字）｜`!voice bot [jp]`（`!botvoice`）｜`!voiceclone`：克隆
• `!tts status`/`channels`/`mute`｜**管理**：`channel`/`bind`/`ai`/`proxy`/`vconly`
• **擁有者**：`!tts preload`/`keepalive`/`unload`/`reloadvoices`

🎮 **桌遊大廳與 80 億分之 1 (!play / !life)**
• `!play`：黑白/西洋/四子/五子棋（`!m <座標>`）｜ `!life [top|atlas]`：80億分之1

📚 **知識庫與系統 (!wiki / !help / !setup / !reload / !models / !blacklist)**
• `!wiki [詞]`（`!圖鑑`）：查設定，含按鈕、`目錄`/`add`/`import`/`replace`/`list`/`del`、`pending`
• `!help [分類]`：選單（`wiki`/`game`/`tts`/`jp`/`rpg`/`lore`/`tools`/`admin`）
• `!blacklist [add|remove|list]`（`!bl`/`!黑名單`）：封鎖成員（擁有者可 `global`）
• `!setup [check]`｜`!reload` / `!models` / `!reset [undo]`（`!unreset`）/ `!context [clear]`（詳情僅擁有者可見）
