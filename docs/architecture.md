# 架构与数据架构说明

## 1. 架构类型

**CQRS（Command Query Responsibility Segregation，命令查询职责分离）+ 物化视图（Materialized View）**。

- 命令侧：提问、回答、投票、取消投票，只写 MySQL，用规范化表结构、事务与唯一索引保证“不重、不漂”。
- 查询侧：首页列表、热度排序、关键词检索、问题详情，只读 MongoDB 宽文档，一次查询出结果。
- 两侧通过 MySQL 的 `events` 事件表 + 投影器连接。投影器只写 MongoDB，不反向写 MySQL。
- 同一实体的两种形态分居两库：写侧是规范化的“事实”，读侧是可重建的“视图”。

```mermaid
flowchart LR
    U[浏览器] --> V[Flask 视图层]
    V -->|命令: 提问/回答/投票| C[命令服务 commands.py]
    V -->|查询: 首页/检索/详情| Q[查询服务 queries.py]
    C -->|单事务| M[(MySQL 权威写模型)]
    C -.->|同事务写| E[(events 事件表)]
    E -->|轮询消费| P[投影器 projector.py]
    P -->|整篇重算覆盖写入| N[(MongoDB 读模型)]
    Q -->|一次聚合| N
    Q -->|仅全部回答分页| M
    R[重建脚本] -->|全量重算| N
    R -->|只读| M
```

### 1.1 分层与职责

| 层 / 组件 | 承担的职责 | 禁止事项 | 代码位置 |
|---|---|---|---|
| 视图层 | 页面渲染、会话、参数校验提示、投票状态展示 | 不直接连接 MySQL / MongoDB | `src/app.py` |
| 命令服务 | 参数校验、标题唯一性、事务编排、写 Outbox | 不读读模型、不做聚合查询 | `src/commands.py` |
| 查询服务 | 首页、检索、详情、热度排序、分页 | 不写任何库、不修改计数 | `src/queries.py` |
| 权威写模型 | 用户、问题、回答、投票流水、事件表 | 不承担首页与检索查询 | `sql/init_mysql.sql` |
| 读模型 | 问题宽文档、标签统计、投影断点 | 不作为权威源，允许整库重建 | `src/projector.py` |
| 投影器 | 消费事件、构造完整宽文档并覆盖写入 | 不反向写权威库 | `src/projector.py` |
| 重建脚本 | 从权威库全量重算读模型 | 不修改权威数据 | `projector.rebuild()` |

## 2. 架构硬性约束的落实

| 约束 | 落实方式 |
|---|---|
| A1 写侧不得直接改读模型，读模型只能由投影器写入 | `commands.py` 不导入 pymongo；Web 命令提交后只调用 `projector.process_batch()`，由投影器写 Mongo |
| A2 一人一票必须由数据库唯一约束保证 | `votes` 联合唯一索引 `(target_type, target_id, user_id)`，插入即判定，捕获 1062 转为业务提示 |
| A3 计数与流水同事务更新 | `cast_vote / cancel_vote` 在同一 pymysql 事务内写流水、更新计数、写事件，统一 commit/rollback |
| A4 读模型字段必须能由权威库重算 | 宽文档全部字段来自 MySQL；`summary/search_tokens/hotness` 都是确定性派生值，重建时重算 |
| A5 读模型允许秒级延迟，但必须可一键重建 | `/admin/rebuild` 与 `python -m src.projector`；重建后对账差异为 0 |
| A6 说明为什么不直接改读模型、为什么计数以权威库为准 | 见第 6 节 |

## 3. 七条数据流向

### 路径 1：提问

- **触发**：登录用户提交标题、描述、标签。
- **组件**：视图层 → 命令服务 → MySQL。
- **写入**：同一事务内 `INSERT questions`、`INSERT question_tags`、`INSERT events(question.created)`。
- **校验**：标题非空且 ≤80 字、描述必填；标题唯一由 `uk_questions_title` 裁决。
- **失败分支**：唯一键冲突返回“该标题已存在”；其他异常回滚事务，不产生半个问题或孤立事件。
- **投影**：事件被投影器消费后生成宽文档，首页/详情可见。

### 路径 2：回答

- **触发**：登录用户在问题详情页提交回答。
- **组件**：视图层 → 命令服务 → MySQL。
- **写入**：`SELECT ... FOR UPDATE` 锁定问题并确认 `status=1`；同事务 `INSERT answers`、
  `UPDATE questions SET answer_count=answer_count+1`、`INSERT events(answer.created)`。
- **失败分支**：问题不存在或已删除 → 回滚并提示；内容为空或超长 → 参数校验拒绝。
- **可见性**：事务提交后事件由投影器重算宽文档，问题详情与回答数更新。

