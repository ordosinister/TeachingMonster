# TeachingMonster — Progress

> GitHub: ordosinister/TeachingMonster
> Branch: main

## Current Focus
整理 HTML Slide Pipeline 的輸入契約：course requirement 定義課程目標與範圍，processed file 提供教材內容，persona 描述目標受眾。完成這套資料在 Blueprint 與 review agents 之間的傳遞後，需恢復並驗證影片生成各階段。

## TODO
- [ ] 比較 faster-whisper 與 openai-whisper 的實際轉錄速度及記憶體使用量。
- [ ] 補充單元測試與品質檢查工具（ruff / black）
- [ ] 驗證 blueprint cache 在多次 request_id 下的命中行為
- [ ] 驗證 slide_audit → feedback → finetuning agent loop 的收斂行為
- [ ] 補充 image/run.py 的錯誤處理與重試邏輯（目前使用 while True 無上限重試）
- [ ] 驗證 extractors/pdf/ parser 在真實 PDF 上的圖像解析與內容提取正確性
- [ ] 驗證 extractors/word/ parser 在真實 DOCX 上的圖片提取正確性
- [ ] 評估 extractors/powerpoint/ 與 extractors/word/ 共用 generation_pipeline 抽象的可能性
- [ ] 更新 registry.yaml：將 TeachingMonster 的 quality.checks 從空陣列補上基礎項目

## Done (recent)
### 2026-12-15 subtitle generator 改用 faster-whisper
- [x] `src/pipeline/subtitle_generator/run.py` 與 `src/sop_v2/audio/run.py` 改用 faster-whisper `WhisperModel`，CPU 推論設定為 int8，保留語言設定與 word timestamp 參數。
- [x] SOP v2 STT 以 `asyncio.Semaphore(4)` 和執行緒池同時轉錄最多 4 頁；faster-whisper 設定 `num_workers=4`、`cpu_threads=1`。
- [x] `requirements.txt` 加入 `faster-whisper>=1.2.1`；TeachingMonster Conda 環境已有 faster-whisper 1.2.1、CTranslate2 4.9.0。
- [x] faster-whisper 模型快取目錄加入 `.gitignore`。
- [x] `src/sop_v2/run.py` 接收 PDF、persona、language 參數；按 PDF 路徑、persona 與 language 隔離快取，並將影片複製到共用訓練影片目錄。
- [x] SOP2 TTS 失敗時立即中止；旁白指示依 `en`、`de`、`vi`、`zh-tw`、`zh-ch` 選擇對應語言與口音模板；輸出影片沿用 PDF stem 命名。
- [x] 新增 SOP2 桌面介面：選擇資料夾後列出 PDF、選擇旁白語言、輸入 persona、執行流程並在視窗內查看日誌。

### 2026-12-15 Blueprint 輸入資料流統一
- [x] CLI 將 `course_requirement` 與 `persona` 設為必填參數，從 `processed_file.results` 組合 `learning_raw_material`。
- [x] Cache key 納入課程需求、教材內容、persona 與語言，避免不同輸入共用生成快取。
- [x] Blueprint 將三個欄位寫入 `data/<request_id>/<cache_key>/input.json`；slide audit、feedback、finetuning 與 consistency check 使用同一路徑及欄位。
- [x] 更新 Blueprint、review 與 consistency prompts，區分課程範圍和教材事實來源；教材內容為空時可使用模型領域知識。
- [x] 17 個修改的 Python 檔案通過 AST 語法解析，`git diff --check` 通過；LangChain prompt runtime validation 尚未完成。

### 2026-12-11 src/pipeline 整合字幕生成 (移植自 sop_v2)
- [x] 新增 src/pipeline/subtitle_generator/ 模組：
  - run.py: Whisper STT + LLM correction pipeline
  - structured_output.py: 復用 sop_v2 CorrectedSubtitles / CorrectedSegment
  - correction_pipeline.py: 復用 sop_v2 校正 prompt 與 pipeline
- [x] 修改 src/pipeline/renderer/run.py：
  - HTML Player 模板加入 #subtitle-overlay CSS 與 .subtitle-text 樣式
  - JavaScript setTimeout 根據 start_time/end_time 控制字幕淡入淡出
  - 新增 _collect_subtitles() 輔助函數，讀取 slide_{N}_subtitles.json
  - render_video() 接受 subtitle_paths 參數
