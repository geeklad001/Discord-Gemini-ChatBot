# 🤖 Discord Gemini 全能群友・跑團・語音與共學機器人 (Gemini Flash-Lite)

## 升級與使用

- **一般群聊**　預設直接回答，避免自行加入動作或肢體互動旁白。跑團、明確的創作要求及日語共學保留各自的格式。
- **版本維護**　發布前依 [Feedback 對帳清單](docs/RELEASE_CHECKLIST.md) 核對回報與修復版本。

- **圖片與追問**　大型靜態圖片可自動分區，直接回覆同頻道原圖即可追問。讀取失敗時會說明原因。詳見[附件限制及快取](docs/IMAGE_PROCESSING.md)。
- **配點核對**　搭配更新後的 ZombieHighWiki，可核對 D3 冰桶（冰箱）的 23 張卡與隊友增傷方案。僅在明確支援的條件下由 Python 驗算，詳見[卡表驗證](docs/WIKI_VERIFIED_ANSWERS.md)。
- **Discord 排版**　聊天回覆中的表格會轉成清單，程式碼區塊保留原格式。詳見[排版說明](docs/DISCORD_FORMAT.md)。

- **頻道管理**　伺服器管理員或有管理伺服器權限的成員可在本服使用 `/channel list` 和 `/channel inspect`，並調整頻道設定。只有同伺服器的預設日語雙頻道會共用歷史、摘要及轉發。其他日語頻道獨立，私密討論串停用 AI 語音轉播。Bot 擁有者可跨服管理。變更 DB、連線身分或資料根目錄後須重新啟動。
- **提醒與存檔**　原頻道無法投遞時不轉貼全文。永久失敗或連續三次失敗會停用，保留未送達紀錄。RPG 新存檔限定同服存檔者與當時隊員讀取。舊檔只有建立者能載入，可在確認隊伍後重新存檔。詳見 [RPG 指南](docs/RPG_GUIDE.md)。
- **Anki 舊資料**　新版按資料庫檔名分開 `data/imports/<DB_NAME>/` 與 `data/media/<DB_NAME>/`。原目錄內容留在原處。請先確認各檔案所屬實例，將舊圖片和錄音以原檔名複製至對應子目錄，例如 `data/media/assistant.db/`。只有 Bot 擁有者可以使用主機上的匯入檔，使用者仍能上傳附件。
- **Wiki 回答**　點「查看依據」私密翻閱本回合提供給模型的線上來源，每頁最多五筆。點標題開啟原文，依收錄資料顯示平台、類別、日期、簡介與連結狀態。知識庫收錄程度與原文能否開啟分開標示，無法保證逐句正確。按鈕不追加模型請求，詳見[來源索引說明](docs/WIKI_SOURCES.md)。
- **日語主動學習**　啟用日語和單字卡後用 `/card daily` 設定新詞、回顧、文法與選用的 AI 預生成，個人可加入練習與查看私密週報。新排程預設關閉。詳見 [日語學習指南](docs/JP_LEARNING.md)。
- **影片與實驗室資源**　公開通知的「查看進度」開啟私密面板。擁有者可用 `/admin background paused:True` 暫停本實例後續影片與教材背景工作，False 恢復，重啟重設。這不停止一般對話或已交給推論服務的工作。詳見 [影片與工作站指南](docs/VIDEO.md)。
- **網頁預覽**　逐跳檢查公開 IP，直接連線至已驗證的位址並保留原站 Host 與 TLS 驗證。停用環境代理，僅接受未壓縮的文字、JSON、XHTML 預覽，最多 256 KiB。


專為 Discord 好友群、社群跑團與日語共學打造的免費自架 AI 機器人！連接 Google AI Studio 的 **Gemini Flash-Lite（免費額度友善＋多代 Flash-Lite 自動輪替保底）**，免信用卡、不用寫程式，就能一次擁有**多模態聊天、語音頻道朗讀、互動桌遊與 80 億分之 1 人生模擬、TRPG 跑團、日語雙頻道與單字卡、遊戲黑話圖鑑，以及長期記憶與定時提醒**！

> 📖 **相關文件**：[🍼 零基礎小白保母級架設教學](docs/COMMUNITY_SETUP_GUIDE.md) ｜ [📋 Discord 指令簡表 (< 2000 字)](docs/COMMANDS.md) ｜ [🗡️ TRPG 跑團指南](docs/RPG_GUIDE.md) ｜ [📝 更新日誌 (v2.11.0)](CHANGELOG.md)

---

## 🍼 完全不會寫程式？3 步驟快速啟動（全程點滑鼠，不用打指令）

就算從沒碰過程式碼或指令列也沒關係！我們已經把安裝與啟動都做成點兩下就會跑的小工具：

