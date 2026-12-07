# 知问 —— 类知乎问答网站（CQRS + 物化视图）

基于 **MySQL 8.0（命令侧权威写模型）+ MongoDB 4.0+（查询侧读模型）** 的问答社区。
写侧用规范化表结构与唯一索引保证“不重、不漂”，读侧用宽文档保证首页一次查询出结果，
读模型可随时从权威库一键重建。

- 技术栈：Python 3.8+、Flask 2.x/3.x、Jinja2、pymysql、pymongo
- 架构类型：**CQRS（命令查询职责分离）+ 物化视图（Materialized View）**
- 数据库：MySQL 8.0（InnoDB、utf8mb4）+ MongoDB 4.0+（单机即可，无需副本集）

---

## 1. 快速开始

```bash
# 1. 创建虚拟环境
py -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # macOS / Linux

# 2. 安装依赖（网络慢可使用国内镜像）
pip install -r requirements.txt
# pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

# 3. 配置环境变量
copy .env.example .env            # 然后填写 MYSQL_PASSWORD
# macOS/Linux: cp .env.example .env

# 4. 建库建表 + MongoDB 索引
python scripts/init_db.py

# 5. 写入演示数据（12 用户、32 问题、117 回答及投票）
python scripts/seed.py

# 6. 启动网站
python run.py
```

浏览器访问 <http://127.0.0.1:5000>。

> `AUTO_PROJECTOR=1`（默认）时 Web 进程内会启动投影线程，方便单机演示。
> 也可以关闭它，独立运行 `python -m src.projector` 作为投影 Worker。

---

## 2. 项目结构

```
zhihu-qa/
├── run.py                     # 启动入口
├── requirements.txt
├── .env.example / .gitignore
├── src/
│   ├── app.py                 # Flask 视图层：路由、会话、表单校验提示
│   ├── commands.py            # 命令侧：提问/回答/投票 + Outbox 事件（MySQL 事务）
│   ├── queries.py             # 查询侧：首页/检索/详情（MongoDB）；全量回答回源 MySQL
│   ├── projector.py           # 投影器、断点续投、全量重建、对账
│   ├── db.py / config.py      # 连接与配置
│   ├── common.py              # 热度公式、摘要、中英文检索分词
│   ├── templates/             # Jinja2 页面
│   └── static/style.css
├── sql/
│   ├── init_mysql.sql         # 建库建表脚本（可直接执行）
│   └── init_mongo.js          # MongoDB 索引脚本（mongosh 可直接执行）
├── scripts/
│   ├── init_db.py             # 初始化双库（执行 SQL + 建 Mongo 索引）
│   ├── seed.py                # 演示数据
│   ├── test_concurrent_vote.py       # N1 并发投票
│   ├── test_projection_latency.py    # N3 投影延迟
│   ├── test_rebuild_consistency.py   # F8/N4 重建一致性
│   ├── test_projection_failure.py    # 投影失败重试演示
│   ├── benchmark_home.py             # N2 万级首页压测
│   └── smoke_test_web.py             # F1–F8 HTTP 冒烟验收
└── docs/
    ├── architecture.md        # 架构、七条数据流向、约束落实
    ├── data-model.md          # 表 / 集合 / 索引 / 宽文档示例
    ├── test-report.md         # 实测结果与对账输出
    └── 实训报告.md            # 六部分实训报告草稿
```

---

## 3. 架构一览

```
                    ┌──────────────────────────────┐
   浏览器 ──────────▶│ Flask 视图层（app.py）        │
                    └──────────┬───────────────────┘
                    命令       │        查询
              ┌───────────────┴────────────────┐
              ▼                                ▼
   ┌─────────────────────┐          ┌─────────────────────┐
   │ 命令服务 commands.py │          │ 查询服务 queries.py  │
   │ 提问/回答/投票       │          │ 首页/检索/详情       │
   └──────────┬──────────┘          └──────────┬──────────┘
              │ 单事务写                       │ 单次聚合查询
              ▼                                ▼
   ┌─────────────────────┐   Outbox  ┌─────────────────────┐
   │ MySQL 权威写模型     │──事件表──▶│ MongoDB 读模型       │
   │ users/questions/    │  投影器   │ questions_wide/     │
   │ answers/votes/events│          │ tag_stats/checkpoint│
   └─────────────────────┘          └─────────────────────┘
```

