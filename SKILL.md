---
name: scholar-pdf-parse
description: 把科研论文 PDF 解析成“可复核”的结构化文本：恢复双栏/多栏阅读顺序，剔除页眉页脚脚注与 arXiv 戳记，修复行末断词与词间丢空格，按编号重建章节层级，还原三线表/并排双表/合并单元格并导出 CSV，保真公式符号与编号，结构化参考文献（年份/DOI/arXiv），补检纯矢量示意图，扫描页自动 OCR，并给每个段落/图表一个可回指的块锚（页码 + bbox + 置信度）与图表编号。当用户要读论文、做文献综述、抽取方法/实验/结论、中英对照翻译、核对表格数字、按页引用原文、把论文喂给下游写作或 PPT 技能，或抱怨“PDF 复制出来顺序乱了/表格散架了/公式缺符号/整段单词粘在一起”时使用；平台案例（/input/case.json）可直接用 scripts/run_case.py 产出 /app/output/result.json（case_id + 契约字段 + 证据锚点 + 状态）。输出 paper.md + blocks.jsonl + structure.json + source_map.json + evidence.json + qa_report.json，source_map 兼容 nature-reader 的 S###/E### 契约，可直接被 nature-reader、nature-paper-card、ccf-paper-to-exemplar 消费。
---

# scholar-pdf-parse

把一篇论文 PDF 变成“每句话都能回到原页原位置”的结构化结果。定位是**确定性解析后端**：
不做花哨改写，只把版面、表格、公式、扫描件里的信息尽可能无损地摆正，并把不确定性显式标出来。

## 什么时候用它

- 用户给了一个论文 PDF（本地或下载来的），要总结、翻译、抽取、问答、做综述卡片、做汇报。
- 用户抱怨复制粘贴出来的文本“顺序乱”“两栏串行”“表格成一坨”“公式缺上下标”。
- 需要**逐条引用原文并标页码**（综述、审稿意见、答辩材料）。
- 需要把论文交给下游技能：`nature-reader`（中英对照阅读器）、`nature-paper-card`、`ccf-paper-to-exemplar`。
- 扫描版 PDF（没有文字层）也要读。

不适合：需要还原成 Word 排版（那是 `pdf` 技能的 `analyze_pdf_layout.py` 的活）、纯图片图表理解（用多模态直接看图）。

## 最小调用

```bash
python scripts/parse_pdf.py paper.pdf -o out/paper
```

完整参数：

```bash
python scripts/parse_pdf.py <pdf> -o <输出目录> \
  [--pages 1-5,8]         # 只解析指定页（试跑/长文分段）
  [--ocr auto|force|off|agent]   # auto=只在无文字层/乱码页启用
  [--assets on|off]       # 是否裁剪图表图片
  [--equation-render latex|raw]
  [--merge-continuation]  # 跨页续接段合并成一段（会标 continues_prev）
  [--lang zh|en|auto]
  [--quiet]               # 只输出一行 JSON 摘要
```

退出码：`0` success（十项自检 pass/skipped，无 warn）｜`2` partial（有 warn，可交付但要读 qa）｜`3` unsupported（加密/损坏/空文档）｜`4` failed。

跑完可再做一次四维审计（只读输出目录，不改任何文件）：

```bash
python scripts/audit_output.py out/paper --json out/four_dim_audit.json
```

审计四项：**提得全**（字符召回、文献条数/缺号、图表题注）、**排得对**（阅读顺序、编号连续、章节页序）、**拆得清**（块类型、表题是否混进网格、文献体例）、**核得回**（块数=锚点数、每块 page+bbox、资产文件存在）。任一不满足返回码 2。

依赖自检（换机器/进容器先跑这个）：

```bash
python scripts/preflight.py          # 人类可读；--json 给程序判断
```

`0` 核心齐备｜`2` 能解析文字层但 OCR 缺失（扫描页只出渲染图）｜`4` 连 PyMuPDF 都没有（需 `pip install pymupdf`）。

## 案例运行（Harbor / case.json 契约）

