# 输出契约与段号/对齐约定

本文件定义 `scholar-paper-translate` 的稳定接口。调用方只需依赖这些字段，不要依赖内部 `stlib` 的临时结构。

## 1. 段号（tu_id）

- `P###`：按阅读顺序编号的翻译单元（translation unit，TU），从 `P001` 起。
- `P###.1` / `P###.2`：同一超长段按句边界切分后的子段；父段 `parent_id` 指向 `P###`，`char_span` 给出在父段原文中的字符区间。
- 页、栏、块：`page` 为 PDF 页（1-based）；`page_span` 为跨页段的页区间；`column` 为 0-based 栏号；`block_id`/`source_anchor` 为解析块锚点（`S###`/`F###`）。
- `bbox`：`[x0, y0, x1, y1]`，PDF 坐标（左上原点），用于回原页定位。

**不要重编号。** 新增/删除段只能在 `units.jsonl` 层显式操作，并同步 `manifest.json` 计数；否则 `merge`/`check` 会报未知或缺失。

## 2. `work/units.jsonl`

每行一个 TU。关键字段：

| 字段 | 含义 |
| --- | --- |
| `tu_id` | 段号，见上 |
| `source` | 原文（PDF 文字层，已做空格/断词修复；`layout_fixup` 段为人工接续） |
| `role` | `title`/`abstract`/`heading`/`paragraph`/`caption`/`table`/`figure`/`equation`/`equation_note`/`footnote`/`reference`/`meta`/`figure_label` |
| `translatable` | 是否需要译文；`figure`/`equation`/`reference`/`meta` 通常 false |
| `section`/`section_id` | 章节标题与内部 ID |
| `page`/`page_span`/`bbox`/`column`/`block_id` | 证据锚点 |
| `protected` | 受保护 token：numbers/citations/refs/math/urls/eq_numbers/author_years/number_words/latex_cmds |
| `source_flags` | `SOURCE_UNCERTAIN`/`SOURCE_FRAGMENT`/`OCR_LOW_CONF`/`FIGURE_ASSET_AUTO`/`EQUATION_ASSET_AUTO`/`FIGURE_TEXT_VECTOR`/`FIGURE_TEXT_OCR`/`FIGURE_TEXT_LOW_CONF`/`FIGURE_TEXT_UNCERTAIN_TOKENS`/`FORMULA_TEXT_SCRIPTS` 等 |
| `figure_asset` | 可选；题注缺 parser 图时自动裁出的 `assets/figures/FAUTO_*.png`，同时带 `figure_asset_guess`/`figure_asset_bbox` |
| `figure_text` | 可选；图体文字证据，带 `figure_text_source=pdf_text|ocr`、`figure_text_confidence`；不进入翻译/术语核验 |
| `figure_text_status` | 可选；`ok`/`empty`/`missing_asset`/`ocr_failed`，用于证据复核 |
| `figure_text_gloss` | 可选；只把锁表命中的术语替换为目标译名，未知标签保持原文；**不是完整图注翻译**，不进入翻译/术语核验 |
| `figure_text_gloss_terms` | 可选；命中的 `term_id` 列表 |
| `figure_text_gloss_coverage` | 可选；命中字符占比（0–1），用于提示覆盖不足 |
| `equation.text_layer` | 可选；按字号/基线还原上下标的公式文字层，附 `text_layer_similarity`/`text_layer_partial` |
| `layout_fixup` | 可选；人工跨页/跨栏接续说明 |

### 2.1 `work/figure_label_gloss.json`（可选）

当 `ingest` 同时满足 `mode=skill`、提供 `--glossary` 且图内映射开启时生成。它只记录“锁表命中的图内术语”，schema 为 `scholar-paper-translate/figure-label-gloss@1`，包含 `tu_id`/`page`/`terms`/`coverage`。**它不对应译文，不进入 `targets.jsonl`、术语核验或事实核验**；未知标签仍保留在 `figure_text`。C 案例的 `双曲率加强筋` 不会被 `曲率` 拆成 `双curvature加强筋`，因为中文按完整标签段匹配。

## 3. `work/out/chunk_###.jsonl`（翻译输出）

```json
{
  "tu_id": "P001",
  "target": "译文",
  "terms": ["T001", "T002"],
  "notes": "一句译法依据",
  "confidence": "high|medium|low",
  "flags": ["SOURCE_UNCERTAIN", "TERM_CHOICE_UNCERTAIN", "LAYOUT_FIXUP"]
}
```

- 表格另带 `table.header`：与源表头单元格等长的字符串数组；只译表头，不改数据格。
- `equation` 的 `target` 必须与 `source` 完全一致（含编号与符号）。
- 不确定处写 `⟦UNSURE:原因⟧`，并在 `flags` 中标相应来源；不要用空译文代替。

## 4. `work/targets.jsonl`

`merge` 后的统一译文表：每条至少含 `tu_id`/`target`/`terms`/`notes`/`confidence`/`flags`；表格含 `table`。`merge_report.json` 记录 `targets`/`missing`/`duplicates`/`unknown`。

## 5. `alignment.jsonl`（根目录与 `work/` 各一份）

每行一段，字段：