- **命令侧**：只写 MySQL。投票的“一人一票”由联合唯一索引 `(target_type,target_id,user_id)` 保证；
  回答数、票数与投票流水在同一事务中更新；同事务写入 `events`（Outbox）。
- **查询侧**：首页、检索、详情只读 MongoDB 宽文档，一次聚合同时取当页数据与总数；
  详情页内嵌前 5 条高票回答，更多回答才回源 MySQL 分页。
- **投影器**：按事件中的问题 ID 从 MySQL **整篇重算并覆盖写入**宽文档，因此幂等、与事件顺序无关。
- **重建**：复用同一套宽文档构造逻辑，支持一键全量重建并验证计数差异为 0。

### 3.1 数据架构速览

- MySQL（权威写模型）：`users`、`questions`、`answers`、`votes`（联合唯一索引保证一人一票）、
  `events`（Outbox）、`question_tags`（规范化标签）。
- MongoDB（读模型）：`questions_wide`（问题宽文档，`_id` 即问题 ID，内嵌前 5 条高票回答）、
  `tag_stats`（标签统计）、`projection_checkpoint`（投影断点）。
- 读模型每个字段都能由 MySQL 重算；`search_tokens`、`summary`、`hotness` 均为确定性派生值。

详细设计见 [docs/architecture.md](docs/architecture.md)，数据结构见 [docs/data-model.md](docs/data-model.md)。

---

## 4. 功能与验收对照

| 编号 | 需求 | 实现位置 | 验收结果 |
|---|---|---|---|
| F1 | 提问：标题 ≤80 字、内容必填、标题不重复 | `commands.create_question` + `uk_questions_title` | 通过 |
| F2 | 回答：绑定问题，回答数同事务 +1 | `commands.create_answer` | 通过 |
| F3 | 首页按热度降序分页并显示总数 | `queries.list_questions`（`$facet` 一次取回） | 通过，32 问题分 2 页 |
| F4 | 详情：问题描述 + 前 5 条高票回答 | 宽文档 `top_answers` | 通过，按赞数排序 |
| F5 | 展开全部回答：每页 20 条 | `queries.list_answers_from_mysql` | 通过，翻页不重不漏 |
| F6 | 点赞/点踩/取消：一人一票 | `votes` 联合唯一约束 + 同事务计数 | 通过，10 线程并发仅 1 次成功 |
| F7 | 关键词检索：标题与摘要、按相关度排序 | MongoDB 文本索引 + 中英文分词 | 通过，搜索 MongoDB 命中 13 条 |
| F8 | 读模型一键重建 | `/admin/rebuild` / `projector.rebuild` | 通过，重建后差异 0 |
| N1 | 并发投票正确性 | 数据库唯一约束 | 通过：10 线程 × 10 轮，每轮 1 成功、9 拒绝 |
| N2 | 首页 P95 ≤100ms（1 万问题） | 宽文档 + 复合索引 | 通过：10032 文档下 P95 66.0ms |
| N3 | 投影延迟 P95 ≤1s | 轮询 Worker + 整篇重算 | 通过：P50 34.8ms / P95 116.2ms |
| N4 | 重建后两库计数差异为 0 | `reconcile()` | 通过：计数差异 0、标签差异 0 |
| D1 | GitHub 仓库、README、.gitignore、≥6 次提交 | 本仓库 | 见第 7 节提交建议 |
| D2 | 建表与索引脚本放 sql 目录 | `sql/init_mysql.sql`、`sql/init_mongo.js` | 完成 |
| D3 | 架构与数据架构说明 | `docs/architecture.md`、`docs/data-model.md` | 完成 |
| D4 | Trae 过程证据 | 需本人截图：编辑、终端、源代码管理、GitHub 页面、AI 对话 | 待补充截图 |

实测输出与复现命令见 [docs/test-report.md](docs/test-report.md)。

---

## 5. 测试脚本

