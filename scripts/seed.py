"""生成演示数据：用户、问题、回答、投票，并重建 MongoDB 读模型。

用法：
    python scripts/seed.py           # 空库时写入演示数据
    python scripts/seed.py --reset   # 清空业务数据后重新写入
"""
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import projector  # noqa: E402
from src.config import Config  # noqa: E402
from src.db import mysql_connect  # noqa: E402

random.seed(20261207)

USERS = [
    "数据小张", "算法小李", "后端老王", "前端小陈", "运维阿杰", "产品小周",
    "架构师老赵", "实习小吴", "测试小郑", "数据库小孙", "全栈小刘", "大一新生",
]

QUESTIONS = [
    ("如何理解 CQRS 架构中的读写分离？",
     "最近在做一个问答社区，看到 CQRS 要求命令侧和查询侧分离。请问读写分离具体解决什么问题？"
     "写侧用 MySQL、读侧用 MongoDB 时，边界应该怎么划？",
     "CQRS,架构设计,数据库"),
    ("MongoDB 的物化视图应该怎么设计？",
     "首页需要一次查询就拿到问题、作者、前几条高票回答和各项计数。"
     "如果把 MySQL 的多张表直接搬到 MongoDB，文档结构应该怎么组织才能避免关联查询？",
     "MongoDB,数据建模,物化视图"),
    ("MySQL 联合唯一索引能保证一人一票吗？",
     "投票表里有对象类型、对象 ID、用户 ID 三个字段。"
     "我想知道联合唯一索引在并发插入时是否真的能保证同一用户只投一票，失败时应该怎么处理异常？",
     "MySQL,索引,并发"),
    ("为什么读模型中的计数字段会漂移？",
     "项目里把回答数和票数冗余到了 MongoDB 宽文档中。运行一段时间后发现和 MySQL 对不上，"
     "这种漂移通常由哪些原因造成？应该怎样发现并修复？",
     "CQRS,MongoDB,一致性"),
    ("新手如何系统学习 NoSQL 数据库？",
     "已经会一点 MySQL，想系统学习 MongoDB 和 Redis。"
     "应该按什么顺序学？文档模型、索引、聚合管道和事务分别要掌握到什么程度？",
     "NoSQL,学习路线"),
    ("MongoDB 文本索引对中文分词支持不好怎么办？",
     "用 $text 检索中文问题时，发现整句话被当成一个词，搜索结果很不理想。"
     "社区版不能装中文分词插件的情况下，有哪些可行的替代方案？",
     "MongoDB,全文检索"),
    ("同一用户并发投票如何避免重复计数？",
     "点赞接口先查有没有投过票、再插入流水、再更新计数。压测时偶尔出现重复记录和计数多加。"
     "怎样改造成数据库层一次判定？事务边界应该放在哪里？",
     "并发,MySQL,事务"),
    ("投影器如何处理重复投递的事件？",
     "事件表由多个 Worker 消费时，同一个事件可能被处理两次。"
     "投影逻辑应该设计成什么形式，才能保证重复投递后读模型仍然正确？",
     "消息队列,幂等,架构设计"),
    ("什么场景适合用 Redis 缓存首页列表？",
     "首页按热度排序，数据量不大但访问频繁。"
     "用 Redis 缓存整个列表和直接查 MongoDB，各自适合什么场景？缓存一致性怎么保证？",
     "Redis,缓存,性能优化"),
    ("MySQL 事务里写事件表会不会拖慢接口？",
     "准备用 Outbox 模式，把业务写和事件写放在同一个事务里。"
     "这样会不会明显增加接口耗时？事件表需要建哪些索引？积压时如何清理？",
     "MySQL,事务,Outbox"),
    ("Flask 项目如何组织服务层与视图层？",
     "不想把所有逻辑都写在路由函数里。"
     "命令服务、查询服务、投影器和视图层应该怎么分文件？依赖关系如何避免循环导入？",
     "Flask,工程化,Python"),
    ("如何用 Python 压测一个 Web 接口的 P95 延迟？",
     "需要验证首页在 1 万条数据下 P95 不超过 100 毫秒。"
     "用 Python 写压测脚本时，如何统计 P50/P95？预热、并发数和请求次数应该怎么设置？",
     "Python,性能测试"),
    ("1 万条数据分页查询变慢，如何排查？",
     "问题列表使用 LIMIT OFFSET 分页，翻到后面几页明显变慢。"
     "如何用执行计划确认是否走索引？游标分页和 OFFSET 分页应该怎么选？",
     "MySQL,性能优化,索引"),
    ("MongoDB 聚合管道 $facet 有什么使用技巧？",
     "希望一次聚合同时返回当页数据和总数，避免两次查询。"
     "$facet 放在 $match 前后有什么区别？大数据量下需要注意什么？",
     "MongoDB,聚合"),
    ("问答网站的热度排序公式应该怎么设计？",
     "只按点赞数排序会让老问题长期霸榜。"
     "希望综合考虑赞踩、回答数和发布时间，设计一个可以落库并建索引的热度公式。",
     "产品设计,算法,架构设计"),
    ("分布式系统最终一致性如何向用户解释？",
     "用户投票后，首页的新票数可能延迟一秒才变化。"
     "产品问能不能做到强一致。应该怎样解释最终一致性的取舍，并在界面上缓解用户困惑？",
     "分布式,一致性"),
    ("Docker 部署 MySQL 和 MongoDB 需要注意什么？",
     "想把课程项目用 Docker Compose 一键启动。"
     "数据卷、字符集、健康检查和初始初始化脚本分别应该怎么配置？",
     "Docker,运维"),
    ("数据库连接池应该设置多大？",
     "Flask 多线程运行时，每个请求新建连接开销很大。"
     "连接池大小与数据库最大连接数、线程数之间是什么关系？连接泄漏如何排查？",
     "数据库,性能优化"),
    ("如何设计一个可重建的读模型？",
     "老师要求读模型可以随时从权威库重建，并且重建前后计数一致。"
     "宽文档里哪些字段可以存、哪些不能存？重建脚本和日常投影如何复用同一套逻辑？",
     "CQRS,数据建模,物化视图"),
    ("消息队列和 Outbox 表该如何选择？",
     "课程项目只有 MySQL 和 MongoDB，没有 Kafka。"
     "用事件表加轮询 Worker 和引入消息队列相比，各有什么优缺点？事件积压怎么监控？",
     "消息队列,架构设计,Outbox"),
    ("Python 多线程访问 MySQL 有哪些坑？",
     "压测脚本里多个线程共用一个 pymysql 连接，偶尔报错或读到脏数据。"
     "pymysql 连接是否线程安全？每个线程应该怎样管理连接和事务？",
     "Python,并发,MySQL"),
    ("为什么推荐用唯一索引而不是先查再插？",
     "注册、投票、点赞都需要防重。应用层先 SELECT 再 INSERT 看起来也能工作，"
     "但并发下为什么不可靠？数据库唯一约束的异常应该怎样转换成友好提示？",
     "数据库,索引,并发"),
    ("问答社区如何做关键词搜索的相关度排序？",
     "搜索“MongoDB 索引”时，希望标题命中的问题排在只有正文命中的问题前面。"
     "文本索引的权重、词频和相关度分数应该怎样配合使用？",
     "全文检索,算法,MongoDB"),
    ("MongoDB 文档嵌套多少层比较合适？",
     "准备把回答直接嵌在问题文档里。"
     "回答很多时会不会超过文档大小限制？内嵌和高票摘要各适合什么场景？",
     "MongoDB,数据建模"),
    ("数据库主从延迟会导致哪些业务问题？",
     "写主库、读从库的架构下，用户刚发布的问题有时刷新看不到。"
     "主从延迟通常会引发哪些一致性问题？读写分离后应该如何兜底？",
     "数据库,一致性,架构设计"),
    ("Git 提交信息应该怎么写才规范？",
     "课程要求至少 6 次有意义的提交，并使用 feat/fix/docs/refactor 前缀。"
     "一次提交应该包含多少改动？提交信息需要写清楚哪些内容？",
     "Git,工程化"),
    ("缓存穿透、缓存击穿和缓存雪崩有什么区别？",
     "这三个词经常一起出现，但具体成因和解决方案好像不一样。"
     "能否结合问答网站首页缓存的例子说明三者区别和应对手段？",
     "缓存,Redis,架构设计"),
    ("如何给开源项目写一份合格的 README？",
     "项目要提交到 GitHub，README 需要包含项目简介、架构说明、运行步骤和验收对照表。"
     "怎样的结构最方便老师快速验收？有没有容易遗漏的部分？",
     "工程化,文档,Git"),
    ("大数据专业的学生应该掌握哪些数据库技能？",
     "课程里同时学了 MySQL、MongoDB 和 Redis。"
     "面向数据开发岗位，这三类数据库分别需要掌握到什么深度？项目经验应该怎么呈现？",
     "学习路线,大数据,数据库"),
    ("如何评估一次架构改造的收益？",
     "把首页从多表 JOIN 改成 MongoDB 宽文档后，响应时间下降了。"
     "除了接口耗时，还应该从哪些维度评估改造收益和代价？",
     "架构设计,性能优化"),
    ("为什么首页查询不要做多表 JOIN？",
     "首页要展示问题、作者、标签、回答数和票数。"
     "在 MySQL 里 JOIN 四张表也能查，为什么还要专门做一个宽文档读模型？",
     "数据库,性能优化,数据建模"),
    ("微服务拆分越细越好吗？",
     "看到很多项目把用户、问题、回答、投票都拆成独立服务。"
     "对于课程项目或中小团队，拆得太细会带来哪些额外成本？",
     "微服务,架构设计"),
]

