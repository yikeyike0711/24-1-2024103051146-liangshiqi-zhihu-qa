-- =============================================================
-- 项目三：类知乎问答网站 —— MySQL 命令侧（权威写模型）建库建表脚本
-- 数据库：zhihu_qa  引擎：InnoDB  字符集：utf8mb4
-- 说明：本脚本可直接重复执行（DROP IF EXISTS + CREATE）
-- =============================================================

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

CREATE DATABASE IF NOT EXISTS zhihu_qa
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;

USE zhihu_qa;

DROP TABLE IF EXISTS events;
DROP TABLE IF EXISTS votes;
DROP TABLE IF EXISTS question_tags;
DROP TABLE IF EXISTS answers;
DROP TABLE IF EXISTS questions;
DROP TABLE IF EXISTS users;

SET FOREIGN_KEY_CHECKS = 1;

-- 1. 用户表
CREATE TABLE users (
  id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '用户标识',
  nickname   VARCHAR(64)     NOT NULL                COMMENT '昵称',
  created_at DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '注册时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_users_nickname (nickname)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '用户表';

-- 2. 问题表（计数为权威值，与投票流水同事务维护）
CREATE TABLE questions (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '问题标识',
  title        VARCHAR(80)     NOT NULL                COMMENT '标题（不超过 80 字）',
  content      MEDIUMTEXT      NOT NULL                COMMENT '问题描述',
  author_id    BIGINT UNSIGNED NOT NULL                COMMENT '作者',
  answer_count INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '回答数（权威值）',
  upvotes      INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '赞数（权威值）',
  downvotes    INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '踩数（权威值）',
  status       TINYINT         NOT NULL DEFAULT 1      COMMENT '1=正常 0=删除',
  created_at   DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_questions_title (title),
  KEY idx_questions_created (created_at),
  KEY idx_questions_hot (upvotes, answer_count),
  CONSTRAINT fk_questions_author FOREIGN KEY (author_id) REFERENCES users (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '问题表';

-- 3. 回答表
CREATE TABLE answers (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '回答标识',
  question_id BIGINT UNSIGNED NOT NULL                COMMENT '所属问题',
  content     MEDIUMTEXT      NOT NULL                COMMENT '回答内容',
  author_id   BIGINT UNSIGNED NOT NULL                COMMENT '作者',
  upvotes     INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '赞数（权威值）',
  downvotes   INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '踩数（权威值）',
  created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_answers_question_up (question_id, upvotes),
  KEY idx_answers_question_created (question_id, created_at),
  CONSTRAINT fk_answers_question FOREIGN KEY (question_id) REFERENCES questions (id),
  CONSTRAINT fk_answers_author FOREIGN KEY (author_id) REFERENCES users (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '回答表';

-- 4. 投票表（联合唯一约束实现“一人一票”，插入即判定）
CREATE TABLE votes (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '投票标识',
  target_type VARCHAR(16)     NOT NULL                COMMENT 'question / answer',
  target_id   BIGINT UNSIGNED NOT NULL                COMMENT '对象标识',
  user_id     BIGINT UNSIGNED NOT NULL                COMMENT '投票用户',
  direction   TINYINT         NOT NULL                COMMENT '1=赞 -1=踩',
  created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '投票时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_votes_target_user (target_type, target_id, user_id),
  KEY idx_votes_user (user_id),
  KEY idx_votes_target (target_type, target_id),
  CONSTRAINT fk_votes_user FOREIGN KEY (user_id) REFERENCES users (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '投票流水表';

-- 5. 事件表（Outbox 与投影断点来源）
CREATE TABLE events (
  event_no       BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '事件号（自增，天然有序）',
  aggregate_type VARCHAR(16)     NOT NULL                COMMENT 'question / answer / vote',
  aggregate_id   BIGINT UNSIGNED NOT NULL                COMMENT '聚合标识（问题/回答/投票所属问题）',
  event_type     VARCHAR(32)     NOT NULL                COMMENT '事件类型',
  payload        JSON            NOT NULL                COMMENT '事件负载',
  status         TINYINT         NOT NULL DEFAULT 0      COMMENT '0=待处理 1=已处理 2=失败',
  retry_count    INT             NOT NULL DEFAULT 0      COMMENT '重试次数',
  created_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '产生时间',
  processed_at   DATETIME        NULL                    COMMENT '处理完成时间',
  PRIMARY KEY (event_no),
  KEY idx_events_status_no (status, event_no),
  KEY idx_events_aggregate (aggregate_type, aggregate_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '事件表（Outbox）';

-- 6. 问题标签表（写侧规范化，支持标签统计重建）
CREATE TABLE question_tags (
  question_id BIGINT UNSIGNED NOT NULL COMMENT '问题标识',
  tag         VARCHAR(32)     NOT NULL COMMENT '标签',
  PRIMARY KEY (question_id, tag),
  KEY idx_question_tags_tag (tag),
  CONSTRAINT fk_question_tags_question FOREIGN KEY (question_id)
    REFERENCES questions (id) ON DELETE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '问题标签表';
