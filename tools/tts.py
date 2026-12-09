"""用 Gemini TTS 產生錄音檔，並記錄用量。

金鑰從 jplean/.env 的 GEMINI_API_KEY 讀取（影音單位的金鑰，S老闆同意共用），
程式不會印出金鑰。每次呼叫都寫進「語音用量紀錄.md」，累計超過預算就拒絕再呼叫。

用法：
  python3 -I tools/tts.py sample            # 產生試聽檔
"""
import base64, datetime, time, json, os, re, subprocess, sys, tempfile, urllib.request, urllib.error, wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "語音用量紀錄.md")
MODEL = "gemini-3.8-flash-tts"
# 價格（美元／每 100 萬 token）：官方定價頁 2026-12 查詢；文字輸入價格抓寬一點
PRICE_OUT = 9.0
PRICE_IN = 1.0
TWD_PER_USD = 32.5
BUDGET_TWD = 30.0          # S老闆 2026-12-09 核准上限
STOP_AT_TWD = 28.0         # 留一點緩衝


def load_key():
    for line in open(os.path.join(ROOT, ".env"), encoding="utf-8"):
        m = re.match(r"\s*(?:export\s+)?GEMINI_API_KEY\s*=\s*(.*)", line)
        if m:
            return m.group(1).strip().strip("\"'")
    sys.exit("找不到 GEMINI_API_KEY")


def spent_twd():
    if not os.path.exists(LOG):
        return 0.0
    total = 0.0
    for line in open(LOG, encoding="utf-8"):
        m = re.match(r"\|\s*\d{4}-\d\d-\d\d.*\|\s*NT\$([\d.]+)\s*\|\s*$", line)
        if m:
            total += float(m.group(1))
    return total


def log(purpose, voice, text_len, tin, tout, secs, ok):
    cost_usd = tin * PRICE_IN / 1e6 + tout * PRICE_OUT / 1e6
    twd = cost_usd * TWD_PER_USD
    if not os.path.exists(LOG):
        with open(LOG, "w", encoding="utf-8") as f:
            f.write("# 語音用量紀錄\n\n"
                    f"使用影音單位的 Gemini API 金鑰（S老闆同意共用）。模型 {MODEL}。"
                    f"預算上限台幣 {BUDGET_TWD:.0f} 元（S老闆 2026-12-09 核准）。\n"
                    "費用是依官方定價估算，實際以 Google 帳單為準。\n\n"
                    "| 時間 | 用途 | 聲音 | 字數 | 輸入 token | 輸出 token | 秒數 | 結果 | 估計費用 |\n"
                    "|---|---|---|---|---|---|---|---|---|\n")
    with open(LOG, "a", encoding="utf-8") as f:
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        f.write(f"| {now} | {purpose} | {voice} | {text_len} | {tin} | {tout} | {secs:.1f} | "
                f"{'成功' if ok else '失敗'} | NT${twd:.3f} |\n")