平台按案例把 `/input/case.json` + 材料 PDF 交给 Agent，要求结果落到 `/app/output/result.json`。
一条命令做完「解析 → 按契约填字段 → 附锚点 → 写产物」：

```bash
python /skills/weekly-skill/scripts/run_case.py              # 平台装好后的绝对路径（推荐，与 cwd 无关）
python scripts/run_case.py                                  # 在 Skill 目录内跑，默认 /input → /app/work → /app/output
python scripts/run_case.py --in case/x --work work --out out  # 本机复现
python scripts/run_case.py --pdf a.pdf --case-id demo --in . --work w --out o
```

先 `python /skills/weekly-skill/scripts/preflight.py` 自检依赖：返回 `0` 可直接跑；返回 `2`/`4` 时先按
`references/dependencies.md` 装包（`pip install pymupdf`，扫描页再装 `rapidocr-onnxruntime`），
装不上就把 `status` 如实写成 `failed` 并说明缺什么，不要跳过解析直接写答案。

输入口径不假设固定字段名，按同义词表匹配：

| 概念 | 认得的键 |
| --- | --- |
| 案例号 | `case_id` / `id` / `case` / `name` / `slug` |
| 任务文本 | `task` / `instruction` / `prompt` / `description` / `statement`；没有就从 `task.md` 取 |
| 问题清单 | `questions` / `qa` / `asks`（字符串或 `{question}` 皆可） |
| 材料 | `materials` / `files` / `inputs` / `attachments` / `documents`；取不到就递归找 `/input` 下的 `*.pdf` |
| 输出契约 | `output_contract` / `expected_fields` / `expected_outputs` / `fields` / `schema`（字符串、列表、JSON Schema 三种形状都认） |

产出：

| 文件 | 内容 |
| --- | --- |
| `result.json` | `case_id`、`status`、`results`（契约字段逐个填）、`field_states`、`pending_agent_fields`、`answers`（问题 + 证据 + orientation）、`evidence`、`uncertainty`、`sources`（含 sha256）、`runtime`、`changes` |
| `artifacts/<论文>/` | `paper.md`、`structure.json`、`source_map.json`、`blocks.jsonl`、`qa_report.json`、`run_status.json`、`tables/*.csv` |
| `run.log` | 每条命令、解析统计、退出码 |

`results` 里的状态要分清，别当成都填好了：

- `filled`：解析器直接给的事实（题名、作者、摘要、章节、表、图、公式、文献、页数…）；
- `partial`：有原文依据、但需要归纳（如方法/结论章节，已附该节原文与锚点）；
- `pending` / `not_reported`：要么需要阅读理解（答案、翻译、结论），要么原文确实没有 —— 由 Agent 用 `query.py` 补，补不出就写 `not_reported`，**不许编**。

退出码：`0` 成功｜`2` 部分完成（有 warn/低置信）｜`3` 不支持（无 PDF / 加密 / 损坏 / 空文档）｜`4` 失败。
非 0 也照样写出 `result.json`，写清原因与可人工接管的位置（`preview/`、`qa_report.json` 的 `human_checklist`）。

## 问答要证据：query.py

```bash
python scripts/query.py /app/work/parse --q "masked language model" --k 4
python scripts/query.py /app/work/parse --q "GLUE" --kind table --json
python scripts/query.py /app/work/parse --q "^3\.1" --regex --kind heading
```

每条命中给 `p.页码 [S###] bbox=… score cov` 加原文引文：

- `cov` 是查询词覆盖率，`<0.5` 会标 `low_coverage`——只撞上一个词，不能当依据；
- 中英错配时返回 `language_hint`（如「问题中文、正文英文，先换正文里的英文术语」），先换词再查；
- `--kind` 限定块类型（`table` / `figure` / `equation` / `reference` / `heading` / `body`）。

回答里的引用必须是 `p.5 [S014]` 这类真实锚点；给不出锚点的句子不要写成结论。

## 输出（每个 run 目录）

