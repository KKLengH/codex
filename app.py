"""启动本地服务：python app.py"""

from __future__ import annotations

import argparse

import uvicorn

from docviz.config import Config
from docviz.web.routes import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="DOCVIZ 文档可视化分析服务")
    parser.add_argument("--host", default=None, help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=None, help="端口，默认 8770")
    parser.add_argument("--config", default=None, help="config.json 路径")
    args = parser.parse_args()

    cfg = Config.load(args.config)
    if args.host:
        cfg.host = args.host
    if args.port:
        cfg.port = args.port

    app = create_app(cfg)
    print(f"DOCVIZ 已启动：http://{cfg.host}:{cfg.port}")
    print(f"报告输出目录：{cfg.output_dir}")
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    main()