```bash
# 并发投票：10 线程 × 10 轮，每轮只允许 1 次成功
python scripts/test_concurrent_vote.py

# 投影延迟：20 次回答写入到读模型可见
python scripts/test_projection_latency.py

# 重建一致性：重建前后与 MySQL 对账
python scripts/test_rebuild_consistency.py

# 投影失败重试：构造非法事件，观察 5 次后进入失败状态
python scripts/test_projection_failure.py

# 首页压测：1 万条问题规模，100 次随机翻页
python scripts/benchmark_home.py --scale 10000 --queries 100

# Web 冒烟：需先启动 run.py，测试后自动清理数据
python scripts/smoke_test_web.py
```

---

## 6. 关键设计说明

### 6.1 为什么写侧要规范化、读侧要反规范化

写侧关心“不重、不漂”：一个问题、一条回答、一张票各占一行，唯一索引与事务负责正确性。
读侧关心“一次查询出结果”：首页需要标题、作者、标签、回答数、票数、热度，
如果每次 JOIN 四张表，查询会随数据量增长而变慢。宽文档把这些字段冗余到一篇文档中，
按 `hotness` 建索引后可直接排序分页。

### 6.2 中文检索怎么处理

MongoDB 社区版默认分词不支持中文。投影时把标题、摘要、标签切成英文单词 + 中文二元组，
写入 `search_tokens`，文本索引对 `title / summary / search_tokens` 三字段分别加权（10/6/2）。
查询时用同样的规则切词做 `$text` 检索，并按 `textScore` 降序、热度降序排列。

### 6.3 计数为什么以 MySQL 为准

`questions.answer_count / upvotes / downvotes` 与投票流水在同一事务中更新，是权威值；
MongoDB 中的计数只是投影结果。投影器每次从 MySQL 重新计算整篇文档，所以即使事件重复投递、
乱序或中途失败，读模型最终仍会收敛到权威值。发现漂移时，先对账定位，再全量重建修复。

### 6.4 一人一票如何做到数据库层判定

`votes` 表的联合唯一索引 `(target_type, target_id, user_id)` 让“插入”同时完成“判定 + 记录”，
并发下只有一个事务能成功，其余收到 1062 唯一键冲突并转换成友好提示。

---

## 7. Trae 使用说明

1. 用 Trae 打开项目根目录 `zhihu-qa`，在内置终端创建并激活 `.venv`，安装 `requirements.txt`。
2. 在 Trae 编辑器中编写与修改 `src/`、`templates/`、`scripts/`；AI 生成的代码需能自行解释（答辩会抽查）。
3. 在 Trae 内置终端执行建库、造数、测试与启动命令；把报错贴给 AI 分析并截图留痕。
4. 用 Trae 的源代码管理面板暂存、提交、推送；提交信息使用 `feat: / fix: / docs: / refactor:` 前缀。
5. 过程证据需本人补充：编辑与终端截图、源代码管理提交截图、GitHub 仓库页截图、AI 对话记录。

---

## 8. Git / GitHub 交付

本机如未安装 Git，请先安装后执行：

```bash
git init
git add .
git commit -m "feat: 初始化 CQRS 问答网站项目结构"
# 建议按功能拆分提交，至少 6 次，例如：
# feat: 完成 MySQL 建表与事件表设计
# feat: 实现提问回答投票命令服务
# feat: 实现投影器与断点续投
# feat: 实现首页检索与详情页
# test: 增加并发投票与重建一致性验收脚本
# docs: 补充架构说明与实训报告
git remote add origin https://github.com/<你的账号>/<班级-学号-姓名-zhihu-qa>.git
git branch -M main
git push -u origin main
```

- 仓库命名建议：`24大数据1班-2024xxxxxx-张三-zhihu-qa`
- 推送使用 GitHub 个人访问令牌（PAT），不要把令牌写进仓库。
- `.env` 已被 `.gitignore` 忽略，仓库中只保留 `.env.example`。
- Trae 过程证据需本人补充：编辑与终端截图、源代码管理提交截图、GitHub 仓库页截图、AI 对话记录。

---

## 9. 注意事项

- 本项目的 `sql/init_mysql.sql` 会 **DROP 并重建** `zhihu_qa` 库中的业务表，请勿在生产库执行。
- `pyproject` 未使用；依赖统一在 `requirements.txt`。
- 演示数据由 `scripts/seed.py` 生成，ID 与投票分布固定随机种子，便于重复验收。
- 若 MongoDB 未启动，`/health` 会返回 `{"mongo": false}`，首页与检索将不可用；命令侧仍可写 MySQL。
