"""投影器：把 MySQL 权威库的事件投影为 MongoDB 宽文档（物化视图）。

设计要点：
1. 每个事件的处理方式都是“按问题 ID 从权威库重算整篇宽文档并覆盖写入”，
   因此天然幂等、与事件顺序无关，重复投递结果不变。
2. 重建脚本复用同一个 build_question_doc，保证“日常投影”和“全量重建”口径一致。
3. 断点记录在 MongoDB 的 projection_checkpoint 集合，失败事件按 retry_count 重试。
"""
from __future__ import annotations

import sys
import time
from datetime import datetime

from pymongo import UpdateOne

from .common import compute_hotness, make_summary, tokenize_for_search
from .config import Config
from .db import (checkpoint_col, mysql_connect, questions_col, tag_stats_col)

SUPPORTED_EVENTS = {"question.created", "answer.created", "vote.cast", "vote.cancelled"}


# ---------------------------------------------------------------------------
# 宽文档构造（唯一入口，投影与重建共用）
# ---------------------------------------------------------------------------

def build_question_doc(cur, question_id: int, now: datetime | None = None) -> dict | None:
    """从 MySQL 读取一个问题的全部权威数据，构造完整宽文档。"""
    cur.execute(
        "SELECT q.id, q.title, q.content, q.author_id, q.answer_count, q.upvotes, "
        "       q.downvotes, q.status, q.created_at, u.nickname AS author_name "
        "FROM questions q JOIN users u ON u.id = q.author_id "
        "WHERE q.id = %s",
        (question_id,),
    )
    q = cur.fetchone()
    if not q:
        return None

    cur.execute(
        "SELECT tag FROM question_tags WHERE question_id = %s ORDER BY tag",
        (question_id,),
    )
    tags = [row["tag"] for row in cur.fetchall()]

    cur.execute(
        "SELECT a.id, a.content, a.upvotes, a.downvotes, a.created_at, "
        "       u.id AS author_id, u.nickname AS author_name "
        "FROM answers a JOIN users u ON u.id = a.author_id "
        "WHERE a.question_id = %s "
        "ORDER BY a.upvotes DESC, a.downvotes ASC, a.created_at ASC "
        "LIMIT %s",
        (question_id, Config.HOT_ANSWER_LIMIT),
    )
    top_answers = [
        {
            "answer_id": row["id"],
            "author": {"id": row["author_id"], "nickname": row["author_name"]},
            "content": row["content"],
            "upvotes": row["upvotes"],
            "downvotes": row["downvotes"],
            "created_at": row["created_at"],
        }
        for row in cur.fetchall()
    ]

    now = now or datetime.now()
    summary = make_summary(q["content"])
    return {
        "_id": q["id"],
        "title": q["title"],
        "summary": summary,
        "content": q["content"],
        "author": {"id": q["author_id"], "nickname": q["author_name"]},
        "tags": tags,
        "answer_count": q["answer_count"],
        "upvotes": q["upvotes"],
        "downvotes": q["downvotes"],
        "hotness": compute_hotness(q["upvotes"], q["downvotes"], q["answer_count"],
                                   q["created_at"], now),
        "top_answers": top_answers,
        "status": q["status"],
        "search_tokens": tokenize_for_search(q["title"], summary, " ".join(tags)),
        "created_at": q["created_at"],
        "updated_at": now,
    }


# ---------------------------------------------------------------------------
# 标签统计
# ---------------------------------------------------------------------------

def refresh_tag_stats(tags: list[str]) -> None:
    """按标签重算问题数与热度总和（标签数量很少，逐标签聚合即可）。"""
    for tag in tags:
        pipeline = [
            {"$match": {"tags": tag, "status": 1}},
            {"$group": {"_id": None, "count": {"$sum": 1}, "hotness": {"$sum": "$hotness"}}},
        ]
        rows = list(questions_col().aggregate(pipeline))
        if rows:
            tag_stats_col().update_one(
                {"tag": tag},
                {"$set": {
                    "tag": tag,
                    "question_count": rows[0]["count"],
                    "hotness": round(rows[0]["hotness"], 2),
                    "updated_at": datetime.now(),
                }},
                upsert=True,
            )
        else:
            tag_stats_col().delete_one({"tag": tag})


def rebuild_tag_stats() -> int:
    """全量重建标签统计。"""
    tag_stats_col().delete_many({})
    pipeline = [
        {"$match": {"status": 1}},
        {"$unwind": "$tags"},
        {"$group": {
            "_id": "$tags",
            "question_count": {"$sum": 1},
            "hotness": {"$sum": "$hotness"},
        }},
        {"$sort": {"question_count": -1}},
    ]
    docs = [
        {
            "tag": row["_id"],
            "question_count": row["question_count"],
            "hotness": round(row["hotness"], 2),
            "updated_at": datetime.now(),
        }
        for row in questions_col().aggregate(pipeline)
    ]
    if docs:
        tag_stats_col().insert_many(docs)
    return len(docs)


# ---------------------------------------------------------------------------
# 事件投影
# ---------------------------------------------------------------------------

def apply_event(cur, event: dict) -> int:
    """处理单个事件，返回受影响的问题 ID。"""
    event_type = event["event_type"]
    if event_type not in SUPPORTED_EVENTS:
        raise ValueError(f"不支持的事件类型: {event_type}")

    payload = event["payload"]
    if isinstance(payload, str):
        import json
        payload = json.loads(payload)
    question_id = payload.get("question_id") or event["aggregate_id"]

    doc = build_question_doc(cur, question_id)
    if doc is None:
        raise ValueError(f"问题 {question_id} 不存在，无法投影")

    questions_col().replace_one({"_id": question_id}, doc, upsert=True)
    refresh_tag_stats(doc["tags"])
    return question_id


