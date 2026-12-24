from __future__ import annotations

# 数据来源：豆瓣电影排行榜页面中的「豆瓣新片榜」，该榜单固定展示 10 部新片。
SOURCE_URL = "https://movie.douban.com/chart"
SOURCE_LIST_NAME = "豆瓣新片榜"
TOP_LIMIT = 10

# 数据来源：豆瓣电影「选电影」接口，支持按年份筛选并按评分降序返回。
NEW_SEARCH_SOURCE_URL = "https://movie.douban.com/j/new_search_subjects"
NEW_FILMS_LIST_NAME = "豆瓣新片评分榜 Top 100"
TOP100_LIMIT = 100
TOP100_PAGE_SIZE = 20
