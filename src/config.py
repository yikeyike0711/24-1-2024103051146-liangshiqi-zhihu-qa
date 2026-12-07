"""集中配置：从环境变量 / .env 读取双库连接信息。"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-secret-change-me")

    # MySQL 命令侧（权威写模型）
    MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = _int("MYSQL_PORT", 3306)
    MYSQL_USER = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DB = os.getenv("MYSQL_DB", "zhihu_qa")

    # MongoDB 查询侧（读模型）
    MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017")
    MONGO_DB = os.getenv("MONGO_DB", "zhihu_qa")

    # 业务参数
    PAGE_SIZE = _int("PAGE_SIZE", 20)
    HOT_ANSWER_LIMIT = _int("HOT_ANSWER_LIMIT", 5)
    TITLE_MAX_LEN = 80
    ANSWER_CONTENT_MAX_LEN = 10000
    MAX_TAGS = 5
    TAG_MAX_LEN = 32

    # 是否在 Web 进程内自动启动投影器（演示方便；生产应独立进程）
    AUTO_PROJECTOR = os.getenv("AUTO_PROJECTOR", "1") == "1"
    PROJECTOR_POLL_SECONDS = float(os.getenv("PROJECTOR_POLL_SECONDS", "0.1"))

    # 投影失败重试上限
    PROJECTOR_MAX_RETRY = _int("PROJECTOR_MAX_RETRY", 5)