def tts(text, voice, purpose):
    """回傳 24kHz 16-bit 單聲道 PCM。"""
    if spent_twd() >= STOP_AT_TWD:
        sys.exit(f"已用約 NT${spent_twd():.2f}，接近上限，停止。")
    body = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        data=json.dumps(body).encode(),
        headers={"x-goog-api-key": load_key(), "Content-Type": "application/json"},
    )
    try:
        d = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        log(purpose, voice, len(text), 0, 0, 0, False)
        msg = e.read().decode(errors="replace")
        if e.code == 429 and "PerDay" not in msg and getattr(tts, "waits", 0) < 6:
            tts.waits = getattr(tts, "waits", 0) + 1     # 每分鐘次數限制：等一分鐘再試
            print("每分鐘額度滿了，等 65 秒…", flush=True); time.sleep(65)
            return tts(text, voice, purpose)
        ids = sorted(set(re.findall(r'"quotaId": "([^"]+)"', msg)))
        sys.exit(f"API 錯誤 {e.code}：{msg[:200]} {ids}")
    pcm = base64.b64decode(d["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
    u = d.get("usageMetadata", {})
    secs = len(pcm) / 2 / 24000
    log(purpose, voice, len(text), u.get("promptTokenCount", 0),
        u.get("candidatesTokenCount", 0) or u.get("totalTokenCount", 0), secs, True)
    return pcm


def save_mp3(pcm, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as t:
        tmp = t.name
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(pcm)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp,
                    "-af", "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                           "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                           "adelay=80,apad=pad_dur=0.15",
                    "-ac", "1", "-b:a", "48k", path], check=True)
    os.remove(tmp)


STYLE = "Read slowly and clearly, pausing briefly between lines (Japanese in standard Tokyo accent, Chinese in Taiwanese Mandarin):\n"

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "sample":
        voices = sys.argv[2:] or ["Kore", "Leda", "Charon", "Orus"]
        for v in voices:
            pcm = tts(STYLE + "あ。\nあめ。\n雨。\nい。\nいしゃ。\n醫生。", v, "試聽")
            save_mp3(pcm, os.path.join(ROOT, "audio_samples", f"試聽_{v}.mp3"))
            print("完成", v)
        print(f"累計約 NT${spent_twd():.3f}")
    elif cmd != "build":
        print(__doc__)


# ---------- 產生網頁要用的全部錄音 ----------
import hashlib, time

VOICE = "Leda"   # S老闆 2026-12-09 選定


def collect():
    """從 index.html 抓出要錄的日文與中文。"""
    s = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    ja, zh = [], []
    for m in re.finditer(r'^\s*\["(.)","(.)","[a-z]+",', s, re.M):     # KANA 表：只錄平假名（片假名同音）
        ja.append(m.group(1))
    wh = s[s.index("const WH = {"):s.index("const AH = {")]
    for m in re.finditer(r'\w+:\["([^"]+)","([^"]+)","[^"]+","([^"]+)"\]', wh):
        ja.append(m.group(2)); zh.append(m.group(3))
    wk = s[s.index("const WK = {"):s.index("const AK = {")]
    for m in re.finditer(r'\w+:\["([^"]+)","[^"]+","([^"]+)","[^"]*"\]', wk):
        if m.group(1) != "ヲ":
            ja.append(m.group(1))
        zh.append(m.group(2).strip("（）"))
    dedup = lambda xs: list(dict.fromkeys(xs))
    return dedup(ja), dedup(zh)


def fname(lang, text):
    return f"{lang}_{hashlib.sha1((lang + text).encode()).hexdigest()[:10]}.mp3"


BATCH = 8   # 一次請求唸幾行（試聽時多行格式不會把指令唸進去；單一個字會）
PROMPT = {
    "ja": "Read slowly and clearly, pausing about one second between lines (standard Tokyo Japanese):\n",
    "zh": "Read slowly and clearly, pausing about one second between lines (Taiwanese Mandarin):\n",
}


def speech_segments(wav, n):
    """用靜音切段，回傳 n 段 (開始, 結束)；切不出剛好 n 段就回 None。"""
    fallback = None
    for d in (0.45, 0.35, 0.6, 0.28, 0.8):
        o = subprocess.run(["ffmpeg", "-i", wav, "-af", f"silencedetect=noise=-40dB:d={d}", "-f", "null", "-"],
                           capture_output=True, text=True).stderr
        st = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", o)]
        en = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", o)]
        total = float(re.search(r"Duration: (\d+):(\d+):([\d.]+)", o).group(3)) + \
            60 * float(re.search(r"Duration: (\d+):(\d+):", o).group(2))
        # 說話區間 = 靜音之間
        edges = [0.0]
        for s0, e0 in zip(st, en):
            edges += [s0, e0]
        if len(st) > len(en):
            edges.append(st[-1])
        else:
            edges.append(total)
        segs = [(edges[i], edges[i + 1]) for i in range(0, len(edges) - 1, 2) if edges[i + 1] - edges[i] > 0.12]
        if len(segs) == n:
            return segs
        fallback = fallback or (segs[-n:] if len(segs) > n else None)
    # 段數太多：通常是開頭把英文指令唸出來了，取最後 n 段（之後轉文字檢查會再把關）
    return fallback


def cut_mp3(wav, start, end, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
                    "-ss", f"{max(0, start - 0.05):.3f}", "-to", f"{end + 0.08:.3f}",
                    "-af", "volume=-4dB,afade=t=in:d=0.02,areverse,afade=t=in:d=0.04,areverse,adelay=80,apad=pad_dur=0.15",
                    "-ac", "1", "-b:a", "64k", path], check=True)


