# QA 口径与人工复核清单

`check` 只证明“可机器核验的部分没有丢”，不证明译文自然、术语在领域内绝对正确。交付前必须人工抽查。

## 1. 机器指标

| 指标 | 口径 | 门槛 |
| --- | --- | --- |
| `completeness_rate` | `units_translated / units_translatable`；缺段/空译文都算未完成 | 必须 1.0 |
| `source_coverage.status` | parser C1 逐字召回 + C2 漏段块 + C4 跨栏/同行冲突 | 必须 pass；`missing_blocks>0`/跨栏/同行冲突判 fail |
| `term_consistency_rate` | 原文出现锁定术语的段中，译文命中锁定译名的比例 | ≥0.90；fail 线 |
| `term_forbidden_hits` | 禁用变体命中数 | 必须 0；否则 warn |
| `term_extra_units` | 译文出现锁表译名但原文未出现对应术语的段数 | 复核信号，不自动判错 |
| `protected_token_recall` | 数字/引用/文献/公式占位/URL 的保留比例 | ≥0.90；fail 线 |
| `fact_flagged_units` | 有 hard 事实类 flag 的段数 | 0 才 pass |
| `relations` | 否定/only/hedge/比较级/引用/编号的缺失、增写、漂移；因果/转折/条件/时序提示缺失 | 缺失应为 0；增写/漂移逐条看 |
| `relation_extra_units` | 否定/only/引用/作者年份/编号增写的段数 | 复核信号；不单独判 fail |
| `residue_units` | 译文中未译残留（非术语、非专名） | 0 |
| `length_outlier_units` | 译文/原文长度比异常（按语言方向阈值） | 0 |
| `duplicate_targets` | 不同段共用同一译文 | 0 |
| `unsure_markers` | `⟦UNSURE` 数量 | 允许，但必须成对并列入人工清单 |
| `source_uncertain_unmarked` | 源低置信但译文没标注 | 0 |

`status`：

- `pass`：完整 1.0、source_coverage pass、protected ≥0.90、term ≥0.90、无 fact/forbidden。
- `warn`：有 fact/forbidden。
- `fail`：完整/源文覆盖/recall/术语率任一不达标。

注意：`status=pass` 不代表所有软关系都完美；`qa_report.json` 里的 `relations.*_extra/_drift`、`causal_missing`/`contrast_missing`/`condition_missing`/`temporal_missing` 仍需看。

## 1.1 源文覆盖（`qa_report.source_coverage`）

`source_coverage` 复用 `parse/qa_report.json` 的 C1/C2/C4：

| 字段 | 含义 | 判定 |
| --- | --- | --- |
| `char_recall` / `missing_chars` | 全文逐字召回 | 只作证据；`missing_chars` 不等于漏段 |
| `missing_blocks` / `missing_block_ids` | 原文块未进入解析输出 | >0 直接 fail |
| `cross_column` / `row_conflicts` | 跨栏段/同行横向冲突 | >0 直接 fail |
| `x_jumps` | 异常横跳 | 只提示复核 |
| `low_recall_pages` | 选中页逐字召回 <0.98 | 提示回看原页，不单独 fail；图内/公式/参考文献文字可能不在所选范围 |

没有 `parse_dir/qa_report.json` 时状态是 `unknown`，整体 `status` 判 `fail`，不能声称源文覆盖已核验。

## 1.2 证据复核（`qa_report.evidence`）

`evidence` 是独立于 `status` 的“回原页”提示，不改变 pass/warn/fail：

| 字段 | 含义 | 动作 |
| --- | --- | --- |
| `figure_text_failures` | 图体无文字层（`empty`/`missing_asset`） | 打开原页/裁图人工读图，不能声称图内文字已覆盖 |
| `formula_text_layer_partial` | 公式文字层末尾可能缺失 | 以 `assets/equations/` 原图为准，不能把 partial 当精确 LaTeX |
| `formula_text_layer_missing` | 公式无文字层 | 只能看原图 |
| `ocr_failed_pages` / `ocr_low_conf_pages` / `vision_pages` | OCR 失败/低置信/整页回退 | 逐页核对 `assets/pages/`；不要把 OCR 当逐字真值 |

这些字段出现在 `bilingual.md` 头部的“证据复核”行和 `translation_report.md` 的“证据复核”节；C 的 `P010(empty)` 是典型例子。

## 1.2 图内术语映射（`figure_text_gloss`）

- 只映射 `policy=translate`/`translate+abbr` 且 `target != src` 的锁表术语；`keep`/自映射不替换。
- 未知标签保留原文；`figure_text_gloss_coverage` 是命中字符占比，覆盖低时不能当图注译文。
- 中文（`zh-en`）只在完整标签段命中；`双曲率加强筋` 不会被 `曲率` 拆成 `双curvature加强筋`。
- 它不进入 `targets.jsonl`、术语核验或事实核验；不要把它写成“图注已译”。

