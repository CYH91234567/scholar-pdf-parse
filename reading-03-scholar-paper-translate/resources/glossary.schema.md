# 术语表 schema 与维护规则

## 1. 文件结构

```json
{
  "schema": "scholar-paper-translate/glossary@1",
  "direction": "en-zh",
  "domain": "machine learning / NLP",
  "version": "1.0.0",
  "updated": "2026-11-27",
  "maintainer": "scholar-paper-translate",
  "notes": "可选的维护说明",
  "entries": [
    {
      "term_id": "T001",
      "src": "attention",
      "target": "注意力",
      "policy": "translate",
      "src_variants": ["attentions"],
      "target_variants": ["注意力机制"],
      "forbidden": ["关注度"],
      "note": "与 self-attention 区分"
    }
  ]
}
```

`direction` 必须是 `en-zh` 或 `zh-en`；与 run 的 `--direction` 不一致时，`ingest` 写 `work/glossary_errors.json`，但不会静默阻断；必须人工修正。

## 2. 字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `term_id` | 是 | 唯一 ID；建议 `T###`/`B###`/`C###`，不要重复 |
| `src` | 是 | 原文术语；中文可用 substring 匹配 |
| `target` | 是 | 锁定译名；英文大小写不敏感、允许复数与连字符/空格互换 |
| `policy` | 是 | `translate`/`keep`/`abbr`/`translate+abbr` |
| `src_variants` | 否 | 原文允许的变体；**不要填过宽的上位词**（如把“铺放”作为“自动纤维铺放”的变体，会误要求全篇） |
| `target_variants` | 否 | 允许的等价译名；用于同一概念的不同惯用译法 |
| `forbidden` | 否 | 明确禁止的错译；**不要填 target 的子串**，否则会误报 |
| `note` | 否 | 维护说明/出处/边界 |
| `first_tu` | 否 | 首次出现段号，可由 `check` 回填 |

## 3. 策略语义

- `translate`：原文出现 `src`/`src_variants` 时，译文必须出现 `target`/`target_variants` 之一。
- `keep`：保留原文；target forms 自动包含 `src`（例如 `BERT`、`Transformer`、`[CLS]`）。
- `abbr`：译文用缩写（适合 AP、CNN 等已定义缩写）。
- `translate+abbr`：首次 `译名（ABBR）`，后续可用缩写；`target_forms` 同时接受 `target` 与 `abbr`。

## 4. 方向与语言

- `en-zh`：`src` 英文，`target` 中文；英文匹配大小写不敏感、复数 `-s/-es`、连字符/空格互换。
- `zh-en`：`src` 中文，`target` 英文；英文 target 同样大小写不敏感、复数/连字符兼容。中文按 substring 匹配，因此**短词要谨慎**（如“末端”“铺放”“缺陷”会命中复合词）。
- 目标语言匹配使用词边界，避免 `die` 命中 `studied` 这类子串误报。

## 5. 维护流程

1. 从 `work/glossary.candidates.csv` 按频次/章节选术语，不要一次性收几百条。
2. 每条只锁一个概念；同义词合并到 `target_variants`，错译放 `forbidden`。
3. 先跑 3–5 段试点，看 `check` 的 missing/forbidden 是否合理；误报就改 `src_variants`/`forbidden`，不要改译文迁就表。
4. 术语变更后重跑 `plan`→`prompt`→`merge`→`check`→`render`，并记录影响段号。
5. 版本号+日期+维护人写入文件头；跨学科复用另存为 `glossary_seed_<domain>.json`，不要覆盖旧表。

## 6. 自检清单

- `term_id` 无重复；`src` 无空值；`target` 无空值；`policy` 合法。
- `forbidden` 不是 `target` 的子串；`src_variants` 不是过宽上位词。
- 同一术语在标题/摘要/正文/图注/结论中译名一致；缩写首次出现有全称。
- 未使用的条目不是错误，但要在 `glossary_used.tsv` 中可见（出现段数 `0`）。
