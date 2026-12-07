// =============================================================
// 项目三：类知乎问答网站 —— MongoDB 查询侧（读模型）索引脚本
// 用法：mongosh "mongodb://127.0.0.1:27017/zhihu_qa" sql/init_mongo.js
// 说明：脚本可重复执行，索引已存在时会被忽略
// =============================================================

const db = db.getSiblingDB('zhihu_qa');

// 1. 问题宽文档：问题标识直接作为 _id，省掉映射查询
// 一个集合只能建一个文本索引：标题、摘要、检索词共用一个索引并分别加权。
// search_tokens 存中英文切词结果，解决 MongoDB 默认分词不支持中文的问题。
db.questions_wide.createIndex(
  { title: 'text', summary: 'text', search_tokens: 'text' },
  {
    name: 'idx_search_text',
    default_language: 'none',
    weights: { title: 10, summary: 6, search_tokens: 2 }
  }
);
db.questions_wide.createIndex({ hotness: -1 }, { name: 'idx_hotness_desc' });
db.questions_wide.createIndex({ tags: 1 }, { name: 'idx_tags_multikey' });
db.questions_wide.createIndex({ status: 1, hotness: -1 }, { name: 'idx_status_hotness' });

// 2. 标签统计：标签唯一
db.tag_stats.createIndex({ tag: 1 }, { name: 'uk_tag', unique: true });
db.tag_stats.createIndex({ question_count: -1 }, { name: 'idx_tag_question_count' });

// 3. 投影断点：单文档记录最后处理的事件号
db.projection_checkpoint.createIndex({ _id: 1 }, { name: 'pk_checkpoint' });

print('MongoDB 索引创建完成：questions_wide / tag_stats / projection_checkpoint');