### ✅ 事前準備（4 樣免費東西）
1. 一台 **Windows 電腦**（機器人在線上時電腦需保持開機連網）。
2. 安裝好 **Python 3.11+**：到 [Python 官網](https://www.python.org/downloads/) 下載安裝，**🔥 安裝第一頁最下方務必勾選 `Add python.exe to PATH`**！
3. 一個 **Discord 帳號**（到 [Discord Developer Portal](https://discord.com/developers/applications) 建立 Bot 並開啟 **Message Content Intent**）。
4. 一個 **Google 帳號**（到 [Google AI Studio](https://aistudio.google.com/) 免費拿一組 Gemini API Key，**完全免綁信用卡**）。

### 🖱️ 點 3 次滑鼠就開張（檔案都在 `scripts/` 資料夾內）
1. **雙擊 `scripts/1_設定金鑰_Setup_Env.bat`**
   * 會自動建立設定檔並用**記事本**打開 `.env`，貼入 3 個設定（`GEMINI_API_KEY`、`DISCORD_BOT_TOKEN`、`TARGET_CHANNEL_ID`），順手也可在 `BOT_OWNER_IDS=` 貼上自己的 Discord 使用者 ID，按 `Ctrl + S` 存檔關閉。
2. **雙擊 `scripts/2_一鍵安裝_Install.bat`**
   * 黑色視窗會自動建立獨立環境並裝好所有必要套件（只需執行這一次，約 1～3 分鐘）。
3. **雙擊 `scripts/3_一鍵啟動_Start_Bot.bat`**
   * 看到 `登入成功！`、Discord 裡機器人頭像亮起綠燈，就能直接在頻道打字聊天、輸入 `/help` 或 `/play` 開玩囉！

> 👉 **第一次架設？卡關不知去哪找金鑰或頻道 ID？**
> 請直接跟著超詳細的零術語圖文步驟走：**[docs/COMMUNITY_SETUP_GUIDE.md（零基礎小白保母級架設教學）](docs/COMMUNITY_SETUP_GUIDE.md)**（內含語音權限、選配 FFmpeg 安裝與常見排錯 FAQ）。

---

## 🌟 核心特色功能

### 1. 💬 AI 聊天與多模態看圖／貼圖／語音／短影片／YouTube 3 分鐘短片分析
* **自然口語聊天**：支援看圖片、Discord 貼圖、GIF 動圖、網址自動摘要，還能直接分析 **Discord 上傳短影片（.mp4/.mov/.webm，上限 20 MB）** 與 **YouTube 影片／Shorts（上限 3 分鐘）**；日語模式下還可直接傳 **Discord 原生語音訊息（30 秒／3 MB 內）** 獲得發音微調回饋！
* **動圖**：GIF、APNG 及動態貼圖依播放時間取樣，最多 24 格，按序標註時間。只有靜態縮圖的分享連結可能無法還原動作。
* **本機視覺模型**：`ENABLE_LOCAL_VIDEO=true`（預設）且首選 OpenAI 相容設定支援圖片時，Bot 在本機用 FFprobe 和 FFmpeg 取樣，將 JPEG 影格及當前提問傳給設定的模型端點。Qwen 使用時間戳拼圖，Glimmer 1.5 依時間逐張送圖（每批最多 18 格）。這個獨立回合只讀畫面，不含音軌、對話歷史、Wiki 或工具，不會把影格自動轉送給其他備援。關閉此開關會恢復原有影片路由，可能使用 Gemini 備援。
* **YouTube 不公開列出的影片**：Gemini URL 輸入只支援公開影片。偵測到不公開列出時，Bot 會用連結取得免登入可讀的影片資料，核對時長後直接送給 Gemini，大小取 12 MiB 與附件上限的較小值，可能無音軌。失敗時請改傳附件。背景影片請求禁止自動載入模型，載入失敗會停止。
* **影片回覆**：每則只處理第一支影片附件，沒有附件時取第一個 YouTube 連結。30 秒內通常直接回答，超過 30 秒、忙碌或處理超過 12 秒會先回報狀態，YouTube 可附標題與說明節錄。完成後再回覆原訊息。可指定 `01:05` 附近或詢問「結算分數」以集中取樣。畫面抽樣可能漏掉短暫動作或小字。
* **取樣與排程**：`LOCAL_VIDEO_CONTEXT_TOKENS=8192` 為每次請求估算的預算，最小 4096。最多 3 張拼圖，短片最多 27 格，長片分 2～5 批，每批最多 18 格。依畫面變化去重，忙碌或推論過慢時減少影格。每個 Bot 行程最多同時受理 4 支，每人 1 支，影片推論逐批串行，批次之間等候一般聊天。單批上限 25 秒，預檢後排隊與分析合計上限 90 秒。成功回覆依使用者、頻道、模型、來源及提問隔離，記憶體快取 5 分鐘，最多 32 筆。
* **部署**：安裝 `requirements.txt` 並將 `ffmpeg`、`ffprobe` 加入 PATH。公開 YouTube 影片透過 yt-dlp 解析，建議安裝 Deno，下載最高 480p 並沿用 `MAX_YOUTUBE_DURATION_SECONDS`（預設 180 秒）。附件與 YouTube 下載均受 `MAX_VIDEO_ATTACHMENT_BYTES` 限制（預設 20 MB）。直播、時長不明、需登入、缺少可用格式或超限時請改傳片段或截圖。
* **Flash-Lite 優先 ＋ Flash / Hydrogen / Gemma 4 / OpenAI 相容多後端熱切換**：預設以免費額度最充沛的 Flash-Lite 輕量系列優先（`gemini-flash-lite-latest` ➔ `3.5/3.1/2.5-flash-lite`），尖峰限流（429）或 503 逾時時自動接續備援標準 Flash、**`gemini-4-hydrogen`** 與 **Gemma 4**，亦可透過 `OPENAI_BASE_URL` ＋ `OPENAI_MODEL` 或 `data/llm_profiles.json` 接入 **Ollama / llama.cpp / LM Studio / vLLM / OpenRouter** 等 OpenAI 相容後端（支援純本地免 Gemini Key 啟動、混合輪替與 `/admin model_use` 免重啟熱切換、每模型獨立溫度／`reasoning_effort`／`<think>` 過濾與能力路由）；若只需純輕量模型，也可於 `/admin setup` 一鍵切換回「純 Flash-Lite 鏈」。

### 2. 🔊 語音頻道原生朗讀（Edge-TTS 免費免顯卡 16 聲線＋選配本地 F5-TTS 與語音克隆）
* **無須外掛 HornBot，零顯卡免費開聲**：只要輸入 `/tts join`，機器人就會進入你所在的語音頻道，即時朗讀語音文字區的打字代說，也能自動朗讀日語教學或 AI 回覆！
* **16 種免費聲線自由換＋個人靜音不讀字**：一般成員可用 `/voice panel` 或 `/voice set` 下拉挑選台灣／中國／日本 16 種免費 Edge-TTS 聲線並微調語速、音高，或用 `/voice mute` 設定不要自動朗讀自己打的字；也可用 `/voice bot` 設定機器人自己說話的聲音（一般對話／`jp` 日語共學）。
* **三層權限控管＋選配本地 F5-TTS 快取直讀／常駐選項**：伺服器管理員可用 `/tts channel` / `/tts bind` 指定代說頻道；主機擁有者可選配本地 **F5-TTS**（優先直讀本機 Hugging Face 快取免重複連網檢查，並可透過 `/tts owner` 的 `preload` / `keepalive` 或 `/admin setup` 依顯卡 VRAM 餘裕切換「啟動預載常駐」或「閒置自動卸載」），也能開啟 `ENABLE_USER_VOICE_CLONE` 讓成員以 `/voice clone_submit` 私密上傳建立專屬語音克隆。
* **聲線與音效**　`/voice panel` 可搭配 12 種音效，包含低音共鳴、空靈和聲、金屬顫音。個人克隆也能套用。`/voice bot` 分開設定一般和日語朗讀，僅可使用公開聲線，日語限標準日語聲線。在面板按「語速 / 音高 / 強度」輸入語速（-50 至 +50%）、音高（-30 至 +30 Hz）與強度（0 至 100%），試聽後按「儲存」套用。連接語音頻道時試聽會在頻道播放，離線時會私下回傳音檔。選「原聲」或強度 0% 會略過後製。深淵魔王需要 FFmpeg 的 `rubberband`。低音共鳴、空靈和聲和金屬顫音需要 `rubberband` 與 `afreqshift`。處理失敗時播放原聲。
* **本機 F5 聲線包**　[10 種預設的暫存與合併指南](docs/F5_PRESET_STAGING.md)。音檔與私人目錄留在本機。公開預設在 `/voice panel` 或 `/voice list` 選取。克隆管理清單只列使用者上傳的聲線。實際可用聲線依服務端目錄與使用者授權決定。升級時先更新 F5 服務，再更新 Bot，舊服務可能忽略相對語速且不支援快取版本驗證。
* **F5 台灣華語讀音**　每個 Bot 實例預設啟用台灣讀音，可用 `TTS_F5_TAIWAN_READINGS=false` 關閉。更新並重新啟動 F5 服務與該 Bot 後，預設聲線及獲授權的克隆聲線會套用「垃圾」ㄌㄜˋ ㄙㄜˋ、「蝸牛」ㄍㄨㄚ ㄋㄧㄡˊ、「角色」ㄐㄧㄠˇ ㄙㄜˋ、「音樂」ㄧㄣ ㄩㄝˋ，包含「垃圾車」與「音樂會」等複合詞。「快樂」維持原讀音。另納入「星期、日期、期待、假期、期間、企業、企劃、危險、危機、微波、暫時、打擊、配樂」，第四版另擴充「品質、研究、熟悉」等 14 個詞與 16 條破音字規則，含「快樂團隊」等跨詞保護。詳見[詞典與試聽紀錄](docs/VOICE_TTS_PLAN.md)。保留 Discord 原文及參考稿，日語和 Edge-TTS 路由不變。舊版 F5 服務可能忽略新設定。
* 💡 *不需要語音朗讀時完全不必裝 FFmpeg，將 `ENABLE_VOICE_TTS=false`（或進 `/admin setup` 點一下關閉）即可純文字使用。*

### 3. 🎮 遊戲大廳（`/play` / `/life`：4 款經典桌遊 ＋ 🌍 80億分之1 深度版）
* **一鍵開啟互動大廳（`/play`）**：內建 **黑白棋、西洋棋、四子棋、五子棋**，支援**玩家對戰（PvP）**、**本地 AI** 與 **🧠 Gemini LLM 對戰**，支援圖片棋盤即時渲染、按鈕操控、悔棋、戰績統計、`/move` 座標落子與口語直接報步下棋。
* **🌍 80億分之1（`/life` / `/play game:1in8b`）**：以真實世界人口機率隨機投胎到全球 **197 個國家**，含 **城鄉機率、先天特質、78+ 條件＆歷史大事件、機率檢定擲骰、五種副行動與跨國移居解鎖第 2 國**，支援 **⚡ 0-Token 深度本地版（預設） / 🎭 精華混合版 / 🧠 全程 AI 劇情版**、軌跡折線紀念卡與伺服器排行榜（`/life action:top`）！

### 4. 🗡️ TRPG 跑團與多人組隊（`/rpg`）
* **SQLite 本地權威狀態 ＋ 互動一鍵檢定按鈕**：血量（HP）、背包道具、所在位置與任務全部由本地資料庫嚴格計算；遭遇關鍵檢定時 DM 會自動貼上 **`🎲 擲骰檢定` 互動按鈕**，點擊即自動加值擲骰並喚醒 DM 續寫劇情！
* **全宇宙自適應視覺角色卡（`/rpg sheet` / `/rpg party`）**：修仙、賽博龐克、克蘇魯 CoC、D&D 都能直接貼上或上傳 `.txt`/`.md`/`.json` 匯入，系統依世界觀自動換色繪製 **高清視覺角色卡** 與 **小隊狀態儀表板圖卡**。
* **完整跑團工具箱**：`/rpg start` 自動建獨立討論串開局、多人組隊管理（`/rpg join` / `leave` / `kick`）、手動擲骰（`/rpg roll`）、全隊進度存讀檔（`/rpg save` / `load` / `saves` / `del_save`）、旅程手記（`/rpg note` / `journal` / `del_note`）與關鍵字觸發的世界觀設定集（`/lore`）。

### 5. 🌸 日語雙頻道共學、每日單詞/文法推播、單字卡與跟讀（`/card`）
* **日語雙頻道音字分離 ＋ 口說跟讀回饋（`/card shadow`）**：在綜合學習頻道輸出純日語正文＋粉色繁中翻譯與重點單字小卡，並附帶 **`⭐ 存成單字卡`** 一鍵收藏按鈕；搭配 `/tts join` 可自動朗讀純日語。直接於日語頻道發 **Discord 語音訊息**，或執行 `/card shadow` / 點單字卡 **`🎙️ 跟讀練習`**，即可評測發音！也可開啟 `ENABLE_GENERAL_VOICE_INPUT=true`（或 `/channel flag flag_name:voice state:on`）讓一般群聊頻道同樣聽得懂語音訊息。
* **互動式 SRS 單字卡與每日推播（`/card study` / `due` / `daily`）**：支援到期 SRS 優先排程、按鈕翻面、Anki 真人原音或 Edge-TTS 朗讀、AI 家教解說與跟讀練習；開啟 `/card daily action:on time_hhmm:09:00` 後，有到期卡片時會推播每日 SRS 複習，無待複習卡片時則推播 **每日單詞／文法精選小卡**！
* **三合一匯入＆搶答（`/card import` / `/card quiz`）**：支援聊天室貼字、由 Bot 擁有者讀取 `data/imports/<DB_NAME>/` 大型 Anki `.apkg` 牌組（支援 N1~N5 分級與高低頻篩選）或直接上傳；執行 `/card quiz` 就能展開 Kotoba 風格多人限時搶答！

### 6. 📚 可插拔遊戲／社群知識庫（`/wiki` ＋ `GAME_WIKI_DIR`）
* **專為輕量模型打造的防幻覺檢索**：內建 `data/game_wiki_example/` 範例知識包，並支援透過 `.env` 的 `GAME_WIKI_DIR`（或 `data/wiki_dir.local`）掛載任何外部私有／公開知識庫（支援 `wiki_pack.json`、`prompt_rules.md`、`pack_hooks.py` 與 `resource_links` 多連結攻略導覽）；文字或圖片提問時會先由 Python 自動預檢索並注入精準事實（圖片支援兩階段 OCR 提取畫面文字與外文縮寫），大幅降低模型亂猜風險。
* **自動檢索篇幅**：短問句會依標題中的專名和提問細節排序，最多帶入 3 筆主要長篇條目。一般提問以 5,900 字元為目標，找影片或來源時提高至 8,000，故事、群組總覽或圖片提問則為 10,000。超出時先減少延伸連結與背景資料，再摘錄次要條目。為保留核心證據、OCR、社群熱修補及防幻覺規則，必要時可超出目標。此限制只適用於對話自動檢索，不影響 \`/wiki\` 手動查詢。
* **互動圖鑑＋群友共編待審機制**：輸入 `/wiki search`（支援關鍵字自動補全）或 `/wiki browse` 即可分頁瀏覽；群友可用圖卡上的 **`🖼️ 引用攻略圖`**（附完整出處與跨服隱私保護）、**`➕ 投稿新詞條`**／**`📝 建議修改 / 勘誤`** 按鈕表單，或用 `/wiki add` / `/wiki import`（貼文或傳 `.txt`/`.md`）與 `/wiki replace` 提交提案（預設進入 `WIKI_REQUIRE_APPROVAL` 待審佇列並產生 Git Diff，由管理員透過 `/wiki pending`（或 `/admin wiki_pending`）面板或 `scripts/export_wiki_pending.py` 離線審閱後熱重載生效）。

### 7. 🧠 長期記憶、對話脈絡、待辦清單、定時提醒與回饋信箱（`/memory` / `/admin` / `/todo` / `/remind` / `/feedback`）
* **雙層長期記憶庫（`/memory`）**：區分「個人專屬」與「共用共識」雙層結構，支援衝突事實原地更新與「日期最新優先」規則；跨重啟與對話重設永久保存，且一般成員可自由維護、編輯與刪除共用記憶，個人記憶則僅限本人或管理員管理。
* **跨視窗對話脈絡強化（`/admin context` / `/admin reset`）**：討論串自動採用加長原文視窗，點選 Discord 回覆引用時會自動向上補抓引用鏈脈絡，並於背景維護滾動對話摘要覆蓋視窗外較早內容；誤清時可用 `/admin reset undo:True` 撤銷重設，隨時以 `/admin context` 檢視目前視窗與摘要狀態。
* **待辦清單（`/todo`）**：直接口語說「幫我把買牛奶加進待辦」、「牛奶買好了」，或用指令快速管理。
* **準時與週期背景提醒（`/remind`）**：支援相對時間（「10 分鐘後提醒我關火」）、絕對時間（「今天 18:30 提醒倒垃圾」）與 **週期提醒**（`/remind every` 支援 `daily` / `weekdays` / `weekly` / `monthly` / `2h`），到期推播自動附帶 **`✅ 完成` / `⏰ 延後 15 分鐘 / 1 小時` / `🛑 停止重複`** 按鈕！
* **多頻道彈性綁定與遙測看板（`/channel` / `/admin stats`）**：管理員可用 `/channel bind` / `flag` / `style` 為不同頻道個別設定模式（`general` / `japanese` / `rpg` / `disabled`）、僅 `@提及` 回覆與單頻道開關；擁有者可用 `/admin stats` 檢視各模型呼叫量、Fallback 比例、Token 消耗與 Wiki 未命中熱詞！
* **🏆 社群比賽記分與排行榜（`/tourney` / `/rank`）**：指定賽事投稿頻道後自動驗收「`@3位隊友`（固定 4 人隊伍，隊名可選、無須預先登記）＋ 影片／連結 ＋ 結算截圖」，並由 AI 視覺讀分建立管理員按鈕審核卡（核准／修正分數／退回／撤銷）；嚴格禁止跨隊，所有人隨時可用 `/rank` 指令輸出成績排行榜（含 40 萬達標基線分隔線），並支援一鍵匯出頒獎名單（第一名＋全達標隊伍）！
* **非即時回饋與建議信箱（`/feedback`）**：群友直接在對話裡提出錯誤回報或明確建議（如「建議...」、「這裡 Wiki 有錯」）即自動收錄，亦可透過 `/feedback submit` 匿名表單提交；**完全不寫入聊天 Prompt、不影響線上回答品質，且處理看板 (`/feedback list`) 與結案回覆皆不點名回報者**。每筆新回報最多附上本人同頻道近 30 分鐘的最後三輪已送出問答、圖片處理結果、模型與檢索條目。診斷僅供主機端用 `scripts/export_feedback.py --diagnostics` 查閱，不會出現在 Discord 看板或一般匯出。刪除回報會連同診斷資料一起刪除。
* **⚡ 全模組 19 組 Discord `/` 斜線指令自動同步與舊 `!` 前綴退場引導**：完整支援 Discord 原生 `/` 斜線指令選單——管理／比賽／設定（`/tourney`、`/rank`、`/channel`、`/blacklist`、`/admin`、`/help`）、知識庫與記憶（`/wiki` 含關鍵字自動補全、`/lore`、`/memory`、`/todo`、`/remind`、`/feedback`）、桌遊與模擬（`/play`、`/move`、`/life`）、TRPG 與學習（`/rpg` 含存檔自動補全、`/card` 含牌組自動補全與檔案匯入）、語音朗讀與克隆（`/tts`、`/voice` 含聲線搜尋與音檔上傳）；開機預設自動執行 `AUTO_SYNC_SLASH_COMMANDS=true` 同步至已加入伺服器（亦可手動 `/admin sync`），並預設 `DISABLE_PREFIX_COMMANDS=true` 停用舊 `!` 前綴——開啟時**所有** `!` 前綴輸入（包含 `!sync`、 `!setup` 等管理指令）皆僅回覆對應 `/` 斜線指令的改版引導而不執行，管理員請直接使用 `/admin sync` 與 `/admin setup`（僅在設為 `DISABLE_PREFIX_COMMANDS=false` 時才保留傳統 `!` 前綴執行）。
* **🛡️ Ephemeral 隱私分級與擁有者保護**：斜線指令依場景區分公開與私密（`僅自己可見`）——個人操作、語音克隆上傳與管理員面板（`/voice` 全系列、`/voice clone_submit`、`/voice clone_manage`、`/tts` 除 `join`/`leave` 外、`/todo`、`/feedback`、`/card study|due|add|generate|import|decks|set_deck|new_deck|del_deck`、`/card daily` 除 `now` 外、`/wiki add|replace|import|list|del|pending`、`/rpg saves|del_save|del_note`、`/lore list|del|clear`、`/tourney status|pending|scan|manual|rename|revoke|dq`、`/channel`、`/blacklist`、`/admin` 除 `reset` 外、`/rank me:True`）預設採 **Ephemeral 私密回覆**（且絕不於 Webhook 過期時誤退回公開頻道）；共享資訊（`/help`、`/memory`、`/remind`、`/voice clone_guide`、`/tts join|leave`、`/play`、`/move`、`/life`、`/card quiz|shadow`、`/wiki search|browse`、`/rpg status|sheet`、`/rank`）預設公開，其中 `/help`、`/wiki search|browse`、`/rpg status|sheet` 與 `/rank` 均另提供 `private:True` 自由切換僅自己可見！在伺服器執行 `/admin setup`、`/admin models`、`/admin reload` 等系統指令時亦維持擁有者私密回覆與按鈕保護；管理員／擁有者並可使用 `/blacklist`（擁有者可設 `global_scope:True`）封鎖指定成員。

---

## 🎛️ 免改設定檔開關功能（`/admin setup` 面板 ＋ 記事本兩用）

* **✨ 最簡單方式（推薦）**：如果你已在 `.env` 填入自己的 `BOT_OWNER_IDS`，開機後直接在 Discord 輸入 **`/admin setup`**，即可用滑鼠點按鈕開關 6 大功能、用下拉選單綁定頻道、切換模型與執行 **`/admin setup check:True` 一鍵環境健檢**（變更自動保存在本地 SQLite，不需改動 `.env`）！
* **進階／離線編輯方式**：也可直接用記事本打開你的 `.env` 檔案，把等號右邊改成 `true`（開啟）或 `false`（關閉）存檔重開：

| 設定開關 | 填 `true`（開啟） | 填 `false`（關閉） | 新手版預設 |
| :--- | :--- | :--- | :---: |
| `ENABLE_JAPANESE_MODE` | 開啟日語雙頻道共學（日文正文＋中文翻譯小卡） | 純繁體中文群聊與助理模式 | `false` |
| `ENABLE_FLASHCARD_MODE` | 開啟 `/card` Anki 單字卡與 `/card quiz` 日語搶答 | 關閉單字卡功能並隱藏相關指令 | `false` |
| `ENABLE_GAME_WIKI` | 開啟 `/wiki` 遊戲／社群知識庫（可搭配 `GAME_WIKI_DIR` 掛載外部知識包） | 關閉專屬遊戲知識庫 | `false` |
| `ENABLE_BOARD_GAMES` | 開啟 `/play` 桌遊大廳（4 款棋類＋80億分之1） | 關閉桌遊與人生模擬模組 | `true` |
| `ENABLE_VOICE_TTS` | 開啟 `/tts join` / `/voice` 語音頻道朗讀功能 | 關閉語音朗讀（完全免裝 FFmpeg） | `true` |
| `ENABLE_GENERAL_VOICE_INPUT` | 允許一般群聊頻道理解語音訊息（亦可單頻道設定） | 一般頻道不讀取語音附件 | `false` |
| `ENABLE_SAFETY_GUARDRAIL` | 開啟本地防 Prompt 注入與防白嫖護欄 | 關閉本地護欄，讓群友自由暢聊 | `false` |
| `ENFORCE_TRADITIONAL_CHINESE` | 強制回覆使用台灣繁體中文（提示詞＋後置簡轉繁防護，自動略過日文／程式碼／連結） | 停用繁體中文後置轉換防護 | `true` |
| `AUTO_SYNC_SLASH_COMMANDS` | 啟動時自動將 19 組 `/` 斜線指令同步至已加入伺服器 | 停用開機自動同步（改用手動 `/admin sync`） | `true` |
| `DISABLE_PREFIX_COMMANDS` | 全面停用舊 `!` 指令，所有 `!` 輸入（含 `!sync`、`!setup`）皆只回覆 `/` 改版引導而不執行；管理員直接使用 `/admin sync` 與 `/admin setup` | 同時允許傳統 `!` 文字前綴與 `/` 斜線指令 | `true` |

> ⚠️ **修改 `.env` 新手提醒**：如果某一行**最前面有 `# `**，代表它是停用註解，修改它是不會生效的！要啟用請記得**刪掉開頭的 `# `**，且等號前後不要多留空格。
>
> 💡 **三種開箱設定範本（支援同電腦多實例完全隔離資料庫）**：
> * **新手自架／好友分享版**（`.env.starter.example` + `prompts/general_prompt_starter.txt`）：純中文群聊＋桌遊＋80億分之1＋TRPG＋語音朗讀。
> * **社群跑團與知識庫版**（`.env.community.example` + `prompts/general_prompt_community.txt`）：額外開啟遊戲／社群知識庫（支援 `GAME_WIKI_DIR` 掛載外部知識包）與安全護欄，獨立使用 `data/community.db`。
> * **雙語共學管家版**（`.env.example` + `prompts/system_prompt.txt`）：完整開啟日語雙頻道共學與 Anki 單字卡，獨立使用 `data/assistant.db`。

---

## 📖 指令大全（19 組 `/` 斜線指令）

| 指令 | 說明 | 範例 |
| :--- | :--- | :--- |
| `/help [topic] [detailed] [private]` | 依目前啟用模組動態顯示指令速查表，預設精簡常用並可按按鈕或 `detailed:True` 展開完整清單 | `/help`、`/help topic:tts detailed:True` |
| `/admin sync [scope]` | **管理員／擁有者**：將全模組 **19 組** `/` 斜線指令同步至本伺服器（`guild`，預設）或全域（`global`，擁有者專用） | `/admin sync`、`/admin sync scope:clear` |
| `/admin setup [check]` | **擁有者專用**：免改 `.env` 互動設定面板與一鍵環境健康檢查（私密回覆） | `/admin setup`、`/admin setup check:True` |
| `/admin background [paused]` | Bot 擁有者查詢、暫停或恢復本實例的背景影片與教材推論 | `/admin background paused:True` |
| `/admin reload` | **Bot 擁有者** 重新載入可變設定與知識庫（私密回覆） | `/admin background [paused]` | Bot 擁有者查詢、暫停或恢復本實例的背景影片與教材推論 | `/admin background paused:True` |
| `/admin reload` |
| `/admin models` / `model_use` / `model_profile` | **擁有者專用**：檢視模型輪替鏈與冷卻狀態、熱切換後端模型（支援自動補全）與管理每模型參數檔 | `/admin models`、`/admin model_use model:qwen4-35b` |
| `/admin stats [days] [reset]` | **擁有者專用**：檢視 LLM 模型呼叫統計、Fallback 率、Token 與 Wiki 未命中熱詞 | `/admin stats`、`/admin stats days:30` |
| `/rank [me] [page] [private]` | 查看進行中／最近賽事的成績排行榜與 40 萬達標基線狀態（`me:True` 私密查看自己隊伍） | `/rank`、`/rank me:True` |
| `/tourney <子指令>` | **管理員／擁有者**：賽事控制（`start` / `status` / `pending` / `scan` / `manual` / `rename` / `revoke` / `dq` / `awards` / `close`） | `/tourney start`、`/tourney awards` |
| `/channel <子指令>` | **本服管理員／Bot 擁有者** 用 `inspect` 查看有效路由，管理多頻道綁定、僅 `@提及` 與單頻道功能開關 | `/channel list`、`/channel bind` |
| `/blacklist <list\|add\|remove>` | **管理員／擁有者**：封鎖指定成員使其無法使用機器人（擁有者可設 `global_scope:True` 全服封鎖） | `/blacklist add`、`/blacklist list` |
| `/admin reset [undo]` | 封存當前頻道／討論串的歷史對話並開啟全新話題；勾選 `undo:True` 可撤銷重設並恢復上下文 | `/admin reset`、`/admin reset undo:True` |
| `/admin context [clear]` | 查看對話視窗、重設標記與較早對話摘要（`clear:True` 清除較早摘要，社群模式限管理員） | `/admin context`、`/admin context clear:True` |
| `/todo <list\|add\|done\|del>` | 私密管理個人待辦事項清單（支援 `show_all:True` 查看歷史清單） | `/todo add item:訂週六燒肉`、`/todo done todo_id:1` |
| `/remind <add\|every\|list\|del>` | 只向原頻道投遞定時或週期提醒（支援 `daily`/`weekdays`/`weekly`/`monthly`/`2h`；到期附互動按鈕） | `/remind add`、`/remind every` |
| `/memory <list\|add\|edit\|del>` | 查看、寫入、原地編輯或刪除個人／共用長期記憶（共用記憶全體可共管，個人記憶限本人／管理員） | `/memory list`、`/memory add` |
| `/feedback <submit\|list\|view>` | 回饋與建議信箱。新回報會附同頻道近期問答供本機診斷，管理員的 Discord 匯出不含診斷資料 | `/feedback list`、`/feedback submit` |
| `/play` / `/life` | 開啟桌遊大廳或 **80億分之1** 深度版（支援 `/life action:top` 排行榜、`/life action:atlas` 圖鑑、混合與 AI 模式） | `/play`、`/play game:chess opponent:llm`、`/life action:top` |
| `/move <coord>` | （輔助捷徑）棋盤座標落子；遊戲中皆可用卡片按鈕與口語下棋、悔棋、做人生抉擇與查戰績/圖鑑 | `/move coord:d3`、`/move coord:e2e4` |
| `/rpg start [topic]` | 自動建立專屬獨立討論串開啟 TRPG 冒險（遇到檢定會貼 **🎲 互動按鈕**，點擊即由 DM 續寫） | `/rpg start topic:迷霧森林遺跡` |
| `/rpg join` / `leave` / `kick` | 主動加入、單獨退出冒險隊伍，或將指定成員移出小隊 | `/rpg join`、`/rpg leave` |
| `/rpg status` / `/rpg party` | 查看個人冒險狀態卡（支援 `private:True`） ／ 視覺化小隊全員儀表板圖卡 | `/rpg status`、`/rpg party` |
| `/rpg sheet [sheet_text\|file]` | 查看自適應視覺化角色卡（修仙/賽博/CoC/奇幻自動換色）或貼字／上傳 `.txt`/`.md`/`.json` 匯入 | `/rpg sheet`、`/rpg sheet file:char.txt` |
| `/rpg save` / `load` / `saves` / `del_save` | 存取本服本人或存檔時同隊的快照，舊檔限建立者，社群刪檔限本人 | `/rpg save save_name:第一章`、`/rpg load` |
| `/rpg note` / `journal` / `del_note` | 記錄、查看或刪除當前冒險旅程手記（`rename` / `set_class` / `reset` 可改名、改職與重置冒險） | `/rpg note content:守衛怕老鼠`、`/rpg journal` |
| `/rpg roll [dice_expr]` | TRPG 多面骰手動擲骰檢定 | `/rpg roll`、`/rpg roll dice_expr:2d6` |
| `/lore <list\|add\|import\|del\|clear>` | 查看、新增、批次匯入（貼字或上傳 `.txt`/`.md`/`.json`）或管理世界觀設定集 | `/lore list`、`/lore add` |
| `/wiki <search\|browse\|add\|replace\|import\|list\|del\|pending>` | 互動分頁查詢已掛載知識庫的術語、角色與攻略（含關鍵字自動補全與按鈕投稿；管理員另可用 `/admin wiki_pending`） | `/wiki search`、`/wiki browse`、`/wiki pending` |
| `/card <study\|due\|decks\|set_deck\|new_deck\|del_deck\|add\|generate\|import\|daily>` | 開啟互動式單字卡學習（含到期 SRS、每日推播與主動學習設定、`🎙️ 跟讀練習`、牌組自動補全與檔案匯入） | `/card due`、`/card daily action:on time_hhmm:09:00` |
| `/card shadow [sentence]` | 日語口說跟讀評測（亦可直接於日語頻道傳送 Discord 語音訊息取得發音建議） | `/card shadow`、`/card shadow sentence:よろしくお願いします` |
| `/card quiz [deck] [count]` | Kotoba 風格多人限時搶答測驗 | `/card quiz deck:N5 count:5` |
| `/tts join` / `/tts leave` | 讓機器人加入或退出你所在的語音頻道 | `/tts join`、`/tts leave` |
| `/tts say` / `/tts skip` | 私密輸入文字立即在語音頻道代為朗讀 ／ 跳過目前正在朗讀的語音 | `/tts say text:大家晚上好` |
| `/voice <panel\|set\|mute\|reset\|list>` | 開啟個人聲線選單（16 種 Edge 聲線與可用 F5 聲線、語速、音高、音效強度、試聽後儲存，及 `mute` 不自動朗讀個人打字） | `/voice panel`、`/voice mute state:off` |
| `/voice bot [mode] [action] [value]` | 設定機器人自己說話的聲線與音效（一般對話／`jp` 日語共學，全體可用） | `/voice bot`、`/voice bot mode:jp` |
| `/voice clone_guide` / `clone_submit` / `clone_manage` | 查看克隆教學（公開）、私密上傳音檔與逐字稿申請語音克隆，及管理槽位／審核 | `/voice clone_guide`、`/voice clone_submit` |
| `/tts <status\|channels\|channel\|bind\|unbind\|ignore\|toggle\|clear\|owner>` | 查看狀態；**管理員**設對象頻道與策略開關；**擁有者**管理進階語音服務（硬體／VRAM 細節於群組私密檢視） | `/tts status`、`/tts owner action:keepalive keepalive_value:on` |

---

## ⚙️ 進階玩家：雙實例與本地 F5-TTS 啟動方式

**Windows 日常操作**　完成[新手教學](docs/COMMUNITY_SETUP_GUIDE.md)的設定與安裝後，雙擊專案根目錄的 **`開啟機器人控制台.pyw`**，只會顯示控制台。只有一個 Bot 就按「主 Bot」旁的「啟動」。要套用變更時按「重啟」，要下線時按「停止」。關閉面板不會停止服務。

社群 Bot 和 F5 都是選配。面板每次只操作選定的服務，三項都可用時才顯示全部操作。狀態會自動更新，請到 Discord 確認 Bot 已登入。停止和重啟會中斷工作，操作前會請你確認。

**聲線中心**　按「聲線中心」可在本機瀏覽器檢查聲線、試聽公開聲線、比較兩段音訊及執行批次檢查。第一次更新後請只重啟 F5，再按「更新聲線庫」。私人聲線限查看管理資訊。詳見[聲線中心指南](docs/VOICE_STUDIO.md)。

**即時監控**　按「即時監控」才會讀取最近的背景紀錄。可選主 Bot、社群 Bot、F5 或全部服務，查看標準輸出及診斷訊息，服務重啟後會自動切換新檔。可暫停更新、關閉自動捲動或清空畫面，不會刪除原始紀錄。監控為唯讀，前景模式的輸出仍在原本的終端分頁。

若 Windows 沒有設定如何開啟 `.pyw`，或需要查看詳細錯誤，請雙擊 `scripts/控制台除錯.bat`，這個備用入口會保留終端視窗。

**指令操作**　在專案根目錄的 PowerShell 執行下列指令，或直接雙擊對應的批次檔。

| 需求 | 指令 | 關閉分頁後 |
| --- | --- | --- |
| 啟動 F5、主 Bot 和社群 Bot | `.\scripts\start_background.bat` | 三個服務繼續運作 |
| 在同一個分頁看三個服務的即時輸出與錯誤 | `.\scripts\watch_logs.bat` | 只停止觀看，也可以按 Ctrl+C |
| 只看 F5 日誌 | `.\scripts\watch_logs.bat -Service f5` | F5 繼續運作 |
| 查看這個專案的程序與 PID | `.\scripts\services.ps1 -Action Status` | 不影響服務 |
| 除錯時在 Windows Terminal 各開一個前景分頁 | `.\scripts\start_terminal.bat` | 關閉服務分頁會中斷對應的程序 |

* 背景模式仍需要電腦保持喚醒和登入。登出或重新開機後需自行再啟動。日誌存放於 `data/service-logs/啟動時間/`，可能含私人資訊。觀看工具會分別選取每個服務最新的背景日誌，包含舊版 `data/releases/` 的記錄。服務重啟後請重新開啟觀看工具。前景模式的輸出直接顯示在各自分頁。
* 一次啟動全部前請先設定好兩個 Bot 和 F5。可加 `-Service main`、`-Service community` 或 `-Service f5` 指定服務。主實例使用 `.env` 和 `data/assistant.db`，社群實例使用 `.env.community` 和 `data/community.db`。啟動器會略過已偵測到的程序，切換模式前請先結束舊程序。加 `-Preview` 可預覽啟動計畫。
* 個別前景入口為 `scripts/start_bot.bat`、`scripts/start_community_bot.bat` 和 `scripts/start_f5_tts_server.bat`。使用 Windows Terminal 最近使用的視窗，沒有視窗時建立新視窗。未安裝 Windows Terminal 時可在現有 PowerShell 執行 `.\scripts\services.ps1 -Action Console -Service main`，此模式只執行指定服務。
* **選配本地 F5-TTS 語音伺服器**整合於 `services/tts_server.py` 與 `data/tts_voices/`。執行 `scripts/setup_f5_tts.bat` 建立 `.venv_tts` 後，單獨啟動任一 Bot 也會以相同模式啟動 F5。若 `127.0.0.1:9880` 已被占用便略過 F5。
* **選配 OpenAI 相容本地／第三方模型後端**：支援於 `.env` 設定 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL` 與 `LLM_PROFILES_FILE`（範本見 `data/llm_profiles.example.json`），即可接入本地 **llama.cpp / Ollama / LM Studio / vLLM** 或相容雲端端點，並透過 `/admin model_use`、`/admin model_profile` 與 `/admin setup` 免重啟熱切換。

### 在 Windows 重啟服務

在專案根目錄開啟 PowerShell，選擇要重啟的服務。**重啟會強制結束選定的程序樹，請先等語音播放、推論或其他工作完成。** 新程序一律在背景執行，尚未啟動的服務會直接啟動。

| 目標 | 指令 |
| --- | --- |
| 只重啟 F5 | `.\scripts\services.ps1 -Action Restart -Service f5` |
| 只重啟主 Bot | `.\scripts\services.ps1 -Action Restart -Service main` |
| 只重啟社群 Bot | `.\scripts\services.ps1 -Action Restart -Service community` |
| 重啟全部 | `.\scripts\services.ps1 -Action Restart -Service all` |

* 加上 `-Preview` 可預覽要停止的 PID 與啟動指令，不會停止或啟動程序。省略 `-Service` 時預設為 `all`。
* 單獨重啟 Bot 不會連帶啟動或停止 F5。重啟全部會先停止兩個 Bot，再停止 F5，等預設連接埠 9880 釋放後依序啟動 F5、主 Bot 和社群 Bot。
* 腳本只自動停止符合本專案啟動器路徑和參數的程序。遇到重複或無法辨識的啟動方式時，請執行 `.\scripts\services.ps1 -Action Status` 核對程序。若為手動啟動的前景服務，在原分頁按 Ctrl+C 停止後重新執行指令。
* 重啟後重新開啟 `.\scripts\watch_logs.bat`，確認 F5 就緒、Bot 成功登入。Bot 如需回到語音頻道，請使用 `/tts join`。
