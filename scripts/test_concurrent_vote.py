"""N1 并发投票验收：同一用户 10 线程同时投票，只允许 1 次成功、计数只加 1。

用法：python scripts/test_concurrent_vote.py
"""
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import commands, projector  # noqa: E402
from src.commands import DuplicateVote  # noqa: E402
from src.db import mysql_connect, questions_col  # noqa: E402

THREADS = 10
ROUNDS = 10


def first_question():
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, upvotes FROM questions WHERE status = 1 ORDER BY id LIMIT 1")
            return cur.fetchone()
    finally:
        conn.close()


def main() -> int:
    question = first_question()
    if not question:
        print("没有可用问题，请先执行 python scripts/seed.py")
        return 1
    qid = question["id"]
    base_up = question["upvotes"]

    round_results = []
    for r in range(ROUNDS):
        user = commands.ensure_user(f"并发投票测试-{r}-{int(time.time() * 1000) % 100000}")
        barrier = threading.Barrier(THREADS)
        results = []
        lock = threading.Lock()

        def worker():
            barrier.wait()
            try:
                commands.cast_vote(user["id"], "question", qid, 1)
                outcome = "成功"
            except DuplicateVote:
                outcome = "被唯一约束拒绝"
            except Exception as exc:  # noqa: BLE001
                outcome = f"异常:{exc}"
            with lock:
                results.append(outcome)

        threads = [threading.Thread(target=worker) for _ in range(THREADS)]
        start = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        elapsed = (time.perf_counter() - start) * 1000

        success = results.count("成功")
        dup = results.count("被唯一约束拒绝")
        other = len(results) - success - dup

        conn = mysql_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT upvotes FROM questions WHERE id = %s", (qid,))
                current_up = cur.fetchone()["upvotes"]
        finally:
            conn.close()

        round_results.append((r + 1, success, dup, other, current_up - base_up, elapsed))
        print(f"第 {r + 1:02d} 轮：成功 {success}，被拒绝 {dup}，其他 {other}，"
              f"累计赞数增量 {current_up - base_up}，耗时 {elapsed:.1f} ms")
        base_up = current_up

    projector.process_batch(limit=1000)
    doc = questions_col().find_one({"_id": qid}, {"upvotes": 1})
    expected_up = question["upvotes"] + ROUNDS
    mongo_up = doc["upvotes"] if doc else -1

    print("\n=========== 并发投票验收汇总 ===========")
    print(f"并发配置：{THREADS} 线程 × {ROUNDS} 轮")
    print(f"成功次数：{sum(item[1] for item in round_results)}（期望每轮 1 次，共 {ROUNDS} 次）")
    print(f"MySQL 最终赞数：{expected_up}（期望 {question['upvotes']} + {ROUNDS}）")
    print(f"MongoDB 最终赞数：{mongo_up}（投影后应与 MySQL 一致）")

    ok = (all(item[1] == 1 and item[4] == 1 for item in round_results)
          and expected_up == question["upvotes"] + ROUNDS
          and mongo_up == expected_up)
    print("结论：" + ("通过" if ok else "未通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
