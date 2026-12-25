# 📝 更新日誌 (CHANGELOG)

本文件記錄 DiscordGeminiBot 的重大版本演進與功能更新歷程。

---

## [v2.11.1] - 2026-12-25

- **語音連線自癒與聲線容錯**　自動偵測並清理斷線殘留 `VoiceClient`，於原頻道仍有成員且非主動離線時進行冷卻重連；F5 聲線失效或無權限時自動降級至安全 Edge 備援聲線續播；修正 `/tts status` 日語朗讀顯示、`/voice clone_submit` 結構化參數與 `F5_TTS_DATA_DIR` 讀取、`services/tts_server.py` 邊界防護及 Windows FFmpeg 無黑窗旗標。
- **Windows 控制台重啟加速與日誌修正**　改用單次 WMI 快照、`netstat` 取代慢速 `Get-NetTCPConnection`、平行停止多個 launcher，並移除固定 2 秒盲等與 UI 執行緒卡頓；修正即時監控 UTF-8 截斷亂碼與目錄重掃負擔。
- **安全、自動補全與核心管線修正**　修復 `/wiki` 自動補全（改讀 `name_zh`）、比賽跨服隔離與原子審核狀態轉換、Wiki Modals 黑名單／權限二次驗證／`defer` 與審核寫檔競態鎖；調整 `on_message` 順序，補齊本地影片與日語雙頻道卡片 TTS 路由、純 OpenAI-compatible 續寫與摘要支援、收緊 404/429 誤觸冷卻，並修復迴圈防飢餓、提醒防洗頻與跨服個人記憶／頻道隔離。
- **日語羅馬拼音支援（主實例 Feedback #13）**　新增純標準庫確定性假名轉羅馬拼音引擎 `engines/jp_romaji.py`，套用至每日主動學習推播、每日精選小卡、單字卡翻面、跟讀提示與 `prompts/system_prompt.txt` `[ZH]` 詞彙註記規範，並完成雙實例 Feedback 對帳。

## [v2.11.0] - 2026-12-24

- **Windows 控制台**　雙擊 `開啟機器人控制台.pyw` 可查看、啟動、重啟或停止主 Bot、社群 Bot 與 F5。關閉控制台後，背景服務會繼續執行。除錯入口移至 `scripts/控制台除錯.bat`，並固定批次檔的 Windows 換行格式，修正部分電腦啟動時閃退的問題。
- **即時監控**　可選擇查看單一或全部服務的背景輸出，支援暫停、自動捲動及重啟後追蹤新紀錄。命令列也可使用 `Restart`、`Stop` 和 `-Preview`。
- **[本機聲線中心](docs/VOICE_STUDIO.md)**　支援公開聲線試聽、A/B 盲聽、批次檢查、選配離線辨識及託管聲線可見性管理。私人聲線僅顯示管理資訊。聲線中心不保存投票歷史。
- **F5 試聽排程**　Discord 使用推論期間及結束後兩秒內暫緩新試聽，已開始的單次推論會繼續完成。更新後只需重啟 F5 即可啟用聲線中心的合成與權限管理。

## [v2.10.1] - 2026-12-24

