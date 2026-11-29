# 完整工作流与命令参考

## 1. 环境

- Python 3.10+；依赖 `pymupdf`（PyMuPDF 1.24+），扫描件可选 `rapidocr_onnxruntime`。
- 本机验证解释器：`C:\Users\27067\AppData\Local\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe`（Python 3.13.18，pymupdf 2.1）。
- 脚本无网络依赖；不自动调用 LLM。翻译由 Agent/人读取 `work/prompts/*.md` 后写入 JSONL。

安装（如环境缺依赖）：

```powershell
python -m pip install pymupdf
# 扫描件 OCR 可选
python -m pip install rapidocr_onnxruntime
```

## 2. 目录约定

```text
<run>/
├── work/
│   ├── units.jsonl          # 翻译单元
│   ├── manifest.json       # 范围/计数/边界
│   ├── figure_label_gloss.json  # 可选；图内锁表术语映射
│   ├── glossary.lock.json  # 锁定术语表
│   ├── glossary.candidates.csv
│   ├── plan.json
│   ├── prompts/chunk_*.md
│   ├── out/chunk_*.jsonl
│   ├── targets.jsonl
│   ├── merge_report.json
│   ├── checks.jsonl
│   ├── qa.json
│   ├── alignment.jsonl     # 工作副本
│   └── state.json
├── assets/                 # 表格/图原图
├── bilingual.md
├── alignment.jsonl         # 交付副本
├── source_map.json         # 兼容 nature-reader 的块/页/图/公式索引
├── glossary_used.tsv
├── translation_report.md
├── qa_report.json
├── run_status.json
└── compare_baseline.json   # 仅对照实验
```

## 3. ingest

```powershell
python scripts/translate_pipeline.py ingest `
  --pdf <pdf> --out <run> --direction <en-zh|zh-en> `
  [--sections "abstract,1-7,2.1.2"] [--pages "1-6"] `
  [--parse-dir <existing_parse>] `
  [--glossary <locked.json>] [--seed <seed.json>] `
  [--mode skill|baseline] [--figure-labels map|off] `
  [--max-words 220] [--max-chars 420] `
  [--refs] [--meta]
```

- `--sections`：逗号分隔；`abstract` 为摘要，数字区间 `1-7` 表示顶层节 1..7 及其子节，`2.1.2` 为精确子节。标题必须匹配编号，表格残片不会被当成章节。
- `--pages`：1-based，`1-6` 含端点。与 `--sections` 同时给时取交集。
- `--parse-dir`：复用已有 `parse_pdf.py` 输出，省解析时间；缓存必须与 PDF 同源。
- `--glossary`：复制为 `work/glossary.lock.json`；`--seed` 只用于候选提示，不锁定。
- `--figure-labels map|off`：默认 `map`；仅在 `mode=skill` 且提供 `--glossary` 时生效。把图内文字中命中的锁表术语替换为目标译名，写出 `figure_text_gloss` 与 `work/figure_label_gloss.json`；**不是完整图注翻译，不进入译文/术语核验**。`off` 只保留原始图内证据。
- `--mode baseline`：空术语表、单 chunk，用于公平对照；正常翻译不要用。
- `--refs`/`--meta`：纳入参考文献/元信息；默认不译。

**检查点**：

```powershell
Get-Content <run>\work\manifest.json
Get-Content <run>\work\units.jsonl -TotalCount 5
```

看 `boundary_note`、`counts_by_section`、`units_total`；若选区为空，先修 `--sections`/`--pages`，不要继续。

## 4. 术语表锁定

1. 打开 `work/glossary.candidates.csv`，按 `count`/`section` 选核心术语。
2. 写 `work/glossary.lock.json`（或复制 `resources/glossary_seed_*.json` 后改）。
3. 校验：

```powershell
python scripts/translate_pipeline.py ingest ... --glossary work\glossary.lock.json
# 会在 work/glossary_errors.json 报字段/方向/重复 ID 问题
```

字段与策略见 `resources/glossary.schema.md`。

**不要**把目标译名的子串填进 `forbidden`（例如 target `卷积神经网络`，forbidden `卷积神经网`），否则会大量误报。

## 5. plan + prompt

```powershell
python scripts/translate_pipeline.py plan --run <run> [--chunk-words 900] [--single-chunk]
python scripts/translate_pipeline.py prompt --run <run> --all
```

- `plan` 整节打包；单节超预算才按句边界切。每 chunk 带上一 chunk 原文尾段 + 已产出译文尾段。
- `prompt` 输出范围、硬规则、上文、本段术语卡、待译 JSONL、输出 schema。
- 若修改了术语表，必须重跑 `plan` 和 `prompt`。

**检查**：`work/plan.json` 中 chunk 的 `tu_ids` 不应跨节乱跳；`work/prompts/chunk_001.md` 的术语卡应与锁表一致。

## 6. 翻译与写回

读取每个 prompt，按 `tu_id` 逐段翻译，写入 `work/out/chunk_###.jsonl`：

