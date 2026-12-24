"use strict";

// Auth remains in this tab. No prompts, generated audio or votes go into storage.
const fragment = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
const token = fragment || sessionStorage.getItem("studio-session");
if (fragment) sessionStorage.setItem("studio-session", fragment);

async function post(path, body = {}, signal) {
    if (!token) throw new Error("請從機器人控制台開啟聲線中心。");
    let response;
    try {
        response = await fetch("/api/" + path, {
            method: "POST", mode: "same-origin", redirect: "error", cache: "no-store",
            headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
            body: JSON.stringify(body), signal
        });
    } catch (err) {
        if (signal?.aborted) throw err;
        throw new Error("無法連線，請從機器人控制台重新開啟聲線中心。");
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        const error = new Error(data.error || "操作失敗，請更新聲線庫後再試。");
        error.status = response.status;
        throw error;
    }
    if (path === "reference") return response.blob();
    if (path !== "ping") return response.json();
}

const identify = voice => ({ id: voice.id, revision: voice.revision });
const api = {
    catalog: () => post("catalog"),
    reference: voice => post("reference", identify(voice)),
    render: (voice, params, signal) => post("render", { ...params, ...identify(voice) }, signal),
    visibility: voice => post("visibility", { ...identify(voice), public: !voice.public }),
    ping: () => post("ping")
};

const $ = id => document.getElementById(id);
const each = (selector, callback) => document.querySelectorAll(selector).forEach(callback);
function node(tag, text = "", cls = "") {
    const el = document.createElement(tag);
    el.textContent = text;
    if (cls) el.className = cls;
    return el;
}

const category = v => !v.public ? "private" : v.managed ? "public" : "preset";
const names = { private: "私人自訂", public: "公開自訂", preset: "預設聲線" };
const allowed = v => v?.public === true && v.playable === true;
let catalog, selected, latest, busy = false, batch;
const pair = [null, null];
let order = null;

function showError(text = "") {
    $("error").hidden = !text;
    $("error").textContent = text;
}
function updateLocks() {
    $("reload").disabled = busy;
    $("visibility").disabled = busy;
    $("source").disabled = busy;
    $("settings").disabled = !allowed(selected) || busy;
    $("plan").disabled = busy;
    $("cancel").hidden = !batch;
    $("list").inert = busy;
}
async function run(message, fn) {
    if (busy) return;
    busy = true;
    updateLocks();
    $("load").textContent = message;
    showError();
    try { await fn(); }
    catch (err) { showError(err.message); }
    finally {
        busy = false;
        batch = null;
        $("load").textContent = "";
        updateLocks();
    }
}
function pauseAudio() {
    each("audio", a => a.pause());
}
document.addEventListener("play", e => each("audio", a => {
    if (a !== e.target) a.pause();
}), true);
function navigate(page) {
    pauseAudio();
    each("main > section", section => section.hidden = section.id !== page);
    each("nav button", b => b.setAttribute("aria-pressed", b.dataset.page === page));
    window.scrollTo(0, 0);
}
each("nav button", b => b.onclick = () => navigate(b.dataset.page));
$("back").onclick = () => navigate("studio");

