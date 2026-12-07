"""Web 功能冒烟验收：通过真实 HTTP 会话走一遍 F1–F8 的主要路径。

用法（需先启动 python run.py）：
    python scripts/smoke_test_web.py
"""
import http.cookiejar
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import projector  # noqa: E402
from src.db import get_mongo_db, mysql_connect  # noqa: E402

BASE = "http://127.0.0.1:5000"
checks = []


def check(name, condition, detail=""):
    checks.append((name, bool(condition), detail))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))


def build_opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def request(opener, path, data=None):
    url = BASE + path
    body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    try:
        resp = opener.open(urllib.request.Request(url, data=body), timeout=15)
        return resp.geturl(), resp.read().decode("utf-8", "ignore"), resp.status
    except urllib.error.HTTPError as exc:
        return url, exc.read().decode("utf-8", "ignore"), exc.code


def cleanup(question_id, nickname):
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM answers WHERE question_id = %s", (question_id,))
            answer_ids = [row["id"] for row in cur.fetchall()]
            if answer_ids:
                placeholders = ",".join(["%s"] * len(answer_ids))
                cur.execute(
                    f"DELETE FROM votes WHERE target_type = 'answer' AND target_id IN ({placeholders})",
                    answer_ids,
                )
            cur.execute(
                "DELETE FROM votes WHERE target_type = 'question' AND target_id = %s",
                (question_id,),
            )
            cur.execute("DELETE FROM question_tags WHERE question_id = %s", (question_id,))
            cur.execute("DELETE FROM answers WHERE question_id = %s", (question_id,))
            cur.execute("DELETE FROM events WHERE aggregate_id = %s", (question_id,))
            cur.execute("DELETE FROM questions WHERE id = %s", (question_id,))
            cur.execute("DELETE FROM users WHERE nickname = %s", (nickname,))
        conn.commit()
    finally:
        conn.close()
    get_mongo_db()["questions_wide"].delete_one({"_id": question_id})
    projector.rebuild_tag_stats()


def main() -> int:
    opener = build_opener()
    stamp = int(time.time())

    url, html, status = request(opener, "/")
    check("F3 首页可访问并展示热门问答", status == 200 and "热门问答" in html)

    url, html, status = request(opener, "/search?q=MongoDB")
    check("F7 关键词检索 MongoDB 有结果", status == 200 and "搜索" in html and "MongoDB" in html)

    url, html, status = request(opener, "/login", {"nickname": f"验收测试员{stamp}"})
    check("登录/自动注册", status == 200 and "验收测试员" in html)

    title = f"【验收】CQRS 与物化视图测试问题 {stamp}"
    url, html, status = request(opener, "/ask", {
        "title": title,
        "content": "这是冒烟测试创建的问题，用于验证提问、回答、投票、检索与重建流程。",
        "tags": "验收测试,CQRS",
    })
    match = re.search(r"/question/(\d+)", url)
    question_id = int(match.group(1)) if match else None
    check("F1 提问成功并跳转详情", status == 200 and question_id and title in html,
          f"question_id={question_id}")

    if not question_id:
        return 1

    url, html, status = request(opener, f"/question/{question_id}/answer", {
        "content": "这是一条冒烟测试回答，验证回答计数与投影是否同步。",
    })
    check("F2 回答成功且详情可见", status == 200 and "冒烟测试回答" in html)

    url, html, status = request(opener, "/vote", {
        "target_type": "question", "target_id": question_id, "direction": 1,
        "question_id": question_id,
    })
    check("F6 首次点赞成功", "投票成功" in html)

    url, html, status = request(opener, "/vote", {
        "target_type": "question", "target_id": question_id, "direction": 1,
        "question_id": question_id,
    })
    check("F6 重复点赞被拒绝", "已经投过票" in html)

    url, html, status = request(opener, "/unvote", {
        "target_type": "question", "target_id": question_id,
    })
    check("F6 取消投票成功", "已取消投票" in html)

    url, html, status = request(opener, f"/question/{question_id}/answers?page=1")
    check("F5 全部回答分页页可访问", status == 200 and ("全部回答" in html or "个回答" in html))

    url, html, status = request(opener, "/admin/rebuild", {})
    check("F8 一键重建读模型", status == 200 and "读模型重建完成" in html)

    url, html, status = request(opener, f"/question/{question_id}")
    check("F8 重建后详情仍可读", status == 200 and title in html)

    cleanup(question_id, f"验收测试员{stamp}")
    print("\n测试数据已清理。")

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\n=========== 冒烟测试汇总：{passed}/{len(checks)} 通过 ===========")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
