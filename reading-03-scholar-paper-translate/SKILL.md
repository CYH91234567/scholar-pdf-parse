---
name: scholar-paper-translate
description: 面向科研 PDF 的可核验文献翻译流水线：解析 PDF、锁定术语表、按语义边界分段、逐段产出双语对照与对齐锚点，并核验源文覆盖、数字/引用/公式、否定/限定/因果/转折/条件/时序关系。用户要求翻译论文、期刊文章、预印本，或要术语一致的双语对照、长文续译、译文核验时使用。
---

# Scholar Paper Translate

> 版本 `1.4.1`（2026-11-29）。在 `1.4.0` 的评测入口上补：`result.json` 增加 `answer / translations / terms / metrics` 同义入口（适配不同 `output_contract` 的判分器）、缺 PyMuPDF 时自动 `pip install` 一次、仍失败则 `status=blocked`。解析/分段/术语/核验口径未变（自测 34/34）。

把一篇科研 PDF 变成**可回查、可复核、可复用**的双语对照结果，而不是一段不可定位的译文。

本 Skill 是确定性的“解析 → 术语锁定 → 分段 → 翻译提示 → 合并 → 核验 → 渲染”流水线。翻译动作由调用的 Agent（或人）完成；脚本负责边界、术语、覆盖、对齐和核验，避免漏段、串栏、术语漂移和数字/引用丢失。阅读器契约与公式锚点兼容 `nature-reader` 2.1.1 的 `source_map.json`/数学校验口径，差异见 `references/inherited-practices.md`。

## 何时使用

- 用户给出论文 PDF，要求全文或明确章节/页码区间的中英互译。
- 用户要求“术语统一”“双语对照”“段落对齐”“译文核验”“长文分段续译”。
- 用户需要对已有译文做数字、单位、公式、图表编号、文献引用、否定/限定关系的核查。
- 评测/批量运行给了 `/input/case.json`（或任意 `case.json`）时，直接用 `scripts/run_case.py` 走完整流程。
- 不适用于：只想要摘要大意、文学翻译、同声传译、扫描件纯 OCR 识别、PDF 版式还原。

## 评测/容器入口：case.json → result.json

输入在 `/input/case.json`，材料（PDF）与 `task.md` 同目录；工作区写 `/app/work`，最终结果写 `/app/output`。

```bash
python scripts/run_case.py --case /input/case.json --out /app/output --stage prepare
# 读 /app/output/NEXT_STEPS.md 和 /app/work/case/work/prompts/chunk_*.md，
# 把译文逐段写进 /app/work/case/work/out/chunk_*.jsonl
python scripts/run_case.py --case /input/case.json --out /app/output --stage finish
```

- `prepare`：解析 PDF → 锁术语 → 分段 → 生成逐段提示；**同时先写一份 `result.json`**（`status=partial`，逐段带原文、页码、bbox 锚点，译文留空，未译单元列在 `uncertainty`）。不会静默假装已翻译。
- `finish`：`merge → check → render`，把逐段双语、术语表、qa 指标、证据锚点、不确定项写回 `result.json`；未译完时 `status=partial`，`completeness_rate` 如实反映完成度。
- `result.json` 字段：`schema / case_id / status / status_reasons / task / results.bilingual / results.term_table / results.counts / field_states / qa / evidence / uncertainty / sources / artifacts / runtime / changes`；另有同义入口 `answer / translations / terms / metrics`，方便不同 `output_contract` 的判分器取值。
- 方向、选集、术语表从 `case.json` 的 `direction / sections / pages / glossary` 读；缺字段时用默认（`en-zh`、全文、参考文献不译），并在 `task.scope` 写明。
- 找不到 PDF、解析或合并失败时写 `status=blocked` + 日志路径（默认 `<work>/logs/*.log`），不伪造译文。
- 依赖：Python 3.10+ 与 `pymupdf`（`run_case.py` 先 `import`，缺了会试一次 `pip install --quiet pymupdf`）；OCR 可选 `rapidocr-onnxruntime`。两者都拿不到就写 `status=blocked`，不猜正文。
- 想手工控制每一步，下面 0–7 的分解命令仍然可用；`run_case.py` 只是把它们串起来并落 `result.json`。

