#!/bin/bash
# DOCVIZ macOS 启动器：本机虚拟环境 + 默认纯规则（不调用付费大模型）
# 不会覆盖已有 config.json，也不会打印任何密钥内容。
set -euo pipefail
cd "$(dirname "$0")"
URL="http://127.0.0.1:8770"
MIN_PY_MAJOR=3
MIN_PY_MINOR=10

echo "============================================"
echo "  DOCVIZ · 本地文档可视化分析工具（macOS）"
echo "============================================"
echo

if lsof -nP -iTCP:8770 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "检测到 127.0.0.1:8770 已在运行，正在打开浏览器…"
  open "$URL" 2>/dev/null || true
  exit 0
fi

if [[ ! -f config.json ]]; then
  if [[ -f config.example.json ]]; then
    cp config.example.json config.json
    echo "[提示] 已从 config.example.json 创建 config.json（无 API Key，默认纯规则模式）。"
    echo "       若以后要启用大模型，请自行用文本编辑器填写 llm.api_key；本脚本不会读取或打印密钥。"
    echo
  else
    echo "[错误] 缺少 config.example.json，无法创建默认配置。"
    read -r -p "按回车关闭…" _
    exit 1
  fi
else
  echo "[提示] 保留现有 config.json（不会覆盖）。"
fi

pick_python() {
  local c
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1; then
      if "$c" -c "import sys; raise SystemExit(0 if sys.version_info>=(${MIN_PY_MAJOR},${MIN_PY_MINOR}) else 1)" 2>/dev/null; then
        echo "$c"
        return 0
      fi
    fi
  done
  return 1
}

if ! PY="$(pick_python)"; then
  echo "[错误] 未找到 Python ${MIN_PY_MAJOR}.${MIN_PY_MINOR}+。"
  echo "  请先安装官方 Python：https://www.python.org/downloads/macos/"
  echo "  本脚本不会执行 brew / 系统级安装。"
  read -r -p "按回车关闭…" _
  exit 1
fi

PYVER="$("$PY" -c 'import sys; print("%d.%d.%d"%sys.version_info[:3])')"
echo "检测到 Python $PYVER （$PY）"

VENV_PY=".venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  echo "[首次运行] 正在创建独立虚拟环境 .venv …"
  "$PY" -m venv .venv
  echo "[首次运行] 正在安装依赖（requirements.txt），请耐心等待…"
  "$VENV_PY" -m pip install --upgrade pip
  if ! "$VENV_PY" -m pip install -r requirements.txt; then
    echo
    echo "[错误] 依赖安装失败（多为网络问题）。可关闭后重试；本脚本未改动系统 Python。"
    read -r -p "按回车关闭…" _
    exit 1
  fi
  echo "[首次运行] 核心依赖已安装。"
  echo "[可选] 扫描件 OCR 体积较大且在 Mac 上可能遇 wheel 问题；需要时再双击「安装OCR.command」。"
  echo
fi

( sleep 5; open "$URL" 2>/dev/null || true ) &
echo "正在启动：${URL}"
echo "默认绑定本机回环地址；关闭本窗口即停止服务。"
echo "当前为本地规则模式优先；是否调用大模型完全取决于你的 config.json（本窗口不会打印密钥）。"
echo
exec "$VENV_PY" app.py --host 127.0.0.1 --port 8770
