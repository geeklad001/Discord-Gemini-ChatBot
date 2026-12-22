"""Daily Japanese mini-lessons (N5-N3 vocab & grammar) and JP chat vocab candidate extractor."""

import re

DAILY_JP_LESSONS: tuple[dict, ...] = (
    {
        "kind": "單字",
        "level": "N5",
        "front": "木漏れ日",
        "reading": "こもれび",
        "meaning": "從樹葉縫隙灑落進來的陽光",
        "pattern": "名詞",
        "example_jp": "木漏れ日の中を歩くのがとても気持ちいいです。",
        "example_zh": "走在穿過樹葉縫隙的陽光中真是非常舒服。",
        "tip": "日語特有的浪漫自然詞彙，「木（こ）」＋「漏れ（もれ）」＋「日（び）」組合而成。",
    },
    {
        "kind": "文法",
        "level": "N5",
        "front": "〜てみる",
        "reading": "てみる",
        "meaning": "試著做某件事看看",
        "pattern": "動詞て形 ＋ みる",
        "example_jp": "この新しい抹茶ラテを飲んでみましょう。",
        "example_zh": "來喝喝看這杯新的抹茶拿鐵吧。",
        "tip": "表示「抱著嘗試看看的心情去做」，常用於推薦美食、去新景點或嘗試新事物。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "お疲れ様",
        "reading": "おつかれさま",
        "meaning": "辛苦了（對他人辛勞的慰問）",
        "pattern": "寒暄慣用語",
        "example_jp": "今日も一日お仕事お疲れ様でした。",
        "example_zh": "今天一整天的工作也辛苦你了。",
        "tip": "對同輩、朋友或平時對話用「お疲れ様（です）」，對長輩或正式場合通常加上「でした」。",
    },
    {
        "kind": "文法",
        "level": "N5",
        "front": "〜たばかり",
        "reading": "たばかり",
        "meaning": "剛剛才……（主觀覺得時間不久）",
        "pattern": "動詞た形 ＋ ばかり",
        "example_jp": "さっき昼ご飯を食べたばかりなので、まだお腹がいっぱいです。",
        "example_zh": "因為剛剛才吃過午飯，所以肚子還很飽。",
        "tip": "就算實際過了幾個月，只要說話者主觀覺得「才剛發生不久」，就能用「〜たばかり」。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "気分転換",
        "reading": "きぶんてんかん",
        "meaning": "轉換心情、散心",
        "pattern": "名詞 / する動詞",
        "example_jp": "疲れた時は、散歩して気分転換するのが一番です。",
        "example_zh": "累的時候，去散步轉換一下心情是最棒的。",
        "tip": "非常常用的生活詞，喝杯咖啡、聽音樂、出門走走都可以說是「気分転換」。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜てしまう",
        "reading": "てしまう",
        "meaning": "不小心……／徹底做完……",
        "pattern": "動詞て形 ＋ しまう（口語：〜ちゃう／〜じゃう）",
        "example_jp": "ケーキが美味しすぎて、全部食べてしまいました。",
        "example_zh": "蛋糕太好吃了，不小心全部吃光了。",
        "tip": "口語中常縮音為「〜ちゃう／〜じゃう」，如「食べちゃった（吃掉了）」。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "せっかく",
        "reading": "せっかく",
        "meaning": "難得、好不容易、特地",
        "pattern": "副詞",
        "example_jp": "せっかくの週末なのに、雨が降っていますね。",
        "example_zh": "明明是難得的週末，卻在下雨呢。",
        "tip": "常與「〜のに（卻）」、「〜から（既然）」搭配，強調機會珍貴不要浪費。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜かもしれない",
        "reading": "かもしれない",
        "meaning": "說不定……、也許……",
        "pattern": "普通形 ＋ かもしれない（口語：かも）",
        "example_jp": "午後は少し涼しくなるかもしれません。",
        "example_zh": "下午說不定會變得涼爽一點。",
        "tip": "跟朋友聊天時常直接簡略成「〜かも」，語氣自然又柔和。",
    },
    {
        "kind": "單字",
        "level": "N3",
        "front": "もったいない",
        "reading": "もったいない",
        "meaning": "好可惜、浪費、太過分了（受之有愧）",
        "pattern": "い形容詞",
        "example_jp": "まだ食べられるのに捨てるのはもったいないよ。",
        "example_zh": "明明還能吃卻丟掉太浪費了吧。",
        "tip": "除了「浪費食物/資源」，時間浪費掉或收到過於貴重的讚美時也能用。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜ようにする",
        "reading": "ようにする",
        "meaning": "盡量做到……、設法養成習慣",
        "pattern": "動詞辭書形／ない形 ＋ ようにする",
        "example_jp": "毎日少しずつ日本語を聞くようにしています。",
        "example_zh": "我盡量每天都聽一點日文。",
        "tip": "用「〜ようにしている」表示目前正在持續維持某個好習慣。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "のんびり",
        "reading": "のんびり",
        "meaning": "悠閒地、無憂無慮地",
        "pattern": "副詞 / する動詞",
        "example_jp": "休みの日は家でコーヒーを飲みながらのんびり過ごしたいです。",
        "example_zh": "放假日想在家一邊喝咖啡一邊悠閒度過。",
        "tip": "形容不趕時間、放慢步調的舒服狀態，非常適合聊天時使用。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜ておく",
        "reading": "ておく",
        "meaning": "事先做好……（為後續做準備）",
        "pattern": "動詞て形 ＋ おく（口語：〜とく）",
        "example_jp": "旅行の前にホテルを予約しておきます。",
        "example_zh": "在旅行之前先把飯店預約好。",
        "tip": "口語常說「予約しとく（先訂好）」、「買っとく（先買好）」。",
    },
    {
        "kind": "單字",
        "level": "N3",
        "front": "懐かしい",
        "reading": "なつかしい",
        "meaning": "懷念的、令人想起往事的",
        "pattern": "い形容詞",
        "example_jp": "この曲を聴くと、学生時代を思い出して懐かしい気持ちになります。",
        "example_zh": "一聽到這首歌，就會想起學生時代而感到懷念。",
        "tip": "看見老照片、小時候的零食或很久沒見的場景時，脫口說「懐かしい！」非常道地。",
    },
    {
        "kind": "文法",
        "level": "N3",
        "front": "〜おかげで",
        "reading": "おかげで",
        "meaning": "多虧了……（正向感謝的因果）",
        "pattern": "普通形（名詞の／な形容詞な）＋ おかげで",
        "example_jp": "みんなが応援してくれたおかげで、テストに合格できました。",
        "example_zh": "多虧大家的加油打氣，我才能通過考試。",
        "tip": "用於好事與感謝；相對地，造成壞結果時要改用「〜せいで（都怪……）」。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "約束",
        "reading": "やくそく",
        "meaning": "約定、承諾",
        "pattern": "名詞 / する動詞",
        "example_jp": "来週の土曜日、一緒に出かける約束をしました。",
        "example_zh": "約好了下週六一起出門。",
        "tip": "「約束を守る」是遵守約定；「約束を破る」則是違約、食言。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜ながら",
        "reading": "ながら",
        "meaning": "一邊……一邊……",
        "pattern": "動詞ます形去ます ＋ ながら",
        "example_jp": "音楽を聴きながら部屋を片付けました。",
        "example_zh": "一邊聽音樂一邊整理了房間。",
        "tip": "前後兩個動作必須是「同一個人」同時進行，且主要動作放在句尾。",
    },
    {
        "kind": "單字",
        "level": "N3",
        "front": "相変わらず",
        "reading": "あいかわらず",
        "meaning": "一如往常、還是老樣子",
        "pattern": "副詞",
        "example_jp": "ここは相変わらず料理が美味しくて落ち着きますね。",
        "example_zh": "這裡的料理還是一如往常地好吃又讓人放鬆呢。",
        "tip": "寒暄或稱讚店家、朋友沒變時超好用：「相変わらず元気だね！（還是一樣很有精神呢！）」。",
    },
    {
        "kind": "文法",
        "level": "N3",
        "front": "〜ことにする",
        "reading": "ことにする",
        "meaning": "決定……（個人主觀做出的決定）",
        "pattern": "動詞辭書形／ない形 ＋ ことにする",
        "example_jp": "健康のために、今夜から早く寝ることにしました。",
        "example_zh": "為了健康，決定從今晚開始早點睡。",
        "tip": "如果是外在規定或別人決定的結果，則用「〜ことになる（變成要……）」。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "お気に入り",
        "reading": "おきにいり",
        "meaning": "最喜歡的東西、心頭好、收藏夾",
        "pattern": "名詞",
        "example_jp": "これは最近見つけたお気に入りのカフェです。",
        "example_zh": "這是我最近找到的最喜歡的咖啡廳。",
        "tip": "日本網站或 App 裡的「我的最愛／收藏」按鈕也常寫成「お気に入り」。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜てばかりいる",
        "reading": "てばかりいる",
        "meaning": "淨是做……、光顧著……",
        "pattern": "動詞て形 ＋ ばかりいる",
        "example_jp": "休みの日は寝てばかりいて、ちょっともったいなかったです。",
        "example_zh": "放假日淨是在睡覺，感覺有點可惜。",
        "tip": "通常帶有一點「做太多某件事、有點不好意思或無奈」的語氣。",
    },
    {
        "kind": "單字",
        "level": "N3",
        "front": "ほっとする",
        "reading": "ほっとする",
        "meaning": "鬆一口氣、放下心來",
        "pattern": "する動詞（擬態詞）",
        "example_jp": "試験が無事に終わって、ようやくほっとしました。",
        "example_zh": "考試順利結束，終於鬆了一口氣。",
        "tip": "形容從緊張、擔心之中解除後的安心感，也可以說「ほっと一息つく（喘口氣）」。",
    },
    {
        "kind": "文法",
        "level": "N3",
        "front": "〜やすい／〜にくい",
        "reading": "やすい・にくい",
        "meaning": "容易……／很難……",
        "pattern": "動詞ます形去ます ＋ やすい／にくい",
        "example_jp": "この例文はとても分かりやすくて覚えやすいです。",
        "example_zh": "這個例句非常淺顯易懂，也很容易記起來。",
        "tip": "「分かりやすい（好懂）」、「使いやすい（好用）」、「言いにくい（難以啟齒）」都是高頻詞。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "そろそろ",
        "reading": "そろそろ",
        "meaning": "差不多該……了、快要……",
        "pattern": "副詞",
        "example_jp": "もう遅いから、そろそろ帰りましょうか。",
        "example_zh": "時間不早了，差不多該回去了吧。",
        "tip": "聚會結束想禮貌提議散會或睡覺時，說「そろそろ〜」非常溫柔自然。",
    },
    {
        "kind": "文法",
        "level": "N3",
        "front": "〜ばかりに",
        "reading": "ばかりに",
        "meaning": "只因為……（導致令人遺憾的結果）",
        "pattern": "普通形（な形容詞な／名詞である）＋ ばかりに",
        "example_jp": "目覚まし時計をセットし忘れたばかりに、遅刻してしまいました。",
        "example_zh": "只因為忘了設鬧鐘，結果就遲到了。",
        "tip": "強調「就只差那一個小原因」，後面通常接懊惱或不好的結果。",
    },
    {
        "kind": "單字",
        "level": "N3",
        "front": "思いがけない",
        "reading": "おもいがけない",
        "meaning": "意想不到的、出乎意料的",
        "pattern": "い形容詞",
        "example_jp": "駅で思いがけない友達にばったり会いました。",
        "example_zh": "在車站意外地巧遇了朋友。",
        "tip": "大多用於讓人驚喜或沒預料到的好／特殊狀況。",
    },
    {
        "kind": "文法",
        "level": "N5",
        "front": "〜たり〜たりする",
        "reading": "たりたりする",
        "meaning": "有時……有時……（列舉代表性動作）",
        "pattern": "動詞た形 ＋ り、動詞た形 ＋ りする",
        "example_jp": "日曜日は映画を見たり、買い物をしたりしました。",
        "example_zh": "星期天看了電影、還逛了街。",
        "tip": "注意最後一定要加上「する」來表達時態（如「しました」「しています」）。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "ぴったり",
        "reading": "ぴったり",
        "meaning": "剛剛好、非常合適、準時",
        "pattern": "副詞 / な形容詞",
        "example_jp": "この服のサイズ、君にぴったりだね。",
        "example_zh": "這件衣服的尺寸剛剛好適合你呢。",
        "tip": "衣服合身、時間準時、甚至兩人想法默契很搭都可以說「ぴったり」！",
    },
    {
        "kind": "文法",
        "level": "N3",
        "front": "〜てよかった",
        "reading": "てよかった",
        "meaning": "做了……真是太好了",
        "pattern": "動詞て形 ＋ よかった",
        "example_jp": "今日は傘を持ってきて本当によかったです。",
        "example_zh": "今天有帶傘過來真是太好了。",
        "tip": "表達由衷慶幸與感謝的暖心句型，日常對話使用率極高。",
    },
    {
        "kind": "單字",
        "level": "N3",
        "front": "余裕",
        "reading": "よゆう",
        "meaning": "餘裕、充裕（時間、金錢或心理空間）",
        "pattern": "名詞",
        "example_jp": "朝は少し早めに起きて、余裕を持って家を出ます。",
        "example_zh": "早上早一點起床，從容不迫地出門。",
        "tip": "「余裕がある」代表從容有餘地；口語說「余裕！」有時也像中文「小意思／穩的」。",
    },
    {
        "kind": "文法",
        "level": "N3",
        "front": "〜ように見える",
        "reading": "ようにみえる",
        "meaning": "看起來像是……",
        "pattern": "普通形（名詞の／な形容詞な）＋ ように見える",
        "example_jp": "彼は落ち着いているように見えますが、実は緊張しています。",
        "example_zh": "他看起來很鎮定，但其實正在緊張。",
        "tip": "從外觀視覺判斷「看起來像……」，不一定代表真實情況如此。",
    },
    {
        "kind": "單字",
        "level": "N4",
        "front": "お大事に",
        "reading": "おだいじに",
        "meaning": "請多保重（對生病或受傷的人說）",
        "pattern": "寒暄慣用語",
        "example_jp": "風邪ですか？無理しないで、お大事にしてくださいね。",
        "example_zh": "感冒了嗎？別太勉強自己，請多保重身體喔。",
        "tip": "⚠️ 只能對「身體不舒服、生病或受傷」的人說！一般道別要說「またね」或「お気をつけて」。",
    },
    {
        "kind": "文法",
        "level": "N4",
        "front": "〜てあげる／〜てくれる",
        "reading": "てあげる・てくれる",
        "meaning": "幫對方做……／對方幫我做……",
        "pattern": "動詞て形 ＋ あげる／くれる",
        "example_jp": "いつも話を聞いてくれて本当にありがとう。",
        "example_zh": "謝謝你總是願意聽我說話。",
        "tip": "對方為你做某事時用「〜てくれる」，對朋友表達感謝時「〜てくれてありがとう」最自然。",
    },
)

