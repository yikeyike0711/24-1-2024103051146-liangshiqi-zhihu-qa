# 数据模型说明

## 1. 设计原则

1. **命令侧规范化**：用户、问题、回答、投票、标签各存一张表，唯一约束与事务负责正确性。
2. **查询侧反规范化**：一篇文章承载首页与详情需要的全部字段，避免跨库关联与多表 JOIN。
3. **读模型可重建**：宽文档每个字段都能由 MySQL 重算；`search_tokens`、`summary`、`hotness` 都是确定性派生值。
4. **跨库只用业务主键关联**：`question_id` 直接作为 Mongo 文档 `_id`，省掉一次映射查询，不建外键、不做跨库 JOIN。

## 2. MySQL 表结构

建表脚本：[sql/init_mysql.sql](../sql/init_mysql.sql)

### 2.1 users

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | BIGINT UNSIGNED | PK, AUTO_INCREMENT | 用户标识 |
| nickname | VARCHAR(64) | UNIQUE `uk_users_nickname` | 昵称，登录时自动注册 |
| created_at | DATETIME | DEFAULT CURRENT_TIMESTAMP | 注册时间 |

### 2.2 questions

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | BIGINT UNSIGNED | PK | 问题标识，同时作为宽文档 `_id` |
| title | VARCHAR(80) | **UNIQUE `uk_questions_title`** | 标题防重 |
| content | MEDIUMTEXT | NOT NULL | 问题描述 |
| author_id | BIGINT UNSIGNED | FK → users.id | 作者 |
| answer_count | INT UNSIGNED | DEFAULT 0 | 回答数（权威值） |
| upvotes | INT UNSIGNED | DEFAULT 0 | 赞数（权威值） |
| downvotes | INT UNSIGNED | DEFAULT 0 | 踩数（权威值） |
| status | TINYINT | DEFAULT 1 | 1 正常 / 0 删除 |
| created_at | DATETIME | INDEX `idx_questions_created` | 创建时间 |

额外索引：`idx_questions_hot (upvotes, answer_count)` 便于权威库侧统计。

### 2.3 answers

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | BIGINT UNSIGNED | PK | 回答标识 |
| question_id | BIGINT UNSIGNED | FK → questions.id | 所属问题 |
| content | MEDIUMTEXT | NOT NULL | 回答正文 |
| author_id | BIGINT UNSIGNED | FK → users.id | 作者 |
| upvotes / downvotes | INT UNSIGNED | DEFAULT 0 | 票数（权威值） |
| created_at | DATETIME | — | 回答时间 |

索引：`idx_answers_question_up (question_id, upvotes)` 支撑“按问题取高票回答”；
`idx_answers_question_created (question_id, created_at)` 支撑稳定排序与分页。

### 2.4 votes

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| id | BIGINT UNSIGNED | PK | 投票流水号 |
| target_type | VARCHAR(16) | 联合唯一的一部分 | `question` / `answer` |
| target_id | BIGINT UNSIGNED | 联合唯一的一部分 | 对象标识 |
| user_id | BIGINT UNSIGNED | 联合唯一的一部分，FK → users.id | 投票用户 |
| direction | TINYINT | NOT NULL | 1 赞 / -1 踩 |
| created_at | DATETIME | — | 投票时间 |

**核心约束**：`UNIQUE KEY uk_votes_target_user (target_type, target_id, user_id)`。
一次 `INSERT` 同时完成“是否投过”的判定与“记录投票”，并发下只有一个事务能成功。

### 2.5 events（Outbox）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| event_no | BIGINT UNSIGNED | PK, AUTO_INCREMENT | 事件号，天然有序 |
| aggregate_type | VARCHAR(16) | — | question / answer / vote |
| aggregate_id | BIGINT UNSIGNED | INDEX | 聚合标识（问题 ID） |
| event_type | VARCHAR(32) | — | question.created / answer.created / vote.cast / vote.cancelled |
| payload | JSON | NOT NULL | 事件负载，至少包含 question_id |
| status | TINYINT | INDEX `(status, event_no)` | 0 待处理 / 1 已处理 / 2 失败 |
| retry_count | INT | DEFAULT 0 | 重试次数 |
| created_at / processed_at | DATETIME | — | 产生与处理时间 |

### 2.6 question_tags

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| question_id | BIGINT UNSIGNED | PK 一部分，FK → questions.id ON DELETE CASCADE | 问题 |
| tag | VARCHAR(32) | PK 一部分，INDEX `idx_question_tags_tag` | 标签 |

写侧规范化存储标签，读模型投影为数组，标签统计由 `GROUP BY tag` 重建。

