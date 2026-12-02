"""运行日志配置：同时写控制台和 backend/logs/backend.log。

日志按 2MB 轮转，保留 5 份；目录不存在时自动创建。
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_FILE = LOG_DIR / "backend.log"
CLIENT_LOG_FILE = LOG_DIR / "customer-web.log"

_FORMAT = "%(asctime)s %(levelname)-8s %(name)s %(message)s"


class _ClientLogFormatter(logging.Formatter):
    """网页端日志已经自带时间戳，这里不再重复加。"""

    def format(self, record: logging.LogRecord) -> str:
        return record.getMessage()


def get_client_logger() -> logging.Logger:
    """浏览器端（客户端 Flutter Web）日志的落盘 logger。"""
    logger = logging.getLogger("customer-web")
    logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            CLIENT_LOG_FILE,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(_ClientLogFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    return logger


def setup_logging() -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    if not any(isinstance(handler, RotatingFileHandler) for handler in root.handlers):
        file_handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(file_handler)

    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastapi"):
        logging.getLogger(name).propagate = True

    return LOG_FILE
