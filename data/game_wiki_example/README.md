# 📚 範例遊戲／社群知識庫 (External Wiki Pack 範本)

本資料夾 `data/game_wiki_example/` 為 **DiscordGeminiBot** 內建的最小可執行知識庫範本，用於示範外部知識庫（Wiki Pack）的標準檔案結構與 YAML V2.2 條目格式。

當未掛載任何私人／外部知識庫時，機器人會安全回退讀取此範例包（不會包含任何特定遊戲的私人資料）。

---

## 📁 外部知識庫目錄結構

你可以建立一個獨立的 Git 私有／公開知識庫資料夾（例如 `../ZombieHighWiki` 或 `D:/MyGameWiki`），結構如下：

```text
MyWikiPack/
├── wiki_pack.json          # 知識庫顯示名稱、分類定義、領域觸發詞與 CRAG/OCR 設定
├── prompt_rules.md         # （選配）注入至系統提示詞的專屬領域規範與譯名鐵律
├── pack_hooks.py           # （選配）進階 Python 掛鉤（複合房名語法解析、座標消歧義等）
├── wiki/                   # 知識條目主目錄（亦支援直接放於根目錄）
│   ├── *.md                # YAML V2.2 格式條目檔（支援 mtime 自動熱重載）
│   ├── character_translations_tw.csv   # （選配）角色多語對照 CSV
│   └── community_contributions.md      # 由 !wiki add/import/replace 自動寫入與維護
├── image_catalog.json      # （選配）圖庫索引設定
└── images/                 # （選配）條目圖片資源目錄
```

---

## 🔌 如何掛載外部知識庫

支援以下兩種掛載方式（依優先順序）：

### 方式一：透過 `.env` 設定 `GAME_WIKI_DIR`（推薦）

在你的 `.env`（或 `.env.community`）中設定：

```env
ENABLE_GAME_WIKI=true
GAME_WIKI_DIR=../MyWikiPack
```

> 支援相對路徑（相對於 `DiscordGeminiBot` 專案根目錄）或絕對路徑（例如 `C:\Projects\ZombieHighWiki`）。

### 方式二：透過本機指標檔 `data/wiki_dir.local`（不進 Git）

若不想修改 `.env`，可在 `data/wiki_dir.local` 建立純文字檔（此檔案已被 `.gitignore` 忽略），於第一行寫入外部知識庫路徑：

```text
../MyWikiPack
```

---

## 🛠️ 條目格式檢查與測試

可使用專案內建的通用 Linter 工具檢查條目格式、字數上限與連結規範：

```powershell
.venv\Scripts\python.exe scripts/wiki_linter.py check data/game_wiki_example/wiki/sample_guide.md
```
