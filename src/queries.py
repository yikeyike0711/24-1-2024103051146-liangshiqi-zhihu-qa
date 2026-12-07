"""查询侧服务：首页、详情、检索只读 MongoDB 物化视图；全量回答回源 MySQL。"""
from __future__ import annotations

from .common import build_text_query
from .config import Config
from .db import get_mongo_db, mysql_connect, questions_col, tag_stats_col

# 列表页只需要展示字段，显式投影减少网络传输
LIST_PROJECTION = {
    "_id": 1, "title": 1, "summary": 1, "author": 1, "tags": 1,
    "answer_count": 1, "upvotes": 1, "downvotes": 1, "hotness": 1,
    "created_at": 1,
}


def _facet(page: int, page_size: int, sort: dict) -> dict:
    skip = max(page - 1, 0) * page_size
    return {
        "items": [
            {"$sort": sort},
            {"$skip": skip},
            {"$limit": page_size},
            {"$project": LIST_PROJECTION},
        ],
        "total": [{"$count": "value"}],
    }


def list_questions(page: int = 1, page_size: int = None, tag: str | None = None) -> tuple[list, int]:
    """首页热度榜：一次聚合同时取当页数据与总数。"""
    page_size = page_size or Config.PAGE_SIZE
    match = {"status": 1}
    if tag:
        match["tags"] = tag

    pipeline = [
        {"$match": match},
        {"$facet": _facet(page, page_size, {"hotness": -1, "_id": -1})},
    ]
    result = list(questions_col().aggregate(pipeline, allowDiskUse=True))[0]
    total = result["total"][0]["value"] if result["total"] else 0
    return result["items"], total


def search_questions(keyword: str, page: int = 1, page_size: int = None) -> tuple[list, int]:
    """标题/摘要全文检索：文本索引打分排序，一次聚合取数据与总数。"""
    page_size = page_size or Config.PAGE_SIZE
    text_query = build_text_query(keyword)
    if not text_query:
        return [], 0

    pipeline = [
        {"$match": {"status": 1, "$text": {"$search": text_query}}},
        {"$addFields": {"score": {"$meta": "textScore"}}},
        {"$facet": _facet(page, page_size, {"score": -1, "hotness": -1, "_id": -1})},
    ]
    result = list(questions_col().aggregate(pipeline, allowDiskUse=True))[0]
    total = result["total"][0]["value"] if result["total"] else 0
    return result["items"], total


def get_question(question_id: int) -> dict | None:
    """问题详情：唯一读源是宽文档，包含前 5 条高票回答摘要。"""
    return questions_col().find_one({"_id": question_id, "status": 1})


def tag_ranking(limit: int = 12) -> list:
    return list(tag_stats_col().find({}, {"_id": 0}).sort("question_count", -1).limit(limit))


def search_suggestions(limit: int = 8) -> list:
    """侧栏热门标签。"""
    return tag_ranking(limit)


# ---------------------------------------------------------------------------
# 以下查询回源 MySQL（权威库），不属于读模型
# ---------------------------------------------------------------------------

def list_answers_from_mysql(question_id: int, page: int = 1,
                            page_size: int = None) -> tuple[list, int]:
    """展开全部回答：读模型只内嵌 5 条，更多回答回源权威库分页。"""
    page_size = page_size or Config.PAGE_SIZE
    offset = max(page - 1, 0) * page_size
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS total FROM answers WHERE question_id = %s",
                (question_id,),
            )
            total = cur.fetchone()["total"]
            cur.execute(
                "SELECT a.id, a.content, a.upvotes, a.downvotes, a.created_at, "
                "       u.nickname AS author_name "
                "FROM answers a JOIN users u ON u.id = a.author_id "
                "WHERE a.question_id = %s "
                "ORDER BY a.upvotes DESC, a.downvotes ASC, a.created_at ASC "
                "LIMIT %s OFFSET %s",
                (question_id, page_size, offset),
            )
            return cur.fetchall(), total
    finally:
        conn.close()


def get_vote_state(user_id: int | None, target_type: str, target_ids: list[int]) -> dict:
    """当前用户对一组对象的投票状态：从 MySQL 投票流水读取（权威）。"""
    if not user_id or not target_ids:
        return {}
    placeholders = ",".join(["%s"] * len(target_ids))
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT target_id, direction FROM votes "
                f"WHERE user_id = %s AND target_type = %s AND target_id IN ({placeholders})",
                [user_id, target_type, *target_ids],
            )
            return {row["target_id"]: row["direction"] for row in cur.fetchall()}
    finally:
        conn.close()


def get_question_id_of_answer(answer_id: int) -> int | None:
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT question_id FROM answers WHERE id = %s", (answer_id,))
            row = cur.fetchone()
            return row["question_id"] if row else None
    finally:
        conn.close()


def ping_mongo() -> bool:
    try:
        get_mongo_db().command("ping")
        return True
    except Exception:
        return False