## 3. MongoDB 集合

索引脚本：[sql/init_mongo.js](../sql/init_mongo.js)，也可由 `python scripts/init_db.py` 执行。

### 3.1 questions_wide

```json
{
  "_id": 4,
  "title": "……",
  "summary": "正文前 120 字",
  "content": "完整问题描述",
  "author": {"id": 6, "nickname": "产品小周"},
  "tags": ["CQRS", "MongoDB"],
  "answer_count": 2,
  "upvotes": 5,
  "downvotes": 1,
  "hotness": 7.8352,
  "top_answers": [
    {"answer_id": 13, "author": {"id": 3, "nickname": "后端老王"},
     "content": "……", "upvotes": 3, "downvotes": 0, "created_at": "2026-11-28T10:12:00"}
  ],
  "status": 1,
  "search_tokens": ["为什", "什么", "么读", "读模", "模型", "mongodb"],
  "created_at": "2026-11-28T09:00:00",
  "updated_at": "2026-12-07T15:40:00"
}
```

索引：

| 索引 | 字段 | 用途 |
|---|---|---|
| `idx_search_text` | text(title, summary, search_tokens)，权重 10/6/2 | 关键词检索与相关度排序 |
| `idx_hotness_desc` | hotness: -1 | 纯热度排序（备用） |
| `idx_status_hotness` | status: 1, hotness: -1 | 首页过滤 + 排序（实际命中） |
| `idx_tags_multikey` | tags: 1 | 按标签筛选 |

执行计划实测（32 篇文档时）：

```
winningPlan: FETCH
  inputStage: IXSCAN
    indexName: "idx_status_hotness"
    keyPattern: { status: 1, hotness: -1 }
    indexBounds: { status: ["[1, 1]"], hotness: ["[MaxKey, MinKey]"] }
executionStats: nReturned 32, totalKeysExamined 32, totalDocsExamined 32
```

说明首页聚合走 `(status, hotness)` 复合索引，没有全表扫描。

### 3.2 tag_stats

```json
{"tag": "MongoDB", "question_count": 6, "hotness": 42.18, "updated_at": "2026-12-07T15:40:00"}
```

索引：`uk_tag` 唯一、`question_count` 降序。

### 3.3 projection_checkpoint

```json
{"_id": "main", "last_event_no": 702, "updated_at": "2026-12-07T15:40:00"}
```

用于记录最后处理的事件号，Worker 重启后可继续消费。

## 4. 字段可重建性

| 宽文档字段 | 来源 | 重建方式 |
|---|---|---|
| `_id` | `questions.id` | 直接映射 |
| `title/content/created_at` | `questions` | 直接读取 |
| `author` | `users.nickname` | JOIN users |
| `tags` | `question_tags` | 按 question_id 查询 |
| `answer_count/upvotes/downvotes` | `questions` 权威计数 | 直接读取 |
| `top_answers` | `answers JOIN users` | 按赞数、时间排序取前 5 |
| `summary` | `questions.content` | `make_summary()` 截取 |
| `search_tokens` | 标题、摘要、标签 | `tokenize_for_search()` 重算 |
| `hotness` | 票数、回答数、创建时间 | `compute_hotness()` 重算 |
| `updated_at` | 投影/重建时间 | 写入时生成 |

**结论**：不存在“只存在于读模型、无法从权威库重算”的字段，满足 A4。

## 5. 检索分词说明

MongoDB 社区版文本索引对中文按空白/标点切词，整句中文会被当作一个词，直接 `$text` 检索命中率很低。
本项目在投影时生成 `search_tokens`：

- 英文/数字：完整单词小写，如 `mongodb`、`cqrs`、`pymysql`；
- 中文：连续汉字串切成二元组（bigram），如“读模型漂移”→“读模/模型/型漂/漂移”；
- 去重后写入数组，文本索引对 `search_tokens` 权重 2，对 `title` 权重 10、`summary` 权重 6。

查询时用同一套规则切词，拼成带引号的 `$text` 查询，按 `textScore` 降序、热度降序排序。
这样既保留了文本索引与相关度打分，又能在不安装中文分词插件的前提下支持中文检索。

## 6. 容量与边界

- 单篇宽文档内嵌最多 5 条回答摘要，避免文档无限增长；完整回答回源 MySQL 分页。
- `summary` 最长 120 字，`search_tokens` 最多几十个词，单文档体积可控。
- 首页每页 20 条，用 `$facet` 一次返回当页数据与总数，避免两次往返。
- 1 万问题压测下 P95 为 66 ms（详见 [test-report.md](test-report.md)）。