_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•・▪▫]|\d+[.)、])\s*(.+)$")
_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_KANA_PAREN_RE = re.compile(r"[（(\[]([ぁ-んァ-ヶー]{1,30})[）)\]]")
_INLINE_FURIGANA_RE = re.compile(
    r"([一-龯々ヶぁ-んァ-ヶー]{1,20}[（(\[][ぁ-んァ-ヶー]{1,30}[）)\]][ぁ-んァ-ヶー]{0,8})"
)


_ADVANCED_WORDS = (
    ("N2", "普段", "ふだん", "平常", "普段は駅まで歩いています。", "平常我會走路到車站。", "生活"),
    ("N2", "備える", "そなえる", "預做準備", "台風に備えて水を買いました。", "為了防颱，我買了水。", "生活"),
    ("N2", "見直す", "みなおす", "重新檢視", "毎月の出費を見直しました。", "我重新檢視了每個月的支出。", "生活"),
    ("N2", "片付ける", "かたづける", "收拾", "食事のあとで机を片付けました。", "吃完飯後，我收拾了桌子。", "生活"),
    ("N2", "取り組む", "とりくむ", "著手處理", "新しい課題に取り組んでいます。", "我正在著手處理新的課題。", "生活"),
    ("N2", "心掛ける", "こころがける", "留心做到", "相手の話をよく聞くよう心掛けています。", "我提醒自己要仔細聽對方說話。", "人際"),
    ("N2", "引き受ける", "ひきうける", "接受委託", "友人の頼みを引き受けました。", "我答應了朋友的請託。", "人際"),
    ("N2", "打ち明ける", "うちあける", "坦白說出", "彼女は友達に悩みを打ち明けました。", "她向朋友說出了自己的煩惱。", "人際"),
    ("N1", "赴く", "おもむく", "前往", "用事があって市役所へ赴きました。", "我因有事前往市公所。", "生活"),
    ("N1", "滞る", "とどこおる", "停滯、延宕", "大雪のため配送が滞りました。", "配送因大雪而延宕。", "生活"),
    ("N1", "賄う", "まかなう", "負擔、供應", "収入だけで家賃を賄っています。", "我只靠收入來支付房租。", "生活"),
    ("N1", "労わる", "いたわる", "體恤、照顧", "疲れた同僚を労わる言葉をかけました。", "我對疲憊的同事說了幾句關心的話。", "人際"),
    ("N1", "諭す", "さとす", "勸導", "先生は生徒を静かに諭しました。", "老師平靜地勸導學生。", "人際"),
    ("N1", "取り持つ", "とりもつ", "居中協調", "彼が二人の仲を取り持ちました。", "他在兩人之間協調。", "人際"),
    ("N1", "疎ましい", "うとましい", "令人厭煩的", "何度も同じことを聞かれて疎ましく感じました。", "對方反覆問同一件事，讓我感到厭煩。", "人際"),
    ("N1", "ささやか", "ささやか", "小小的、微薄的", "退職する友人にささやかな贈り物をしました。", "我送了一份小禮物給要離職的朋友。", "人際"),
)

