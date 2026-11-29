# 与 `nature-reader` 的能力继承、差异与兼容

本 Skill 不重复造“论文阅读器”，而是把 `nature-reader` 2.1.1 已经验证的阅读器契约，接到确定性的术语/分段/核验流水线上。这里记录**继承什么、没有继承什么、如何兼容**，方便复核与后续维护。

## 1. 继承的阅读器原则

以下原则来自 `nature-reader` 的 `core/principles.md`、`core/workflow.md`、`core/output-contract.md`，并在本 Skill 中改写为可执行字段：

- **先建 source map 再翻译**：每个正文块、题注、图、表、公式都有稳定锚点；本 Skill 用 `P###`（TU）+ `block_id`（`S###/F###/E###`）+ `page/bbox` 表达。
- **不降级为摘要**：默认保留可抽取正文、段落顺序、章节流；只有用户明确要摘要才摘要。
- **公式是一等块**：公式不翻译；优先用 `$$...$$` 显示，低置信/图片公式保留原式 crop，并明确标“以原图为准”。本 Skill 输出 `E001...` 公式锚点和 `assets/equations/` 原图。
- **图表贴近正文**：图注/表题翻译，数据区保留原图；图内文字不冒充正文。
- **回答要回到原文**：后续问答必须给 `p.N + P###/block_id`，原文没有就说“原文未明确说明”。

## 2. 本 Skill 的增量（`nature-reader` 没有硬约束的部分）

| 能力 | `nature-reader` | 本 Skill |
| --- | --- | --- |
| 术语 | 翻译时保持，术语表是阅读辅助 | `glossary.lock.json` 逐段 required/ok/forbidden 审计；锁定译名/禁用变体硬约束 |
| 分段 | 按页/章节增量写 | `plan` 整节打包、超预算按句切；`merge` 严格 tu_id 覆盖；缺段/重复直接报错 |
| 数字/引用/否定 | 以译者判断为主 | `check` 做多重集比对、否定/only/hedge/比较级、表头、公式逐字核验 |
| 公平对照 | 不含对照协议 | `compare` 固定共同 tu_id，输出 `delta = skill - baseline` |
| 可重复 | 依赖模型按契约写 | 提示、JSONL、checks、render 全链可重跑；`selftest.py` 错误注入 |
| 输出 | `paper.md` + `source_map.json` | `bilingual.md` + `alignment.jsonl` + `source_map.json` + `qa_report.json` |

一句话：`nature-reader` 强在“读得完整、公式不裸奔、锚点可读”；本 Skill 强在“术语真的被锁住、段真的不漏、事实真的被逐段点名”。

## 3. 兼容 `nature-reader` 的公式校验

本 Skill 的 `source_map.json` 采用以下兼容字段：

- `blocks[]`：`id`（公式用 `E###`，正文用 `P###`）、`tu_id`、`page`、`type`、`original_text`、`translation`、`bbox`、`confidence`
- `pages[]`：`page` + `block_ids`
- `figures[]`：`id`、`page`、`image_path`、`bbox`
- `equations[]`：`id`、`tu_id`、`page`、`equation_number`、`latex`、`bbox`、`confidence`、`image_path`
- `glossary[]`：`term_id`、`term`、`translation`、`policy`、`forbidden`

如果本机装有 `nature-reader`，可做**可选**兼容检查：

```powershell
python <nature-reader>/scripts/validate_reader_math.py <run>\bilingual.md `
  --source-map <run>\source_map.json
```

本机本地演练的 A/B/C 均返回 `No math validation findings. Ready: yes`。该脚本不是本 Skill 的运行依赖；未安装时跳过，不影响 `check`/`render`。

## 4. 没有直接复用 `nature-reader` 的原因

- 它的输出契约以 `paper.md` 为主，翻译动作由模型按阅读 workflow 完成，**没有“锁表未命中/禁用变体/缺段”这类可失败的门槛**。
- 它不生成 chunk 计划、不校验 `tu_id` 覆盖、不做数字/引用/否定关系的逐段多重集比对。
- 它的公式校验器依赖 `source_map.json` 的 `E###`；本 Skill 在 render 阶段生成该文件，才可直接兼容。

因此本项目是“**继承 reader 契约 + 自研 deterministic QA**”，不是另起一套阅读器，也不是把 `nature-reader` 改名后冒充新能力。