def clipped(pcm, start, end):
    """這一段原始錄音裡有幾個樣本貼到上限（破音）。"""
    import array
    a = array.array("h"); a.frombytes(pcm[int(start * 24000) * 2:int(end * 24000) * 2])
    return sum(1 for x in a if x >= 32000 or x <= -32000)


def build():
    ja, zh = collect()
    out = os.path.join(ROOT, "audio")
    jobs = [("ja", t) for t in ja] + [("zh", t) for t in zh]
    todo = [(l, t) for l, t in jobs if not os.path.exists(os.path.join(out, fname(l, t)))]
    print(f"共 {len(jobs)} 段，還要錄 {len(todo)} 段")
    try:
        for lang in ("ja", "zh"):
            items = [t for l, t in todo if l == lang]
            for i in range(0, len(items), BATCH):
                chunk = items[i:i + BATCH]
                pcm = tts(PROMPT[lang] + "\n".join(t + "。" for t in chunk), VOICE, f"正式-{lang}-{len(chunk)}行")
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                    wav = tf.name
                with wave.open(wav, "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(pcm)
                segs = speech_segments(wav, len(chunk))
                if not segs:
                    # 切不準就保留原檔給人看，這批先跳過
                    keep = os.path.join(ROOT, "audio_bad", f"切不開_{lang}_{i}.wav")
                    os.makedirs(os.path.dirname(keep), exist_ok=True); os.replace(wav, keep)
                    print("切不開，跳過：", "、".join(chunk)); continue
                for t, (s0, e0) in zip(chunk, segs):
                    c = clipped(pcm, s0, e0)
                    if c > 2:
                        print(f"破音（{c} 個樣本），不收：{t}"); continue
                    cut_mp3(wav, s0, e0, os.path.join(out, fname(lang, t)))
                os.remove(wav)
                print("完成", "、".join(chunk))
                time.sleep(2)
    finally:
        ver = lambda f: hashlib.md5(open(os.path.join(out, f), "rb").read()).hexdigest()[:6]   # 檔案換了網址就換，手機不會播到舊的
        manifest = {f"{l}:{t}": f"audio/{fname(l, t)}?v={ver(fname(l, t))}" for l, t in jobs
                    if os.path.exists(os.path.join(out, fname(l, t)))}
        with open(os.path.join(out, "manifest.js"), "w", encoding="utf-8") as fh:
            fh.write("// 自動產生：文字 → 錄音檔（Gemini TTS，聲音 " + VOICE + "）\nwindow.AUDIO = " +
                     json.dumps(manifest, ensure_ascii=False, indent=0) + ";\n")
        print(f"已錄 {len(manifest)}／{len(jobs)} 段，累計約 NT${spent_twd():.3f}")

def resplit():
    """重新切 audio_bad/切不開_*.wav（不花錢）。"""
    ja, zh = collect()
    jobs = [("ja", t) for t in ja] + [("zh", t) for t in zh]
    out = os.path.join(ROOT, "audio")
    for f in sorted(os.listdir(os.path.join(ROOT, "audio_bad"))):
        m = re.match(r"切不開_(ja|zh)_(\d+)\.wav$", f)
        if not m: continue
        lang, i = m.group(1), int(m.group(2))
        items = [t for l, t in jobs if l == lang]
        chunk = items[i:i + BATCH]
        wav = os.path.join(ROOT, "audio_bad", f)
        segs = speech_segments(wav, len(chunk))
        if not segs:
            print("還是切不開：", f); continue
        for t, (s0, e0) in zip(chunk, segs):
            cut_mp3(wav, s0, e0, os.path.join(out, fname(lang, t)))
        os.remove(wav)
        print("重切完成", "、".join(chunk))

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "build":
    build()
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "resplit":
    resplit()
