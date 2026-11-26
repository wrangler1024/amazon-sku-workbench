"""Input validation for the single-site Listing generation prerequisite."""

import re
import unicodedata

REQUIRED = "请至少填写 1 个与本品相关的目标站点关键词或词组。"
PLACEHOLDERS = {
    "keyword", "keywords", "search term", "search terms", "search volume",
    "关键词", "核心关键词", "核心词", "搜索词", "搜索量", "月搜索量", "词组",
    "暂无", "无", "待填", "待补充", "待确认", "未填写", "请输入关键词", "n/a", "na", "none", "null", "tbd",
}
PADDING = re.compile(r"^[\s\"'“”‘’\u200b-\u200d\ufeff]+|[\s\"'“”‘’\u200b-\u200d\ufeff]+$")


def has_listing_keywords(value):
    if not isinstance(value, str):
        return False
    for raw in re.split(r"[\n\r,;\t]+", unicodedata.normalize("NFKC", value)):
        term = PADDING.sub("", raw).lower()
        if term not in PLACEHOLDERS and not term.startswith(("http://", "https://", "www.")):
            if any(char.isalpha() for char in term):
                return True
    return False