| 文件 | 用途 |
| --- | --- |
| `paper.md` | 人读的正文：页标记、章节层级、表格 markdown+HTML 双份、图题表题、脚注、参考文献 |
| `blocks.jsonl` | 机读的块流：`id / page / bbox / kind / column / text_plain / confidence`，一行一块 |
| `structure.json` | 文档骨架：题名、作者、单位、摘要、关键词、章节树（`numbering/title/full_title/path`）、表结构（含合并单元格）、图与图题、公式、参考文献（含年份/DOI/arXiv 号） |
| `source_map.json` | 下游契约：`S###/E###/T###/F###` 锚点 + 页码 + bbox + 方法 + 置信度 + 资产路径 |
| `evidence.json` | 证据链：每个块落在哪页哪坐标、用了哪种方法、哪些地方低置信 |
| `qa_report.json` | 十项自检结果（见下）+ 人工复核清单 |
| `run_status.json` | 运行状态：退出码语义、warnings（真问题）、notes（正常排版提示，如段尾接回数）、耗时、输出清单 |
| `assets/` | `figures/`、`tables/`（每表另有 `.csv`，UTF-8 BOM，Excel 可直接开）、`equations/` |
| `preview/` | 扫描页/需视觉复核页的渲染图（`--ocr agent` 时） |

## 回答用户时的三段式（必须遵守）

用这个技能回答，输出固定分三段，不要合成一大段散文：

1. **解析结果**——直接给用户要的东西（摘要/方法/结论/表格/译文），正文引用写成 `p.5 [S014]` 这种形式，页码用印刷页码。
2. **证据与边界**——哪些结论有原文块支撑（贴 bbox 或锚点），哪些是推断；`qa_report.json` 里 warn/fail 的项要如实说；扫描页、低置信块、公式还原的损失要点名。
3. **运行状态**——`run_status.json` 的 status / 页数 / 耗时 / 用了 OCR 没有 / 有无资产裁剪。

不许把 warn 当没事：`qa_overall=warn` 时要在第 2 段明确写出是哪一项、影响什么。

## 十项自检（qa_report.json）

| 项 | 查什么 | 失败意味着 |
| --- | --- | --- |
| C1 | 正文文字层字符覆盖率 | 有整块文字没进输出 |
| C2 | 原文块是否都进了输出 | 漏段（图内示意文字、竖排页边戳不计） |
| C3 | 页眉页脚残留（只判短行，长段落里提到刊名不算） | 正文里混进了刊名/页码 |
| C4 | 串栏与错行（跨栏段、同行横向冲突；单栏页不判） | 阅读顺序被打乱 |
| C5 | 表格行列数与合并单元格自洽（覆盖位齐全、无重叠） | 表格结构可疑 |
| C6 | 公式编号（只判“原文有编号却没接上”，原本无编号不算） | 编号丢失或符号被改写 |
| C7 | 章节层级与参考文献条数（≤3 页的无章节样张给 skipped） | 目录树塌了 |
| C8 | 私用区字符/替换字符 | 字体编码坏了（要 OCR） |
| C9 | OCR 置信度 | 扫描页识别不可靠 |
| C10 | 段落接续（相邻两段该接没接；中间隔着图/公式/标题不算） | 同一句话被拆成两段，读起来断 |

`human_checklist` 给出“必须人工看一眼”的位置清单。

## 四维验收（交付时按这四项说，不按“能跑”说）

| 维度 | 怎么看 | 本仓库六案例 |
| --- | --- | --- |
| 提得全 | C1 字符召回、文献条数/缺号、图表题注、纯矢量图补检 | 召回 0.9999–1.000（t1/BERT/AAS/scan 1.000，Attention 0.9999）；AAS 221/221 无缺号；BERT 图 1–5、表 1–8 全有题注；Attention 图 1–5 |
| 排得对 | C4 串栏率、章节页序、文献 n 递增、图表编号连续 | 六案例串栏率 0；章节/文献/图表编号单调 |
| 拆得清 | 块类型、表题不混网格、左右并排表拆分、文献体例 | AAS 9 表/14 图面板；BERT 并排的 SQuAD 表与 SWAG 表已拆开；ACL 无编号文献不造 `None` |
| 核得回 | 块数=锚点数、page+bbox、资产存在、公式碎片清理 | 六案例全部相等；`audit_output.py` 返回 0 |

