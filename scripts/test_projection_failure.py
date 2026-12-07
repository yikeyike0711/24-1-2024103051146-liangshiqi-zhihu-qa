"""投影失败演示：构造非法事件，观察重试次数与最终失败状态。

用法：python scripts/test_projection_failure.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import projector  # noqa: E402
from src.config import Config  # noqa: E402
from src.db import mysql_connect  # noqa: E402


def main() -> int:
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM questions WHERE status = 1 ORDER BY id LIMIT 1")
            row = cur.fetchone()
            if not row:
                print("没有可用问题，请先执行 python scripts/seed.py")
                return 1
            qid = row["id"]
            cur.execute(
                "INSERT INTO events (aggregate_type, aggregate_id, event_type, payload) "
                "VALUES ('question', %s, 'demo.unknown', %s)",
                (qid, json.dumps({"question_id": qid}, ensure_ascii=False)),
            )
            event_no = cur.lastrowid
        conn.commit()

        print(f"已构造非法事件 event_no={event_no}，事件类型 demo.unknown")
        for attempt in range(1, Config.PROJECTOR_MAX_RETRY + 1):
            projector.process_batch(limit=100)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT retry_count, status FROM events WHERE event_no = %s",
                    (event_no,),
                )
                state = cur.fetchone()
            # pymysql 默认 REPEATABLE READ，提交后重新开始快照才能看到 Worker 的更新
            conn.commit()
            print(f"第 {attempt} 次投影后：retry_count={state['retry_count']}, "
                  f"status={state['status']}（0=待处理 1=已处理 2=失败）")

        ok = state["retry_count"] >= Config.PROJECTOR_MAX_RETRY and state["status"] == 2
        with conn.cursor() as cur:
            cur.execute("DELETE FROM events WHERE event_no = %s", (event_no,))
        conn.commit()
        print("\n结论：" + ("通过，失败事件已进入失败状态并被清理" if ok else "未通过"))
        return 0 if ok else 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