function renderList() {
    const key = $("search").value.trim().toLowerCase();
    const filter = $("filter").value;
    const voices = catalog.voices.filter(v =>
        (filter === "all" || category(v) === filter || (filter === "issue" && v.issues.length)) &&
        [v.name, v.id, v.owner].join(" ").toLowerCase().includes(key));
    $("count").textContent = voices.length + " / " + catalog.voices.length;
    $("list").replaceChildren();
    for (const voice of voices) {
        const item = node("button");
        item.setAttribute("aria-pressed", voice === selected);
        const badge = node("span", Array.from(voice.name || voice.id)[0], "avatar " + category(voice));
        const body = node("span");
        body.append(node("strong", voice.name), node("small", names[category(voice)] + " · " + voice.id));
        item.append(badge, body);
        if (voice.issues.length) item.append(node("small", "檢查", "warning"));
        item.onclick = () => selectVoice(voice);
        $("list").append(item);
    }
    if (!voices.length) $("list").append(node("p", "沒有符合條件的聲線。"));
}
function resetSettings() {
    $("speed").value = selected.speed;
    $("steps").value = selected.steps;
    $("seed").value = selected.seed;
    $("taiwan").checked = true;
    $("pitch").value = 0;
    $("effect").value = "none";
    $("intensity").value = 100;
    syncControls();
}
function syncControls() {
    each("output", output => {
        const id = output.getAttribute("for");
        output.value = $(id).value + ({ speed: "×", pitch: " Hz", intensity: "%" }[id] || "");
    });
    $("intensity").disabled = $("effect").value === "none";
    $("length").textContent = $("prompt").value.length + " / 200";
}
function selectVoice(v) {
    pauseAudio();
    selected = v;
    renderList();
    $("editor").hidden = !v;
    $("empty").hidden = !!v;
    clearAudio($("reference"));
    if (!v) return;
    $("name").textContent = v.name;
    $("type").textContent = names[category(v)] + "　/　" + v.id;
    $("description").textContent = v.description;
    $("source").hidden = v.managed || !v.public || v.issues.length > 0;
    $("details").open = !v.public;
    $("meta").replaceChildren();
    const info = {
        "擁有者": v.owner || "系統",
        "使用範圍": v.public ? "公開" : v.allowed.join("、") || "私人",
        "參考音長度": v.seconds == null ? "未知" : v.seconds.toFixed(2) + " 秒",
        "預設參數": v.speed + "×　" + v.steps + " 步　種子 " + v.seed
    };
    for (const [label, value] of Object.entries(info)) {
        $("meta").append(node("dt", label), node("dd", value));
    }
    $("visibility").hidden = !v.managed || !v.can_change;
    $("visibility").textContent = v.public ? "改為私人" : "改為公開";
    const notes = [...v.issues];
    if (!v.public) notes.push("私人聲線僅顯示管理資訊，無法在這裡合成或播放。");
    else if (!allowed(v)) notes.push("目前無法合成，請檢查服務狀態與聲線資料。");
    $("issues").textContent = notes.join("　");
    $("form").hidden = !v.public;
    resetSettings();
    updateLocks();
}
$("search").oninput = $("filter").onchange = () => { if (catalog) renderList(); };
$("reset").onclick = resetSettings;
$("form").oninput = syncControls;
$("example").onchange = () => {
    if ($("example").value) $("prompt").value = $("example").value;
    $("example").selectedIndex = 0;
    syncControls();
};
async function loadCatalog() {
    const data = await api.catalog();
    catalog = data;
    $("status").textContent = data.status + (data.vram == null ? "" : "　·　顯存 " + data.vram + " GB");
    $("status").classList.toggle("online", !!data.ready);
    $("effect").replaceChildren(...Object.entries(data.effects).map(([id, name]) => new Option(name, id)));
    $("example").replaceChildren(new Option("套用測試句", ""), ...data.samples.map(text => new Option(text, text)));
    if (!$("prompt").value) $("prompt").value = data.samples[0] || "";
    // A reload may follow a permissions change. Discard all previous audio.
    clearSession();
    selectVoice(data.voices.find(v => v.id === selected?.id) || data.voices.find(allowed) || data.voices[0]);
    populatePlan();
}
$("reload").onclick = () => run("正在更新…", loadCatalog);
$("visibility").onclick = () => {
    const v = selected;
    if (!v?.managed || !v.can_change) return;
    const warning = v.public ? "改為私人後，只有擁有者可以使用，先前的授權名單不會復原。" :
        "公開將清空授權名單，所有使用者都能用此聲線合成。轉回私人後僅限擁有者使用。請確認已取得擁有者明確授權後再繼續。";
    if (!confirm("確定要變更「" + v.name + "」的權限嗎？\n" + warning + "\n這會清除頁面上的試聽結果。")) return;
    run("正在更新權限…", async () => {
        await api.visibility(v);
        clearSession();
        await loadCatalog();
    });
};

