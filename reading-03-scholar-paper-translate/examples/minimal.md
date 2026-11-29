# 最小调用示例（示例输出，不是案例结果）

下面用一段**合成的**两句话演示接口，不来自任何正式案例，也不冒充真实论文译文。

## 输入

`demo.pdf` 只有一段：

```text
Attention lets the model weight 8 input tokens differently.
```

`demo_glossary.json`：

```json
{
  "schema": "scholar-paper-translate/glossary@1",
  "direction": "en-zh",
  "domain": "demo",
  "entries": [
    {"term_id": "D001", "src": "attention", "target": "注意力", "policy": "translate", "forbidden": ["关注度"]},
    {"term_id": "D002", "src": "input token", "target": "输入词元", "policy": "translate", "forbidden": ["输入标记"]}
  ]
}
```

## 调用

```powershell
python scripts/translate_pipeline.py ingest --pdf demo.pdf --out demo_run --direction en-zh --sections abstract --glossary demo_glossary.json
python scripts/translate_pipeline.py plan --run demo_run --single-chunk
python scripts/translate_pipeline.py prompt --run demo_run --chunk chunk_001
# 读 demo_run/work/prompts/chunk_001.md，写 demo_run/work/out/chunk_001.jsonl：
```

```json
{"tu_id":"P001","target":"注意力使模型能够以不同权重处理 8 个输入词元。","terms":["D001","D002"],"notes":"attention/input token 按锁表；8 保留。","confidence":"high","flags":[]}
```

```powershell
python scripts/translate_pipeline.py merge --run demo_run
python scripts/translate_pipeline.py check --run demo_run
python scripts/translate_pipeline.py render --run demo_run
```

## 示意输出（节选）

`demo_run/bilingual.md`：

```markdown
### **P001** · p.1 · [S001]

**原文**

> Attention lets the model weight 8 input tokens differently.

**译文**

> 注意力使模型能够以不同权重处理 8 个输入词元。

`译注：attention/input token 按锁表；8 保留。`
```

`demo_run/qa_report.json` 的关键字段（示意）：

```json
{
  "status": "pass",
  "metrics": {
    "completeness_rate": 1.0,
    "term_consistency_rate": 1.0,
    "protected_token_recall": 1.0,
    "fact_flagged_units": 0
  }
}
```

## 说明

- 真实论文请用 `--sections`/`--pages` 限定范围，不要用 `abstract` 外的空选区。
- 术语表没有 `D001`/`D002` 时，`check` 不会检查术语；这不等于术语正确。
- 这个示例只演示“输入 → 命令 → JSONL → 双语/QA”的接口，不是任何固定案例的答案。

## case.json 入口（同一示例的另一种跑法）

把上面的输入写成一个 `case.json`，评测/容器里就不用记 7 条命令：

```json
{
  "case_id": "demo-minimal",
  "task": "把摘要译成中文，给出逐段双语与术语表。",
  "materials": [{"role": "paper", "path": "demo.pdf"}],
  "sections": "abstract",
  "direction": "en-zh"
}
```

```bash
python scripts/run_case.py --case ./case.json --out ./out --stage prepare
# 按 ./out/NEXT_STEPS.md 写 ./out/_work/work/out/chunk_001.jsonl
python scripts/run_case.py --case ./case.json --out ./out --stage finish
```

示意输出（`./out/result.json` 节选，示例而非案例结果）：

```json
{
  "schema": "scholar-paper-translate/result/v1",
  "case_id": "demo-minimal",
  "status": "success",
  "results": {"counts": {"units_total": 1, "units_translatable": 1, "units_translated": 1}},
  "field_states": {"bilingual_paragraphs": {"state": "filled", "note": "1/1 可译单元有译文"}},
  "qa": {"status": "pass", "metrics": {"completeness_rate": 1.0, "term_consistency_rate": 1.0}},
  "uncertainty": []
}
```

