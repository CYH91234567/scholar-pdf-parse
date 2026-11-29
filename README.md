# scholar-pdf-parse — 文献文档解析 Skill（提交说明）

本题的交付物就是 Skill 本体：**本仓库根目录即 Skill**（`SKILL.md` 在最外层，`scripts/`、`references/`、`docs/` 等与它同级）。
提交给平台时，同一份内容放在包内 `outputs/` 顶层（平台预检要求 `outputs/SKILL.md`），平台把这个目录整份拷到
`/app/submission`，再装到 `/skills/weekly-skill`，然后对 3 个固定案例各跑一遍。其余目录是 ARM 提交脚手架，人读用。

作品公开地址（public，未登录浏览器可直接打开）：<https://github.com/CYH91234567/scholar-pdf-parse>
（`GITHUB_URL.txt` 首行同此，第二行指向 `SKILL.md`）。

## 一条命令跑完一个案例

```bash
python /skills/weekly-skill/scripts/run_case.py          # 与 cwd 无关，推荐
python scripts/run_case.py                                # 在 Skill 目录内跑，默认 /input → /app/work → /app/output
```

产出：`result.json`（`case_id`、`status`、契约字段逐个填、`field_states`、`pending_agent_fields`、
`answers`（问题 + 证据 + 导航）、`evidence`（页码 + bbox 锚点）、`uncertainty`、`sources`（sha256）、`runtime`、`changes`）、
`artifacts/<论文>/`（`paper.md`、`structure.json`、`source_map.json`、`blocks.jsonl`、`qa_report.json`、`run_status.json`、`tables/*.csv`）、
`run.log`。

问答取证据：`python scripts/query.py <run目录> --q "关键词" --k 4` → 每条给 `p.页码 [S###] bbox` 加原文引文与覆盖率。

## 目录（仓库根目录 = Skill 本体）

| 路径 | 作用 |
| --- | --- |
| `SKILL.md`（提交包里是 `outputs/SKILL.md`） | 契约入口：触发条件、调用方式、输出契约、异常处理、边界 |
| `scripts/parse_pdf.py` | 解析主程序（版面/栏序/表格/公式/文献/OCR） |
| `scripts/run_case.py` | 案例合同 → `result.json` |
| `scripts/query.py`、`scripts/sparse/retrieve.py` | 带锚点的证据检索 |
| `scripts/audit_output.py` | 四维审计（提得全/排得对/拆得清/核得回） |
| `scripts/preflight.py` | 依赖自检（换机器/进容器先跑） |
| `references/` | 运行时契约、输出契约、数值口径、依赖与安装 |
| `docs/benchmark.md` | 同一把尺子的基线对照与实测数字 |
| `examples/minimal.md` | 最小调用示例（示意输出已标注为示例） |
| `src/reproduce.py`（仅提交包） | 自证脚本：现场合成双栏样张 → 解析 → 现算指标 |
| `execution/run.log`、`execution/results/metrics.json`（仅提交包） | 上述那次运行的原样日志与数字 |
| `trace/`、`traces/`、`native_trace/`（仅提交包） | 原生 tool_call/tool_result 轨迹（同内容三处放置，各喂给不同读者） |
| `arm_manifest.json`、`characterization.json`、`Dockerfile`（仅提交包） | ARM v1.1 清单、适用性声明、环境记录 |

## 实测（本机，非组织方固定案例）

| 样本 | 页 | 串栏率 基线 → 本 Skill | 字符召回 | 块锚点 | 表单元 |
| --- | --- | --- | --- | --- | --- |
| BERT（英文双栏） | 16 | 0.9410 → 0.0000 | 1.0000 | 355 | 372 |
| 自动化学报中文双栏综述 | 25 | 0.9566 → 0.0000 | 1.0000 | 240 | 287 |
| 扫描件（无文字层） | 2 | — | 1.0000（OCR 均分 0.913） | 28 | 0 |
| 合成复杂表 | 1 | — | 1.0000 | 3 | 26（合并 4/4） |

带脚注的 2 页双栏样张（`execution/` 里的自证样本，每次运行现场生成，数字写进 `execution/results/metrics.json`，
本文不手填）：串栏率 0.7143（朴素按 y 排序）→ 0.1429（本 Skill 按栏序），字符召回 1.0000，QA overall=pass。
剩下的 0.1429 是段落跨页时前后两段确实落在不同栏，属正确行为，不是漏改。

## 如实说明

- `outputs/` 里**不含任何案例答案**：3 个固定案例由平台下发，现场解析；`examples/` 的输出明确标注为示意。
- 图表内部的示意文字不进入正文流；公式给保真近似 LaTeX，不保证可编译。
- `trace*/` 里的时间戳按步序重构（不是墙钟），命令与产物路径为真。
- `src/`、`execution/`、`trace*/`、`Dockerfile`、`arm_manifest.json`、`characterization.json` 是 ARM 提交脚手架，
  删掉不影响 `outputs/scripts/run_case.py` 运行。
