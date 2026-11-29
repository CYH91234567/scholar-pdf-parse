# 依赖、安装与来源

## 必需

| 包 | 版本（本机实测） | 用途 | 缺了会怎样 |
| --- | --- | --- | --- |
| `pymupdf`（`import pymupdf`，旧别名 `fitz` 仍可用） | 2.1 | 页面几何、文字层 span、位图对象、表格线、渲染 | 无法解析。`preflight.py` 返回 4，`run_case.py` 写 `failed` 并给修复命令 |
| Python | ≥ 3.10（本机 3.13.18） | 3.9 以下 `dict|None` 一类注解会报错 | 同上 |

安装：`pip install pymupdf`

## 可选（扫描件才有用）

| 包 / 命令 | 用途 | 缺了会怎样 |
| --- | --- | --- |
| `rapidocr-onnxruntime`（或新包名 `rapidocr`） | 300dpi 扫描页 OCR | 扫描页退化为「只输出渲染页到 `preview/` + 标低置信」，交多模态或人工 |
| `paddleocr` / `pytesseract` | 备用 OCR（`ocr.py` 按顺序探测） | 同上 |
| `pdftotext` / `pdftoppm`（poppler）、`mutool`、`gs` | 外部兜底渲染/取字 | 用不上就全靠 pymupdf |

安装：`pip install rapidocr-onnxruntime`（首次运行会下载 ONNX 模型，离线环境需预置模型目录）

## 平台镜像里的对应物

题面声明的工具位：`pdf-text-tool`、`pdf-render-tool`、`ocr-tool`、`scientific-python`。
本技能不依赖它们的 CLI，只依赖 Python 侧同名能力；进容器先跑：

```bash
python scripts/preflight.py --json
```

`status=success` 全功能；`partial` 只是没 OCR；`failed` 说明 PyMuPDF 缺失，需要 `pip install pymupdf`（容器内如无网，用镜像自带的 PDF 库同名包替换时，`sparse/layout.py` 的 `pymupdf` 导入是唯一耦合点）。

## 字体与语言

- 中英混排、日文标点、连字（ﬁ/ﬂ）、软连字符都在 `sparse/textnorm.py` 里按 Unicode 处理，**不依赖系统字体**；
- 私用区字符（PUA）与 `U+FFFD` 按比例判「字体编码坏了」，转 OCR 或直接标 C8 warn；
- 不下载外部词典，断词与粘连修复只用「本文档自己的词频」。

## 数据来源

- 代码、规则、阈值全部在本目录内，无外部服务调用、无联网请求；
- 示例 PDF 不进提交包，`samples/` 与 `runs/` 留在作者仓库用于复现；容器里可用 `scripts/make_samples` 等价方式现造合成样张（不需要下载）。

## 版本与升级

- 版本号在 `scripts/parse_pdf.py` 的 `VERSION`，同步写进 `run_status.version`、`source_map.source.parser`、`paper.md` 头注释；
- 改阈值/规则时同时更新 `docs/benchmark.md` 的实测表，避免“说明与提交版本不一致”。