- [x] 修改 src/pipeline/run.py：
  - 新增 Stage 7 字幕生成（帶 JSON cache: stage_7_subtitles）
  - render_video() 呼叫傳入 subtitle_paths
  - result.json 輸出 subtitle_paths
  - Stage 重新編號：6.5→7, 7→8, 8→9
- [x] 修復 render_video 中 image_files → image_paths 變數名錯誤
- [x] 通過 end-to-end 測試，無異常


### 2026-11-11 SOP audio STT 改用 ProcessPoolExecutor 並行
- [x] src/sop/audio/run.py：移除 asyncio + async function，改用 ProcessPoolExecutor(max_workers=4)
- [x] 新增模組級 worker 函式 _init_whisper_worker / _transcribe_one，每個 process 獨立 load whisper model
- [x] STT 與 correction 分離階段：先並行 transcribe 收集 stt_results，再依序跑 correction pipeline + 存字幕
- [x] 語法驗證通過：src/sop/audio/run.py

### 2026-11-10 SOP v2 邏輯正式併入 src/sop
- [x] 複製 `src/sop_v2/renderer/` -> `src/sop/renderer/`（HTML + Playwright 影片渲染器）
- [x] 更新 `src/sop/run.py`：入口改為呼叫 `src.sop.renderer.run`（取代舊 moviepy-based `video_gen`）
- [x] 同步 `src/sop/audio/run.py`：加入 `subtitle/` 目錄自動建立與字幕快取機制（已有字幕則 skip）
- [x] 語法驗證通過：`src/sop/run.py`、`src/sop/audio/run.py`、`src/sop/renderer/run.py`


### 2026-11-10 SOP v2 HTML Renderer (full-screen image + subtitle overlay + Playwright)
- [x] 新建 `src/sop_v2/renderer/`：HTML-based 影片渲染器，取代 moviepy-based `video_gen`
- [x] `src/sop_v2/renderer/run.py`：
  - 讀取 `image/slide_{N}_image.png` 並 base64 嵌入 HTML
  - 讀取 `subtitle/slide_{N}_subtitles.json`，以 JS timer 控制字幕出現/消失時間
  - 使用 `mutagen.mp3` 讀取 `audio/slide_{N}_audio.mp3` 取得每頁時長
  - 生成 `player.html`：1920x1080 全螢幕圖片 + 底部字幕 overlay，自動換頁
  - Playwright 錄製 viewport 為 silent webm
  - ffmpeg concat 混音，輸出 `output.mp4`（libx264 + aac）
- [x] `src/sop_v2/run.py`：改呼叫 `run_renderer.main(source_dir)`，pipeline 完整串接
- [x] 語法驗證通過：`src/sop_v2/renderer/run.py`、`src/sop_v2/run.py`


### 2026-11-10 專案結構重組（src/logic/writers + src_v2 + sop_writers 合併）
- [x] 新建 `src/blueprint/`：由 `src/logic/writers/blueprint/` 遷移（agent、post_processing、system_prompt_warehouse、generation_pipeline、run.py、structured_output）
- [x] 新建 `src/pipeline/`：由 `src_v2/` 遷移（slide_layout、image_generator、audio_generator、html_embedder、renderer、validator），`run_v2.py` → `src/pipeline/run.py`
- [x] 新建 `poc/`：收納 `src_v2/run_concept.py` 與 `src_v2/slide_content/`（POC 專用簡化內容生成器）
- [x] 新建 `legacy/v1/`：收納舊版 `src/logic/writers/` 中已淘汰的 adaptation / image / audio / video_gen
- [x] 新建 `src/sop/`：由 `src/logic/sop_writers/` 遷移（PDF 頁面轉圖 + 語音旁白 pipeline）
- [x] 更新所有 import 路徑：`src.logic.writers.blueprint` → `src.blueprint`、`src_v2.*` → `src.pipeline.*`、`src.logic.sop_writers` → `src.sop`、`src.logic.writers.adaptation/image/audio/video_gen` → `legacy.v1.*`
- [x] 刪除空目錄 `src/logic/`、`src/logic/writers/`、`src_v2/`
- [x] 語法驗證通過：`src/pipeline/run.py`、`poc/run_concept.py`、`run.py`、`src/blueprint/run.py`

