"""N4 / F8 读模型重建验收：重建前后与权威库计数差异必须为 0。

用法：python scripts/test_rebuild_consistency.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import projector  # noqa: E402
from src.db import get_mongo_db, mysql_connect  # noqa: E402


def mysql_stats():
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM questions WHERE status = 1")
            questions = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM answers")
            answers = cur.fetchone()["c"]
            cur.execute("SELECT COUNT(*) AS c FROM votes")
            votes = cur.fetchone()["c"]
            cur.execute(
                "SELECT tag, COUNT(*) AS c FROM question_tags GROUP BY tag"
            )
            tags = {row["tag"]: row["c"] for row in cur.fetchall()}
        return {"questions": questions, "answers": answers, "votes": votes, "tags": tags}
    finally:
        conn.close()


def mongo_stats():
    db = get_mongo_db()
    questions = db["questions_wide"].count_documents({"status": 1})
    tags = {row["tag"]: row["question_count"] for row in db["tag_stats"].find({})}
    return {"questions": questions, "tags": tags}


def main() -> int:
    before = projector.reconcile()
    mysql = mysql_stats()
    mongo = mongo_stats()
    print("=========== 重建前 ===========")
    print(f"MySQL 问题数：{mysql['questions']}，MongoDB 宽文档数：{mongo['questions']}")
    print(f"对账差异：{before['diff_count']} 条")
    if before["diffs"]:
        for diff in before["diffs"][:10]:
            print("  ", diff)

    print("\n开始全量重建读模型 …")
    stats = projector.rebuild()
    print(f"重建完成：{stats['questions']} 篇宽文档、{stats['tags']} 个标签，"
          f"补偿未处理事件 {stats['events_marked']} 条")

    after = projector.reconcile()
    mysql2 = mysql_stats()
    mongo2 = mongo_stats()
    tag_diff = []
    for tag, count in mysql2["tags"].items():
        if mongo2["tags"].get(tag) != count:
            tag_diff.append({"tag": tag, "mysql": count, "mongo": mongo2["tags"].get(tag)})
    for tag in mongo2["tags"]:
        if tag not in mysql2["tags"]:
            tag_diff.append({"tag": tag, "mysql": 0, "mongo": mongo2["tags"][tag]})

    print("\n=========== 重建后 ===========")
    print(f"MySQL 问题数：{mysql2['questions']}，MongoDB 宽文档数：{mongo2['questions']}")
    print(f"计数差异：{after['diff_count']} 条")
    print(f"标签统计差异：{len(tag_diff)} 条")
    if after["diffs"]:
        for diff in after["diffs"][:10]:
            print("  ", diff)
    if tag_diff:
        for diff in tag_diff[:10]:
            print("  ", diff)

    ok = (after["diff_count"] == 0 and len(tag_diff) == 0
          and mysql2["questions"] == mongo2["questions"])
    print("\n结论：" + ("通过（差异为 0）" if ok else "未通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