```json
{
  "tu_id": "P001",
  "page": 1,
  "page_span": [1],
  "bbox": [152.0, 98.5, 440.0, 116.5],
  "column": 0,
  "section": "Front Matter",
  "section_id": "",
  "role": "title",
  "label": "",
  "source_anchor": "S002",
  "source": "原文",
  "target": "译文",
  "source_sha1": "395316974148",
  "confidence": "high",
  "figure_text": "",
  "figure_text_source": "pdf_text",
  "figure_text_gloss": "",
  "figure_text_gloss_terms": [],
  "figure_text_gloss_coverage": 0.0,
  "equation_text_layer": "",
  "terms": ["C001", "C002"],
  "terms_verified": [],
  "flags": [],
  "info": {"neg_src": 0, "neg_tgt": 0, "hedge_src": 0, "hedge_tgt": 0,
           "causal_src": 0, "causal_tgt": 0, "contrast_src": 0, "contrast_tgt": 0},
  "notes": "译法依据",
  "method": "",
  "table": null
}
```

`terms_verified` 目前由 `glossary_used.tsv`/`qa.json` 承担；`info` 是核验器的诊断信息（包含 `*_extra`/`*_drift` 与显式关系提示计数），不是评分结论。

## 5.1 `source_map.json`（兼容 `nature-reader`）

`render` 同时生成根目录 `source_map.json`。它把 `alignment.jsonl` 重排成 reader 可消费的索引：

- `blocks[]`：`id`（公式为 `E###`，其余为 `P###`）、`tu_id`、`page`、`type`、`original_text`、`translation`、`bbox`、`confidence`、`flags`
- `paper`：标题、源 PDF、方向、页数、边界说明，以及 `source_coverage`（parser C1/C2/C4 的源文覆盖摘要）
- `pages[]`：`page` + `block_ids`
- `figures[]`：图块、`image_path`、`bbox`；题注自动裁图带 `auto_cropped=true` 与 `caption_id`；有文字层时带 `text_ocr`/`text_ocr_source`/`text_gloss`/`text_gloss_terms`/`text_gloss_coverage`
- `equations[]`：`E###`、`tu_id`、`equation_number`、`latex`、`bbox`、`confidence`、`image_path`、`text_layer`/`text_layer_similarity`/`text_layer_partial`
- `glossary[]`：术语、译名、策略、禁用变体

`work/manifest.json` 另含 `ocr_pages`、`ocr_failed_pages`、`vision_pages`/`vision_assets`（失败或低分扫描页整页图）、`figure_assets`（题注自动裁图）、`equation_assets`（公式自动裁图）、`figure_label_gloss`（锁表术语映射计数，可选）；这些是证据字段，不是“已翻译”的声明。

公式在 `bilingual.md` 中有 `<a id="E001"></a>`、`$$...$$` 与 `assets/equations/` 原式 crop；`E###` 与 `source_map.equations[].id` 一一对应。若本机装有 `nature-reader`，可选用其 `validate_reader_math.py` 校验；未安装不影响本 Skill 运行。

## 6. `qa.json` / `qa_report.json`

`qa.json`（工作层）与 `qa_report.json`（交付层）同内容，关键字段：

- `status`：`pass|warn|fail`
- `reasons`：失败/告警原因
- `metrics`：完整性、术语一致率、受保护 token 召回、事实告警、关系缺失/增写/漂移、未译残留、长度异常、重复译文等；`metrics.source_coverage` 与顶层 `source_coverage` 同值
- `source_coverage`：源文覆盖，schema `scholar-paper-translate/source-coverage@1`；含 `parser_overall`/`char_recall`/`missing_blocks`/`cross_column`/`row_conflicts`/`x_jumps`/`low_recall_pages`；`missing_blocks>0` 或跨栏/同行冲突会把 `status` 判 fail
- `evidence`：独立证据复核，含 `figure_text_failures`（空图体/缺资产）、`formula_text_layer_partial`/`formula_text_layer_missing`、`ocr_failed_pages`/`ocr_low_conf_pages`/`vision_pages`；**不改变 `status`**，只提示必须回原页看图
- `flags_by_tu`：逐段 flags（含软关系 `*_EXTRA`/`*_DRIFT`）
- `term_summary`：术语 required/ok/missing/forbidden/extra
- `records`/`checks.jsonl`：逐段核验明细

## 7. 状态语义

| 状态 | 含义 | 交付动作 |
| --- | --- | --- |
| `pass` | 完整性 1.0、source_coverage pass、受保护 token 召回 ≥0.90、术语率 ≥0.90，无 hard/forbidden | 可交付；仍需人工抽查 |
| `warn` | 有非硬告警、事实/术语告警，或需人工确认 | 在报告中列清单，修后再交付 |
| `fail` | 完整性/源文覆盖/受保护 token/术语率不达标 | 不得声称完成；修或缩范围并声明 |

## 8. 范围与“未译”约定

- `manifest.boundary_note` 是范围真值：列出已纳入/未纳入章节；`render` 原样写入 `bilingual.md`。
- `figure` 保留原图，不译图内文字；题注缺 parser 图时自动裁 `assets/figures/FAUTO_*.png` 供核对；`table` 表头双语、数据区保留原图；`equation` 原样显示 `$$...$$` 并配 `assets/equations/` crop（缺图时用 `EAUTO_*.png`）；`equation_note` 只展示原文并提示对照同页公式图。
- 图内文字有锁表命中时，`figure_text_gloss` 只替换命中的术语，并同时给出 `terms`/`coverage`；它仍是**术语提示**，不能当完整图注译文。中文（`zh-en`）只在完整标签段命中，避免把 `双曲率加强筋` 拆成 `双curvature加强筋`。
- 公式文字层被 PDF 拉平（如上标/下标/根号丢失）时，必须明确写“以原图为准”，不得假装文字层就是精确 LaTeX。
- 未译/无法判断必须用 `⟦UNSURE:原因⟧` 或 `flags` 标出，不能留空、不能用模糊措辞掩盖。