function clearAudio(container) {
    for (const audio of container.querySelectorAll("audio")) {
        audio.pause();
        URL.revokeObjectURL(audio.src);
        audio.removeAttribute("src");
        audio.load();
    }
    container.replaceChildren();
}
function player(blob, download) {
    const box = node("div", "", "player");
    const audio = node("audio");
    audio.controls = true;
    audio.preload = "metadata";
    audio.src = URL.createObjectURL(blob);
    box.append(audio);
    if (download) {
        const link = node("a", "下載 WAV");
        link.href = audio.src;
        link.download = download + ".wav";
        box.append(link);
    } else audio.controlsList?.add("nodownload");
    return box;
}
$("source").onclick = () => run("正在載入參考音…", async () => {
    const v = selected;
    if (!v.public || v.managed) return;
    const blob = await api.reference(v);
    clearAudio($("reference"));
    $("reference").append(player(blob));
    $("reference").querySelector("audio").play().catch(() => {});
});
function waveform(peaks) {
    const canvas = node("canvas");
    canvas.width = 960;
    canvas.height = 100;
    canvas.setAttribute("aria-label", "音量波形");
    const ctx = canvas.getContext("2d");
    const step = canvas.width / peaks.length;
    ctx.fillStyle = "#53dfc2";
    peaks.forEach((v, i) => {
        const height = Math.max(2, v * 98);
        ctx.fillRect(i * step, (100 - height) / 2, Math.max(1, step * .75), height);
    });
    return canvas;
}
async function generate(voice, params, signal) {
    if (!allowed(voice)) throw new Error("這個聲線目前無法試聽。");
    const { audio, ...meta } = await api.render(voice, params, signal);
    const bytes = Uint8Array.from(atob(audio), char => char.charCodeAt(0));
    return { meta, name: voice.name, params, blob: new Blob([bytes], { type: "audio/wav" }) };
}
function showClip(box, clip, blind = false) {
    const { params, name, blob, meta } = clip;
    if (blind) {
        box.append(player(blob));
        return;
    }
    const { text, effect, speed, steps, pitch, intensity, taiwan, seed } = params;
    const fx = catalog.effects[effect] + (effect === "none" ? "" : " " + intensity + "%");
    box.append(node("h3", name), node("p", text),
        node("small", [speed + "×", pitch + " Hz", steps + " 步", "種子 " + seed, fx, "台灣讀音" + (taiwan ? "開" : "關")].join("　")),
        waveform(meta.peaks), player(blob, name));
    const stats = [meta.seconds.toFixed(2) + " 秒", "合成耗時 " + meta.elapsed.toFixed(2) + " 秒",
        "首尾靜音 " + meta.leading_ms + " / " + meta.trailing_ms + " ms"];
    if (meta.vram != null) stats.push("顯存 " + meta.vram + " GB");
    box.append(node("small", stats.join("　")));
    if (meta.transcript) box.append(node("p", "辨識文字　" + meta.transcript));
    if (meta.flags.length) box.append(node("p", meta.flags.join("　"), "warning"));
}
function defaults(v) {
    return { speed: v.speed, steps: v.steps, seed: v.seed, taiwan: true, effect: "none", pitch: 0, intensity: 100 };
}
$("form").onsubmit = e => {
    e.preventDefault();
    const v = selected;
    const text = $("prompt").value.trim();
    if (!text) return showError("請先輸入試聽文字。");
    const params = { text, taiwan: $("taiwan").checked, asr: $("asr").checked, effect: $("effect").value };
    for (const key of ["speed", "steps", "seed", "pitch", "intensity"]) params[key] = $(key).valueAsNumber;
    run("正在合成…", async () => {
        latest = await generate(v, params);
        clearAudio($("clip"));
        showClip($("clip"), latest);
        $("result").hidden = false;
        if (!$("studio").hidden) $("result").scrollIntoView({ block: "nearest" });
    });
};

function showPair() {
    clearAudio($("pairs"));
    $("blind").disabled = !pair.every(Boolean) || pair[0] === pair[1];
    $("prepare").hidden = !!order;
    $("voting").hidden = !order;
    for (let i = 0; i < 2; i++) {
        const box = node("div", "", "well");
        box.append(node("h3", order ? "第 " + (i + 1) + " 段" : "AB"[i], "eyebrow"));
        const clip = pair[order ? order[i] : i];
        if (clip) showClip(box, clip, !!order);
        else box.append(node("p", "尚未放入音訊"));
        $("pairs").append(box);
    }
}
function updatePair(index = null) {
    if (index == null) pair.fill(null);
    else pair[index] = latest;
    order = null;
    $("verdict").textContent = $("notes").value = "";
    for (let i = 0; i < 2; i++) $("to" + "AB"[i]).textContent = (pair[i] ? "取代 " : "放入 ") + "AB"[i];
    showPair();
    if (index != null && pair.every(Boolean)) navigate("compare");
}
$("toA").onclick = () => updatePair(0);
$("toB").onclick = () => updatePair(1);
$("clear").onclick = () => updatePair();
$("blind").onclick = () => {
    order = Math.random() < 0.5 ? [0, 1] : [1, 0];
    $("verdict").textContent = $("notes").value = "";
    showPair();
};
$("voting").onsubmit = e => {
    e.preventDefault();
    if (!order || !e.submitter) return;
    const vote = e.submitter.value;
    const preference = vote === "tie" ? "兩段差不多" : "你偏好 " + "AB"[order[Number(vote)]];
    $("verdict").textContent = preference + "。第 1 段是 " + "AB"[order[0]] + "，第 2 段是 " +
        "AB"[order[1]] + "。 " + $("notes").value.trim();
    order = null;
    showPair();
};