### src_v2 投影片 Pipeline（內容 + 統一視覺風格 + 兩階段排版 + 圖像生成 + 檢驗）
- [x] src_v2/slide_content/models.py: SlideBase（+slide_title）+ LessonBlueprint
- [x] src_v2/slide_content/prompts.py: SYSTEM_PROMPT（繁體中文，4 頁結構）
- [x] src_v2/slide_content/pipeline.py: create_slide_content_pipeline
- [x] src_v2/slide_content/run.py: generate_slide_content（含 retry）
- [x] src_v2/slide_layout/models.py: SlideImagePrompt + SlideLayout（兩階段模型）
- [x] src_v2/slide_layout/prompts.py: IMAGE_PROMPT_SYSTEM_PROMPT（注入 VISUAL_GUIDANCE）+ LAYOUT_SYSTEM_PROMPT
- [x] src_v2/slide_layout/pipeline.py: create_image_prompt_pipeline + create_slide_layout_pipeline
- [x] src_v2/slide_layout/run.py: generate_slide_layouts_two_stage（Semaphore(4) × 2）
- [x] src_v2/slide_layout/models.py: SlideImagePrompt.image_prompt 描述改為要求 Positive Prompt / Negative Prompt 兩段式格式
- [x] src_v2/slide_layout/prompts.py: IMAGE_PROMPT_SYSTEM_PROMPT 明確要求輸出 Positive/Negative Prompt 格式，並包含人物負面詞清單
- [x] src_v2/slide_layout/prompts.py: LAYOUT_SYSTEM_PROMPT 新增 VISUAL_GUIDANCE Input，配色必須嚴格遵循統一色板
- [x] src_v2/slide_layout/run.py: _generate_image_prompts 接收 anti_patterns 參數，傳遞至 pipeline
- [x] src_v2/image_generator/__init__.py
- [x] src_v2/image_generator/visual_style.py: VisualStyle（因果順序: style_category → rationale → tone_descriptor → anti_patterns → visual_guidance）
- [x] src_v2/image_generator/run.py: generate_images（AsyncOpenAI, Semaphore(4), visual_guidance 前置於 prompt, 尺寸映射, 重試邏輯）
- [x] src_v2/validator/html_validator.py: QuickValidator
- [x] src_v2/run.py: 總入口 orchestator（content → visual_style → image_prompt → layout → validate → image_gen → save JSON）
- [x] src_v2/audio_generator/pipeline.py: TTS vibe/instructions generation pipeline（參考 src/logic/writers/audio SYSTEM_PROMPT）
- [x] src_v2/audio_generator/run.py: AsyncOpenAI gpt-4o-mini-tts audio generation（Semaphore(4), MP3 duration via mutagen）
- [x] src_v2/run.py: Stage 5 Audio Generation 整合（build_instructions 以 visual_style.tone_descriptor 為 vibe）
- [x] src_v2/run.py: 全 pipeline cache 機制（_CacheManager, SHA256(user_input+ persona) cache_key, 每 stage 獨立 JSON cache）
- [x] src_v2/html_embedder/run.py: 批次將圖片以相對路徑 embed 到 slide HTML（找 dashed border placeholder 替換為 img）
- [x] src_v2/renderer/run.py: 影片渲染器（embed 圖片 + 自動翻頁 player.html + Playwright 錄製影片 + ffmpeg 混音輸出 output.mp4）
- [x] src_v2/run.py: Stage 6 重構為 Render Video（整合 images + audio + Playwright + ffmpeg），原 Save Results 變為 Stage 7


### src_v2 Pipeline 修正與完善
- [x] src_v2/renderer/run.py: 修正 video_files 選擇邏輯（改為按 mtime 排序取最新，修正原本按字母排序抓到舊檔的 bug）
- [x] src_v2/renderer/run.py + html_embedder/run.py: 修正 _PLACEHOLDER_RE 與 style_match regex，支援單引號與雙引號 style 屬性，解決圖片無法 embed 的問題
- [x] src_v2/slide_layout/prompts.py: LAYOUT_SYSTEM_PROMPT 新增字級規格（標題 48~64px、正文 28~36px，一律使用 px 禁止 rem/em）與行距/間距要求
- [x] src_v2/slide_layout/prompts.py: LAYOUT_SYSTEM_PROMPT 新增 IMAGE_TYPE=None 時的排版規則（移除圖片預留區、文字區 flex:1 置中、單欄全寬）
- [x] src_v2/run.py: Stage 編碼重整（1.5→2、2→3、3→4、4→5、5→6、6→7、7→8），cache key 同步更新
- [x] src_v2/run.py: 輸出目錄重構（data/src_v2_output/cache/{key}/ → data/{key}/），CacheManager 直接以 output_dir 為 cache 根目錄
- [x] src_v2/audio_generator/run.py: TTS 改為 gpt-4o-mini-tts（原 tts-1-hd），回傳音檔時長