### 路径 3：投票与取消

- **触发**：登录用户点击赞 / 踩 / 取消。
- **组件**：视图层 → 命令服务 → MySQL。
- **去重**：`INSERT votes` 依赖联合唯一索引；重复投票收到 1062，返回“你已经投过票了”。
- **计数**：赞/踩方向对应 `upvotes/downvotes +/- 1`，与投票流水、事件同一事务。
- **取消**：`SELECT ... FOR UPDATE` 找到流水 → `DELETE votes` → 对应计数 -1（下限 0）→ 写 `vote.cancelled` 事件。
- **失败分支**：重复投票、未投票就取消、对象不存在都只回滚当前事务，计数不变。
- **可见性**：用户自己的投票状态从 MySQL `votes` 读取（权威）；首页新票数来自读模型，最大延迟见第 5 节。

### 路径 4：投影

- **消费者**：`src/projector.py` 的 Worker，`AUTO_PROJECTOR=1` 时随 Web 进程启动，也可独立进程运行。
- **取事件**：`SELECT ... WHERE status=0 AND retry_count<5 ORDER BY event_no LIMIT N`。
- **构造宽文档**：按 `payload.question_id` 从 MySQL 读取问题、作者、标签、前 5 条高票回答，
  重新计算摘要、热度、检索词，`replace_one({_id: qid}, doc, upsert=True)` 整篇覆盖。
- **幂等**：覆盖写入 + 每次全量重算，重复投递结果不变；同一问题的事件顺序不影响最终结果。
- **断点续投**：每成功处理一条事件，更新 `projection_checkpoint.last_event_no`；Worker 重启后从事件表继续消费。
- **失败重试**：异常时 `retry_count+1`；达到 5 次置 `status=2`（失败），保留现场供排查，不阻塞后续事件。
- **标签统计**：宽文档写入后，对涉及的标签重新聚合 `tag_stats`。

### 路径 5：首页与检索

- **读哪个集合**：只读 `questions_wide`，`status=1`。
- **首页**：`$match` → `$facet`（当页 `$sort hotness desc, _id desc` + `$skip/$limit`，另一分支 `$count` 总数），
  一次聚合同时返回列表与总数。
- **检索**：用户关键词按同样规则切词 → `$text` 查询 `title/summary/search_tokens` →
  `$addFields score = $meta.textScore` → 按相关度、热度排序，同样用 `$facet` 取总数。
- **分页**：页码从 1 开始，每页 20 条；到最早一页继续点时按钮置灰。
- **失败分支**：MongoDB 不可用时首页/检索报错提示，命令侧仍可写 MySQL；恢复后重建或等待投影追平。

### 路径 6：展开全部回答

- **何时回源**：详情页只内嵌前 5 条高票回答；点击“展开全部”进入 `/question/<id>/answers`。
- **读哪里**：MySQL `answers JOIN users`，按 `upvotes DESC, downvotes ASC, created_at ASC` 排序。
- **分页**：每页 20 条，`LIMIT/OFFSET`；同时 `COUNT(*)` 返回总数。
- **为什么回源**：回答数量无上限，全部内嵌会撑大文档并导致写放大；读模型只保留列表/详情需要的高票摘要。

### 路径 7：重建与故障

- **全量重建**：`projector.rebuild()` 清空 `questions_wide`，按 MySQL 中 `status=1` 的问题逐篇重算并批量插入，
  再全量重建 `tag_stats`，最后把未处理的正常事件标记为已处理并把断点推进到当前最大事件号。
- **重建口径**：与日常投影共用 `build_question_doc()`，避免“两套逻辑算出两种结果”。
- **投影失败**：重试上限 5 次，超限置失败并打印事件号；修复数据后可将 `status` 置回 0 重投，或直接全量重建。
- **视图漂移**：`reconcile()` 逐问题比较 `answer_count/upvotes/downvotes`，并检查缺档与多余文档；
  只报告差异，不自动改数。修复手段是全量重建，重建后差异应为 0。
- **一致性验证**：`scripts/test_rebuild_consistency.py` 重建前后各对账一次，输出差异条数。

## 4. 表与集合清单

### 4.1 MySQL（6 张表，至少满足要求中的 5 张）