ADVANCED_JP_WORDS = tuple(
    dict(kind="單字", level=level, front=front, reading=reading, meaning=meaning,
         example_jp=jp, example_zh=zh, topic=topic)
    for level, front, reading, meaning, jp, zh, topic in _ADVANCED_WORDS
)


def pick_daily_jp_lesson(topic_index: int) -> tuple[dict, int]:
    """依輪替索引挑選每日單詞或文法精選，並回傳 `(lesson_dict, next_topic_index)`。"""
    total = len(DAILY_JP_LESSONS)
    idx = int(topic_index or 0) % total
    return dict(DAILY_JP_LESSONS[idx]), (idx + 1) % total


def _strip_markdown(text: str) -> str:
    cleaned = re.sub(r"[*_`~【】「」『』]", "", text or "")
    return cleaned.strip()


def _split_term_and_reading(raw_term: str) -> tuple[str, str]:
    """解析 `漢字（かな）`、`美味（おい）しい` 等標註形式為 `(front, reading)`。"""
    term = _strip_markdown(raw_term)
    if not term:
        return "", ""

    # 1. 完整詞彙括號標註，例如 桜（さくら）、木漏れ日（こもれび）
    m_full = re.match(r"^([^\s（(\[]+)[（(\[]([ぁ-んァ-ヶー]+)[）)\]]$", term)
    if m_full:
        return m_full.group(1).strip(), m_full.group(2).strip()

    # 2. 行內假名標註，例如 美味（おい）しい、買（か）い物（もの）
    if _KANA_PAREN_RE.search(term):
        front = _KANA_PAREN_RE.sub("", term).strip()
        reading = re.sub(
            r"[一-龯々ヶ]+[（(\[]([ぁ-んァ-ヶー]+)[）)\]]",
            r"\1",
            term,
        )
        reading = _KANA_PAREN_RE.sub(r"\1", reading).strip()
        return front, reading

    return term, ""