### Prompt 工程：統一術語與語言規則
- [x] src/logic/writers/blueprint/system_prompt_warehouse/background.py: 新增 Terminology 詞彙表（SOURCE/TARGET/PEDAGOGICAL_STATE/presentation pipeline），移除未定義的 LearnerModel
- [x] src/logic/writers/blueprint/system_prompt_warehouse/presentation.py: Goal 與 Inputs 改為自包含定義（明確標註 SOURCE 教材、TARGET 受眾、PEDAGOGICAL_STATE 來源），新增 Terminology 詞彙表
- [x] src/logic/writers/blueprint/system_prompt_warehouse/decompress.py: Goal 與 Inputs 改為自包含定義，新增 Terminology 詞彙表（含 Draft/PERSONA 同義詞），統一 PERSONA → STUDENT_PERSONA（TARGET 受眾）
- [x] src/logic/writers/blueprint/system_prompt_warehouse/presentation.py: 新增 Rule 9 — 輸出語言依 STUDENT_PERSONA 地區自動判斷（中國大陸→簡體中文、台灣/香港→繁體中文）
### extractors 統一重構：PowerPoint / PDF / Word pipeline 標準化
- [x] extractors/powerpoint/generation_pipeline.py: 改為 ChatPromptTemplate + MessagesPlaceholder（移除 build_standard_chat_prompt_template 依賴）
- [x] extractors/powerpoint/main.py: print() → logging.info()，加入 request_id / 耗時記錄
- [x] extractors/powerpoint/parser.py: 移除 win32com / pptx_to_pdf 廢棄程式碼
- [x] extractors/pdf/__init__.py: **新增 PDF 專屬 SYSTEM PROMPT**（參照 PowerPoint 結構，改為頁面圖像輸入）
- [x] extractors/pdf/parser.py: **全面重構** — 移除 PowerPoint 結構化解析，改為 pymupdf 頁面轉 JPEG Base64
- [x] extractors/pdf/generation_pipeline.py: 改為 ChatPromptTemplate + MessagesPlaceholder
- [x] extractors/pdf/main.py: 改為 logging、加入 request_id 記錄、修正 hash 邏輯
- [x] extractors/word/generation_pipeline.py: 改為 ChatPromptTemplate + MessagesPlaceholder
- [x] extractors/word/main.py: print() → logging.info()，加入 request_id 記錄，測試檔案改為 `勞工道德管理培訓教材.docx`
- [x] extractors/word/parser.py: 加入 subprocess import（支援外部工具呼叫）
- [x] requirements.txt: 修正依賴格式（pymupdf / python-docx / docling 分行）
- [x] run.py: 改為支援 pptx/pdf 自動判斷入口、DEV 模式、測試檔案改為 PDF

### writers 修正與優化
- [x] src/logic/writers/blueprint/run.py: 修正 `create_decompression_pipeline` 函數名（原為 `create_decompress_pipeline`）；json.dump 加入 `ensure_ascii=False`
- [x] src/logic/writers/image/run.py: OpenAI image generation 加入固定 `size="1792x1008"`
- [x] src/logic/writers/video_gen/run.py: 加入 PIL / numpy import；改為 logging.info；移除 cropped 尺寸修正邏輯（改由上游控制）；暫時註解掉 preset / audio_bitrate / movflags / logger 參數

### extractors 擴充：新增 Word DOCX parser 草稿
- [x] extraction/ → extractors/ 目錄統一並清理遺留引用（shared/pipeline.py 刪除、pptx.py → powerpoint/__init__.py 遷移）
- [x] extractors/word/__init__.py: 企業培訓語境 SYSTEM PROMPT（對照 PowerPoint 版本，改為 Word Document Analyst）
- [x] extractors/word/parser.py: DOCX 結構解析（段落含 style、表格、內嵌圖片 zip/xml 提取）
- [x] extractors/word/generation_pipeline.py: LangChain pipeline 使用 build_standard_chat_prompt_template + image_caption model
- [x] extractors/word/main.py: 入口 run(docx_path)，含 SHA256 快取與 data/{hash}/input.json 輸出
- [x] requirements.txt: 新增 python-docx