- 修正 F5-TTS 用「麥塊村民」朗讀「妖貓妖貓妖貓」時，開頭可能多念英文參考語音尾句的問題。同步更新語音快取版本。
- 一般群聊抑制未要求的角色動作旁白，保留跑團與創作情境。加入發布前的雙實例 Feedback 對帳清單。
- Windows 啟動器支援背景執行、分頁除錯、程序查詢與即時日誌。重啟方法見 [README](README.md#在-windows-重啟服務)。

## [v2.10.0] - 2026-12-24

- **聲線面板**　`/voice panel` 與 `/voice bot` 可分開選聲線、音效、強度、語速和音高。語速與音高整合至面板，移除個人與機器人的獨立斜線微調選項。先試聽，再儲存或取消。個人和伺服器的一般、日語設定分開保存。
- **音效**　12 種可選效果支援公開聲線及授權克隆。強度為零時直接使用原聲。F5 短句快取會重新核對權限與聲線版本。
- **台灣華語**　第四版詞典含 47 條讀音與破音字規則，可用 `TTS_F5_TAIWAN_READINGS=false` 關閉。F5 支援各聲線的推論步數與相對語速。
- **部署**　先更新 F5 服務及 `services/f5_pronunciation.py`，再重啟 Bot。9 個預設及 1 個既有公開聲線的音檔與授權目錄保留在本機，詳見[聲線指南](docs/F5_PRESET_STAGING.md)。

## [v2.9.0] - 2026-12-22

- **圖片處理**　支援大型靜態圖片分區、同頻道原圖追問與短期快取。無法讀取圖片時提示使用者，避免模型在缺少圖片時猜測。
- **Wiki 配點**　支援知識包指定精確條目與本機驗算。搭配新版 ZombieHighWiki，可處理 D3 冰桶隊友增傷配點，並修正將關卡炸彈誤認為強化卡的問題。
- **排版**　將模型輸出的 Markdown 表格轉換成 Discord 清單，保留程式碼區塊與長訊息分段。
- **回饋**　新回報會附上同一位使用者在同頻道的近期問答與處理狀態，僅供本機診斷。

## [v2.8.1] - 2026-12-22

- **Wiki 回答依據**　「查看依據」改用可點擊標題，每頁最多五筆。每位讀者獨立翻頁，依知識包附上資料類型、發布日期、簡介及可用性。
- **知識包相容性**　可選用離線 `source_catalog.json` 補全 Naver Cafe 文章連結並合併重複來源。無索引時保留條目原有的連結與標題。詳見[來源索引說明](docs/WIKI_SOURCES.md)。

## [v2.8.0] - 2026-12-22

- **日語主動學習**　從 `/card daily` 啟用每日新詞、回顧與文法，支援 AI 預生成、個人練習紀錄與私密週報。詳見[日語學習指南](docs/JP_LEARNING.md)。
- **Wiki 回答依據**　按「查看依據」私密查看本回合提供給模型的線上連結或 Naver Cafe 文章編號。隱藏檔名、內部 ID 與整理備註，不增加模型呼叫。
- **影片與工作站資源**　加入本機影片取樣、YouTube 短片、動圖處理、私密進度面板與授權取消。擁有者可用 `/admin background` 暫停或恢復背景推論。詳見[影片指南](docs/VIDEO.md)。
- **頻道與權限**　`/channel inspect` 顯示本服有效路由。修正額外日語頻道誤用主要對話、跨頻道訊息合併與私密討論串朗讀。熱重載時保留執行中實例的資料庫身分。
- **提醒與 RPG**　提醒限原位置投遞，失敗不會標成送達。存檔按伺服器及原隊員授權，完整驗證快照後再還原。舊存檔限建立者讀取。
- **升級注意**　Anki 改用 `data/imports/<DB_NAME>/` 和 `data/media/<DB_NAME>/`。舊檔留在原處，請確認歸屬後按原檔名複製至對應實例。更新 Python 相依套件並確認 FFmpeg 與 FFprobe 在 PATH。
- **工程維護**　拆分媒體模組、強化網頁預覽檢查、共用模型設定快照。CI 納入 `services/`，清理 Ruff 檢查項目。

## [v2.7.5] - 2026-12-21

- **故事劇情 CG 三層防誤引護欄**（[engines/game_wiki/media.py](engines/game_wiki/media.py)、[engines/assistant_tools.py](engines/assistant_tools.py)、[core/chat/cards.py](core/chat/cards.py)、[tests/test_wiki_images_and_packs.py](tests/test_wiki_images_and_packs.py)）：
  - `search_wiki_images()` 支援 `media_kind: "story_cg"` 預設隔離，僅於明確 CG／過場意圖或 `include_story_cg=True` 時開放檢索；強制要求命中至少一個非通用章節／事件詞（總分 `>= 12.0`），模糊詞（如「劇情 CG」、「結局 CG」）一律零回傳 `story_cg`，且首筆為 `story_cg` 時強制鎖定相同 `(series, chapter)` 並收緊尾端門檻至 `0.72`，杜絕跨系列／跨章節誤附。
  - `send_game_wiki_image(query, max_results=2, include_story_cg=False)` 新增顯式開關與防雷標註，同步更新 4 份 `prompts/*.txt` 之工具使用規範。
- **Discord 原生模糊防雷遮罩與 3 圖派送上限對齊**（[core/chat/cards.py](core/chat/cards.py)）：
  - 遇 `spoiler: true` 圖片時自動加掛 `⚠️【劇透防雷】` 標題與防雷提醒，以 `discord.File(..., spoiler=True)` 發送原生點擊展開遮罩並跳過 `embed.set_image`。
  - 將 `dispatch_wiki_images()` 單次派送上限由 `2` 調升為 `3`，與三時期角色立繪對照（`max_results=3`）一致。
- **版本與測試**：`APP_VERSION`、`pyproject.toml`、`README.md` 同步升級至 `v2.7.5`；全套件通過 **259 項**單元測試（`py_compile` 157 檔全數通過、`docs/COMMANDS.md` 1,780 字）。

---

## [v2.7.4] - 2026-12-21

- **雙層台灣繁體中文強制規範**（[core/zh_converter.py](core/zh_converter.py)、[core/config.py](core/config.py)、[core/chat/prompts.py](core/chat/prompts.py)、[core/context_summary.py](core/context_summary.py)、[cogs/lifesim_cog.py](cogs/lifesim_cog.py)、[cogs/flashcard_views.py](cogs/flashcard_views.py)、[tests/test_zh_converter.py](tests/test_zh_converter.py)）：
  - 新增 `ENFORCE_TRADITIONAL_CHINESE=true`（支援執行期動態覆寫）並整合 `opencc-python-reimplemented>=0.1.7`（`s2tw` + 台灣慣用語保護，並於未安裝 `opencc` 時提供字元對應表降級），針對主對話、上下文摘要、`80 億分之 1` 人生模擬與單字卡家教解說統一輸出台灣繁體中文。
  - 轉換器自動保護 `[JP]` 日語區段、假名子句、程式碼區塊、URL、Discord 標籤與韓文原文；偵測使用者明確要求簡體中文時自動放行（並排除抱怨簡體字之提問誤判）。
  - 同步強化 4 份 `prompts/*.txt` 之繁體中文輸出規範，並於 `.env.example`、`.env.community.example`、`.env.starter.example` 與 `requirements.txt` 補齊設定與依賴。
- **多時期角色立繪檢索升級與跨角色尾端防洩漏**（[engines/assistant_tools.py](engines/assistant_tools.py)、[engines/game_wiki/media.py](engines/game_wiki/media.py)、[tests/test_wiki_images_and_packs.py](tests/test_wiki_images_and_packs.py)）：
  - `send_game_wiki_image(query, max_results=1..3)` 支援單時期精準附圖（如 `重啟立繪`、`S1 立繪`、`S2 立繪`）或跨時期並列對照（動態放寬單回合上限至 `max(2, limit)`）；同步更新 4 份 `prompts/*.txt` 工具使用說明。
  - `search_wiki_images()` 加入雙詞以上全命中門檻，防止查詢僅有 1～2 張立繪的角色且 `max_results=3` 時誤補入其他角色圖片。
- **版本與測試**：`APP_VERSION`、`pyproject.toml`、`README.md` 同步升級至 `v2.7.4`；全套件於預設與獨立模式皆通過 **258 項**單元測試（`py_compile` 157 檔全數通過、`docs/COMMANDS.md` 1,780 字）。

---

## [v2.7.3] - 2026-12-20

- **本地 OpenAI 相容模型備援順序強化與測試隔離**（[cogs/setup_cog.py](cogs/setup_cog.py)、[tests/test_openai_backend_and_profiles.py](tests/test_openai_backend_and_profiles.py)、[tests/test_setup_panel.py](tests/test_setup_panel.py)）：
  - 於 `/setup` 模型選擇選單切換至本地 `openai_compat` 模型為主力時，自動將 `gemini-flash-lite-latest` 置於 `FALLBACK_MODELS` 首位，並於所有模式下確保本地模型不會被自動塞入備援清單。
  - 補齊本地模型切換備援優先順序單元測試，並為 `tests/test_setup_panel.py` 隔離 `llm_profiles_file`，避免單元測試誤讀本機實際設定檔。
- **文件與版本號對齊**：`pyproject.toml`、`core/config.py`、`README.md` 同步升級至 `v2.7.3`；全套件於預設與獨立模式皆通過 248 項單元測試。

---

## [v2.7.2] - 2026-12-20

- **`/help` 精簡常用 vs. 完整詳細雙模式體驗升級**（[core/help_embeds.py](core/help_embeds.py)、[cogs/help_views.py](cogs/help_views.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)、[cogs/slash/general_and_wiki.py](cogs/slash/general_and_wiki.py)、[tests/test_help_ui.py](tests/test_help_ui.py)）：
  - 全 8 個非管理分類預設以精簡常用版（`detailed=False`）呈現，將 `/help tts` 精簡約 66%（1,088 → 371 字元），置頂常用入口（如 `/voice panel`）並隱藏管理員／擁有者指令牆。
  - `HelpView` 新增 `📖 展開詳細指令` ↔ `⚡ 切回精簡常用` 切換按鈕，`/help` 斜線指令新增選填中英雙語布林參數 `detailed`，保留直接呼叫建構函式之向後相容性。
- **文件與版本號對齊**：`pyproject.toml`、`core/config.py`、`README.md`、`docs/COMMANDS.md` 同步升級至 `v2.7.2`；全套件於預設與獨立模式皆通過 247 項單元測試。

---

## [v2.7.1] - 2026-12-15

- 改善知識庫自動檢索的短問句排序，優先提供與專名、機制或劇情相關的條目。
- 依問題類型調整檢索篇幅，先精簡延伸連結與背景資料，保留核心證據、來源及防幻覺規則。

---

## [v2.7.0] - 2026-12-15

本次更新完成 **全模組 19 組 `/` 斜線指令遷移與中英雙語在地化**、**`/help` 視覺排版重構**、**原生 Discord Reply 與防重入對話協調器重構**、**多後端 OpenAI 相容 LLM 與每模型參數檔熱切換**、**社群比賽計分排行與 AI 讀分審核系統**、**知識庫 SQLite FTS5 / BM25 混合檢索**，以及 **多頻道綁定／週期提醒／遙測統計／日語每日推播** 等重大功能升級：

### 🌟 重點新功能與升級

* **⚡ 全模組 19 組 `/` 斜線指令、中英雙語在地化與隱私分級**（[cogs/slash/](cogs/slash/)、[cogs/slash_cog.py](cogs/slash_cog.py)、[cogs/slash/i18n.py](cogs/slash/i18n.py)、[core/config.py](core/config.py)）
  * **統一斜線指令介面與雙語翻譯**：透過 `SlashCog` 與 `BotCommandTranslator`（`_T(en, zh)`）提供英文預設與繁／簡體中文雙語斜線指令介面，並支援開機自動同步 `AUTO_SYNC_SLASH_COMMANDS`。
  * **舊 `!` 前綴退場引導與隱私分級**：提供 `DISABLE_PREFIX_COMMANDS` 開關，輸入舊 `!` 前綴時引導改用 `/` 斜線指令；私密類型指令（如 `/todo`、`/feedback`、`/voice clone_submit` 等）全面採用 Ephemeral 回覆，僅操作者自己可見。
* **📖 `/help` 互動排版與分類卡片視覺重構**（[core/help_embeds.py](core/help_embeds.py)、[cogs/help_views.py](cogs/help_views.py)）
  * **卡片視覺優化**：`build_help_overview_embed`、`build_help_topic_embed` 與 `HelpView` 改為單欄防折行總覽、統一 `🔒`（私密）／`👁️`（公開）標記與一致頁尾，移除密集括號牆，並拆分管理員／擁有者區塊與 `/tts`／`/voice` 說明區塊。
* **💬 原生 Discord Reply 回覆、多使用者獨立回覆與防重入協調器重構**（[core/chat/](core/chat/)、[core/chat_pipeline.py](core/chat_pipeline.py)）
  * **對話管線模組化**：將 `core/chat_pipeline.py` 拆為 `coordinator.py`（`ChannelTurnCoordinator` 防重入與多使用者合併協調）、`dispatch.py`（`build_reply_send_kwargs`、`build_safe_reply_reference` 原生 Reply 派送）、`history.py`、`prompts.py` 與 `cards.py`，支援多使用者獨立回覆與完整回覆鏈上下文。
* **🔌 多後端 OpenAI 相容 LLM 與每模型參數檔熱切換**（[core/openai_adapter.py](core/openai_adapter.py)、[core/llm_profiles.py](core/llm_profiles.py)、[data/llm_profiles.example.json](data/llm_profiles.example.json)）
  * **本地／第三方後端支援**：新增非同步 `OpenAI-compatible` 轉接層（支援訊息／工具呼叫轉換、`<think>` 標籤過濾與自訂 `base_url`）與 `ModelProfile` 每模型參數檔（`temperature`、`top_p`、`reasoning_effort`、多模態能力旗標等），支援純本地免 Gemini API Key 啟動，並可透過 `/admin model_use` 與 `/admin model_profile` 即時切換。
* **🏆 社群比賽計分排行與 AI 讀分審核系統**（[engines/tournament_engine.py](engines/tournament_engine.py)、[cogs/tournament_cog.py](cogs/tournament_cog.py)、[cogs/tournament_views.py](cogs/tournament_views.py)）
  * **隊伍投稿、AI 視覺讀分與即時排行**：支援 4 人固定隊伍投稿截圖／影片，由 AI 自動視覺讀分並產生持久化審核卡（`TournamentReviewView`、`TournamentEditScoreModal`、`TournamentRejectModal`），提供防跨隊鎖定、`/rank` 40 萬達標線即時排行（`TournamentLeaderboardView`）與 `/tourney` 建賽／補掃描／開獎匯出流程。
* **🔍 知識庫 SQLite FTS5 / BM25 混合檢索與語境導覽連結排序**（[engines/game_wiki/fts.py](engines/game_wiki/fts.py)、[engines/game_wiki/rag.py](engines/game_wiki/rag.py)、[engines/game_wiki/search.py](engines/game_wiki/search.py)）
  * **混合檢索與語境排序**：新增記憶體內 SQLite FTS5 / BM25 索引（`tokenize_for_fts`、`query_fts_scores`），依中／英／韓文字集邊界精準斷詞；結合難度、韓服、影片與分數語境進行優先排序，並擴大檢索導覽連結上限。
* **📅 多頻道綁定 `/channel`、週期提醒 `/remind every`、遙測統計 `/admin stats` 與日語每日推播**（[cogs/reminder_views.py](cogs/reminder_views.py)、[engines/flashcard_daily.py](engines/flashcard_daily.py)）
  * **頻道、提醒與共學循環強化**：支援多頻道綁定與風格設定（`/channel`）、`daily`／`weekdays`／`weekly`／`monthly` 及定時區間週期提醒（`/remind every` 與 `cogs/reminder_views.py`）、`/admin stats` 運行遙測統計，以及 `DAILY_JP_LESSONS`（N5–N3 單字文法）日語每日推播與對話生詞擷取。
* **🧪 工程品質與測試驗證**（[pyproject.toml](pyproject.toml)、[.github/workflows/ci.yml](.github/workflows/ci.yml)、[docs/COMMANDS.md](docs/COMMANDS.md)）
  * **CI 規範與雙模式測試驗證**：新增 `pyproject.toml`（設定 `version = "2.7.0"` 與 Ruff 規則）與 GitHub Actions CI 工作流程（`py_compile`、`ruff check`、預設與 `GAME_WIKI_DIR=""` 獨立模式單元測試），於雙模式下均通過 **243 項單元測試**；並確認 `docs/COMMANDS.md` 維持 `< 2000` 字元（1,759 字元）。

---

## [v2.6.0] - 2026-12-06

本次更新完成 **雙層長期記憶系統升級**、**長對話上下文視窗與滾動摘要（Scheme A/B/C/D）**、**全功能黑名單 `!blacklist` 機制**，以及 **Discord 底層實作細節隔離與擁有者專用 Ephemeral 卡片**：

### 🌟 重點新功能與升級

* **🧠 雙層長期記憶架構與衝突處理 (`assistant_db.py` / `assistant_tools.py` / `chat_pipeline.py`)**
  * **個人專屬 × 群組共用分層**：個人長期記憶（`personal`，每名成員上限 `20` 筆）僅限本人檢視／編輯／刪除及套用對本人有效之無害互動偏好；群組共用記憶（`shared`，總上限 `40` 筆）開放全體群組成員自由共同維護、編輯與刪除。
  * **個人偏好前置置頂與安全隔離**：對話管線在每回合系統指令頂端優先掛載當前發言者的個人長期記憶與風格偏好，並由 [engines/safety_guardrail.py](engines/safety_guardrail.py) 阻絕越獄／系統設定洩漏寫入，不跨帳號污染其他成員。
* **🧭 上下文記憶升級：滑動視窗、滾動摘要與 `!reset` 防誤觸**（[core/context_summary.py](core/context_summary.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)）
  * **四軌上下文強化 (A/B/C/D)**：新增獨立滾動對話摘要（`ENABLE_ROLLING_SUMMARY`、`SLIDING_WINDOW_LIMIT`、`THREAD_WINDOW_LIMIT`）、回覆鏈遞迴追蹤強化、`!reset undo`／`!unreset`（`!復原記憶`）復原重設標記，以及 `!context [clear]` 查詢／管理目前頻道與討論串上下文狀態；記憶寫入不再造成上下文歸零，歷史過濾嚴格區分雙頻道鏡像轉發卡與系統指令面板。
* **🚫 全機器人黑名單與互動視圖防護 (`!blacklist`)**（[core/access_control.py](core/access_control.py)、[bot.py](bot.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)）
  * **全域四層靜默攔截**：新增 `bot_blacklist` 資料表與執行緒安全 O(1) 快取，支援單伺服器與擁有者專用全服（`global`）封鎖（擁有者永遠免疫）；透過 `on_message`、`@bot.check`、`on_command_error` 與全體 `GuardedView` 互動視圖，靜默阻斷黑名單成員的文字對話、語音代說、指令與按鈕互動。
* **🔒 Discord 底層實作細節隱藏與擁有者私人卡片**（[core/owner_views.py](core/owner_views.py)、[cogs/setup_cog.py](cogs/setup_cog.py)、[cogs/tts/admin_commands.py](cogs/tts/admin_commands.py)、[cogs/wiki_views.py](cogs/wiki_views.py)、[cogs/flashcard_cog.py](cogs/flashcard_cog.py)、[cogs/rpg_cog.py](cogs/rpg_cog.py)）
  * **公開頻道無實作外洩**：`!reload`、`!models`、`!setup`、`!context`、`!tts status/preload/keepalive/unload/reloadvoices`、`!wiki pending`、`!card import`、`!lore import` 在群組頻道皆不再揭露 `.env`、檔名、模型名稱、GPU/VRAM、視窗常數或內部檔案路徑；機器人擁有者於群組可透過 `OwnerOnlyDetailView` 按鈕以 **Ephemeral 私人卡片（僅自己可見）** 檢視／操作完整資訊，於擁有者私訊則直接展開。
* **✅ 測試與文件同步**
  * 新增 [tests/test_memory_and_context_upgrades.py](tests/test_memory_and_context_upgrades.py) 與 [tests/test_blacklist_and_privacy.py](tests/test_blacklist_and_privacy.py)，全套件於 `GAME_WIKI_DIR=""` 與外部私有包掛載模式下皆通過 **182 項單元測試**。

---

## [v2.5.0] - 2026-12-06

本次更新完成 **外部知識包架構全面解耦（External Wiki Pack Architecture）** 與 **Route A 來源歸屬策展圖庫引用／Discord 原生轉發機制**：

### 🌟 重點新功能與升級

* **📦 外部知識包解耦架構 (`GAME_WIKI_DIR` / `data/wiki_dir.local` / `pack.py`)**
  * **引擎模組化與動態熱重載**（[engines/game_wiki/pack.py](engines/game_wiki/pack.py)、[core/config.py](core/config.py)、[core/chat_pipeline.py](core/chat_pipeline.py)、[AGENTS.md](AGENTS.md)）：將知識庫設定、領域詞彙、系統提示規則與選用掛鉤從公開程式本體抽離；本機可透過 `GAME_WIKI_DIR` 或 gitignored 指標檔 `data/wiki_dir.local` 動態掛載獨立私有知識庫，公開倉庫僅保留中立示範包 [data/game_wiki_example/](data/game_wiki_example/)，並自動熱重載外部 `wiki_pack.json`、`prompt_rules.md` 與 `pack_hooks.py`。
  * **工具與介面去特定化**（[engines/assistant_tools.py](engines/assistant_tools.py)、[cogs/wiki_cog.py](cogs/wiki_cog.py)、[cogs/wiki_views.py](cogs/wiki_views.py)、[cogs/setup_cog.py](cogs/setup_cog.py)、[engines/safety_guardrail.py](engines/safety_guardrail.py)）：通用查詢別名整理為 `!wiki` / `!圖鑑` / `!黑話`，並同步清理 `AGENTS.md`、說明文件與公開測試中對特定遊戲私有資料的相依性。
* **🖼️ Route A 來源歸屬策展圖庫與 Discord 原生轉發 (`media.py` / `send_game_wiki_image`)**
  * **強制出處檢核與跨伺服器隱私防護**（[engines/game_wiki/media.py](engines/game_wiki/media.py)、[core/chat_pipeline.py](core/chat_pipeline.py)、[engines/assistant_tools.py](engines/assistant_tools.py)）：新增 `load_image_catalog()`、`validate_image_item()` 與 `dispatch_wiki_images()`，並掛載 `send_game_wiki_image(query)` 工具；同伺服器優先發送出處 Embed 並以 `discord.MessageReference(..., type=discord.MessageReferenceType.forward)` 原生轉發（失敗時優雅降級為純連結出處卡），跨伺服器僅提供出處連結卡、絕不跨服重傳原圖；雙頻道日語模式下圖片僅派送至主頻道，不干擾 `[JP]`/`[ZH]` 與 TTS 朗讀。
  * **`!wiki` 互動式引用按鈕**（[cogs/wiki_views.py](cogs/wiki_views.py)）：於 `WikiSearchView` 新增 `🖼️ 引用攻略圖 (N)` 按鈕與 `WikiImagePickerView` 多圖下拉選單（先 `defer(ephemeral=True)` 再派送至頻道並於私人提示確認）。
* **🔗 1 對 1 連結歸屬防呆**
  * 於 [engines/game_wiki/rag.py](engines/game_wiki/rag.py) 與提示詞介面強化「單一作者／單一標題 ↔ 單一網址」一對一綁定提示，防止多筆攻略或翻譯影片網址被誤併。
* **✅ 測試與驗證**
  * 新增 [tests/test_wiki_images_and_packs.py](tests/test_wiki_images_and_packs.py)，全套件於 **獨立無外掛包模式 (`GAME_WIKI_DIR=""`)** 與 **外部私有包掛載模式** 均實測通過 **165 項單元與回歸測試**。

---

## [v2.4.1] - 2026-12-03

本次更新聚焦於 **《殭屍學園》Wiki Phase 6《Reboot（重製版）》專區正式擴充入庫**、**12/02 Naver Cafe 每日增量更新**與 **知識庫健康度修復**：

### 🌟 重點更新內容

* **🔄 《Reboot（重製版）》系統／職業／破滅的裂隙／速刷與頭目攻略專檔入庫（29 卡）**
  * **全新專區知識庫**（[data/game_wiki/reboot_mode.md](data/game_wiki/reboot_mode.md) `29` 卡，連同 [data/game_wiki/reboot_story.md](data/game_wiki/reboot_story.md) `6` 卡合計 `35` 卡）：完整彙整 Namuwiki、Naver Cafe 官方公告與攻略、Notion 繁中翻譯對照、Discord 7 頻道繁中實戰精華與 FB 社團攻略等 6 份原文歸檔，涵蓋重啟成長／專武系統、`Heroes` 原創職業機制（鎖定台灣玩家通稱 `球棒`／`綠弓`／`拖鞋`）、《破滅的裂隙》季賽與礦團／強化券速刷（鎖定 `速刷票・刷票`），以及進擊 Act 1–3／Heroes Act 1 頭目打法；全數通過兩輪獨立引用稽核與無 `--force` `promote` 入庫。
* **📅 2026-12-02 Naver Cafe 每日增量更新與實測勘誤**
  * **9 週年魔法高校 & 聖誕活動補遺**（[data/game_wiki/anniv9_magic_high.md](data/game_wiki/anniv9_magic_high.md) 擴充至 `23` 卡、[data/game_wiki/christmas_events.md](data/game_wiki/christmas_events.md) 更新 `16` 卡）：釐清 `고대 괴수의 힘` 增幅機制、`드래곤 하트 조각` 進度鏈與黑龍通關取得，並補齊刻印後 `60사이클` 實戰計時、出入口共享地城秒退與《聖誕快車 2》生板／照相館互動規則。
* **🩹 知識庫健康度修復與譯名對齊**
  * **關聯修復與譯名統一**（[data/game_wiki/slang.md](data/game_wiki/slang.md)、[data/game_wiki/reboot_story.md](data/game_wiki/reboot_story.md)）：移除 `slang.md` 失效關聯 ID `slang_level_req`，並將重啟劇情中的機械手臂角色稱呼統一對齊為 `藍拳頭／金屬拳頭`。
* **📚 文件同步與測試驗證**
  * **文件與測試更新**（[AGENTS.md](AGENTS.md)、[docs/WIKI_IMPLEMENTATION_PLAN.md](docs/WIKI_IMPLEMENTATION_PLAN.md)、[tests/test_core_pipeline_and_cogs.py](tests/test_core_pipeline_and_cogs.py)）：同步知識庫檔案清單與 Phase 6 完成進度，並修正 `WikiSearchView` 展開全文分頁測試改為選取結果中的多頁長條目（因搜尋「椅子」時新入庫的 `reboot_role_chair_medic` 微知識卡正確躍升第 1 名）；正式知識庫累計 `338` 筆條目（`0` 錯誤、`0` 警告），全套件實測通過 **160 項單元與回歸測試**。

---

## [v2.4.0] - 2026-12-02

本次更新為全方位功能與體驗大改版：完成 **Wiki Pending 待審佇列與 Git 風格 Diff 審查流程**、**F5-TTS 日文繞過／數字口語正規化／短句防吞字三合一修復**、**《殭屍學園》劇情總覽 RAG 修復、台韓譯名口徑分離與世界觀／Division／Reboot 主線故事補完（42 卡）**、**`!help` 精簡重構與互動選單**，以及 **Gemma 4 高可用末段備援整合**，並全數結案雙伺服器 6 筆使用者回饋。

### 🌟 重點新功能與升級

* **📥 Wiki Pending 待審佇列、按鈕編輯表單與 Git 風格 Diff**
  * **待審佇列與統一 Diff 引擎**（[engines/game_wiki/staging.py](engines/game_wiki/staging.py)、[engines/game_wiki/__init__.py](engines/game_wiki/__init__.py)、[engines/game_wiki_engine.py](engines/game_wiki_engine.py)、[bot.py](bot.py)）：新增 `wiki_pending_submissions` SQLite 資料表、`generate_wiki_unified_diff()`（支援長行切句比對）、投稿 CRUD 與核准後自動寫入/替換 `community_contributions.md`；新增 [scripts/export_wiki_pending.py](scripts/export_wiki_pending.py) 供離線匯出待審內容。
  * **按鈕勘誤 Modal 與管理員審核面板**（[cogs/wiki_views.py](cogs/wiki_views.py)、[cogs/wiki_cog.py](cogs/wiki_cog.py)、[core/config.py](core/config.py)、[.env.example](.env.example)、[.env.community.example](.env.community.example)、[.env.starter.example](.env.starter.example)）：新增 `WIKI_REQUIRE_APPROVAL=true` 與 `!wiki pending [approve|reject|resolve]`；詞條卡片新增 `📝 建議修改 / 勘誤`、總覽新增 `➕ 投稿新詞條` 表單與 `.diff` 檢視/下載；移除情侶模式管理權限繞過，統一要求管理員身分核准。
* **🎙️ F5-TTS 三合一修復與日文頻道標準語音強制**
  * **日文頻道／假名優先繞過 F5**（[engines/tts/synthesizer.py](engines/tts/synthesizer.py)、[engines/tts/text_processor.py](engines/tts/text_processor.py)、[cogs/tts/pipeline.py](cogs/tts/pipeline.py)、[cogs/tts_cog.py](cogs/tts_cog.py)、[cogs/tts/views.py](cogs/tts/views.py)、[cogs/tts/voice_settings.py](cogs/tts/voice_settings.py)）：新增 `contains_japanese_kana()` 與 `force_japanese` 快取隔離旗標，日文頻道及日語假名片段優先改用標準 `ja-JP-*` 語音而不進 F5，並將 `!voice bot jp` 與日語聲線選單鎖定為標準日語聲線，同時保留中混日段落中後續中文詞彙的 F5 聲線。
  * **中文數字正規化與短句防吞字**（[engines/tts/text_processor.py](engines/tts/text_processor.py)、[services/tts_server.py](services/tts_server.py)）：新增 `normalize_chinese_numbers_for_f5()` 與 `prepare_text_for_f5()`，將中文語境百分比、時間、年份、小數、量詞 `2`（轉 `兩`）與整數轉為中文讀音（保留 `EP2`、`S1`、`v2.3` 與純英文縮寫）；TTS 伺服端同步補上標點定錨、短句 `fix_duration`、自適應 `nfe_step >= 32` 與溫和尾段靜音裁切。
* **🧟 《殭屍學園》劇情總覽 RAG 修復、台韓譯名分離與主線補完（42 卡）**
  * **劇情總覽檢索修復與防幻覺護欄**（[engines/game_wiki/constants.py](engines/game_wiki/constants.py)、[engines/game_wiki/search.py](engines/game_wiki/search.py)、[engines/game_wiki/nlp.py](engines/game_wiki/nlp.py)、[prompts/general_prompt_community.txt](prompts/general_prompt_community.txt)、[engines/assistant_tools.py](engines/assistant_tools.py)）：將泛詞 `"殭屍"` 移入停用過濾避免誤擊進擊模式轉向速查、強化 8+1 主線系列總覽優先權與「主線 vs AU」降權隔離、擴充「重啟／進擊／Heroes」查詢座標，並於提示詞明訂禁編未收錄劇情的誠實止步原則。
  * **台服官方譯名 vs 韓服中文圈社群譯名口徑分離**（[engines/game_wiki/loader.py](engines/game_wiki/loader.py)、[engines/game_wiki/rag.py](engines/game_wiki/rag.py)）：分離並標記 `🇹🇼 台服官方譯名`（或 `暫無收錄台服官方譯名`）與 `🇰🇷 韓服中文圈／社群譯名`（支援 YAML V2.2 `name_tw`／`name_kr_cn`），避免跨服譯名混淆。
  * **主線劇情與世界觀詞條補完**（[data/game_wiki/worldview_and_main_story.md](data/game_wiki/worldview_and_main_story.md) `32` 卡、[data/game_wiki/division_story.md](data/game_wiki/division_story.md) `4` 卡、[data/game_wiki/reboot_story.md](data/game_wiki/reboot_story.md) `6` 卡）：補齊世界觀與經典／像素／英雄／Apocalypse／Division／2025 Reboot 主線條目，全數通過獨立引用稽核與 `wiki_linter` 檢查（`errors=0, warnings=0`）。
* **📖 `!help` 精簡重構與互動選單 `HelpView`**
  * **精簡總覽與分類下拉選單**（[core/help_embeds.py](core/help_embeds.py)、[cogs/help_views.py](cogs/help_views.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)、[docs/COMMANDS.md](docs/COMMANDS.md)）：`!help` 總覽精簡為多欄排版（`< 1000` 字），將管理指令收納至專屬分類頁並新增互動分類下拉選單與 `🏠 返回總覽` 按鈕；補齊桌遊、日語與工具詳細頁並同步精簡 `docs/COMMANDS.md` 至 1988 字。
* **🧠 Gemma 4 高可用末段備援整合**
  * **末段模型適配與容錯保護**（[core/llm_client.py](core/llm_client.py)、[core/config.py](core/config.py)、[cogs/setup_cog.py](cogs/setup_cog.py)、[.env.example](.env.example)、[.env.community.example](.env.community.example)、[.env.starter.example](.env.starter.example)）：將 `gemma-4-26b-a4b-it` 與 `gemma-4-31b-it` 納入 `DEFAULT_FALLBACK_MODELS` 與 `FLASH_LITE_PRESET_MODELS` 末段備援；支援 `gemma-4*` 自動映射 `thinking_level="minimal"`、遇到音訊或影片輸入自動跳過不支援模型，並為 `503`／逾時錯誤新增 30 秒冷卻避讓。
* **✅ 測試與驗證**
  * 新增 [tests/test_wiki_pending_and_diff.py](tests/test_wiki_pending_and_diff.py) 與 [tests/test_help_ui.py](tests/test_help_ui.py)，全套件實測通過 **160 項單元與回歸測試**，且雙伺服器 6 筆使用者回饋全數標記完成。

---

## [v2.3.1] - 2026-11-27

本次更新為 Discord 介面體驗優化：全面導入 **動態伺服器機器人名稱（`guild.me.display_name`）**，讓桌遊對戰、語音設定、`!help` 與互動小遊戲自然以機器人在各伺服器的實際暱稱稱呼本體。

### 🌟 重點新功能與升級

* **🏷️ 動態伺服器機器人名稱（`guild.me.display_name`）**
  * **共用名稱解析工具**（[core/config.py](core/config.py)）：新增 `resolve_bot_display_name()`，依序解析伺服器暱稱（`guild.me.display_name`）➔ 全域顯示名稱（`bot.user.display_name`）➔ 實例設定名稱（`bot_instance_name`）➔ 預設詞，內建長度上限防截斷保護。
  * **桌遊大廳與對戰介面**（[engines/boardgame_engine.py](engines/boardgame_engine.py)、[cogs/boardgame_views.py](cogs/boardgame_views.py)、[cogs/boardgame_cog.py](cogs/boardgame_cog.py)、[engines/assistant_tools.py](engines/assistant_tools.py)）：大廳對手模式選單（`與 <暱稱> 對戰（會陪聊互動 🧠）`）、等待中快速切換按鈕（`改與 <暱稱> 對戰`）、對局卡片標題、對手名稱（`p2_name`）、自然語言開局與操作提示全面自動套用伺服器暱稱。
  * **語音設定、指令說明與《80億分之1》**（[cogs/tts/views.py](cogs/tts/views.py)、[cogs/tts/voice_settings.py](cogs/tts/voice_settings.py)、[cogs/tts/admin_commands.py](cogs/tts/admin_commands.py)、[core/help_embeds.py](core/help_embeds.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)、[cogs/lifesim_cog.py](cogs/lifesim_cog.py)）：`!voice bot` / `!botvoice` 選單與試聽按鈕、`!tts status` 機器人語音設定行、`!help` 總覽標題與《80億分之1》自由行動提示皆動態顯示機器人在該伺服器的暱稱。
* **✅ 測試與驗證**
  * 全套件實測通過 **142 項單元與回歸測試**（含新增 [tests/test_config_and_flags.py](tests/test_config_and_flags.py) `test_resolve_bot_display_name`、[tests/test_boardgames.py](tests/test_boardgames.py) `test_bot_display_name_in_boardgames_and_lobby`，以及 [tests/test_tts_engine_and_cog.py](tests/test_tts_engine_and_cog.py) 動態暱稱測試）。

---

## [v2.3.0] - 2026-11-27

本次更新新增 **語音代說個人不讀字開關**、強化 **`!voice` 面板專屬聲線說明**、推動 **Discord 使用者介面去技術化與技術細節隱藏**，並完成 **《殭屍學園》Wiki Phase 4 Wave 4 全量引用取證稽核與勘誤**。

### 🌟 重點新功能與升級

* **🔇 語音代說個人不讀字開關 & `!voice` 面板強化**
  * **個人靜音代說開關**（[engines/tts/storage.py](engines/tts/storage.py)、[cogs/tts_cog.py](cogs/tts_cog.py)、[cogs/tts/views.py](cogs/tts/views.py)、[cogs/tts/voice_settings.py](cogs/tts/voice_settings.py)、[cogs/tts/admin_commands.py](cogs/tts/admin_commands.py)）：於 `tts_user_prefs` 新增 `proxy_muted` 欄位（支援舊資料庫自動 `ALTER TABLE` 平滑遷移）；所有成員可透過 `!voice` 面板 **`🔇 不要朗讀我的文字`／`🔊 恢復朗讀我的文字`** 按鈕，或 `!voice off/on/toggle`、`!tts mute/unmute` 隨時開關個人自動朗讀，不影響其他群友、明確 `!say` 或 AI 對話。
  * **`!voice` 面板動態加入 `!voiceclone` 說明**：依 `ENABLE_USER_VOICE_CLONE` 與審核模式自動顯示對應的專屬語音克隆教學或聯絡說明，並同步更新 `!voice list` 頁尾導引。
* **✨ Discord 使用者介面去技術化與技術細節隱藏**
  * 全面整理一般成員可見的語音面板、桌遊大廳、《80億分之1》、Wiki、RPG、`!feedback` 詳情頁、`!help` 面板與 [docs/COMMANDS.md](docs/COMMANDS.md)，隱藏底層實作與工程名詞（`Edge-TTS`、`F5-TTS`、`0 顯存/VRAM`、`0-Token`、`Gemini LLM`、`Python/SQLite`、`SRS`、`Token`、`ai_tool`、`熱修補/軟屏蔽` 等），改為更自然生活化的產品文案（同時完整保留擁有者專屬 `!setup` / `!models` / `!tts status` 診斷資訊與既有指令相容別名）。
  * 於 4 份系統提示詞（[prompts/general_prompt_community.txt](prompts/general_prompt_community.txt)、[prompts/general_prompt_starter.txt](prompts/general_prompt_starter.txt)、[prompts/general_prompt.txt](prompts/general_prompt.txt)、[prompts/system_prompt.txt](prompts/system_prompt.txt)）新增「**隱藏底層技術細節**」原則，要求機器人對話不暴露模型名稱、檢索與資料庫實作細節。
* **🧟 《殭屍學園》Wiki Phase 4 Wave 4 全量引用取證稽核與勘誤（`62` 卡）**
  * 完成 Phase 4 全數 `62` 張微知識卡（[data/game_wiki/cafe_namu_glossary.md](data/game_wiki/cafe_namu_glossary.md) `26` 卡、[data/game_wiki/anniv9_magic_high.md](data/game_wiki/anniv9_magic_high.md) `20` 卡、[data/game_wiki/christmas_events.md](data/game_wiki/christmas_events.md) `16` 卡）之「正文 ↔ 原文佐證 ↔ 貼文時間戳」取證勘誤、`resource_links` 導覽連結品質過濾與 11/26 深夜開服實況對照。
  * 於 [docs/WIKI_IMPLEMENTATION_PLAN.md](docs/WIKI_IMPLEMENTATION_PLAN.md) 增訂永久防幻覺稽核鐵律（零臆測與引用核實、禁止矯枉過正／反推肯定、導覽連結品質篩選門檻）。
* **✅ 測試與驗證**
  * 全套件實測通過 **140 項單元與回歸測試**，且全數更新之 Wiki 檔案通過 `wiki_linter` 檢查（`errors=0, warnings=0, unresolved_reviews=0`）。

---

## [v2.2.0] - 2026-11-26

本次更新新增 **非即時使用者回饋與建議信箱系統**、補強 **社群版問答專業友善語氣規則**，並收錄 **《殭屍學園》Wiki Phase 4.4（Wave 3 速刷攻略與 11/26 開服補遺）**。

### 🌟 重點新功能與升級

* **📮 非即時使用者回饋與建議系統（`!feedback` / `!建議` ＋ 自然語言自動收錄）**
  * **隔離式 SQLite 回饋庫**（[engines/assistant_db.py](engines/assistant_db.py)）：新增獨立 `feedback_reports` 資料表，**永不注入聊天 System Prompt**，支援 5 分類自動推斷（`wiki`/`bug`/`feature`/`ux`/`other`）、10 分鐘去重與冷卻保護。
  * **口語自然收錄＋現場脈絡擷取**（[engines/assistant_tools.py](engines/assistant_tools.py)、[core/chat_pipeline.py](core/chat_pipeline.py)）：新增 `submit_user_feedback` 工具，當使用者指出錯誤或提出明確建議（如「建議...」、「希望...」）時自動收錄並附帶被回覆訊息脈絡。
  * **公開匿名看板與離線匯出**（[cogs/feedback_views.py](cogs/feedback_views.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)、[scripts/export_feedback.py](scripts/export_feedback.py)）：`!feedback list`／`view` 全群公開可查、`done`/`triage`/`close`/`reopen`/`export`/`del` 由管理員／擁有者控管；全程隱藏回報者身分並套用 `AllowedMentions.none()` 不提及回報者。同步更新 4 份提示詞、`!help`、[README.md](README.md) 與 [docs/COMMANDS.md](docs/COMMANDS.md)。
* **🤝 社群版問答與互助專業友善語氣規則**
  * 更新 [prompts/general_prompt_community.txt](prompts/general_prompt_community.txt)，於最高優先層級明確規範「使用者詢問訊息或群內有人幫忙回答問題時，立即切換為專業友善的工具人語氣，嚴禁嘲諷」。
* **🧟 《殭屍學園》Wiki Phase 4.4（Wave 3 速刷攻略與 11/26 開服補遺，新增 `11` 卡，全庫達 `153` 張）**
  * [data/game_wiki/anniv9_magic_high.md](data/game_wiki/anniv9_magic_high.md)（`15` ➔ `20` 卡）：補齊 2026-11-26《龍與魔法師的約定》開服補遺（延長維護、劇情跳過、黑龍撒母爾通關獎勵）、魔力券總量（日誌 130 張）與首日避雷／速通路線。
  * [data/game_wiki/christmas_events.md](data/game_wiki/christmas_events.md)（`10` ➔ `16` 卡）：補齊《聖誕快車 2》26 關變體／24 公仔配方、2026 前夜祭 100 公仔速刷與歷代聖誕新舊 `코노` 刷幣對照。
  * 同步更新 [docs/WIKI_IMPLEMENTATION_PLAN.md](docs/WIKI_IMPLEMENTATION_PLAN.md) 速刷覆核規範與 Phase 4.4 進度。
* **✅ 測試與驗證**
  * 全套件實測通過 **139 項單元與回歸測試**，並通過 `wiki_linter` 結構／連結檢查。

---

## [v2.1.0] - 2026-11-26

本次更新涵蓋 **Flash / Gemini 4 Hydrogen 高峰備援模型輪替與 404 冷卻避讓**，以及 **《殭屍學園》知識庫 Phase 4 擴充（Schema V2.1 多連結導覽、Cafe 用語集、9 週年《魔法高中》、聖誕節活動）**。

### 🌟 重點新功能與升級

* **⚡ Flash / Gemini 4 Hydrogen 高峰備援輪替與 404 冷卻避讓**
  * **預設模型輪替鏈升級**（[core/config.py](core/config.py)、`.env*.example`）：維持 `gemini-flash-lite-latest` 與多代 Flash-Lite 優先，遇尖峰限流（429）時自動接續備援 `gemini-flash-latest`、`gemini-3.8-flash`、`gemini-4-hydrogen`、`gemini-2.5-flash`，並於全鏈限流後回落 `FINAL_FALLBACK_MODEL` 保底。
  * **404 自動冷卻避讓**（[core/llm_client.py](core/llm_client.py)）：新增 `_is_not_found_error()` 與 `not_found_cooldown_seconds=600`（10 分鐘）冷卻機制，避免部分帳號尚未開通的模型每回合重複撞 `404 NOT_FOUND` 延遲。
  * **互動面板與診斷強化**（[cogs/setup_cog.py](cogs/setup_cog.py)、[cogs/assistant_cog.py](cogs/assistant_cog.py)）：`!setup` 模型分頁新增完整備援模型選單與 **`🪶 切換純 Flash-Lite 鏈`** 一鍵切換按鈕；`!models` 新增 `hydrogen` 與標準 Flash 可用模型及冷卻狀態檢視。
* **🧟 《殭屍學園》Wiki Phase 4 擴充與 Schema V2.1 多連結導覽**
  * **三大知識庫正式入庫（新增 `51` 張微知識卡，全庫達 `142` 張）**：
    * [data/game_wiki/cafe_namu_glossary.md](data/game_wiki/cafe_namu_glossary.md)（`26` 卡）：Cafe 攻略用語集補完（帳號／加倍／PVE／PVP 術語，對齊 Division 強化能力、APO 失物招領、Notion 成就與舊台服圖鑑）。
    * [data/game_wiki/anniv9_magic_high.md](data/game_wiki/anniv9_magic_high.md)（`15` 卡）：9 週年《魔法高中》歷年改版演進、9 大元素與魔杖 +-4 機制、副本與 Boss 攻略導覽。
    * [data/game_wiki/christmas_events.md](data/game_wiki/christmas_events.md)（`10` 卡）：2014～2026 聖誕節活動總覽、2025《聖誕工坊》與 2026 前夜祭復刻機制與刷幣效率。
  * **Schema V2.1 `resource_links` 多連結導覽與檢索強化**：升級 [engines/game_wiki/](engines/game_wiki/)（`loader.py`、`rag.py`、`community.py`、`nlp.py`、`constants.py`）、[cogs/wiki_views.py](cogs/wiki_views.py) Embed 多連結呈現、[prompts/general_prompt_community.txt](prompts/general_prompt_community.txt) 攻略導覽原則與 [scripts/wiki_linter.py](scripts/wiki_linter.py) 驗證規則；新增 `anniv9`／`christmas` 查詢座標鎖定與 `平行世界`／`活動` 目錄別名。
* **✅ 測試與驗證**
  * 全套件實測通過 **136 項單元與回歸測試**，並通過 `wiki_linter` 結構／連結檢查。

---

## [v2.0.0] - 2026-11-25

本次為全面升級大版本，涵蓋原生語音頻道 TTS 系統、F5-TTS 快取直讀與顯存策略、新手互動設定面板、四大娛樂／學習模組深度強化、資安防呆加固與模組化架構重構。

### 🌟 重點新功能與升級

* **🔊 語音頻道原生朗讀 & 聲線克隆（免外掛 HornBot）**
  * 內建免顯卡・0 VRAM **Edge-TTS 16 種台灣／中國／日本聲線**（`!join`、`!leave`、`!say`、`!voice`、`!botvoice`），支援個人與機器人分開設定語速與音高。
  * 整合可選配的本地 **F5-TTS 懶加載伺服器**（`services/tts_server.py`）與 `!voiceclone` 成員自助／審核克隆流程。
  * **F5-TTS 離線快取直讀 & GPU 常駐切換**：新增 `F5_OFFLINE_FIRST=true` 直接讀取本機 Hugging Face 快取略過連網檢查，支援 `F5_PRELOAD_ON_STARTUP` 啟動預載與 `F5_IDLE_UNLOAD_SECONDS=0` 顯存常駐不自動卸載（持久化於 `server_prefs.json`），並新增 `!tts preload` 與 `!tts keepalive [on|off|秒]` 即時控制。
* **⚙️ 新手免改 `.env` 的互動設定與健檢面板（`!setup` / `!setup check`）**
  * 僅限機器人擁有者使用，透過非機敏 SQLite 動態覆寫層（`bot_runtime_config`）支援熱切換 6 大功能與動態載入／卸載 Cog、Discord 原生 `ChannelSelect` 下拉綁定頻道、Flash-Lite 主模型切換，以及一鍵檢查 FFmpeg、頻道權限、Gemini API 與本地 F5-TTS 狀態。
* **🌍 《80億分之1 (1in8B)》深度升級（`!life` / `!play`）**
  * 拆分重構為 `engines/lifesim/` 套件，**預設維持 `⚡ 0-Token 深度本地版`**（亦可切換 `🎭 精華混合版` 或 `🧠 全程 AI 劇情版`）。
  * 實作 **78+ 條件與歷史大事件**、真實城鄉出生率（`urban_pct`）、15 種互不衝突先天特質、高風險抉擇機率擲骰檢定、關係網與每階段 5 種副行動（含 `✈️ 跨國移居` 成功解鎖第 2 國圖鑑）、`LifeSimCustomDecisionModal` 自訂決定彈窗、五維軌跡折線＋稱號紀念圖卡與 `!life top` 伺服器排行榜。
* **🗡️ TRPG 體驗升級（`!rpg` / `!sheet` / `!party`）**
  * 新增 Gemini `rpg_request_check` 工具，AI 遇危機時自動貼出 **`🎲 互動檢定按鈕`**，玩家點擊即由本機計算屬性加值＋專長熟練擲骰，並自動喚醒 DM 接續後續劇情。
  * 新增 `engines/rpg_renderer.py`，為 `!sheet` 與 `!party` 自動依世界觀（修仙、賽博、克蘇魯 CoC、奇幻）套色渲染視覺狀態圖卡。
* **🎙️ 日語口說跟讀回饋（`!shadow` / `!card`）**
  * 新增 3 MB / 30 秒音訊護欄（[core/media.py](core/media.py)），支援在日語共學頻道直接傳 Discord 原生語音訊息取得發音診斷，以及單字卡 `🎙️ 跟讀練習` 按鈕與 `!shadow` 指令的 0～100 分跟讀評測與標準發音試聽。
* **⚡ 全 Flash-Lite 模型輪替鏈 & 429 限流冷卻**
  * `core/llm_client.py` 採用純 Flash-Lite 輪替（`gemini-flash-lite-latest` ➔ `3.5` ➔ `3.1` ➔ `2.5` ➔ 保底回落 `FINAL_FALLBACK_MODEL`），內建 45 秒 429 冷卻避讓與跨世代 `GenerateContentConfig` 自適應調整，新增 `!models` 診斷指令。

### 🔒 資安防護與架構重構

* **資安與邊界修復**：修復棋盤模組 `NameError`、`.apkg` 路徑穿越與 Zip Bomb 防護、SSRF 重導向阻擋、YouTube/短影片時長 FAIL-CLOSED 與 `<untrusted_*>` 標籤隔離、F5-TTS 權杖驗證與綁定安全鎖、TTS 管線清理與全數 DB/PIL 動作 `asyncio.to_thread` 非同步卸載。
* **模組化套件架構**：拆解 `engines/tts/`、`cogs/tts/`、`engines/game_wiki/`、`engines/lifesim/` 與獨立 Views / `core/help_embeds.py` 維持 100% 門面相容；改版新手保母級設定教學與指令手冊。
* **完整測試覆蓋**：測試套件擴展至 **134 項測試全數通過**。

---

## [v1.x] - 歷史基礎版本摘要

* **Evolution Mode Wiki 與互動 UX**（`148fbef`）：《殭屍學園》進化感染百科雙階段 OCR＋LightRAG、互動分頁與勘誤熱修補。
* **桌遊大廳 & 《80億分之1》初版**（`edfce04`、`86278c0`、`9b4fef4`）：黑白棋／西洋棋／四子棋／五子棋與 197 國統計人生模擬初版。
* **TRPG 引擎 & 日語單字卡系統**（`f1e649b`、`fe0b481`、`67486b5`）：雙實例隔離架構、SRS 單字卡／Kotoba 搶答與多模組重構。