function clearSession() {
    latest = null;
    updatePair();
    for (const id of ["clip", "reports", "reference"]) clearAudio($(id));
    $("progress").textContent = "";
    $("result").hidden = true;
}
function makeCheck(title, value, checked) {
    const label = node("label");
    const input = node("input");
    input.type = "checkbox";
    input.value = value;
    input.checked = checked;
    label.append(input, document.createTextNode(title));
    return label;
}
function populatePlan() {
    const eligible = catalog.voices.filter(allowed);
    $("targets").replaceChildren(...eligible.map((v, i) => makeCheck(v.name + " · " + v.id, v.id, i === 0)));
    $("samples").replaceChildren(...catalog.samples.map((s, i) => makeCheck(s, s, i === 0)));
    updateCount();
}
function checked(group) {
    return Array.from($(group).querySelectorAll(":checked"), el => el.value);
}
function updateCount() {
    const n = checked("targets").length * checked("samples").length;
    $("start").textContent = "開始檢查 · " + n + " 筆";
    $("start").disabled = !n;
}
$("plan").onchange = updateCount;
each("[data-toggle]", button => button.onclick = () => {
    const inputs = Array.from($(button.dataset.toggle).querySelectorAll("input"));
    const check = inputs.some(i => !i.checked);
    for (const input of inputs) input.checked = check;
    updateCount();
});

async function batchClip(v, text, signal) {
    const params = { ...defaults(v), text, asr: $("recognize").checked };
    for (let attempt = 0; ; attempt++) {
        signal.throwIfAborted();
        try { return await generate(v, params, signal); }
        catch (err) {
            if (err.status !== 503 || attempt >= 3) throw err;
            $("load").textContent = "服務忙碌，等候重試 " + (attempt + 1) + " / 3";
            await new Promise(resolve => setTimeout(resolve, 2000));
        }
    }
}
$("cancel").onclick = () => batch?.abort();
$("start").onclick = () => {
    const ids = checked("targets");
    const jobs = catalog.voices.filter(v => allowed(v) && ids.includes(v.id))
        .flatMap(v => checked("samples").map(text => ({ v, text })));
    if (!jobs.length || busy) return;
    batch = new AbortController();
    const signal = batch.signal;
    run("開始批次檢查", async () => {
        clearAudio($("reports"));
        let done = 0, warnings = 0;
        try {
            for (const {v, text} of jobs) {
                $("load").textContent = v.name + "　" + (done + 1) + " / " + jobs.length;
                $("progress").textContent = text;
                const report = node("details", "", "report");
                const title = node("summary");
                report.append(title);
                let flag = "";
                try {
                    const clip = await batchClip(v, text, signal);
                    signal.throwIfAborted();
                    if (clip.meta.flags.length) flag = "待確認";
                    showClip(report, clip);
                } catch (err) {
                    if (signal.aborted) break;
                    flag = "未完成";
                    report.append(node("p", err.message, "warning"));
                    if ([401, 403, 503].includes(err.status) || !err.status) {
                        signal.throwIfAborted();
                        showError(err.message);
                        batch.abort();
                    }
                }
                if (flag) {
                    warnings++;
                    title.className = "warning";
                }
                title.textContent = [flag || "已完成", v.name, text].join("　");
                $("reports").append(report);
                done++;
                if (signal.aborted) break;
            }
        } finally {
            $("progress").textContent = (signal.aborted ? "已停止" : "檢查結束") + "　處理 " + done + " / " +
                jobs.length + " 筆，" + warnings + " 筆需要確認。";
        }
    });
};
showPair();
run("正在載入…", loadCatalog);
setInterval(() => { if (token) api.ping().catch(err => showError(err.message)); }, 45000);