## 快速开始

在 Skill 根目录执行（Windows PowerShell 示例；Linux/macOS 把 `python` 换成对应解释器）：

```powershell
cd <skill-root>
python scripts/translate_pipeline.py ingest `
  --pdf "D:\papers\attention.pdf" `
  --out "D:\runs\attention" `
  --direction en-zh `
  --sections "abstract,1-7" `
  --glossary "resources\glossary_seed_ml_nlp.json"
```

随后按顺序执行：

```powershell
python scripts/translate_pipeline.py plan   --run "D:\runs\attention"
python scripts/translate_pipeline.py prompt --run "D:\runs\attention" --all
# Agent 读取 work/prompts/chunk_*.md，逐段翻译，写入 work/out/chunk_*.jsonl
python scripts/translate_pipeline.py merge  --run "D:\runs\attention"
python scripts/translate_pipeline.py check  --run "D:\runs\attention"
python scripts/translate_pipeline.py render --run "D:\runs\attention"
```

产物在 `D:\runs\attention\`：

| 文件 | 用途 |
| --- | --- |
| `bilingual.md` | 人读的双语对照，逐段带段号、页码、块锚点、译注 |
| `alignment.jsonl` | 机器可读的段落对齐：原文/译文/页码/bbox/术语/方法/标记 |
| `source_map.json` | 兼容 `nature-reader` 的块/页/图/公式/术语索引；公式用 `E###` 锚点 |
| `glossary_used.tsv` | 实际执行的术语、出现段数、一致率 |
| `translation_report.md` | 术语与范围说明、逐段统计、需人工确认项 |
| `qa_report.json` | 核验指标、状态、失败原因、逐段 flags；`evidence` 单独列空图体/公式 partial/OCR 低置信页 |
| `run_status.json` | 运行阶段、chunk 完成情况、最终状态；有证据复核项时 warnings 带 `evidence:` |
| `work/figure_label_gloss.json` | 可选；图内锁表术语映射，不是完整图注译文 |

## 核心步骤

### 0. 先判输入边界

- 确认 PDF 有文字层：`ingest` 会跑解析后端并给出 `parse/qa_report.json`。扫描件走 OCR，低置信行会标 `SOURCE_UNCERTAIN`；`ocr_failed_pages` 或低分页会生成 `assets/pages/page-XXX.png` 整页图并在 `vision_pages` 暴露，低分页同时写入 `ocr_low_conf_pages`，不要当作确定原文。
- 确认语言方向：`--direction en-zh` 或 `zh-en`。中英混排、公式/表格为图片时，先记录限制，不要假装全文可译。
- 选集必须明确：`--sections "abstract,2.1.2"` 或 `--pages "1-6"`；两者同时给出时取交集。未选集默认全文，但参考文献默认不译。
- `--sections` 的 `1-7` 是整数章节范围；`2.1.2-2.1.3` 是层级点分范围（会包含子节）；`3.2.1 Scaled Dot-Product Attention` 这种带连字符的完整标题按标题名匹配，不会被当成范围。
- 读 `work/manifest.json` 的 `boundary_note`：它列出“已纳入/未纳入”章节。未纳入不是遗漏，是显式边界，必须在交付中保留。

### 1. ingest：解析、切段、抽候选

```powershell
python scripts/translate_pipeline.py ingest --pdf <pdf> --out <run> --direction <dir> `
  [--sections <list>] [--pages <range>] [--parse-dir <cache>] `
  [--glossary <locked.json>] [--seed <seed.json>] [--mode skill|baseline] `
  [--figure-labels map|off]