def process_batch(limit: int = 100) -> int:
    """取出待处理事件并逐条投影，返回处理条数。"""
    conn = mysql_connect()
    processed = 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT event_no, aggregate_type, aggregate_id, event_type, payload, retry_count "
                "FROM events WHERE status = 0 AND retry_count < %s "
                "ORDER BY event_no ASC LIMIT %s",
                (Config.PROJECTOR_MAX_RETRY, limit),
            )
            events = cur.fetchall()

            for event in events:
                try:
                    apply_event(cur, event)
                    cur.execute(
                        "UPDATE events SET status = 1, processed_at = NOW() WHERE event_no = %s",
                        (event["event_no"],),
                    )
                    conn.commit()
                    processed += 1
                    checkpoint_col().update_one(
                        {"_id": "main"},
                        {"$set": {"last_event_no": event["event_no"], "updated_at": datetime.now()}},
                        upsert=True,
                    )
                except Exception as exc:  # noqa: BLE001 投影失败要记录并重试
                    conn.rollback()
                    retry_count = event["retry_count"] + 1
                    status = 2 if retry_count >= Config.PROJECTOR_MAX_RETRY else 0
                    cur.execute(
                        "UPDATE events SET retry_count = %s, status = %s WHERE event_no = %s",
                        (retry_count, status, event["event_no"]),
                    )
                    conn.commit()
                    print(f"[projector] 事件 {event['event_no']} 处理失败({retry_count}): {exc}",
                          file=sys.stderr)
        return processed
    finally:
        conn.close()


def run_forever(stop_event=None, poll_seconds: float | None = None) -> None:
    """常驻轮询。stop_event 为 threading.Event 时可用于测试退出。"""
    interval = poll_seconds or Config.PROJECTOR_POLL_SECONDS
    while True:
        if stop_event is not None and stop_event.is_set():
            return
        try:
            count = process_batch()
        except Exception as exc:  # noqa: BLE001 数据库短暂不可用时继续轮询
            print(f"[projector] 轮询异常: {exc}", file=sys.stderr)
            count = 0
        if count == 0:
            time.sleep(interval)


# ---------------------------------------------------------------------------
# 全量重建
# ---------------------------------------------------------------------------

def rebuild() -> dict:
    """从 MySQL 全量重算并重建读模型，返回重建统计。"""
    coll = questions_col()
    coll.delete_many({})

    conn = mysql_connect()
    total = 0
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM questions WHERE status = 1 ORDER BY id")
            ids = [row["id"] for row in cur.fetchall()]
            now = datetime.now()
            batch = []
            for qid in ids:
                doc = build_question_doc(cur, qid, now)
                if doc:
                    batch.append(doc)
                if len(batch) >= 500:
                    coll.insert_many(batch)
                    total += len(batch)
                    batch = []
            if batch:
                coll.insert_many(batch)
                total += len(batch)

            tag_count = rebuild_tag_stats()

            # 全量重建已覆盖所有存量数据，把未处理的正常事件标记为已处理
            cur.execute(
                "UPDATE events SET status = 1, processed_at = NOW() "
                "WHERE status = 0 AND retry_count < %s",
                (Config.PROJECTOR_MAX_RETRY,),
            )
            marked = cur.rowcount
            cur.execute("SELECT MAX(event_no) AS max_no FROM events")
            max_no = cur.fetchone()["max_no"] or 0
            conn.commit()

        checkpoint_col().update_one(
            {"_id": "main"},
            {"$set": {"last_event_no": max_no, "updated_at": datetime.now()}},
            upsert=True,
        )
    finally:
        conn.close()

    return {"questions": total, "tags": tag_count, "events_marked": marked,
            "last_event_no": max_no}


# ---------------------------------------------------------------------------
# 对账
# ---------------------------------------------------------------------------

def reconcile() -> dict:
    """对比 MySQL 与 MongoDB 的计数，输出差异清单（只报告，不自动修复）。"""
    conn = mysql_connect()
    diffs = []
    mysql_ids = set()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, answer_count, upvotes, downvotes, status FROM questions WHERE status = 1"
            )
            rows = cur.fetchall()
        for row in rows:
            mysql_ids.add(row["id"])
            doc = questions_col().find_one(
                {"_id": row["id"]},
                {"answer_count": 1, "upvotes": 1, "downvotes": 1},
            )
            if not doc:
                diffs.append({"question_id": row["id"], "issue": "读模型缺档"})
                continue
            for field in ("answer_count", "upvotes", "downvotes"):
                if int(doc.get(field, -1)) != int(row[field]):
                    diffs.append({
                        "question_id": row["id"],
                        "issue": field,
                        "mysql": int(row[field]),
                        "mongo": int(doc.get(field, -1)),
                    })
    finally:
        conn.close()

    extra = 0
    for doc in questions_col().find({}, {"_id": 1}):
        if doc["_id"] not in mysql_ids:
            extra += 1
            diffs.append({"question_id": doc["_id"], "issue": "读模型多余文档"})

    return {
        "checked": len(mysql_ids),
        "extra_docs": extra,
        "diff_count": len(diffs),
        "diffs": diffs[:50],
    }


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        print(f"处理事件数: {process_batch()}")
    else:
        print("投影器已启动，Ctrl+C 退出")
        run_forever()