ANSWER_TEMPLATES = [
    "我做过类似的功能，关键是把“判定”和“记录”合并成一条数据库命令。"
    "应用层先查再写，在并发下一定会出现检查与写入之间的窗口，唯一索引才是最终裁决者。",
    "建议先明确权威数据在哪里。{kw} 这类问题如果两边都写，迟早会出现不一致；"
    "更稳妥的做法是只写权威库，再由投影器构建读模型。",
    "可以从执行计划入手。先用 EXPLAIN 看是否走索引，再对比数据量和回表次数，"
    "不要只凭感觉加索引。",
    "实际项目里我会把这个过程拆成三步：参数校验、事务内写入、异步投影。"
    "这样接口耗时可控，读侧也能通过重建脚本兜底。",
    "这个问题没有银弹。数据量小时怎么做都行，但要把扩展点留出来，"
    "例如把排序字段单独落库并建索引，而不是每次查询现算。",
    "补充一个容易忽略的点：异常处理。唯一键冲突要识别 1062 错误码并转换成用户能看懂的提示，"
    "不能直接把数据库异常抛到页面上。",
    "我在课程项目里用事件表加轮询 Worker 实现过，重点是投影必须幂等："
    "每次按业务主键整篇重算并覆盖写入，重复消费不会改变结果。",
    "可以写一个对账脚本，把权威库和读模型的计数逐条比较。"
    "发现差异后不要自动改数，先定位是漏投、重复投还是业务写漏了事件。",
]