| 表 | 关键字段 | 约束 / 索引 | 作用 |
|---|---|---|---|
| `users` | id、nickname、created_at | 昵称唯一 | 用户 |
| `questions` | id、title、content、author_id、answer_count、upvotes、downvotes、status、created_at | 标题唯一、创建时间索引、（upvotes, answer_count）索引、作者外键 | 问题权威数据 |
| `answers` | id、question_id、content、author_id、upvotes、downvotes、created_at | （question_id, upvotes）复合索引、问题外键、作者外键 | 回答权威数据 |
| `votes` | id、target_type、target_id、user_id、direction、created_at | **联合唯一（target_type,target_id,user_id）**、用户索引 | 一人一票流水 |
| `events` | event_no、aggregate_type、aggregate_id、event_type、payload、status、retry_count、created_at、processed_at | （status,event_no）复合索引、聚合索引 | Outbox / 投影断点 |
| `question_tags` | question_id、tag | 主键（question_id,tag）、tag 索引、问题外键 | 写侧规范化标签 |

### 4.2 MongoDB（3 个集合）

| 集合 | 内容 | 索引 | 用途 |
|---|---|---|---|
| `questions_wide` | `_id=问题ID`、标题、摘要、正文、作者、标签、回答数、赞踩数、热度、前 5 条高票回答、检索词、更新时间 | 文本索引（title/summary/search_tokens 加权）、hotness 降序、tags 多键、（status,hotness） | 首页、检索、详情唯一读源 |
| `tag_stats` | tag、question_count、hotness、updated_at | tag 唯一、question_count 降序 | 标签热度榜 |
| `projection_checkpoint` | last_event_no、updated_at | `_id` | 断点续投 |

宽文档示例：

```json
{
  "_id": 4,
  "title": "为什么读模型中的计数字段会漂移？",
  "summary": "项目里把回答数和票数冗余到了 MongoDB 宽文档中……",
  "content": "……",
  "author": {"id": 6, "nickname": "产品小周"},
  "tags": ["CQRS", "MongoDB", "一致性"],
  "answer_count": 2,
  "upvotes": 5,
  "downvotes": 1,
  "hotness": 7.8352,
  "top_answers": [
    {
      "answer_id": 13,
      "author": {"id": 3, "nickname": "后端老王"},
      "content": "……",
      "upvotes": 3,
      "downvotes": 0,
      "created_at": "2026-11-28T10:12:00"
    }
  ],
  "status": 1,
  "search_tokens": ["为什", "什么", "么读", "读模", "模型", "mongodb", "cqrs"],
  "created_at": "2026-11-28T09:00:00",
  "updated_at": "2026-12-07T15:40:00"
}
```

## 5. 去重、计数与延迟

1. **去重**：投票的“不重”由联合唯一约束保证，一次 `INSERT` 同时完成判定与记录；
   应用层不做“先查再插”，避免并发窗口。
2. **计数**：回答数、赞数、踩数以 MySQL 为准，与流水同事务更新；读模型中的计数是派生物。
3. **热度**：`hotness = (2*upvotes - downvotes + 3*answer_count + 1) / sqrt(age_hours + 2)`，
   投影时计算并落库，查询只按索引排序，不现算。
4. **可见性**：投票后首页新票数的最大延迟 = 投影轮询间隔 + 单批处理耗时。
   实测 P95 约 116 ms（见 `docs/test-report.md`）。用户自己的投票状态始终直接读 MySQL，不受投影延迟影响。
5. **漂移修复**：先对账输出差异清单，再全量重建；重建后计数与标签统计差异均为 0。

## 6. 两个必须回答的问题

### 6.1 为什么不在读模型上直接改数据？

读模型是“可由权威库重算的派生数据”，不是事实来源。如果允许页面直接改 MongoDB：

- 同一事实存在两个可写入口，票数与流水可能不一致；
- 唯一约束只存在于 MySQL，读模型无法可靠阻止重复投票；
- 一旦出错，无法判断哪边是正确值，重建时手工修改会被覆盖。

因此读模型只允许投影器写入，页面所有写操作都回到命令侧。

### 6.2 为什么计数要以权威库为准？

计数必须与投票流水严格对应。MySQL 中“插入/删除投票流水”和“加减计数”在同一个事务里，
要么都成功、要么都回滚，且唯一约束保证一人一票。MongoDB 中的计数只是为了让首页一次查询出结果，
即使投影失败、重复投递或延迟，也能通过重算整篇文档收敛到 MySQL 的值。反过来若以读模型计数为准，
一旦漂移就没有可靠的修复基准。

## 7. 投影顺序与并发

- 同一问题的事件在单个 Worker 中按 `event_no` 顺序处理；每次处理都整篇重算，因此不依赖增量顺序。
- 多 Worker 并行时，以 `event_no % N` 或按 `aggregate_id` 哈希分片可避免同一问题并发处理；
  即使重复处理也因覆盖写入而幂等。
- 当前课程实现默认单 Worker，满足 N3 的 P95 ≤ 1 秒。