```

- 阅读顺序由 `stlib/extract.py` 重建：双栏按栏序，跨栏/跨页续接，表格/公式/图注单独定角色。
- `P###` 是阅读顺序段号；超长段按句边界切成 `P###.1/.2`，`char_span` 记录切分位置。
- `figure`/`equation`/`table` 不是普通段落：图不译图内文字，公式 target 必须与 source 逐字一致，表格只译题注与表头。
- 缺资产时自动兜底：OCR 失败/低分页渲染整页图到 `assets/pages/`；题注附近没有 parser figure 时按 drawings/图像 bbox 或页面几何裁图到 `assets/figures/FAUTO_*.png`；公式没有 parser 图片时按 bbox 裁到 `assets/equations/EAUTO_*.png`。三者都写 `vision_pages`/`figure_assets`/`equation_assets`，并在 `boundary_note` 标明“仅用于看版式，不等于内容已译”。
- 图内文字：`figure`/自动裁图的 `caption` 优先读 PDF 文字层（`figure_text_source=pdf_text`，矢量文字，保留排版形式，如 B 的 `dog`/`Token Embeddings`；`Emy`/`Edog` 的下划线可能不完整）；文字层没有时才 OCR（`figure_text_source=ocr`），OCR 框按空间行重排后再写入 `figure_text`。它只作原文证据，不变成翻译单元，也不进入术语/事实核验。
- 图内术语映射（`--figure-labels map`，默认开启，且要求提供 `--glossary`）：只把锁表中 `translate`/`translate+abbr` 且 `target != src` 的命中词替换为目标译名，未知标签保留原文；同时写 `figure_text_gloss`/`figure_text_gloss_terms`/`figure_text_gloss_coverage` 和 `work/figure_label_gloss.json`。它是**部分术语提示，不是完整图注翻译**，不进入译文、术语核验或事实核验；中文（`zh-en`）只在完整标签段命中，避免把 `双曲率加强筋` 拆成 `双curvature加强筋`。`--figure-labels off` 可关闭。
- 产出 `work/units.jsonl`、`work/manifest.json`、`work/glossary.candidates.csv`。

### 2. 锁定术语表（强制约束）

`--glossary` 会复制为 `work/glossary.lock.json`。没有现成表时，用候选 CSV 人工筛 10–30 个核心术语，写成同 schema 的锁表，再重跑 `plan`/`prompt`。

每条术语至少包含：

```json
{"term_id":"T001","src":"attention","target":"注意力","policy":"translate","forbidden":["关注度"]}
```

- `policy`：`translate` 用锁定译名；`keep` 保留原文；`translate+abbr` 用缩写。
- `src_variants` 用于复数和连字符变体；`target_variants` 用于允许的等价译名；`forbidden` 必须是被禁止的错译，不要填目标译名的子串。
- 术语表是**硬约束**：`check` 会逐段统计 required/ok/missing/forbidden，未命中不算通过。
- 改锁表后必须重跑 `plan` 和 `prompt`，否则提示中的术语卡仍旧。

### 3. plan：整节打包，超预算才切

```powershell
python scripts/translate_pipeline.py plan --run <run> [--chunk-words 900] [--single-chunk]
```

- 默认按“整节打包”，只有单节超过预算才按句边界切；避免把一节拆碎导致指代丢失。
- 每个 chunk 携带上一 chunk 的原文尾段和已产出译文尾段作为上下文；`prompt` 会写入。
- `work/plan.json` 记录 chunk 边界、TU 列表、术语数；先检查是否有空 chunk 或异常跨节。

### 4. prompt + 翻译：逐段写 JSONL

```powershell
python scripts/translate_pipeline.py prompt --run <run> --all
```

读取 `work/prompts/chunk_###.md`，按其中的硬规则和术语卡翻译，写入 `work/out/chunk_###.jsonl`：

```json
{"tu_id":"P001","target":"译文","terms":["T001"],"notes":"译法依据/取舍","confidence":"high","flags":[]}
```

- 每个 `tu_id` 只输出一条，不合并、不拆分、不重排。
- 数字、单位、公式、图表编号、文献引用、否定/限定必须原样保留；不确定处写 `⟦UNSURE:原因⟧`，不要猜。
- `notes` 写一句译法依据；`flags` 可用 `SOURCE_UNCERTAIN`、`TERM_CHOICE_UNCERTAIN`、`LAYOUT_FIXUP`。
- 表格另带 `table.header`；公式只回填 target，且与 source 完全一致。