def _extract_examples(zh_text: str, jp_text: str) -> tuple[str, str]:
    ex_jp = ""
    if jp_text:
        jp_lines = [ln.strip() for ln in jp_text.splitlines() if ln.strip()]
        if jp_lines:
            ex_jp = " ".join(jp_lines)[:300]

    ex_zh = ""
    if zh_text:
        non_bullet_lines = []
        for ln in zh_text.splitlines():
            stripped = ln.strip()
            if not stripped:
                continue
            if _BULLET_LINE_RE.match(stripped):
                continue
            if stripped.startswith(("💡", "📝", "🎙️", "【單字", "【詞彙", "單字讀音")):
                continue
            non_bullet_lines.append(stripped)
        if non_bullet_lines:
            ex_zh = " ".join(non_bullet_lines)[:300]
        else:
            ex_zh = zh_text.strip()[:300]
    return ex_jp, ex_zh


def extract_jp_vocab_candidates(zh_text: str, jp_text: str = "") -> list[dict]:
    """從日語聊天回覆的 `[ZH]` / `[JP]` 區段自動萃取可收錄的單字卡候選（最多 5 筆）。"""
    zh_str = (zh_text or "").strip()
    jp_str = (jp_text or "").strip()
    if not zh_str and not jp_str:
        return []

    example_jp, example_zh = _extract_examples(zh_str, jp_str)
    candidates: list[dict] = []
    seen_fronts: set[str] = set()

    def _add_candidate(front: str, reading: str, back: str) -> None:
        f_clean = front.strip()[:120]
        if not f_clean or not _JP_CHAR_RE.search(f_clean):
            return
        key = f_clean.lower()
        if key in seen_fronts:
            return
        seen_fronts.add(key)
        candidates.append({
            "front": f_clean,
            "reading": reading.strip()[:120],
            "back": (back.strip() or example_zh or f_clean)[:300],
            "example_jp": example_jp,
            "example_zh": example_zh,
        })

    # 1. 優先解析條列重點單字（• / - / 1. 等）
    for raw_line in zh_str.splitlines():
        if len(candidates) >= 5:
            break
        m_bullet = _BULLET_LINE_RE.match(raw_line)
        if not m_bullet:
            continue
        body = m_bullet.group(1).strip()
        # 移除行首裝飾符號或標籤
        parts = re.split(r"\s*(?:：|:|—|–|＝|=|\s-\s)\s*", body, maxsplit=1)
        term_raw = parts[0].strip()
        meaning_raw = _strip_markdown(parts[1]) if len(parts) > 1 else ""
        front, reading = _split_term_and_reading(term_raw)
        # 避免把純中文說明誤認成日文詞彙（日文詞彙通常含假名、漢字標註，或與 jp_text 重疊）
        has_kana_or_reading = bool(reading) or bool(re.search(r"[ぁ-んァ-ヶー]", front)) or (
            bool(jp_str) and front in jp_str
        )
        if front and has_kana_or_reading:
            _add_candidate(front, reading, meaning_raw)

    # 2. 解析行內 漢字（かな） / 漢字(かな) 標註
    if len(candidates) < 5 and zh_str:
        for m in _INLINE_FURIGANA_RE.finditer(zh_str):
            if len(candidates) >= 5:
                break
            span = m.group(1)
            front, reading = _split_term_and_reading(span)
            if not front:
                continue
            # 嘗試擷取緊接在後的釋義（例如 "：好吃"）
            tail = zh_str[m.end() : m.end() + 80]
            m_meaning = re.match(r"^\s*(?:：|:|—|\s-\s)\s*([^\n。；;]+)", tail)
            meaning = _strip_markdown(m_meaning.group(1)) if m_meaning else ""
            _add_candidate(front, reading, meaning)

    # 3. 若以上皆無命中，從 jp_text / zh_text 擷取日語詞塊作為保底候選
    if not candidates:
        source = jp_str or zh_str
        for token in re.findall(r"[一-龯々ヶ][一-龯々ヶぁ-んァ-ヶー]{1,15}|[ァ-ヶー]{2,15}", source):
            if len(candidates) >= 5:
                break
            _add_candidate(token, "", example_zh)

    return candidates[:5]
