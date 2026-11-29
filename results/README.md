# outputs/ 自检产物（不是案例答案）

本目录只有一个合成 2 页双栏样张的解析自检结果，由 `src/reproduce.py` 每次运行时现场生成：

- `checks/metrics.json`：串栏率、字符召回、QA 结论等现算数字
- `checks/qa_report.json`：十项自检明细
- `checks/paper.md`、`checks/blocks.jsonl`、`checks/structure.json`、`checks/source_map.json`：该样张的解析产物与页/bbox 锚点

平台下发的 3 个固定案例不在这里，也不应该有：那些结果由 Skill 现场跑出来写进 `/app/output/result.json`。
