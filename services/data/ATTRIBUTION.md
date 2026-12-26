# 教育部《國語辭典簡編本》離線發音詞典來源聲明

`moe_tw_lexicon.json.gz` 由 `scripts/build_moe_tw_lexicon.py` 自下列公開資料衍生建置，僅供本專案離線語音合成發音校正使用：

- **原始著作**：中華民國教育部《國語辭典簡編本》
- **開放資料集**：`g0v/moedict-data`（萌典專案）[`dict-concised.audio.json`](https://github.com/g0v/moedict-data/blob/master/dict-concised.audio.json)
- **授權條款**：創用 CC 姓名標示－禁止改作 3.0 臺灣授權條款（CC BY-ND 3.0 TW）
  - 原始教育部國語辭典資料依教育部授權條款開放；本專案於本機將注音標記轉換為 F5-TTS `vocab.txt` 相容之拼音差異索引，僅保留與預設前端（`pypinyin`）讀音不同之多字詞條，未對辭典釋義文字進行改作。
  - 若公開再散布，請依授權條款保留原始出處與授權聲明，或由使用者於本機自行執行 `scripts/build_moe_tw_lexicon.py` 重新產生。
