"""初始化双库：执行 MySQL 建表脚本 + 创建 MongoDB 索引。

用法：
    python scripts/init_db.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import Config  # noqa: E402
from src.db import get_mongo_db, mysql_connect  # noqa: E402


def run_mysql_script() -> None:
    sql_text = (ROOT / "sql" / "init_mysql.sql").read_text(encoding="utf-8")
    sql_text = re.sub(r"--[^\n]*", "", sql_text)
    statements = [s.strip() for s in sql_text.split(";") if s.strip()]

    conn = mysql_connect(with_db=False, autocommit=True)
    try:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
        with conn.cursor() as cur:
            cur.execute("USE zhihu_qa")
            cur.execute("SHOW TABLES")
            tables = [list(row.values())[0] for row in cur.fetchall()]
        print(f"MySQL 初始化完成，共 {len(tables)} 张表：{', '.join(tables)}")
    finally:
        conn.close()


def init_mongo_indexes() -> None:
    db = get_mongo_db()
    wide = db["questions_wide"]
    # 一个集合只能有一个文本索引：标题、摘要、检索词共用一个索引，分别加权
    wide.create_index(
        [("title", "text"), ("summary", "text"), ("search_tokens", "text")],
        name="idx_search_text",
        default_language="none",
        weights={"title": 10, "summary": 6, "search_tokens": 2},
    )
    wide.create_index([("hotness", -1)], name="idx_hotness_desc")
    wide.create_index([("tags", 1)], name="idx_tags_multikey")
    wide.create_index([("status", 1), ("hotness", -1)], name="idx_status_hotness")

    db["tag_stats"].create_index([("tag", 1)], name="uk_tag", unique=True)
    db["tag_stats"].create_index([("question_count", -1)], name="idx_tag_question_count")
    db["projection_checkpoint"].create_index([("_id", 1)], name="pk_checkpoint")

    print("MongoDB 索引创建完成：")
    for name in db.list_collection_names():
        indexes = [idx["name"] for idx in db[name].list_indexes()]
        print(f"  - {name}: {', '.join(indexes)}")


if __name__ == "__main__":
    print(f"MySQL: {Config.MYSQL_HOST}:{Config.MYSQL_PORT}/{Config.MYSQL_DB}")
    print(f"MongoDB: {Config.MONGO_URI}/{Config.MONGO_DB}")
    run_mysql_script()
    init_mongo_indexes()
    print("双库初始化完成。")
