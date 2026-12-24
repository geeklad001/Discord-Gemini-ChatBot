# 依卡表檢核配點

知識包可用 `focus_entry_id(query_text, recent_context_text, ocr_extracted_text)` 指定單一正式條目。它只適合能明確辨識主題的請求。未命中時保留既有檢索，已被取代的資料與未審核社群筆記不能作為權威卡表。

`verified_answer(entry, query_text, recent_context_text, ocr_extracted_text)` 由 Python 根據正式資料產生可直接顯示的建議。傳回空字串時交由一般流程處理。面板保留使用的知識條目及其原文連結，無需為驗算呼叫第二個模型。