```json
{"tu_id":"P001","target":"...","terms":["T001"],"notes":"译法依据","confidence":"high","flags":[]}
```

要求：

- 一条 `tu_id` 一行；不合并/拆分/重排。
- 数字、单位、引用、图表编号、公式原样。
- 不确定用 `⟦UNSURE:原因⟧`；不要留空。
- 表格 `table.header` 与源表头等长；公式 target 与 source 一致。

## 7. merge + check

```powershell
python scripts/translate_pipeline.py merge --run <run>
python scripts/translate_pipeline.py check --run <run>
```

`merge` 报 `missing/duplicates/unknown`，必须为 0。`check` 输出 `pass|warn|fail`；看 `work/qa.json` 的 `flags_by_tu`。

术语回填（可选，谨慎）：

```powershell
python scripts/translate_pipeline.py fix --run <run>
# 读 work/backfill_log.jsonl，逐条确认替换是否符合语义
```

## 8. render + 验收

```powershell
python scripts/translate_pipeline.py render --run <run>
python scripts/translate_pipeline.py status --run <run>
```

验收：

- `bilingual.md` 的每段有 `P###`、页码、块锚点、原文/译文/译注；公式有 `E###` 与 `$$...$$`，原式 crop 在 `assets/equations/`。
- `alignment.jsonl` 与 `bilingual.md` 段号一致；`source_map.json` 的 `blocks`/`pages`/`equations` 可解析。
- `glossary_used.tsv` 高频术语一致率 1.0。
- `qa_report.json` 无 hard flag；`⟦UNSURE` 已列人工清单。
- `run_status.json` 的 `status_label` 与 `qa_report.json` 一致。
- 可选：用 `nature-reader/scripts/validate_reader_math.py` 检查公式/锚点，见 `references/inherited-practices.md`。

## 9. 公平对照（可选）

同一 PDF、同一选集、同一 tu_id 交集：

```powershell
# 技能运行
python scripts/translate_pipeline.py ingest --pdf <pdf> --out <run_skill> --direction en-zh --sections "abstract,1,2" --glossary <locked.json>
# 基线运行：空术语表、单 chunk、不同提示
python scripts/translate_pipeline.py ingest --pdf <pdf> --out <run_base> --direction en-zh --sections "abstract,1,2" --mode baseline
python scripts/translate_pipeline.py plan --run <run_base> --single-chunk
python scripts/translate_pipeline.py prompt --run <run_base> --baseline
# 两边写回后
python scripts/translate_pipeline.py merge --run <run_skill>; check; render
python scripts/translate_pipeline.py merge --run <run_base>; check; render
python scripts/translate_pipeline.py compare --a <run_skill> --b <run_base> --out <run_skill>\compare_baseline.json
```

`compare` 只在共同 `tu_id` 上算 delta，`delta = a - b`；不能把不同选集硬比。基线只证明“同模型、通用提示 vs 技能流水线”，不是独立模型对比。

## 10. 复跑与清理

- 术语变更：`plan`→`prompt`→`merge`→`check`→`render` 全链重跑。
- 解析规则变更：删 `work/units.jsonl` 后重新 `ingest`；或换新 `--out`。
- `work/out` 旧 chunk 会参与 `merge`；重跑前清空或整目录重建，避免旧译文混入。
- `run_status.json` 的 `phase` 只表示流水线阶段，不替代 `qa_report.json` 的 `status`。
