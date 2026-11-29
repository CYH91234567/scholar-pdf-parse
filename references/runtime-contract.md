# 运行时契约：case.json → result.json

平台（Harbor / DeepSeek Harness）按案例下发 `case.json` 与材料，要求把结果写到 `/app/output/result.json`。
本技能用 `scripts/run_case.py` 一次跑完，字段规则如下。

## 1. 目录约定

| 路径 | 谁写 | 内容 |
| --- | --- | --- |
| `/input/case.json` | 平台 | 案例号、任务、材料清单、输出契约、问题 |
| `/input/task.md` | 平台（可缺） | 任务自然语言说明；没有时从 case.json 的 `task` 取 |
| `/input/*.pdf` | 平台 | 待解析论文（扫描件同样下发，无预抽文本层） |
| `/app/work/parse/` | 本技能 | 解析中间产物（`paper.md` 等） |
| `/app/output/result.json` | 本技能 | 交付主文件 |
| `/app/output/artifacts/<论文>/` | 本技能 | 完整解析件：`paper.md`、`structure.json`、`source_map.json`、`blocks.jsonl`、`qa_report.json`、`run_status.json`、`tables/*.csv` |
| `/app/output/run.log` | 本技能 | 每条命令、解析统计、退出码 |

`run_case.py` 三个目录都有默认值，也可以显式传 `--in` / `--work` / `--out`。

## 2. case.json 认得的键（同义词宽松匹配）

| 概念 | 键（任一即可） | 取值形状 |
| --- | --- | --- |
| 案例号 | `case_id` `id` `case` `name` `slug` `task_id` | 字符串 |
| 任务 | `task` `instruction` `prompt` `description` `statement` `requirement` `question` | 字符串（对象/数组会序列化） |
| 问题 | `questions` `qa` `asks` `queries` | `["…"]` 或 `[{"question": "…"}]` |
| 材料 | `materials` `files` `inputs` `attachments` `documents` `pdf` `paper` | `["a.pdf"]`、`[{"path": "a.pdf"}]`、目录路径 |
| 输出契约 | `output_contract` `expected_fields` `expected_outputs` `fields` `schema` `result_schema` `required_fields` | 字符串 / 列表 / `{字段: 说明}` / JSON Schema |

材料路径按 case.json 所在目录解析；解析不到就在 `--in` 下递归找 `*.pdf`。
一个都不剩时，`status=unsupported`，`status_reasons` 写明「输入中没有可解析的 PDF」，并且**不根据目录名或标签臆测内容**。

## 3. result.json 字段

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `schema` | str | 固定 `scholar-pdf-parse/result/v1` |
| `case_id` | str | 与输入一致 |
| `status` | str | `success` / `partial` / `unsupported` / `failed` |
| `status_reasons` | list | 一句话说清成功或为什么不是全成功 |
| `task` | obj | `text`（任务原文）、`questions`、`output_contract_declared`（原样保留，便于核对） |
| `results` | obj | 契约字段逐个填；无契约时给一套默认字段（题名/作者/摘要/章节/表/图/公式/文献/页数） |
| `field_states` | obj | 每个字段 `{state, note}`，state ∈ `filled` / `partial` / `pending` / `not_reported` |
| `pending_agent_fields` | list | 必须由 Agent 阅读后补的字段，附 `why` 与契约里的 `hint` |
| `unmapped_contract_fields` | list | 不在解析器结构化范围内的契约字段（不是丢弃，是明确交回） |
| `answers` | list | 每个问题：证据片段（`cite`/`quote`/`score`/`coverage`）、`orientation`（摘要 + 章节导航）、`language_hint`、`needs_agent_reading` |
| `evidence` | obj | `anchors`（题名/作者/摘要/标题/表/图的锚点）、`citation_format`、`source_map` 路径 |
| `uncertainty` | list | QA 的 warn/fail、低置信块、OCR 待复核、解析器 warning、能力边界 |
| `sources` | list | 材料与 case.json 的路径、`sha256`、页数、字节数 |
| `artifacts` | list | 本次写出的产物相对路径 |
| `runtime` | obj | 解析器版本、Python 版本、总耗时、逐篇页数/耗时/QA、选项 |
| `changes` | list | 本次做了什么（解析了多少页/多少锚点、字段填了多少、哪些行为改变了原文排布） |

## 4. 契约字段怎么映射

| 契约字段（同义词） | 取值来源 | 状态 |
| --- | --- | --- |
| `title` / `authors` / `affiliations` / `abstract` / `keywords` / `doi` / `arxiv` / `language` | `structure.json.document`（含版面戳记里的 arXiv 号） | `filled`，缺失时 `not_reported` |
| `sections` / `outline` / `toc` | `structure.sections`（`level`/`numbering`/`full_title`/`page`/`anchor`） | `filled` |
| `tables` | `structure.tables`（行列数、合并单元格、题注、`csv`、锚点） | `filled` |
| `figures` | `structure.figures`（题注、`label`、资产、锚点） | `filled` |
| `equations` / `formulas` | `structure.equations`（编号、编号状态、LaTeX 近似、锚点） | `filled` |
| `references` / `bibliography` | `structure.references`（编号、年份、DOI、arXiv、锚点） | `filled` |
| `footnotes` / `headers_footers` | `structure.footnotes` / `chrome`（页眉页脚已从正文剔除、单列） | `filled` |
| `full_text` / `text` / `markdown` | `paper.md` 正文（超 90k 字截断并标 `truncated`，完整件在 artifacts） | `filled` |
| `page_count` / `tables_count` 之类计数 | `structure.stats`（页数用 `run_status.stats.pages` 补齐） | `filled` |
| `metadata` / `stats` / `sources` / `evidence` / `uncertainty` / `status` | 结果自身的同名段落 | `filled` |
| `method` / `results` / `discussion` / `conclusion` / `introduction` / `related_work` / `experiments` | 按章节标题定位，附该节原文 + 首块锚点 | `partial`（结论需 Agent 归纳） |
| `translation` / `summary` / 具体问答题 | 不给答案 | `pending`，交 Agent 用 `query.py` 取证据后写 |

映射不到的自定义字段一律进 `unmapped_contract_fields`，值为 `null` + 原因；**不猜着填**。

## 5. 状态与退出码

| 退出码 | status | 什么时候 |
| --- | --- | --- |
| 0 | `success` | 解析完成、QA `pass`、契约字段无 warn |
| 2 | `partial` | 有 QA warn / 低置信 / OCR 待复核，或字段仍是 `pending` |
| 3 | `unsupported` | 无 PDF、加密、损坏、0 页 |
| 4 | `failed` | 解析器崩溃、依赖缺失、写盘失败 |

无论哪个码，`result.json` 都会写出来，`status_reasons` 说原因，`uncertainty` 指位置。
上游 Agent 的规矩：`pending` 字段要么用证据填上，要么写 `not_reported` 并说明为什么；不许把没读到的东西写成事实。

## 6. 自测

```bash
python scripts/preflight.py                    # 依赖
python scripts/run_case.py --in case/x --work w --out o
python -c "import json;print(json.load(open('o/result.json'))['field_states'])"
```
