"""N3 投影延迟验收：从回答写入 MySQL 到 MongoDB 宽文档可见，统计 P50 / P95。

用法：python scripts/test_projection_latency.py
"""
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import commands, projector  # noqa: E402
from src.config import Config  # noqa: E402
from src.db import mysql_connect, questions_col  # noqa: E402

SAMPLES = 20
TIMEOUT = 5.0


def percentile(values, p):
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(int(round((p / 100) * (len(ordered) - 1))), len(ordered) - 1)
    return ordered[index]


def first_question_id():
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM questions WHERE status = 1 ORDER BY id LIMIT 1")
            row = cur.fetchone()
            return row["id"] if row else None
    finally:
        conn.close()


def answer_count_mysql(qid):
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT answer_count FROM questions WHERE id = %s", (qid,))
            return cur.fetchone()["answer_count"]
    finally:
        conn.close()


def main() -> int:
    qid = first_question_id()
    if not qid:
        print("没有可用问题，请先执行 python scripts/seed.py")
        return 1

    stop_event = threading.Event()
    worker = threading.Thread(
        target=projector.run_forever,
        args=(stop_event,),
        kwargs={"poll_seconds": Config.PROJECTOR_POLL_SECONDS},
        daemon=True,
    )
    worker.start()
    time.sleep(0.3)

    user = commands.ensure_user(f"延迟测试用户-{int(time.time())}")
    latencies = []
    try:
        for i in range(SAMPLES):
            commands.create_answer(
                user["id"], qid, f"投影延迟测试回答 {i + 1}：用于测量事件产生到读模型可见的耗时。"
            )
            expected = answer_count_mysql(qid)
            started = time.perf_counter()
            while True:
                doc = questions_col().find_one({"_id": qid}, {"answer_count": 1})
                if doc and doc.get("answer_count") == expected:
                    latencies.append((time.perf_counter() - started) * 1000)
                    break
                if time.perf_counter() - started > TIMEOUT:
                    print(f"第 {i + 1} 次等待投影超时")
                    return 1
                time.sleep(0.01)
    finally:
        stop_event.set()
        worker.join(timeout=2)

    p50 = percentile(latencies, 50)
    p95 = percentile(latencies, 95)
    print("\n=========== 投影延迟验收 ===========")
    print(f"样本数：{len(latencies)}")
    print(f"P50：{p50:.1f} ms")
    print(f"P95：{p95:.1f} ms")
    print(f"最大：{max(latencies):.1f} ms")
    print(f"阈值：P95 ≤ 1000 ms")
    ok = p95 <= 1000
    print("结论：" + ("通过" if ok else "未通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
