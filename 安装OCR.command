#!/bin/bash
# 可选：安装 OCR 依赖（扫描件 PDF）。失败不影响核心功能。
set -euo pipefail
cd "$(dirname "$0")"
echo "============================================"
echo "  DOCVIZ · 可选 OCR 组件（macOS）"
echo "============================================"
echo
if [[ ! -x .venv/bin/python ]]; then
  echo "[错误] 尚未创建 .venv。请先双击「启动.command」完成首次安装。"
  read -r -p "按回车关闭…" _
  exit 1
fi
if [[ ! -f requirements-ocr.txt ]]; then
  echo "[错误] 缺少 requirements-ocr.txt"
  read -r -p "按回车关闭…" _
  exit 1
fi
echo "将向本目录 .venv 安装 OCR 依赖（约百兆级）。若 pip/wheel 在 Apple Silicon 上失败，可跳过；其他格式仍可用。"
echo
set +e
.venv/bin/python -m pip install -r requirements-ocr.txt
rc=$?
set -e
if [[ $rc -ne 0 ]]; then
  echo
  echo "[提示] OCR 安装未成功。可稍后重试或忽略；不影响 Markdown/Word/Excel/CSV/普通 PDF。"
else
  echo
  echo "OCR 依赖安装完成。"
fi
read -r -p "按回车关闭…" _
exit $rc