### 5. merge：严格覆盖检查

```powershell
python scripts/translate_pipeline.py merge --run <run>
```

- 校验 tu_id 覆盖、重复、未知；缺段/重复直接报错，不静默补齐。
- 产出 `work/targets.jsonl` 与 `work/merge_report.json`。

### 6. check：硬核验

```powershell
python scripts/translate_pipeline.py check --run <run> [--glossary <locked.json>]
```

核验项包括：完整性、源文覆盖（parser C1 逐字召回/C2 漏段块/C4 栏序）、术语 required/ok/forbidden/extra、数字/引用/作者年份/图表编号/公式占位、否定/only/hedge/比较级的丢失与增写、显式因果/转折/条件/时序提示、未译残留、长度异常、重复译文、`⟦UNSURE` 配对、源低置信未标注。

`qa_report.source_coverage` 是**段落全**的硬证据：`missing_blocks>0`、跨栏/同行冲突或 parser overall=fail 会把 `status` 判为 fail；`low_recall_pages` 只提示回看原页（图内/公式/参考文献文字可能不在所选范围），不单独判失败。`qa_report.evidence` 是独立证据复核，不改变 pass/warn/fail：`figure_text_failures`（空图体/缺资产）、`formula_text_layer_partial`/`formula_text_layer_missing`、`ocr_failed_pages`/`ocr_low_conf_pages`/`vision_pages`。有这些项时必须回原页/裁图看图，不能把“pass”理解成图内文字或公式语义已完全核对。

状态口径：

- `pass`：完整性 1.0，源文覆盖 pass，受保护 token 召回 ≥0.90，术语一致率 ≥0.90，无 hard/forbidden。
- `warn`：有非硬告警或术语/事实告警，需逐条看 `qa_report.json`。
- `fail`：完整性、源文覆盖、受保护 token 或术语率不达标；必须修到 pass，或缩范围并显式声明。

`relations` 的 `*_extra`/`*_drift` 是复核信号，不是自动语义判决：否定/only/引用/作者年份增写会进入 `relation_extra_units`；因果/转折/条件/时序提示用显式连接词审计，译文可以合理省略连接词，因此只列入待人工确认清单。

术语误用可先跑 `fix` 回填 forbidden → 锁定译名，但必须读 `work/backfill_log.jsonl` 复核；`fix` 不负责改语义。

### 7. render：交付双语对照

```powershell
python scripts/translate_pipeline.py render --run <run> [--glossary <locked.json>]
```

产出上表列出的文件。`bilingual.md` 每段都有 `P###`、页码/页跨度、块锚点、原文、译文、译注；公式有 `E###` 锚点、`$$...$$` 与 `assets/equations/` 原式 crop；有 `equation.text_layer` 时另显示“按字号还原上下标”的文字层（并标 partial/相似度，仍以原图为准）。`alignment.jsonl` 是逐段机器对齐，`source_map.json` 是兼容 reader 的块/页/公式索引，供复核与二次编辑。题注带 `figure_asset` 时会在题注上方显示自动裁图，并明确标注“仅核对版式，图内文字不做完整翻译”；`figure_text` 同时标注来源是 `pdf_text` 还是 `ocr`。有 `figure_text_gloss` 时在图内文字下一行显示“图内术语映射（仅锁表命中，非完整翻译）”，并给命中术语与覆盖率；`qa_report.evidence` 会生成“证据复核”节，列出空图体、公式 partial、OCR 低置信页。

## 硬规则（翻译时不可违反）