## 实现要点（为什么不是简单 get_text）

- **栏检测**：1pt 竖直直方图只统计“栏内典型宽度”的行，避免通栏标题把沟槽糊住；沟槽坐标从 bin 索引换算回页面坐标；块级跨栏传播防止末行被拆走。
- **文本修复**：连字（ﬁ/ﬂ）、软连字符、词间丢失的空格（`Fine-tuningisstraightforward` → `Fine-tuning is straightforward`）、行末断词（`informa- tion` → `information`，`self- attention` → `self-attention`）、少连字符的粘连词（`lan guage` → `language`）都按**本文档自己的用词统计**判定，不靠外部词典。
- **章节**：编号与标题分开（`numbering=2.1`、`title=方法`、`full_title=2.1 方法`），层级以编号为准（`2 Related Work` 是一级，不是二级），路径含编号。
- **题注**：表题在上、图题在下；同一张图被 PDF 拆成多个位图碎片时，同一题注会挂到所有碎片（`figures[].caption`）；同一页只有一条图题时，题注上方落在题注范围内的多个面板共享该题注（`panel_of`）；题注被图内标签粘在段首时拆出；不能挂题的成组小图（同页 ≥3、面积 <3%）按版式装饰忽略。图表题注统一抽 `label/number`（如“图 2”“Table 4”）。
- **表格**：有竖线走 `find_tables(lines_strict)`，无竖线或只剩 1 列时走自研 `textgrid_table`（按表头列起点定列、回填单元格、推断 colspan）；三线表被框线策略压成 2–3 行且 textgrid 能恢复更多行时改用 textgrid；多策略按质量分择优；表题被画进网格头两行时拆成 `caption` 并缩表；左右两栏各一张表却被当成一张跨栏大表时，按中缝和两套重复表头拆成两张；三线表空档用空格子补成矩形（不再把缺失列硬并到左侧 colspan），合并单元格按“大 bbox + 覆盖位”还原 rowspan/colspan；参考文献页被误认成“整页大表”时会拒掉（`page_text_block` / `reference_grid`）。
- **公式**：上下标按字号+基线偏移重建，逐字形拆段的角标先合并再判定（`[1]`、`[31−34]`），行尾编号从独立 chip 行认领回公式；LaTeX 保留上下标、补 `\sqrt{}`、函数名转 `\sin/\mathrm{softmax}`。
- **扫描件**：`page_is_scanned` → RapidOCR（300dpi，失败退 420dpi）→ 低分与可疑模式不自动改字，只标 `低置信` 并渲染页面供视觉复核。
- **侧边戳**：`arXiv:1810.04805v2 [cs.CL] 3 Nov 2018` 这类旋转/贴边戳记按行剔除（记 `chrome_kind=stamp`），不会插进参考文献中间。
- **参考文献**：`[1]` 括号式与裸编号都能切；编号单独占一行/一块时按“待接编号”挂到下一条；同一编号跨块并回；编号排在正文左外侧、与首行同基线时按竖直重叠并回首行（否则会被当成页码删掉）；作者简介（“获…学位/研究方向”）出现即结束文献区；每条补 `year/doi/arxiv` 字段。
- **图检测**：位图对象按 `image_block` 收；整页没有位图时，按矢量绘图簇补检 `vector_cluster`（同一 bbox 在 ≥3 页重复的是水印/装饰，排除），补回 BERT 图 2/3/5、Attention 图 3/4/5 这类纯矢量示意图。
- **可回溯**：每个块都有 `page + bbox`，`source_map.json` 的锚点可直接用于“这句话在第几页哪个位置”；`blocks.jsonl` 的块数必须等于 `source_map.blocks` 的锚点数，公式孤儿碎片按 `absorbed_by/merged_into` 清掉后再统一过滤。

## 异常与失败处理（都落到 result.json 里说清，不静默过关）

