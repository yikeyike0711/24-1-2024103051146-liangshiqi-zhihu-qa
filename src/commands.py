"""命令侧服务：提问、回答、投票、取消投票。

所有写操作只落 MySQL，并在同一本地事务内写入事件表（Outbox），
绝不直接写 MongoDB 读模型。
"""
import json

import pymysql

from .common import parse_tags
from .config import Config
from .db import mysql_connect


class ServiceError(Exception):
    """业务异常基类，路由层捕获后转成提示信息。"""


class ValidationError(ServiceError):
    pass


class DuplicateTitle(ServiceError):
    pass


class DuplicateVote(ServiceError):
    pass


class NoVote(ServiceError):
    pass


class NotFound(ServiceError):
    pass


def _insert_event(cur, aggregate_type: str, aggregate_id: int, event_type: str, payload: dict) -> int:
    cur.execute(
        "INSERT INTO events (aggregate_type, aggregate_id, event_type, payload) "
        "VALUES (%s, %s, %s, %s)",
        (aggregate_type, aggregate_id, event_type, json.dumps(payload, ensure_ascii=False)),
    )
    return cur.lastrowid


def create_question(user_id: int, title: str, content: str, tags_raw: str = "") -> int:
    """提问：标题唯一由 uk_questions_title 裁决，事件与问题同事务写入。"""
    title = (title or "").strip()
    content = (content or "").strip()
    if not title:
        raise ValidationError("标题不能为空")
    if len(title) > Config.TITLE_MAX_LEN:
        raise ValidationError(f"标题不能超过 {Config.TITLE_MAX_LEN} 字")
    if not content:
        raise ValidationError("问题描述不能为空")
    tags = parse_tags(tags_raw)

    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "INSERT INTO questions (title, content, author_id) VALUES (%s, %s, %s)",
                    (title, content, user_id),
                )
            except pymysql.err.IntegrityError as exc:
                if exc.args and exc.args[0] == 1062:
                    raise DuplicateTitle("该标题已存在，请换一个标题") from exc
                raise
            question_id = cur.lastrowid
            if tags:
                cur.executemany(
                    "INSERT INTO question_tags (question_id, tag) VALUES (%s, %s)",
                    [(question_id, tag) for tag in tags],
                )
            _insert_event(
                cur, "question", question_id, "question.created",
                {"question_id": question_id, "author_id": user_id, "tags": tags},
            )
        conn.commit()
        return question_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_answer(user_id: int, question_id: int, content: str) -> int:
    """回答：回答、问题回答数 +1、事件三者同事务提交。"""
    content = (content or "").strip()
    if not content:
        raise ValidationError("回答内容不能为空")
    if len(content) > Config.ANSWER_CONTENT_MAX_LEN:
        raise ValidationError(f"回答内容不能超过 {Config.ANSWER_CONTENT_MAX_LEN} 字")

    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM questions WHERE id = %s AND status = 1 FOR UPDATE",
                (question_id,),
            )
            if not cur.fetchone():
                raise NotFound("问题不存在或已删除")
            cur.execute(
                "INSERT INTO answers (question_id, content, author_id) VALUES (%s, %s, %s)",
                (question_id, content, user_id),
            )
            answer_id = cur.lastrowid
            cur.execute(
                "UPDATE questions SET answer_count = answer_count + 1 WHERE id = %s",
                (question_id,),
            )
            _insert_event(
                cur, "answer", question_id, "answer.created",
                {"question_id": question_id, "answer_id": answer_id, "author_id": user_id},
            )
        conn.commit()
        return answer_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _lock_target(cur, target_type: str, target_id: int) -> int:
    """校验投票对象存在，并返回其所属问题 ID。"""
    if target_type == "question":
        cur.execute("SELECT id FROM questions WHERE id = %s AND status = 1", (target_id,))
        row = cur.fetchone()
        if not row:
            raise NotFound("问题不存在或已删除")
        return target_id
    if target_type == "answer":
        cur.execute("SELECT question_id FROM answers WHERE id = %s", (target_id,))
        row = cur.fetchone()
        if not row:
            raise NotFound("回答不存在")
        return row["question_id"]
    raise ValidationError("投票对象类型不合法")


def cast_vote(user_id: int, target_type: str, target_id: int, direction: int) -> int:
    """投票：唯一约束保证一人一票，计数与流水同事务更新。"""
    if target_type not in ("question", "answer"):
        raise ValidationError("投票对象类型不合法")
    if direction not in (1, -1):
        raise ValidationError("投票方向不合法")

    counter_col = "upvotes" if direction == 1 else "downvotes"
    table = "questions" if target_type == "question" else "answers"

    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            question_id = _lock_target(cur, target_type, target_id)
            try:
                cur.execute(
                    "INSERT INTO votes (target_type, target_id, user_id, direction) "
                    "VALUES (%s, %s, %s, %s)",
                    (target_type, target_id, user_id, direction),
                )
            except pymysql.err.IntegrityError as exc:
                if exc.args and exc.args[0] == 1062:
                    raise DuplicateVote("你已经投过票了，请先取消后再投") from exc
                raise
            cur.execute(
                f"UPDATE {table} SET {counter_col} = {counter_col} + 1 WHERE id = %s",
                (target_id,),
            )
            _insert_event(
                cur, "vote", question_id, "vote.cast",
                {
                    "question_id": question_id,
                    "target_type": target_type,
                    "target_id": target_id,
                    "direction": direction,
                    "user_id": user_id,
                },
            )
        conn.commit()
        return question_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def cancel_vote(user_id: int, target_type: str, target_id: int) -> int:
    """取消投票：删除流水并把对应计数减 1，同事务写事件。"""
    if target_type not in ("question", "answer"):
        raise ValidationError("投票对象类型不合法")

    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, direction FROM votes "
                "WHERE target_type = %s AND target_id = %s AND user_id = %s FOR UPDATE",
                (target_type, target_id, user_id),
            )
            vote = cur.fetchone()
            if not vote:
                raise NoVote("你还没有投过票")
            question_id = _lock_target(cur, target_type, target_id)
            cur.execute("DELETE FROM votes WHERE id = %s", (vote["id"],))
            counter_col = "upvotes" if vote["direction"] == 1 else "downvotes"
            table = "questions" if target_type == "question" else "answers"
            cur.execute(
                f"UPDATE {table} SET {counter_col} = IF({counter_col} > 0, {counter_col} - 1, 0) "
                "WHERE id = %s",
                (target_id,),
            )
            _insert_event(
                cur, "vote", question_id, "vote.cancelled",
                {
                    "question_id": question_id,
                    "target_type": target_type,
                    "target_id": target_id,
                    "direction": vote["direction"],
                    "user_id": user_id,
                },
            )
        conn.commit()
        return question_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_user(nickname: str) -> dict:
    """按昵称登录：不存在则注册。昵称唯一由数据库约束保证。"""
    nickname = (nickname or "").strip()
    if not nickname:
        raise ValidationError("昵称不能为空")
    if len(nickname) > 32:
        raise ValidationError("昵称不能超过 32 个字符")
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT IGNORE INTO users (nickname) VALUES (%s)", (nickname,))
            conn.commit()
            cur.execute("SELECT id, nickname FROM users WHERE nickname = %s", (nickname,))
            return cur.fetchone()
    finally:
        conn.close()
