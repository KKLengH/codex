# DOCVIZ · macOS 安装与启动说明

版本见 `VERSION-MAC.txt` 与 `docviz/__init__.py` 的 `__version__`。

## 1. 你需要什么

- macOS（Intel 或 Apple Silicon）
- **Python 3.10 或更高**（建议 https://www.python.org/downloads/macos/）
- 本说明**不会**要求执行 `brew` 或修改系统级软件；首次启动只在本文件夹创建 `.venv`

## 2. 安装（首次）

1. 解压本压缩包到任意本地目录。
2. Finder 中双击 **`启动.command`**。
   - 若提示无法打开：选中文件 → 右键 → 打开。
3. 首次会自动：检测 Python ≥ 3.10、创建 `.venv`、安装 `requirements.txt`；若没有 `config.json`，从 **`config.example.json`** 复制（**无 API Key，默认不启用付费大模型**）。
4. 浏览器打开 http://127.0.0.1:8770

**已有 `config.json` 时：启动器不会覆盖，也不会在终端打印密钥。**

## 3. 之后每次使用

再双击 **`启动.command`**。若 8770 已在运行，会直接打开浏览器。关闭窗口即停止服务。

## 4. 可选 OCR

仅扫描件图片型 PDF 需要：双击 **`安装OCR.command`**。失败可忽略，不影响 Markdown / Word / Excel / CSV。

## 5. 默认安全行为

- 监听 **127.0.0.1:8770**
- 示例配置 **`llm.enabled = false`**，`api_key` 为空 → 默认零费用纯规则
- 请勿把含真实密钥的 `config.json` 打包外传

## 6. 页面

- 主站：http://127.0.0.1:8770/
- Demo（示例数据）：http://127.0.0.1:8770/demo

## 7. 重要说明

本包在 Linux 沙盒打包，**尚未在真实 MacBook 上跑通验证**。以你本机 Python / pip 结果为准。
