#!/usr/bin/env python3
"""依赖自检：跑解析前先确认这台机器到底有什么。

    python scripts/preflight.py            # 人类可读
    python scripts/preflight.py --json     # 机器可读（给 Agent 判断用）

退出码：0 核心齐备｜2 核心齐备但 OCR 缺失（扫描页会退化为“只渲染页面，不给文字层”）｜4 核心缺失（无法解析）
"""
from __future__ import annotations

import argparse
import importlib
import json
import shutil
import sys


def probe(name: str, module: str) -> dict:
    try:
        mod = importlib.import_module(module)
        ver = getattr(mod, "__version__", None) or getattr(mod, "VersionBind", None)
        return {"name": name, "module": module, "ok": True, "version": str(ver) if ver else "unknown"}
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "module": module, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    core = [probe("pymupdf", "pymupdf")]
    if not core[0]["ok"]:
        core.append(probe("pymupdf(旧别名 fitz)", "fitz"))
    pdf_tool = [probe("pypdf", "pypdf"), probe("pdfplumber", "pdfplumber")]
    cli = {name: shutil.which(name) for name in ("pdftotext", "pdftoppm", "mutool", "gs")}
    ocr = [probe("rapidocr", "rapidocr_onnxruntime"), probe("rapidocr(新包名)", "rapidocr"),
           probe("paddleocr", "paddleocr"), probe("tesseract(pytesseract)", "pytesseract")]

    core_ok = any(x["ok"] for x in core)
    ocr_ok = any(x["ok"] for x in ocr)
    status = "success" if core_ok and ocr_ok else ("partial" if core_ok else "failed")

    report = {
        "status": status,
        "python": sys.version.split()[0],
        "pdf_core": core,
        "pdf_alt_python": pdf_tool,
        "pdf_alt_cli": {k: v for k, v in cli.items() if v},
        "ocr": ocr,
        "what_works": {
            "text_layer_parse": core_ok,
            "scanned_page_ocr": ocr_ok,
            "fallback_text_only": (not core_ok) and any(x["ok"] for x in pdf_tool),
        },
        "fix": [] if status == "success" else (
            [] if not core_ok and any(x["ok"] for x in pdf_tool) else ["pip install pymupdf"]
        ) + ([] if ocr_ok else ["pip install rapidocr-onnxruntime"]),
        "note": "核心缺失时 run_case.py 会如实返回 failed/unsupported，不会用替代文本编造正文；"
                "OCR 缺失时扫描页只输出渲染图（preview/）+ 低置信标记，由 Agent 看图或人工复核",
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"python {report['python']}  →  {status}")
        print(f"  PDF 核心 : {'OK' if core_ok else 'MISSING'}  " + ", ".join(
            f"{x['module']}={x.get('version','-') if x['ok'] else 'x'}" for x in core))
        print(f"  OCR      : {'OK' if ocr_ok else 'MISSING'}  " + ", ".join(
            f"{x['module']}={'ok' if x['ok'] else 'x'}" for x in ocr))
        alts = [k for k, v in cli.items() if v]
        print(f"  备用 CLI : {', '.join(alts) if alts else '-'}")
        if report["fix"]:
            print("  修复建议 : " + "; ".join(report["fix"]))
    return {"success": 0, "partial": 2, "failed": 4}[status]


if __name__ == "__main__":
    sys.exit(main())
