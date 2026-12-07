"""N2 首页响应验收：构造 1 万条问题规模，测量首页查询 P95。

用法：
    python scripts/benchmark_home.py            # 默认 10000 条，100 次查询
    python scripts/benchmark_home.py --scale 20000 --queries 200
"""
import argparse
import random
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import queries  # noqa: E402
from src.common import compute_hotness, make_summary, tokenize_for_search  # noqa: E402
from src.db import get_mongo_db, mysql_connect  # noqa: E402

random.seed(42)


def percentile(values, p):
    ordered = sorted(values)
    index = min(int(round((p / 100) * (len(ordered) - 1))), len(ordered) - 1)
    return ordered[index]


def cleanup(cur, ids):
    if not ids:
        return
    get_mongo_db()["questions_wide"].delete_many({"_id": {"$in": ids}})
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        placeholders = ",".join(["%s"] * len(chunk))
        cur.execute(f"DELETE FROM question_tags WHERE question_id IN ({placeholders})", chunk)
        cur.execute(f"DELETE FROM questions WHERE id IN ({placeholders})", chunk)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", type=int, default=10000)
    parser.add_argument("--queries", type=int, default=100)
    args = parser.parse_args()

    conn = mysql_connect()
    ids = []
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE nickname = '压测用户'")
            row = cur.fetchone()
            if row:
                author_id = row["id"]
            else:
                cur.execute("INSERT INTO users (nickname) VALUES ('压测用户')")
                author_id = cur.lastrowid
            conn.commit()

            print(f"正在写入 {args.scale} 条压测问题 …")
            now = datetime.now()
            rows = []
            for i in range(args.scale):
                created = now - timedelta(days=random.randint(0, 365),
                                          hours=random.randint(0, 23))
                title = f"[压测] 性能测试问题 {i:05d}：数据库与架构设计讨论"
                content = ("这是一条用于首页性能压测的示例数据，内容包含 MongoDB、MySQL、索引、"
                           f"CQRS 等关键词，序号 {i:05d}。")
                rows.append((title, content, author_id, random.randint(0, 50),
                             random.randint(0, 80), random.randint(0, 20), created))
            cur.executemany(
                "INSERT INTO questions (title, content, author_id, answer_count, upvotes, "
                "downvotes, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                rows,
            )
            conn.commit()

            cur.execute(
                "SELECT id, title, content, answer_count, upvotes, downvotes, created_at "
                "FROM questions WHERE author_id = %s ORDER BY id",
                (author_id,),
            )
            db_rows = cur.fetchall()
            ids = [r["id"] for r in db_rows]

            print(f"正在构建 {len(ids)} 篇 MongoDB 宽文档 …")
            docs = []
            for r in db_rows:
                summary = make_summary(r["content"])
                docs.append({
                    "_id": r["id"],
                    "title": r["title"],
                    "summary": summary,
                    "content": r["content"],
                    "author": {"id": author_id, "nickname": "压测用户"},
                    "tags": [],
                    "answer_count": r["answer_count"],
                    "upvotes": r["upvotes"],
                    "downvotes": r["downvotes"],
                    "hotness": compute_hotness(r["upvotes"], r["downvotes"],
                                              r["answer_count"], r["created_at"]),
                    "top_answers": [],
                    "status": 1,
                    "search_tokens": tokenize_for_search(r["title"], summary),
                    "created_at": r["created_at"],
                    "updated_at": now,
                })
            coll = get_mongo_db()["questions_wide"]
            for start in range(0, len(docs), 1000):
                coll.insert_many(docs[start:start + 1000], ordered=False)

            total = coll.count_documents({"status": 1})
            print(f"当前读模型文档总数：{total}\n")

            # 预热
            for _ in range(5):
                queries.list_questions(page=1)

            latencies = []
            max_page = max(args.scale // 20, 2)
            for _ in range(args.queries):
                page = random.randint(1, max_page)
                started = time.perf_counter()
                items, total_count = queries.list_questions(page=page, page_size=20)
                latencies.append((time.perf_counter() - started) * 1000)
                if not items:
                    print(f"警告：第 {page} 页没有数据")

            p50 = percentile(latencies, 50)
            p95 = percentile(latencies, 95)
            print("=========== 首页响应验收（N2） ===========")
            print(f"数据规模：{total} 篇宽文档")
            print(f"查询次数：{args.queries}（每页 20 条，页码随机）")
            print(f"平均：{statistics.mean(latencies):.2f} ms")
            print(f"P50：{p50:.2f} ms")
            print(f"P95：{p95:.2f} ms")
            print(f"最大：{max(latencies):.2f} ms")
            print("阈值：P95 ≤ 100 ms")
            ok = p95 <= 100
            print("结论：" + ("通过" if ok else "未通过"))
            return 0 if ok else 1
    finally:
        try:
            with conn.cursor() as cur:
                cleanup(cur, ids)
            conn.commit()
            print(f"\n压测数据已清理（{len(ids)} 条）。")
        finally:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