## 2. hard flag 速查

| flag | 含义 | 处置 |
| --- | --- | --- |
| `MISSING_TARGET` / `EMPTY_TARGET` | 该段没译 | 补译；不要用“略” |
| `NUMBER_MISSING` / `NUMBER_WORD_MISSING` | 数字/数词丢失 | 回原文补数字，保留单位 |
| `CITATION_MISSING` / `AUTHOR_YEAR_MISSING` / `REF_MISMATCH` | 引用标记/作者年份/文献编号丢失或改号 | 原样回填 |
| `MATH_MISSING` / `EQ_MISMATCH` | 公式占位/公式 target 被改 | 恢复原文公式，target 与 source 一致 |
| `NEGATION_MISSING` / `ONLY_MISSING` | 否定/only 限定丢失 | 显式译出 not/only/solely/at most |
| `HEADING_NUM_MISSING` / `CAPTION_LABEL_MISSING` | 章节号/图表编号丢失 | 补 `2.1`/`Figure 3`/`Table 2` |
| `TABLE_HEADER_BAD` | 表头长度/空列/数字不一致 | 按源表头逐列对齐，保留数字 |
| `TERM_FORBIDDEN` | 使用禁用变体 | 改锁定译名；跑 `fix` 后复核 log |
| `UNSURE_UNPAIRED` | `⟦UNSURE` 没闭合 | 补原因并闭合 |

软关系/增写 flag（不进 `hard`，但必须看）：

| flag | 含义 | 处置 |
| --- | --- | --- |
| `NEGATION_EXTRA` / `NEGATION_DRIFT` | 译文多出否定或否定次数漂移 | 回原句确认不是把 `rather than/instead of/除…外` 误当否定 |
| `ONLY_EXTRA` / `ONLY_DRIFT` | 译文多出 only/仅/只或次数漂移 | 确认是否 `single/just/as little as` 等合理译法 |
| `CITATION_EXTRA` / `AUTHOR_YEAR_EXTRA` / `REF_EXTRA` | 译文多出引用/作者年份/编号 | 删除无依据引用，或补原文依据 |
| `HEDGE_EXTRA` / `COMPARATIVE_EXTRA` | 译文多出模糊限制/比较 | 确认不是把陈述改成可能/比较 |
| `CAUSAL_MISSING` / `CONTRAST_MISSING` / `CONDITION_MISSING` / `TEMPORAL_MISSING` | 源文显式连接词在译文中没有对应提示 | 人工读原段；允许合理省略，但不能改成相反关系 |
| `TERM_EXTRA` | 译文出现锁表译名但原文无对应术语 | 确认是同义替换/隐含复指，还是无依据增写 |

## 3. 人工复核（每篇必做）

1. **抽 3 段回原文**：用 `P###` + `page`/`page_span` + `bbox` 在 PDF 里定位，逐句比对。
2. **标题/摘要/正文/图注/结论术语一致性**：从 `glossary_used.tsv` 取高频术语，检查五处是否同译名。
3. **长段/跨页**：检查 `P###.1/.2` 是否重复、漏句、指代错位；跨页段看 `page_span`。
4. **否定/限定/关系**：not/only/without/although/however/because/if/before 是否保留；有没有多出原文没有的否定、only、引用或数字；`relations.*_extra/_drift` 是否逐条确认。
5. **公式与表格**：公式 target 是否逐字一致；公式是否有 `E###` 锚点、`$$...$$` 与 `assets/equations/` 原式 crop；表头是否双语且数据未改；题注 `figure_asset` 是否显示自动裁图且未把图内文字冒充译文；`figure_text_gloss` 若存在，是否只替换了术语、没有把未知标签或整图当成已译。
6. **source_map**：`source_map.json` 是否可解析，`blocks`/`pages`/`equations` 与 `alignment.jsonl` 的段号/页码一致；公式 `E###` 是否一一对应；`vision_pages`/`figure_assets`/`equation_assets` 是否都能在 `assets/` 找到实体文件。
7. **不确定项**：所有 `⟦UNSURE:…⟧` 是否列入 `qa_report.json` 的人工清单；是否擅自补了原文没有的主语/结论。
8. **范围**：`manifest.boundary_note` 的未纳入章节是否在交付中如实说明。

## 4. 复核记录建议

在 `translation_report.md` 或外部交付说明中记录：

- 抽检段号、页码、原文/译文差异、处理结论。
- 未解决项：段号、原因、建议（补原文/缩范围/人工译）。
- 术语变更：旧译名 → 新译名、影响段号、是否重跑。
- 复跑命令与版本（`VERSION`/`docs/版本清单.json`）。
