# Puti-Flow-Video（Antigravity × Google Flow 一氣呵成短片技能）

這是一套給 **Antigravity** 使用的 AI 短影片全自動工作流技能（Skill），整合了台灣中文腳本控管、Google Flow（`Omni 1.2 Flash` / `Nano Banana 2.1`）瀏覽器自動化操作、以及純 `ffmpeg` 成片組裝與自審。

**特點**：免本機 GPU、免 ComfyUI、免本機配音軟體，Windows / macOS 皆可跑。

---

## 特色與工作流

1. **雙軌產出**：一次產出完整分鏡提示詞 (`storyboard.md`) ＋ 機器可讀分鏡表 (`shots.json`)，不再中斷停頓。
2. **解決圖影與配音衝突**：自動區分「素材模式（`@角色`＋`@語音`，可加掛無人場景卡鎖定背景）」與「影格模式（純動作首尾幀轉場）」。
3. **先看圖預審再拍片**：可先建立「無人場景卡」固定空間光線，並用 `Nano Banana 2.1`（或方案內可用圖像模型）生成首幀確認畫質與人物一致，才進影片生成，大幅省點數。
4. **台灣中文語速與 ASR 雙重防呆**：內建 `(N - 1) × 3` 字數檢查器 (`scripts/flow_stage.py check-lines`) 防止語速過快；歸檔 (`collect --shots shots.json`) 時可自動以 ASR（`faster-whisper` / `whisper` / `GEMINI_API_KEY`）比對台詞是否唸錯或重複。
5. **純 `ffmpeg` 一鍵成片**：自動輸出 `1088x1904`（9:16）或 `1920x1080`（16:9）、手機壓縮版、燒錄繁中字幕、`-16 LUFS` 響度標準化與 `review_1fps.jpg` 審查圖。

---

## 其他電腦安裝教學（3 步驟）

### 步驟 1：確認基礎環境
1. **Antigravity** 已安裝並可使用。
2. **Python 3.10+** 與 **FFmpeg / FFprobe**（需可在終端機直接執行 `ffmpeg -version` 且包含 `drawtext` 濾鏡）。
   - Windows 可用 `winget install Gyan.FFmpeg`
   - macOS 需安裝完整版（一般版缺少 `drawtext` 字幕濾鏡）：
     ```bash
     brew install ffmpeg-full
     echo 'export PATH="$(brew --prefix)/opt/ffmpeg-full/bin:$PATH"' >> ~/.zshrc
     ```
3. **Chrome 瀏覽器**（已登入你的 Google Flow 帳號 `https://flow.google.com/`），並開啟遠端偵錯：
   - 在 Chrome 網址列輸入 `chrome://inspect/#remote-debugging`
   - 勾選 **Allow remote debugging for this browser instance**。
4. Antigravity 的 `chrome-devtools` MCP 伺服器設定已啟用 **`--autoConnect`**（或對應遠端偵錯連線參數）。

### 步驟 2：安裝本技能到 Antigravity 全域技能目錄

在終端機執行：

**Windows (PowerShell)**：
```powershell
git clone https://github.com/puti001/puti-flow-video.git "$env:USERPROFILE\.gemini\config\skills\puti-flow-video"
```

**macOS / Linux**：
```bash
git clone https://github.com/puti001/puti-flow-video.git "$HOME/.gemini/config/skills/puti-flow-video"
```

> 註：之後要更新技能，只要進該資料夾執行 `git pull` 即可。

### 步驟 3：開始使用

打開 Antigravity（或建立一個新的影片專案資料夾），直接對它說：
> 「用 `puti-flow-video` 幫我做一支 9:16 的短片，主題是：＿＿＿，照預設開跑！」

Antigravity 就會自動完成腳本、連線 Google Flow 建角綁音色、生成首幀給你確認、拍出影片並用 `ffmpeg` 剪輯上字幕交片。

---

## 工具腳本說明

- `scripts/flow_stage.py`
  - `check-lines <shots.json> --strict`：檢查每鏡台詞是否超過 `(N - 1) × 3` 字數上限
  - `stage <image>` / `clean`：中轉本地圖片至系統暫存區供 `chrome-devtools` 上傳
  - `collect --file <下載.mp4> --out <shots/v01/flow_raw.mp4> [--shots <shots.json>]`：驗證視訊與音軌後安全歸檔；若提供 `--shots` 或 `--expected-text` 且環境有 `faster-whisper`、`whisper` 或 `GEMINI_API_KEY`，自動執行 ASR 台詞核對與異常重複字偵測
- `scripts/assemble.py`（macOS 請改用 `python3`）
  - `python scripts/assemble.py shots.json --work-dir shots --out-dir cut`：自動合成 1080p 成片（直式為 1088×1904 近似 9:16）、手機版與 `review_1fps.jpg`
