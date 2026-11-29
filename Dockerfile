# 仅为记录环境，不参与 Skill 运行：平台用官方镜像跑 /skills/weekly-skill。
FROM python:3.13-slim

RUN pip install --no-cache-dir pymupdf==1.26.5  && pip install --no-cache-dir rapidocr-onnxruntime==1.4.4 || true

WORKDIR /app
COPY . /app/submission
ENV PYTHONUNBUFFERED=1

# 自检：解析一页合成双栏样张并断言 QA 通过（不接触任何真实案例）
CMD ["python", "execution/src/reproduce.py"]