1. **段号一对一**：一个 `tu_id` 一条译文；不合并、不拆分、不重排。
2. **术语锁定**：原文出现锁表术语时，必须使用锁定译名；禁用变体不得出现。
3. **数字/单位/编号零改写**：小数、百分比、年份、页码、`[12]`、`Fig. 1`、`Table 2`、`Eq. (1)` 原样保留。
4. **公式保护**：`role=equation` 的 target 与 source 逐字一致；正文公式占位不得改写。
5. **否定/限定/关系显式**：not/no/never/without/only/solely/at most/rather than 必须译出；because/however/if/before 等显式因果/转折/条件/时序不能改成相反或无条件。
6. **不补原文没有的内容**：不得增加原文没有的否定、only 限定、引用编号、数字或锁表术语；原文截断、指代缺失、表格串行时，用 `⟦UNSURE:原因⟧` 标注，不擅自补主语或结论。
7. **图表分工**：图注/表题/表头翻译，图内文字与数据格不动；`figure_text_gloss` 只替换锁表命中术语，未知标签保留原文，不得把它当整图译文。
8. **参考文献不译**：默认保留原文；如用户明确要求译参考文献，另开范围并标注。

## 异常处理

- **无文字层/扫描件**：解析后端自动 OCR；低置信行标 `SOURCE_UNCERTAIN`，交付中列“需人工看图复核”清单。
- **双栏/跨栏粘连**：`extract.py` 重建栏序并合并跨栏/跨页续接；若仍有残片，按 `failure-modes.md` 缩范围或人工接续，并在 `layout_fixup`/`notes` 记录。
- **表格单元格混入正文**：不要硬译残片；把该段标 `SOURCE_FRAGMENT`，在报告中列为“表格区未纳入”，必要时只译题注/表头。
- **公式被排版切碎**：保留符号与编号，标 `equation_note`；不要用自然语言“解释”公式。
- **原文残缺/语言混杂**：用 `⟦UNSURE:…⟧`，并在 `qa_report.json` 的待确认清单中列出。
- **参考文献无法解析**：`--refs` 才纳入；默认不译，不把裸编号当正文。

详细排查见 `references/failure-modes.md`；解析后端的已知边界见 `references/pdf-parse-limits.md`。

## 质量自检

```powershell
python scripts/selftest.py
```

应输出 `34/34 cases passed`。自测覆盖：正常 en-zh、正常 zh-en（含英文目标大小写）、缺段、数字丢失、否定丢失、否定增写、显式因果提示丢失、禁用术语、术语增写、公式改写、公式锚点/source_map、页索引、中文表格残片清理、双语表题尾/图题块合并、栏间孤片段合并、扫描页 OCR 回退、OCR 失败页可见、低置信 OCR 页预览、图注缺图自动裁图、已有 parser 图不重复裁图、公式缺图自动裁图、带连字符章节名选集、点分章节范围、尺寸/表格数字不误判章节标题、图内文字附加但不变成翻译单元、图内文字不泄漏到正文单元、矢量图文字优先于 OCR、图内术语映射（长词优先/未知标签保留）、中文复合标签不被拆开、公式上下标检测、证据复核、小数不被拆成子串、源文漏块阻断 pass。

交付前人工抽查：

- `bilingual.md` 任取 3 段，能否用 `P###` + 页码 + `alignment.jsonl` 回到原文。
- `qa_report.source_coverage` 的 `missing_blocks` 是否为 0、`cross_column` 是否为 0；`low_recall_pages` 是否已回原页。
- `glossary_used.tsv` 的每个高频术语，标题/摘要/正文/图注/结论是否同译名；`term_extra_units` 是否只是允许的同义替换。
- `qa_report.json` 是否有 hard flag、`relations.*_extra/_drift`、`⟦UNSURE`、未纳入范围、需人工确认项。
- 表格/公式/图是否只译了该译的部分。

## 文件地图

