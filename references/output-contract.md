# source_map.json 契约（scholar-pdf-parse/source_map@1）

产出的锚点格式刻意与 `nature-reader` 的 `output-contract.md` 对齐：下游需要的是
“每个文本块都能回指到原页坐标”，而不是一段漂亮的摘要。

## 顶层结构

```json
{
  "schema": "scholar-pdf-parse/source_map@1",
  "compatible_with": ["nature-reader/output-contract", "nature-paper-card"],
  "source": {"file": "...", "sha256": "...", "pages": 15, "lang": "en",
             "doi": null, "parser": "scholar-pdf-parse v1.2.1", "options": {...}},
  "document": {"title": "...", "authors": "...", "affiliations": "...",
               "abstract": "...", "keywords": "..."},
  "blocks": [ ... ], "equations": [ ... ], "figures": [ ... ],
  "tables": [ ... ], "low_confidence_blocks": [ ... ]
}
```

## 块锚（blocks[]）

| 字段 | 含义 |
| --- | --- |
| `id` | `S001…` 正文块、`T###` 表、`F###` 图、`E###` 公式，全篇唯一且与 `paper.md` 里的注释锚一致 |
| `page` | PDF 物理页码（从 1 起） |
| `printed_page` | 印刷页码（从页脚数字反推，推不出时等于物理页码） |
| `bbox` | `[x0, y0, x1, y1]`，PDF 坐标系，原点左上 |
| `kind` | `paragraph / heading / abstract / keywords / authors / title / caption / table / figure / footnote / reference_group` |
| `section`、`section_title` | 所属章节 id 与标题（无章节时为 null） |
| `text` | 清洗后的纯文本（连字、软连字符、零宽字符、行末断词、词间丢空格已处理；数字与引文保留） |
| `method` | `pymupdf_text_layer` / `rapidocr` / `pymupdf_find_tables` / `textgrid` / `image_block` / `vector_cluster` |
| `confidence` | `high / medium / low`，表格与 OCR 块会带原因；纯矢量补检图默认 `medium` |

## 公式（equations[]）

`id`（`E###`）、`page`、`bbox`、`raw`（原文字符串）、`latex`（保真近似）、`number`（编号，取不到为 null）、
`number_unresolved`（true 表示“这个公式在该排版里确实没有编号或编号未被识别”）。

## 表格（tables[]）

`nrows`、`ncols`、`cells[]`（每格 `row/col/rowspan/colspan/text/bbox`）、`merged_cells[]`（只含 span>1 的格）、
`caption`、`label`（“表 3”/“Table 4”）、`number`（题注编号，整数）、`caption_bbox`（题注原位置；表题被画进网格并拆出时有值）、
`method`（`lines_strict` / `textgrid` / `*_split_left|right`）、`fill_ratio`（非空格占比）、`asset`（裁剪图路径）、
`csv`（网格导出路径，UTF-8 BOM；合并单元格只在锚点写一次）、`continued_from / continued_to`（跨页续表关系）。

## structure.json 特有字段

`source_map` 只给下游阅读器要的锚点；`structure.json` 另带：

- `sections[]`：`numbering`（`2.1`）、`title`（不含编号）、`full_title`（含编号）、`path`（含编号的祖先链）；
- `figures[]`：`caption`（同一张图的多块碎片会共享同一题注）、`caption_block`、`label`（“图 2”/“Figure 4”）、`number`、`panel_of`（多面板共享题注时指向主面板）、`method`（`image_block` / `vector_cluster`）、`asset`；
- `references[]`：`n / marker / marker_style / text / year / doi / arxiv / page / bbox`；
- `tables[].csv`：见上。

## 与 nature-reader 的对接

1. `nature-reader` 读 `source_map.json`，用 `S###` 作为段落锚、`E###` 作为公式锚；
2. 它的引用写法要求 `p.5 S014-S016`，本 schema 的 `printed_page` + `id` 正好能拼出这个串；
3. 需要中英对照时，译文按块锚挂回，不破坏原顺序；
4. `low_confidence_blocks` 是“别直接信”的清单，`nature-reader` 应把它们标成待核。

## 四维审计（可选，只读）

```bash
python scripts/audit_output.py out/paper --json out/four_dim_audit.json
```

输出 `提得全`（recall、refs、图表题注）、`排得对`（串栏、章节页序、n 递增、图表编号）、`拆得清`（块类型、表题是否混进 CSV 首行）、`核得回`（blocks=anchors、page+bbox、资产存在）。六案例当前全部 `ok=True`。

## 为什么不用纯文本

纯文本（`get_text(sort=True)`）能保证字符齐全，但丢了三样下游必需的东西：**块边界**、**坐标**、**方法/置信度**。
没有块边界就无法逐句引用，没有坐标就无法回到 PDF 核对，没有置信度就无法区分“识别出来的”和“猜出来的”。
