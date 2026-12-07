"""双库连接管理：MySQL 使用 pymysql，MongoDB 使用 pymongo。"""
from contextlib import contextmanager

import pymysql
from pymongo import MongoClient

from .config import Config

_mongo_client = None


def mysql_connect(with_db: bool = True, autocommit: bool = False):
    """新建一个 MySQL 连接（每次请求/每个线程独立连接，避免跨线程复用）。"""
    kwargs = dict(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=autocommit,
    )
    if with_db:
        kwargs["database"] = Config.MYSQL_DB
    return pymysql.connect(**kwargs)


@contextmanager
def mysql_cursor(commit: bool = False):
    """以事务方式使用游标：成功提交，异常回滚。"""
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_mongo_db():
    """返回 MongoDB 数据库句柄（进程内复用连接池）。"""
    global _mongo_client
    if _mongo_client is None:
        _mongo_client = MongoClient(Config.MONGO_URI, tz_aware=False, serverSelectionTimeoutMS=3000)
    return _mongo_client[Config.MONGO_DB]


def questions_col():
    return get_mongo_db()["questions_wide"]


def tag_stats_col():
    return get_mongo_db()["tag_stats"]


def checkpoint_col():
    return get_mongo_db()["projection_checkpoint"]