- `scripts/translate_pipeline.py`：CLI 主入口（ingest/plan/prompt/merge/check/fix/render/status/compare）。
- `scripts/run_case.py`：评测入口，`case.json → /app/output/result.json`（prepare/finish 两阶段）。
- `scripts/stlib/extract.py`：栏序、段落、角色、续接、选集。
- `scripts/stlib/glossary.py`：术语匹配、审计、回填、候选、处方、图内术语映射。
- `scripts/stlib/checks.py`：核验器、状态判定、源文覆盖（`source_coverage`）与证据复核（`evidence_review`）。
- `scripts/stlib/render.py`：双语 Markdown、alignment、source_map、报告。
- `scripts/parse_pdf.py` + `scripts/sparse/`：PDF 解析后端（表格/公式/参考文献/OCR/QA）。
- `resources/glossary_seed_*.json`：ML/NLP、BERT、复合材料三份种子术语表；`glossary_seed_bert_plus_ml.json` 是 B 案例使用的 BERT+ML 合并锁表（91 条）。
- `resources/glossary.schema.md`：术语表字段与维护规则。
- `resources/style-rules.md`、`resources/annotation-rules.md`：文体与不确定标注。
- `references/output-contract.md`：输出 schema 与段号/对齐约定。
- `references/inherited-practices.md`：与 `nature-reader` 的继承/差异/兼容。
- `references/workflow.md`：完整命令参数、选集/复跑/对照实验流程。
- `references/qa-checklist.md`：指标口径与人工复核清单。
- `references/failure-modes.md`：异常处置。
- `references/pdf-parse-limits.md`：解析后端已测边界。
- `examples/minimal.md`：最小调用示例（示例输出，不是案例答案）。

## 限制

- 不自动调用 LLM 翻译；它生成提示、校验结果，翻译由 Agent/人执行。这样每次译文都可追溯、可重跑。`run_case.py` 只做装箱与核验落盘，不替你写译文。
- 不还原 PDF 版式，不做图表语义理解；题注缺 parser 图时会自动裁图供核对，图内文字会尽量从 PDF 文字层或 OCR 回看，并可在提供锁表时做**术语级部分映射**（`figure_text_gloss`），但**不做完整图注翻译**，也不能替代多模态复核。
- 公式只做保真近似与编号保护；A 的 PDF 文字层把上下标/根号拉平，因此输出同时给原式 crop 与“按字号还原上下标”的文字层（带 `text_layer_similarity`/`text_layer_partial`），复杂矩阵/分段函数必须对照原页；缺 parser 公式图片时会按 bbox 自动裁 `EAUTO_*.png`。
- 公式 `E###` 锚点与 `source_map.json` 对齐，但不等于公式语义已被验证；公式渲染正确性仍需人工看原图。
- 中文双栏的表格/栏间残片仍是高风险区；遇到时缩范围或人工接续，不能把残片当完整句翻译。章节数字/尺寸噪声（如 `64 mm`、`±1`）已不再被当作标题，但任意嵌套表格仍需人工审计。
- 扫描页没有文字层时，`extract` 会把解析器的 OCR blocks 转成翻译单元并标 `OCR_SOURCE`/`LOW_CONF_OCR`；OCR 失败页或低分页会额外生成 `assets/pages/page-XXX.png` 并在 `vision_pages` 暴露。OCR 字错和低置信段仍必须对照原页，不能把 OCR 文本当成逐字真值。
- `qa_report.evidence` 只提示“哪里需要回原页看图”，不是自动判定对错；空图体、公式 partial、OCR 低置信页不会让 `status` 变成 fail，除非它们同时触发完整性/术语/事实硬指标。
- `source_coverage` 复用解析后端的 C1/C2/C4 结果：它能证明 parser 没有漏块、没有串栏，但不等于“语义段落划分绝对正确”；没有 `parse_dir/qa_report.json` 时状态为 `unknown`，整体 `status` 判 `fail`，不能声称已核验源文覆盖。
- `relations` 的因果/转折/条件/时序是**显式连接词审计**，不是完整语义蕴含证明；译文可合理省略连接词，命中 `*_missing` 时必须人工读原段，不能只凭计数改译。
- `term_extra` 是“译文出现锁表译名但原文未出现对应术语”的复核信号；它不自动判错，因为同义替换或隐含复指可能合法，但必须确认没有无依据增写。
- 正式评分案例由组织方下发；本 Skill 自带的三份种子表和本地演练不构成预制答案。


