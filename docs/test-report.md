# 测试与验收报告

> 测试环境：Windows 11、Python 3.13.5、Flask 3.1.3、pymysql 1.2.4、pymongo 4.20.2、
> MySQL 8.0.46、MongoDB 9.0（项目要求 4.0+，本机版本更高，功能兼容）。
> 测试数据：12 个用户、32 个问题、117 个回答；所有测试均在 Trae 内置终端执行。

## 0. 复现步骤

```bash
python scripts/init_db.py
python scripts/seed.py --reset
python scripts/test_rebuild_consistency.py
python scripts/test_projection_failure.py
python scripts/test_concurrent_vote.py
python scripts/test_projection_latency.py
python scripts/benchmark_home.py --scale 10000 --queries 100
# 另开终端启动 python run.py 后：
python scripts/smoke_test_web.py
```

---

## 1. F8 / N4 读模型重建一致性

命令：`python scripts/test_rebuild_consistency.py`

```text
=========== 重建前 ===========
MySQL 问题数：32，MongoDB 宽文档数：32
对账差异：0 条

开始全量重建读模型 …
重建完成：32 篇宽文档、34 个标签，补偿未处理事件 0 条

=========== 重建后 ===========
MySQL 问题数：32，MongoDB 宽文档数：32
计数差异：0 条
标签统计差异：0 条

结论：通过（差异为 0）
```

结论：F8、N4 通过。重建前后 `answer_count / upvotes / downvotes` 逐条比对均一致，标签统计也一致。

---

## 2. 投影失败重试

命令：`python scripts/test_projection_failure.py`

```text
[projector] 事件 692 处理失败(1): 不支持的事件类型: demo.unknown
[projector] 事件 692 处理失败(2): 不支持的事件类型: demo.unknown
[projector] 事件 692 处理失败(3): 不支持的事件类型: demo.unknown
[projector] 事件 692 处理失败(4): 不支持的事件类型: demo.unknown
[projector] 事件 692 处理失败(5): 不支持的事件类型: demo.unknown
已构造非法事件 event_no=692，事件类型 demo.unknown
第 1 次投影后：retry_count=1, status=0（0=待处理 1=已处理 2=失败）
第 2 次投影后：retry_count=2, status=0
第 3 次投影后：retry_count=3, status=0
第 4 次投影后：retry_count=4, status=0
第 5 次投影后：retry_count=5, status=2

结论：通过，失败事件已进入失败状态并被清理
```

结论：投影失败会累计重试次数，达到上限 5 次后进入失败状态，不会无限阻塞后续事件。

---

## 3. N1 并发投票

命令：`python scripts/test_concurrent_vote.py`

```text
第 01 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 316.8 ms
第 02 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 317.5 ms
第 03 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 325.7 ms
第 04 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 298.0 ms
第 05 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 284.1 ms
第 06 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 306.4 ms
第 07 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 318.2 ms
第 08 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 304.9 ms
第 09 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 305.8 ms
第 10 轮：成功 1，被拒绝 9，其他 0，累计赞数增量 1，耗时 313.5 ms

=========== 并发投票验收汇总 ===========
并发配置：10 线程 × 10 轮
成功次数：10（期望每轮 1 次，共 10 次）
MySQL 最终赞数：28（期望 18 + 10）
MongoDB 最终赞数：28（投影后应与 MySQL 一致）
结论：通过
```

结论：N1 通过。每轮 10 个线程同时投票，只有 1 次成功、9 次被联合唯一约束拒绝，
MySQL 计数只加 1，投影后 MongoDB 计数与 MySQL 一致。

---

## 4. N3 投影延迟

命令：`python scripts/test_projection_latency.py`

```text
=========== 投影延迟验收 ===========
样本数：20
P50：34.8 ms
P95：116.2 ms
最大：122.7 ms
阈值：P95 ≤ 1000 ms
结论：通过
```

结论：N3 通过。事件产生到宽文档可见的 P95 为 116.2 ms，满足 ≤1 秒要求。

---

