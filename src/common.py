"""跨层共用的小工具：热度计算、摘要、检索分词、时间格式化。"""
from __future__ import annotations

import math
import re
from datetime import datetime

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
WORD_RE = re.compile(r"[A-Za-z0-9_+#.]+")
STOP_CHARS = set("的了和是在我你他她它吗呢吧啊就都而及与或一个这那有没不很非常如何为什么怎样")


def compute_hotness(upvotes: int, downvotes: int, answer_count: int,
                    created_at: datetime, now: datetime | None = None) -> float:
    """热度分：票数与回答数的加权，按发布时间做衰减。

    读模型只在投影时计算并落库，查询时直接按 hotness 索引排序，不现算。
    """
    now = now or datetime.now()
    age_hours = max((now - created_at).total_seconds() / 3600.0, 0.0)
    score = upvotes * 2.0 - downvotes + answer_count * 3.0 + 1.0
    return round(score / math.sqrt(age_hours + 2.0), 4)


def make_summary(content: str, limit: int = 120) -> str:
    """取正文前若干字符作为摘要，压掉多余空白。"""
    text = re.sub(r"\s+", " ", content or "").strip()
    return text[:limit]


def tokenize_for_search(*texts: str) -> list[str]:
    """把中英文混合文本切成检索词。

    - 英文/数字按完整单词（小写）；
    - 中文按二元组（bigram）切分，解决 MongoDB 默认分词不支持中文的问题。
    """
    tokens: list[str] = []
    for text in texts:
        if not text:
            continue
        text = text.lower()
        tokens.extend(WORD_RE.findall(text))
        for run in CJK_RE.findall(text):
            if len(run) == 1:
                tokens.append(run)
                continue
            for i in range(len(run) - 1):
                bigram = run[i:i + 2]
                if bigram[0] in STOP_CHARS and bigram[1] in STOP_CHARS:
                    continue
                tokens.append(bigram)
    # 去重并保持稳定顺序
    seen = set()
    result = []
    for token in tokens:
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def build_text_query(keyword: str) -> str:
    """把用户输入转成 $text 查询串（带引号，避免被当作词干或短语拆分）。"""
    tokens = tokenize_for_search(keyword)
    if not tokens:
        return ""
    tokens = tokens[:24]
    return " ".join(f'"{t}"' for t in tokens)


def parse_tags(raw: str) -> list[str]:
    """解析逗号/空格分隔的标签，去重、限长、限数量。"""
    if not raw:
        return []
    parts = re.split(r"[,，;；\s]+", raw.strip())
    result = []
    for part in parts:
        tag = part.strip()[:32]
        if tag and tag not in result:
            result.append(tag)
        if len(result) >= 5:
            break
    return result


def fmt_dt(value) -> str:
    """模板里统一时间展示。"""
    if not value:
        return ""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.strftime("%Y-%m-%d %H:%M")
