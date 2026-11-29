# reading-03 · scholar-paper-translate

Bohrium Playground「阅读03｜文献翻译」的参赛作品：把科研 PDF 变成**可回查的双语对照**——
解析 → 锁术语 → 按语义边界分段 → 逐段双语 + 锚点 → 核验（覆盖/数字/引用/公式/否定/术语）→ 渲染。

- 入口契约：`SKILL.md`（本目录就是 Skill 根）
- 评测入口：`scripts/run_case.py`，`/input/case.json` → `/app/output/result.json`（prepare / finish 两阶段）
- 流水线 CLI：`scripts/translate_pipeline.py`（ingest/plan/prompt/merge/check/fix/render/status/compare）
- 术语表：`resources/glossary_seed_ml_nlp.json`、`glossary_seed_bert.json`、`glossary_seed_bert_plus_ml.json`、`glossary_seed_composites.json`
- 自测：`python scripts/selftest.py` → `34/34 cases passed`

## 跑一遍

```bash
python scripts/run_case.py --case /input/case.json --out /app/output --stage prepare
# 读 /app/output/NEXT_STEPS.md，把译文写进 /app/work/case/work/out/chunk_*.jsonl
python scripts/run_case.py --case /input/case.json --out /app/output --stage finish
```

依赖 Python 3.10+ 与 `pymupdf`（缺了 `run_case.py` 会试装一次；仍失败就写 `status=blocked`）；扫描件加装 `rapidocr-onnxruntime`。不需要 GPU。

## 口径

- 译文由 Agent/人逐段写回，Skill 只负责边界、术语、覆盖、对齐与核验——这样每句都能回到 `p.<页码> [S###] bbox`。
- `result.json` 除 `results.bilingual` 外还提供 `answer / translations / terms / metrics` 同义入口，便于不同 `output_contract` 的判分器取值。
- `qa_report.json` 的 `status=pass` 只代表机器可核验项通过（完整性、源文覆盖、受保护 token、术语一致率），不代表译文语义无争议；`evidence` 会点名必须回原页看的图内文字/公式/OCR 低置信页。
- 未译完或找不到材料时如实写 `partial` / `blocked`，不补写原文没有的内容，也不用含糊措辞掩盖。

## 与仓库其他目录

本仓库同时放了两道题的提交：根目录是「阅读01｜文献文档解析」，本目录是「阅读03｜文献翻译」。
两者共享“解析结果要可核验”的思路，但交付契约不同：前者输出主题化 Markdown + 证据锚点，后者输出逐段双语 + 术语一致率 + 译文核验指标。