### 全系統語境遷移：K-12 STEM → 企業內訓
- [x] blueprint/system_prompt_warehouse/background.py: 固定跨區域落差診斷 SYSTEM PROMPT（source-region → target-region）
- [x] blueprint/system_prompt_warehouse/presentation.py: 重寫為企業教案生成，加入 dependency-first sequencing、在地化改寫策略
- [x] blueprint/system_prompt_warehouse/decompress.py: 重寫為骨架 draft 豐富化，強調 teaching_adjustments 直接實作、PERSONA 語言能力約束
- [x] blueprint/agent/slide_audit/__init__.py: prereq/jargon SYSTEM PROMPT 以 COURSE_REQUIREMENT + KNOWLEDGE_GAPS + PERSONA 三角定位缺口
- [x] blueprint/agent/feedback/__init__.py: 注入 PERSONA context，Cultural Adaptation 從 PERSONA 視角評判
- [x] blueprint/agent/finetuning/__init__.py: 改寫為 gap bridger，要求直接將 SLIDE_AUDIT 缺口轉為 bridging content
- [x] blueprint/post_processing/consistency_check.py + __init__.py + generation_pipeline.py: 一致性檢查與修正 pipeline，明確區分 contradictions / coverage gaps / cultural residues 三種 issue 的修正規則
- [x] image/visual_style/__init__.py: 重寫為企業培訓視覺風格指導，移除 K-12 術語
- [x] image/image_logic/__init__.py: 重寫圖像分類決策，從「數學/物理向量圖」改為「概念圖 vs 數據可視化」
- [x] audio/__init__.py: 重寫語音風格指導，從 AP-level teacher 改為 enterprise training narrator，以 seniority 取代 grade level

### Agent 模組清理與重構
- [x] 移除 blueprint/agent/jargon_overload/、prerequisite_gap/、mathematic_coder_v2/（未使用）
- [x] feedback_v2/ → feedback/、finetuning_v2/ → finetuning/ 目錄重命名
- [x] post_processing/math_validation.py + concept_supervision.py 刪除（STEM 真理驗證不適用企業內訓）
- [x] slide/ → image/ 目錄遷移（image_logic/、image_matplotlib/、visual_style/、render_prompt.py）
- [x] tts/ → audio/ 目錄遷移（run.py、generation_pipeline.py）

### Pipeline 結構統一
- [x] 所有 pipeline 統一使用 build_standard_chat_prompt_template()（generation_pipeline.py、create_slide_pipeline、consistency_check 等）
- [x] blueprint/run.py: 新增 (course_requirement, persona) 指紋快取機制，持久化 pedagogical_state
- [x] image/run.py: 模型升級 gpt-image-2 → gpt-image-2.5-sunburst/flare，source_dir 路徑修正為 {request_id}/{cache_key}
- [x] video_gen/run.py: 新增 cache_key 參數，修正影片尺寸為偶數，升級輸出編碼參數（yuv420p / faststart / medium preset / 192k audio）

### Prompt 結構標準化
- [x] 所有 SYSTEM PROMPT 統一為 #Goal/#Role/#Inputs/#Rules/#Constraints/#Output Markdown 結構
- [x] 所有 Inputs 統一以 <PERSONA> 取代 <STUDENT_PERSONA>，明確包含「受眾地區、語言能力、業務/技術背景」
- [x] 移除所有 STEM/K-12 殘留術語（grade、AP-level、proof、LaTeX、algebraic、vector、physics 等）

### 已知結構性改動
- [x] blueprint/structured_output.py: 移除 subject、target_level、jargon、slide_type、prior_knowledge、inferred_level 欄位
- [x] blueprint/agent/context.py: AgentContext 新增 persona: str 欄位，移除 subject 相關邏輯
- [x] blueprint/run.py: 暫時停用 _save_to_cache（待驗證）

## Known Issues
- 專案尚無統一 formatter / linter（ruff / black 未配置）
- `src/pipeline/run.py` 的 Stage 2–9 目前在工作樹中被註解；CLI 執行只會到 Blueprint 階段，尚不能完成影片生成。
- 本次修改的 Ruff / Black 檢查未通過；目前 Python 環境缺少 `langchain_core` 與 `mypy`，prompt runtime validation 和 mypy 尚未執行成功。
- image/run.py 部分錯誤處理使用 while True 無上限重試
- extractors/pdf/ parser 改用 pymupdf 頁面圖像後，尚未在真實 PDF 上驗證內容提取正確性（特別是表格與圖表）
- extractors/word/ 尚未在真實 DOCX 上驗證圖片提取（僅語法 parse 通過）
- video_gen/run.py 暫時註解掉 preset/audio_bitrate/movflags/logger，輸出品質待驗證
