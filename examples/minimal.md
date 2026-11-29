# 最小调用示例

```bash
# 0) 案例合同（平台给 /input/case.json 与材料 PDF 时，走这条）
python scripts/run_case.py
#    → /app/output/result.json + /app/output/artifacts/<论文>/ + /app/output/run.log

# 1) 普通论文（有文字层）
python scripts/parse_pdf.py paper.pdf -o out/paper

# 2) 扫描件（无文字层），自动 OCR
python scripts/parse_pdf.py scan.pdf -o out/scan --ocr auto --assets on

# 3) 长文先试跑前 3 页
python scripts/parse_pdf.py big.pdf -o out/try --pages 1-3 --quiet

# 4) 跑完做四维审计（提得全/排得对/拆得清/核得回）
python scripts/audit_output.py out/paper --json out/four_dim_audit.json

# 5) 问答取证据（带页码/锚点/引文）
python scripts/query.py out/paper --q "masked language model" --k 4

# 6) 先看这台机器有什么依赖
python scripts/preflight.py
```

`--quiet` 只打印一行 JSON，便于流水线判断：

```json
{"status": "success", "out": "out/paper",
 "stats": {"pages": 15, "blocks": 173, "sections": 10, "tables": 4, "figures": 6,
           "equations": 5, "references": 40, "columns": 1},
 "qa": "pass", "seconds": 10.2}
```

`run_case.py` 的示意输出（**示例，不是正式案例结果**；`case.json` 见下）：

```json
{"schema": "scholar-pdf-parse/result/v1", "case_id": "demo-bert",
 "status": "success",
 "results": {"title": "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
             "page_count": 16, "sections": [{"level": 1, "full_title": "1 Introduction", "anchor": "p.1 [S005] bbox=72.0,557.1,154.8,569.1"}],
             "tables": [{"id": "T001", "page": 4, "rows": 7, "cols": 6, "anchor": "p.4 [T001] bbox=…"}]},
 "answers": [{"n": 1, "question": "BERT 的预训练任务有哪两个？", "answer": null,
              "evidence": [{"cite": "p.1 [S008] bbox=307.3,659.9,525.5,765.6",
                            "quote": "…a “masked language model” (MLM) pre-training objective…"}],
              "needs_agent_reading": true}],
 "uncertainty": [{"kind": "scope", "what": "图内示意文字不进正文流"}],
 "runtime": {"seconds": 12.4, "per_document": [{"name": "paper.pdf", "pages": 16, "qa": "pass"}]}}
```

`case.json` 只需要这几样（字段名宽松，同义词都认）：

```json
{"case_id": "demo-bert",
 "task": "解析这篇论文并回答问题",
 "materials": [{"path": "paper.pdf"}],
 "output_contract": {"title": "题名", "page_count": "页数", "sections": "章节", "answers": "带证据的答案"},
 "questions": ["BERT 的预训练任务有哪两个？"]}
```

## 拿到结果后怎么用

- 要人读的正文 → `out/paper.md`
- 要按块引用 / 喂下游（nature-reader、paper-card）→ `out/source_map.json`
- 要核对某句话在哪一页 → `out/evidence.json` 或 `paper.md` 里的 `<!-- S014 | p.3 | x0,y0,x1,y1 -->`
- 要表格数据做统计 → `out/assets/tables/T001.csv`（合并单元格只在左上角写一次，`structure.json` 里有 span）
- 要判断“这次能不能直接信” → `out/qa_report.json` 的 `overall` 与 `human_checklist`
- 要程序化处理 → `out/blocks.jsonl`（一行一块，字段固定）

## 回答模板（三段式）

```
【解析结果】
……（结论 + 引用写成 p.5 [S014]）

【证据与边界】
- 支撑：p.3 [S021]、p.4 [T002]
- 不确定：C10 pass（相邻段 0 处未接）；另有 16 段原文本身不以标点收尾，多为公式/图表插入处，回原页看边界更稳
- 未做：图内文字未解析（按设计）

【运行状态】
status=success ｜ 15 页 ｜ 10.2 s ｜ OCR 未启用 ｜ assets on（6 图 4 表）｜ qa pass（0 warn）
```