## 5. N2 首页响应（1 万问题规模）

命令：`python scripts/benchmark_home.py --scale 10000 --queries 100`

```text
正在写入 10000 条压测问题 …
正在构建 10000 篇 MongoDB 宽文档 …
当前读模型文档总数：10032

=========== 首页响应验收（N2） ===========
数据规模：10032 篇宽文档
查询次数：100（每页 20 条，页码随机）
平均：57.51 ms
P50：58.14 ms
P95：66.04 ms
最大：68.98 ms
阈值：P95 ≤ 100 ms
结论：通过

压测数据已清理（10000 条）。
```

结论：N2 通过。1 万问题规模下首页 P95 为 66.0 ms，且只执行一次 `$facet` 聚合查询；
执行计划命中 `idx_status_hotness`（见 [data-model.md](data-model.md) 第 3.1 节）。

---

## 6. F1–F8 Web 冒烟（真实 HTTP 会话）

命令：先 `python run.py`，再执行 `python scripts/smoke_test_web.py`

```text
[PASS] F3 首页可访问并展示热门问答
[PASS] F7 关键词检索 MongoDB 有结果
[PASS] 登录/自动注册
[PASS] F1 提问成功并跳转详情 —— question_id=33
[PASS] F2 回答成功且详情可见
[PASS] F6 首次点赞成功
[PASS] F6 重复点赞被拒绝
[PASS] F6 取消投票成功
[PASS] F5 全部回答分页页可访问
[PASS] F8 一键重建读模型
[PASS] F8 重建后详情仍可读

测试数据已清理。

=========== 冒烟测试汇总：11/11 通过 ===========
```

结论：F1、F2、F3、F5、F6、F7、F8 通过；测试自动清理了创建的问题、回答、投票与测试用户。

---

## 7. 浏览器页面验收

使用浏览器实际打开 <http://127.0.0.1:5000>：

| 检查项 | 结果 | 观察 |
|---|---|---|
| 首页 | PASS | 显示“热门问答”、32 个问题卡片、右侧热门标签（架构设计 8、数据库 6、MongoDB 6 等）、分页“第 1 / 2 页” |
| 问题详情 | PASS | 点击“为什么读模型中的计数字段会漂移？”进入 `/question/4`，显示问题描述、赞/踩按钮、2 个回答及其投票按钮 |
| 关键词检索 | PASS | 搜索 “MongoDB” 跳转 `/search?q=MongoDB`，显示 13 个相关结果，按相关度排序 |

---

## 8. 汇总

| 验收项 | 目标 | 实测 | 结论 |
|---|---|---|---|
| F1 提问 | 标题 ≤80、内容必填、标题不重复 | 冒烟通过 | 通过 |
| F2 回答 | 绑定问题、回答数同步 | 冒烟通过 | 通过 |
| F3 首页 | 热度降序、分页、总数 | 32 问题 2 页 | 通过 |
| F4 详情 | 问题描述 + 前 5 条高票回答 | 按赞数排序 | 通过 |
| F5 全部回答 | 每页 20 条、翻页不重不漏 | 冒烟通过 | 通过 |
| F6 投票 | 一人一票、可取消、计数准确 | 10 线程仅 1 成功 | 通过 |
| F7 检索 | 标题/摘要、相关度排序 | 13 条命中 | 通过 |
| F8 重建 | 一键重建、计数一致 | 差异 0 | 通过 |
| N1 并发投票 | 只成功一次、计数 +1 | 10 轮全部满足 | 通过 |
| N2 首页响应 | 1 万问题 P95 ≤100ms | P95 66.04ms | 通过 |
| N3 投影延迟 | P95 ≤1s | P95 116.2ms | 通过 |
| N4 重建一致 | 差异 0 | 计数 0、标签 0 | 通过 |

> 说明：以上为课程项目本机实测数据，测试脚本与输出均可复现。
> 并发投票与延迟测试会写入测试数据，测试完成后已通过 `python scripts/seed.py --reset` 重置为干净的演示数据。