| 情况 | 症状 | 处置 | 结果 |
| --- | --- | --- | --- |
| 有打开密码的加密 PDF | `encrypted pdf requires a password` | 不猜密码；提示用户解密后重跑 | `unsupported`(3)，`status_reasons` 写明 |
| 只有 owner 口令、空用户口令 | `needs_pass` 但 `authenticate("")` 成功 | 自动解密，`run_status.inputs` 记 `decrypted_with=empty_user_password` | 正常解析 |
| 文件损坏 / 不是 PDF | `cannot open pdf: …` | 不做文本臆测 | `unsupported`(3) |
| 空文档（0 页） | `pdf has zero pages` | 同上 | `unsupported`(3) |
| 无文字层的扫描件 | 每页字符数≈0 | 自动 OCR（300dpi，失败退 420dpi） | 成功/`partial`，C9 记均分与待复核行 |
| 机器上没有 OCR | `OCRUnavailable` | 渲染原页到 `preview/`，标低置信，交多模态或人工 | `partial`(2) |
| 乱码字体（私用区/替换符 >5%） | C8 warn | 该页强制 OCR；识别不出就保留原样 + 标低置信 | `partial`，不自动改字 |
| OCR 低置信 | C9 warn | 只标注，不改字；`human_checklist` 点名页码 | `partial` |
| 页数很多（>40 页） | 耗时线性增长（1.1–1.3 s/页） | `--pages 1-20` 分段跑，`run_case --pages` 同参 | 成功，`runtime.seconds` 如实记 |
| 印刷页码与物理页不一致 | 页脚编号跳变 | `printed_labels` 按页脚反推，推不出退回物理页 | 锚点用印刷页码，`notes` 记回退 |
| 三线表列数极多 / 单元格内嵌小表 | C5 warn | 保留 CSV 供人工核对，不硬改结构 | `partial` |
| 表格被画成图片 | 单元格为空、C5 warn | 该表只出图 + 题注，标 `method=image_table` | `partial` |
| 参考文献编号靠左外侧 | 编号被当页码删掉 | 按「竖直重叠 + 横向间距」并回首行 | 成功；仍失败则 C7 点名 |
| 依赖缺失 | `ImportError: pymupdf` | `preflight.py` 返回 4；`run_case` 写 `failed` + 修复命令 | `failed`(4) |
| 重复运行同一案例 | 目录残留 | 每次重建 `parse/` 与 `artifacts/`，只保留本次结果 | 同输入同输出（除时间字段） |

## 边界（必须在回答里说清）

- 图表内部的文字（竖排标签、示意图文字）按设计不进正文流，也不计入覆盖率；它们仍留在 PDF 里，需要时用多模态看图。
- 数学公式给的是**保真近似 LaTeX**，不保证可直接编译；复杂多行公式（矩阵、分段）只保留符号与结构，不做语义重排。原文本来就没印编号的公式（arXiv v7 的 attention 公式等）如实标 `number_status=absent`，不算缺陷。
- 表格单元格里的换行与上下标按纯文本拼接，可能损失单元格内的行内格式。
- 中文期刊常用裸编号参考文献（`1 作者…`），靠“编号连续递增”识别；编号单独占一行时按待接编号处理。编号排在正文外侧（与首行同基线）时按几何位置并回首行，本样本 221 条全召回、编号 1–221 连续；编号与首行不共享基线时仍可能被当页码（`human_checklist` 会点名）。
- `--assets off` 只是不裁图，表格 `.csv` 仍会生成（纯文本资产）。
- 页数很多时耗时线性增长（约 1.1–1.3 s/页，中文双栏 25 页 ≈ 26 s）；长文建议 `--pages` 分段。
- 三线表列数极多、单元格内再嵌小表时，`textgrid_table` 可能把一行拆成多行；`qa_report.json` 的 C5 会点名，必要时人工核 CSV。

## 与其他技能的分工

- `pdf` 技能：PDF→Word 排版还原、图表裁剪脚本。本技能不抢排版活，图表裁剪只在 `--assets on` 时做粗裁。
- `nature-reader`：本技能的 `source_map.json` 直接是它的输入契约，它负责中英对照阅读与 `p.5 S014-S016` 式引用。
- 下游写作/PPT：`nature-paper-card`、`ccf-paper-to-exemplar`、`ppt` 消费 `structure.json` 与 `paper.md`。
