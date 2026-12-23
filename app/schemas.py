from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants import SOURCE_LIST_NAME, SOURCE_URL, TOP_LIMIT


class Movie(BaseModel):
    """榜单中的一部电影。"""

    model_config = ConfigDict(frozen=True)

    rank: int = Field(
        ge=1,
        le=TOP_LIMIT,
        description="在豆瓣新片榜中的排名（从 1 开始）",
        examples=[1],
    )
    title: str = Field(description="电影名称", examples=["一切如你所见"])
    alternative_titles: list[str] = Field(
        default_factory=list,
        description="别名（港/台译名或原名）",
        examples=[["袒裎相见(台)", "你能看见一切"]],
    )
    url: str = Field(
        description="豆瓣电影条目链接",
        examples=["https://movie.douban.com/subject/38643086/"],
    )
    cover_url: str | None = Field(
        default=None,
        description="海报图片链接",
        examples=["https://img9.doubanio.com/view/photo/s_ratio_poster/public/p2936729175.jpg"],
    )
    rating: float = Field(ge=0, le=10, description="豆瓣评分（10 分制）", examples=[8.4])
    rating_count: int = Field(ge=0, description="豆瓣评价人数", examples=[55111])
    year: int | None = Field(default=None, description="从信息行提取的首映年份", examples=[2026])
    info: str = Field(description="豆瓣列表页展示的原始信息行（日期、主创、地区、类型等）")


class TopMoviesResponse(BaseModel):
    """豆瓣新片榜 Top N 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "list_name": SOURCE_LIST_NAME,
                    "source_url": SOURCE_URL,
                    "fetched_at": "2026-12-23T08:00:00Z",
                    "count": 1,
                    "stale": False,
                    "items": [
                        {
                            "rank": 1,
                            "title": "一切如你所见",
                            "alternative_titles": ["袒裎相见(台)", "你能看见一切"],
                            "url": "https://movie.douban.com/subject/38643086/",
                            "cover_url": (
                                "https://img9.doubanio.com/view/photo/s_ratio_poster/"
                                "public/p2936729175.jpg"
                            ),
                            "rating": 8.4,
                            "rating_count": 55111,
                            "year": 2026,
                            "info": "2026-09-06(特柳赖德电影节) / ... / 犯罪 / 纪录片 / 英语",
                        }
                    ],
                }
            ]
        }
    )

    list_name: str = Field(description="榜单名称")
    source_url: str = Field(description="数据来源页面")
    fetched_at: datetime = Field(description="数据抓取时间（UTC）")
    count: int = Field(ge=0, description="本次返回的电影数量")
    stale: bool = Field(description="上游抓取失败时是否返回了旧缓存数据")
    items: list[Movie] = Field(description="按豆瓣榜单顺序排列的电影列表")