TAG_BY_TOPIC = {
    "CQRS": "CQRS", "MongoDB": "MongoDB", "MySQL": "MySQL", "Redis": "Redis",
    "Flask": "Flask", "Python": "Python", "数据库": "数据库", "架构设计": "架构设计",
    "并发": "并发", "性能优化": "性能优化", "缓存": "缓存", "微服务": "微服务",
}


def reset_data(cur):
    cur.execute("SET FOREIGN_KEY_CHECKS = 0")
    for table in ("events", "votes", "question_tags", "answers", "questions", "users"):
        cur.execute(f"TRUNCATE TABLE {table}")
    cur.execute("SET FOREIGN_KEY_CHECKS = 1")


def insert_event(cur, aggregate_type, aggregate_id, event_type, payload, created_at):
    import json
    cur.execute(
        "INSERT INTO events (aggregate_type, aggregate_id, event_type, payload, created_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (aggregate_type, aggregate_id, event_type,
         json.dumps(payload, ensure_ascii=False), created_at),
    )


def main(reset: bool) -> None:
    conn = mysql_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM questions")
            if cur.fetchone()["c"] > 0:
                if not reset:
                    print("数据库中已有问题数据，如需重建演示数据请加 --reset")
                    return
                reset_data(cur)

            # 1. 用户
            user_ids = []
            base = datetime.now() - timedelta(days=60)
            for i, nickname in enumerate(USERS):
                cur.execute(
                    "INSERT INTO users (nickname, created_at) VALUES (%s, %s)",
                    (nickname, base + timedelta(days=i)),
                )
                user_ids.append(cur.lastrowid)

            now = datetime.now()
            question_ids = []
            answer_ids = []

            # 2. 问题与回答
            for i, (title, content, tags) in enumerate(QUESTIONS):
                created = now - timedelta(days=random.randint(1, 30),
                                          hours=random.randint(0, 23))
                author_id = random.choice(user_ids)
                cur.execute(
                    "INSERT INTO questions (title, content, author_id, created_at) "
                    "VALUES (%s, %s, %s, %s)",
                    (title, content, author_id, created),
                )
                qid = cur.lastrowid
                question_ids.append(qid)

                tag_list = [t.strip() for t in tags.split(",") if t.strip()]
                for tag in tag_list:
                    cur.execute(
                        "INSERT IGNORE INTO question_tags (question_id, tag) VALUES (%s, %s)",
                        (qid, tag),
                    )
                insert_event(cur, "question", qid, "question.created",
                             {"question_id": qid, "author_id": author_id, "tags": tag_list},
                             created)

                answer_count = random.randint(2, 5)
                for n in range(answer_count):
                    a_created = created + timedelta(hours=random.randint(1, 72))
                    if a_created > now:
                        a_created = now - timedelta(minutes=random.randint(5, 600))
                    template = random.choice(ANSWER_TEMPLATES)
                    kw = tag_list[0] if tag_list else "这个问题"
                    text = template.format(kw=kw) + f"\n\n（示例回答 {n + 1}，仅用于演示。）"
                    cur.execute(
                        "INSERT INTO answers (question_id, content, author_id, created_at) "
                        "VALUES (%s, %s, %s, %s)",
                        (qid, text, random.choice(user_ids), a_created),
                    )
                    aid = cur.lastrowid
                    answer_ids.append((aid, qid))
                    insert_event(cur, "answer", qid, "answer.created",
                                 {"question_id": qid, "answer_id": aid}, a_created)

                cur.execute(
                    "UPDATE questions SET answer_count = %s WHERE id = %s",
                    (answer_count, qid),
                )

            # 3. 投票（同一用户对同一对象只投一次）
            vote_created = now - timedelta(days=1)
            for qid in question_ids:
                voters = random.sample(user_ids, random.randint(1, min(10, len(user_ids))))
                for uid in voters:
                    direction = 1 if random.random() < 0.85 else -1
                    cur.execute(
                        "INSERT IGNORE INTO votes (target_type, target_id, user_id, "
                        "direction, created_at) VALUES ('question', %s, %s, %s, %s)",
                        (qid, uid, direction, vote_created),
                    )
                    insert_event(cur, "vote", qid, "vote.cast",
                                 {"question_id": qid, "target_type": "question",
                                  "target_id": qid, "direction": direction,
                                  "user_id": uid}, vote_created)

            for aid, qid in answer_ids:
                voters = random.sample(user_ids, random.randint(0, min(6, len(user_ids))))
                for uid in voters:
                    direction = 1 if random.random() < 0.88 else -1
                    cur.execute(
                        "INSERT IGNORE INTO votes (target_type, target_id, user_id, "
                        "direction, created_at) VALUES ('answer', %s, %s, %s, %s)",
                        (aid, uid, direction, vote_created),
                    )
                    insert_event(cur, "vote", qid, "vote.cast",
                                 {"question_id": qid, "target_type": "answer",
                                  "target_id": aid, "direction": direction,
                                  "user_id": uid}, vote_created)

            # 4. 以投票流水为准回填计数，保证权威库自洽
            for target, table in (("question", "questions"), ("answer", "answers")):
                cur.execute(
                    f"UPDATE {table} t SET "
                    f"  upvotes = (SELECT COUNT(*) FROM votes v WHERE v.target_type = %s "
                    f"             AND v.target_id = t.id AND v.direction = 1), "
                    f"  downvotes = (SELECT COUNT(*) FROM votes v WHERE v.target_type = %s "
                    f"             AND v.target_id = t.id AND v.direction = -1)",
                    (target, target),
                )
        conn.commit()
        print(f"演示数据写入完成：{len(USERS)} 个用户、{len(QUESTIONS)} 个问题、"
              f"{len(answer_ids)} 个回答。")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    stats = projector.rebuild()
    print(f"读模型重建完成：{stats['questions']} 篇宽文档、{stats['tags']} 个标签。")
    report = projector.reconcile()
    print(f"对账：检查 {report['checked']} 个问题，差异 {report['diff_count']} 条。")


if __name__ == "__main__":
    main(reset="--reset" in sys.argv)
