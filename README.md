# 豆瓣新片榜 Top 10 API demo

抓取豆瓣电影排行榜中的 **「豆瓣新片榜」**（最新电影评分榜），提供 JSON API。
内置内存缓存、并发请求合并、重试与旧缓存兜底，开箱即用。

- 应用版本：`0.1.0`
- 运行环境：Python 3.11+
- 交互式文档：`/docs`（Swagger UI）、`/redoc`（ReDoc）
- 数据来源：<https://movie.douban.com/chart> 页面里的「豆瓣新片榜」（固定 10 部电影）

## 目录

- [功能特性](#功能特性)
- [快速开始](#快速开始)
- [接口文档](#接口文档)
- [响应示例](#响应示例)
- [错误响应](#错误响应)
- [缓存与容错策略](#缓存与容错策略)
- [配置](#配置)
- [架构与目录结构](#架构与目录结构)
- [本地开发](#本地开发)
- [注意事项](#注意事项)
- [后续扩展](#后续扩展)

## 功能特性

- **抓取豆瓣新片榜**：解析 `https://movie.douban.com/chart` 的「豆瓣新片榜」，按豆瓣页面顺序返回前 10 名
- **灵活条数**：`GET /api/v1/movies/top10` 直接取前 10 名；`GET /api/v1/movies/top?limit=N` 可取 1–10 名
- **开箱即用的 JSON API**：`/docs`、`/redoc` 自动生成交互式文档，`/openapi.json` 提供机器可读接口定义
- **内存 TTL 缓存**：默认缓存 600 秒，减少对豆瓣的请求；`?refresh=true` 可强制刷新
- **并发合并（single-flight）**：缓存失效时多个并发请求只触发一次上游抓取
- **重试与容错**：超时、网络错误、`429/5xx` 自动重试；`403` 等非重试状态立即失败
- **旧缓存兜底**：上游抓取失败且已有旧缓存时，返回旧数据并标记 `stale: true`，避免接口直接不可用
- **统一错误格式**：业务错误、404/405、参数校验失败（422）、未捕获异常（500）都返回同一套 `{"error": {...}}` 结构
- **严格的数据模型**：基于 Pydantic v2，`rank`、评分范围、评价人数等均有校验
- **配置外置**：环境变量 / `.env`（前缀 `DOUBAN_TOP10_`），支持按需启用 CORS
- **质量保障**：42 个 pytest 用例（含真实页面快照解析、重试、缓存、并发、API 测试）+ ruff 代码检查

## 快速开始

```powershell
cd E:\AI\opencode\douban-top10-api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

# 启动开发服务器（默认 http://127.0.0.1:8000）
uvicorn app.main:app --reload
```

生产环境可使用：

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

> 缓存保存在进程内存中。如果启动多个 worker，每个进程各自维护缓存、各自抓取豆瓣；
> 且 `?refresh=true` 可以绕过缓存，因此不建议把该服务无保护地直接暴露在高流量公网环境。

启动后打开：

- Swagger UI：<http://127.0.0.1:8000/docs>
- ReDoc：<http://127.0.0.1:8000/redoc>
- 前 10 名：<http://127.0.0.1:8000/api/v1/movies/top10>

### 调用示例

```bash
# 获取豆瓣新片榜前 10 名
curl "http://127.0.0.1:8000/api/v1/movies/top10"

# 获取前 3 名
curl "http://127.0.0.1:8000/api/v1/movies/top?limit=3"

# 忽略缓存，重新抓取
curl "http://127.0.0.1:8000/api/v1/movies/top10?refresh=true"

# 健康检查
curl "http://127.0.0.1:8000/healthz"
```

Windows PowerShell 中 `curl` 是 `Invoke-WebRequest` 的别名，请改用 `curl.exe` 或：

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/movies/top10" | ConvertTo-Json -Depth 5
```

## 接口文档

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/movies/top10` | 获取豆瓣新片榜前 10 名；支持 `refresh` |
| `GET` | `/api/v1/movies/top` | 获取前 N 名（`limit` 默认 10，范围 1–10）；支持 `refresh` |
| `GET` | `/healthz` | 健康检查，返回 `{"status": "ok"}` |
| `GET` | `/` | 服务信息（不在 OpenAPI 文档中） |
| `GET` | `/docs` / `/redoc` | 交互式接口文档 |
| `GET` | `/openapi.json` | OpenAPI 定义 |

### 查询参数

| 参数 | 位置 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `limit` | 仅 `/movies/top` | int | `10` | 返回条数，必须为 1–10 的整数；超出范围返回 422 |
| `refresh` | 两个榜单接口 | bool | `false` | 为 `true` 时跳过缓存，强制重新抓取豆瓣 |

### 电影字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rank` | int | 在豆瓣新片榜中的排名，从 1 开始 |
| `title` | string | 电影名称 |
| `alternative_titles` | string[] | 别名（港/台译名或原名），没有则为空数组 |
| `url` | string | 豆瓣电影条目链接 |
| `cover_url` | string \| null | 海报图片链接 |
| `rating` | float | 豆瓣评分（10 分制） |
| `rating_count` | int | 评价人数（去掉千分位后的整数） |
| `year` | int \| null | 从信息行中提取的首映年份 |
| `info` | string | 豆瓣列表页展示的原始信息行（日期、主创、地区、类型等） |

### 响应顶层字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `list_name` | string | 榜单名称，固定为 `豆瓣新片榜` |
| `source_url` | string | 数据来源页面 |
| `fetched_at` | string | 数据抓取时间（UTC，ISO 8601） |
| `count` | int | 本次返回的电影数量 |
| `stale` | bool | 是否为上游抓取失败时的旧缓存兜底数据 |
| `items` | object[] | 按豆瓣榜单顺序排列的电影列表 |

> 说明：`rank` 是豆瓣新片榜中的原始排名；当使用 `limit` 截取时，返回的条目仍保留原始排名（如 `1..3`）。
> 若页面某条目暂无评分，会被跳过且不计入排名；正常情况下页面固定有 10 部已评分电影。

## 响应示例

`GET /api/v1/movies/top10` 返回（仅展示第 1 条，其余 9 条结构相同）：

```json
{
  "list_name": "豆瓣新片榜",
  "source_url": "https://movie.douban.com/chart",
  "fetched_at": "2026-12-23T15:48:48.005288Z",
  "count": 10,
  "stale": false,
  "items": [
    {
      "rank": 1,
      "title": "一切如你所见",
      "alternative_titles": ["袒裎相见(台)", "你能看见一切"],
      "url": "https://movie.douban.com/subject/38643086/",
      "cover_url": "https://img9.doubanio.com/view/photo/s_ratio_poster/public/p2936729175.jpg",
      "rating": 8.4,
      "rating_count": 55118,
      "year": 2026,
      "info": "2026-09-06(特柳赖德电影节) / 2026-10-16(美国) / 伊丽莎白·霍姆斯 / 内森·菲尔德 / ... / 犯罪 / 纪录片 / 英语"
    }
  ]
}
```

## 错误响应

所有错误都使用统一结构：

```json
{
  "error": {
    "code": "upstream_error",
    "message": "Douban returned HTTP 403"
  }
}
```

参数校验失败时额外包含 `details`：

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed",
    "details": [
      {
        "field": "query.limit",
        "message": "Input should be less than or equal to 10",
        "type": "less_than_equal"
      }
    ]
  }
}
```

| HTTP 状态码 | `code` | 场景 |
| --- | --- | --- |
| `404` | `not_found` | 路由不存在 |
| `405` | `method_not_allowed` | 请求方法不支持 |
| `422` | `validation_error` | 查询参数校验失败（如 `limit=0`、`limit=11`、`limit=abc`） |
| `502` | `upstream_error` | 访问豆瓣失败、被限制访问、页面结构变化导致解析失败，且没有可用旧缓存 |
| `500` | `internal_error` | 未预期的服务端异常 |

## 缓存与容错策略

1. **TTL 缓存**：默认缓存 600 秒（`DOUBAN_TOP10_CACHE_TTL_SECONDS`）。缓存里保存完整的前 10 名，`limit` 只在输出时截取。
2. **强制刷新**：`refresh=true` 会跳过新鲜缓存重新抓取；等待锁期间若已有其他请求完成刷新，会直接复用那份新数据，避免并发刷新重复请求豆瓣。
3. **并发合并**：缓存过期时，同时到达的多个请求只会有一个真正请求豆瓣，其余请求等待并复用结果。
4. **重试**：网络错误、超时以及 HTTP `429/500/502/503/504` 会按配置重试；`403`、`404` 等不重试。默认重试 1 次，退避 0.5 秒（之后每次递增）。
5. **旧缓存兜底**：如果强制刷新或缓存过期后的抓取失败，但内存中仍有上一次成功的数据，则返回该数据并标记 `stale: true`、保留原来的 `fetched_at`；下一次请求仍会尝试重新抓取。可通过 `DOUBAN_TOP10_SERVE_STALE_ON_ERROR=false` 关闭该行为。
6. **页面解析失败**：如果豆瓣返回 200 但页面中没有 `div.dou-list tr.item`（例如反爬验证页或页面改版），视为上游异常（502 或旧缓存兜底），不重试。

## 配置

复制 `.env.example` 为 `.env` 后按需修改；所有变量均以 `DOUBAN_TOP10_` 为前缀，环境变量优先级高于 `.env`。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DOUBAN_TOP10_APP_NAME` | `Douban Top 10 API` | 服务名称（显示在 OpenAPI 文档中） |
| `DOUBAN_TOP10_API_PREFIX` | `/api/v1` | API 路由前缀 |
| `DOUBAN_TOP10_DEBUG` | `false` | FastAPI 调试模式 |
| `DOUBAN_TOP10_CORS_ORIGINS` | `[]` | 允许跨域的来源，JSON 数组格式；留空则不启用 CORS |
| `DOUBAN_TOP10_CACHE_TTL_SECONDS` | `600` | 缓存时间（秒），范围 0–86400；`0` 表示每次都重新抓取 |
| `DOUBAN_TOP10_REQUEST_TIMEOUT_SECONDS` | `10` | 访问豆瓣的超时时间（秒），范围 (0, 60] |
| `DOUBAN_TOP10_HTTP_RETRIES` | `1` | 失败后重试次数（不含首次请求），范围 0–5 |
| `DOUBAN_TOP10_RETRY_BACKOFF_SECONDS` | `0.5` | 重试退避基数（秒），第 n 次重试等待 `n × 该值` |
| `DOUBAN_TOP10_SERVE_STALE_ON_ERROR` | `true` | 上游失败时是否返回已过期的旧缓存 |

## 架构与目录结构

```text
douban-top10-api/
├── app/
│   ├── __init__.py          # 版本号
│   ├── config.py            # pydantic-settings 配置（DOUBAN_TOP10_ 前缀）
│   ├── constants.py         # 数据来源、榜单名称、Top 10 上限
│   ├── dependencies.py      # FastAPI 依赖：从 app.state 获取 MovieService
│   ├── errors.py            # 统一错误格式与异常处理器
│   ├── main.py              # 应用工厂、lifespan、CORS、路由注册
│   ├── schemas.py           # Pydantic 数据模型（Movie / TopMoviesResponse）
│   ├── scraper.py           # httpx2 抓取 + BeautifulSoup 解析 + 重试
│   ├── service.py           # 内存 TTL 缓存、并发合并、旧缓存兜底
│   └── routers/
│       ├── __init__.py
│       ├── health.py        # /healthz、/
│       └── movies.py        # /api/v1/movies/top、/top10
├── tests/
│   ├── conftest.py          # 页面快照 fixture
│   ├── fixtures/
│   │   └── douban_chart.html  # 2026-12-23 抓取的真实豆瓣排行榜页面
│   ├── helpers.py           # 测试用的假抓取器、可控时钟、构造数据
│   ├── test_api.py          # FastAPI 接口、错误格式、OpenAPI 测试
│   ├── test_config.py       # 配置与环境变量测试
│   ├── test_scraper.py      # 真实页面解析、解析边界、HTTP 重试测试
│   └── test_service.py      # 缓存、刷新、并发、旧缓存兜底测试
├── .env.example
├── .gitignore
├── pyproject.toml           # ruff 与 pytest 配置
├── requirements.txt         # 运行依赖
├── requirements-dev.txt     # 开发/测试依赖
└── README.md
```

分层职责：

- **路由层**（`routers/movies.py`）：参数校验、调用 `MovieService`、返回响应模型
- **服务层**（`service.py`）：缓存生命周期、并发控制、过期/兜底策略；只依赖一个异步 `fetch_movies` 回调
- **抓取层**（`scraper.py`）：请求豆瓣、按配置重试、解析 HTML 为 `Movie` 列表；网络/解析问题统一抛出 `UpstreamError`
- **模型层**（`schemas.py`）：请求响应结构与字段约束
- **错误处理**（`errors.py`）：把 `AppError`、HTTP 异常、校验异常、未捕获异常转换成统一 JSON

## 本地开发

```powershell
# 运行测试
.\.venv\Scripts\python.exe -m pytest

# 代码检查与格式检查
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .

# 重新格式化
.\.venv\Scripts\python.exe -m ruff format .
```

测试不访问真实网络：

- `tests/fixtures/douban_chart.html` 是抓取保存的真实页面快照，用于验证解析逻辑；
- `test_scraper.py` 的重试/超时测试使用 `httpx2.MockTransport`；
- `test_service.py`、`test_api.py` 使用内存假抓取器与可控时钟。

如果豆瓣页面改版导致线上解析失败，可重新抓取页面、更新 `tests/fixtures/douban_chart.html`，并调整 `app/scraper.py` 中的选择器。

## 注意事项

- 本项目抓取的是豆瓣公开网页 **豆瓣新片榜**，不是豆瓣官方 API；榜单含义与「豆瓣电影 Top 250」「一周口碑榜」不同。
- 豆瓣新片榜由豆瓣自行更新（通常按周），因此缓存 600 秒通常足够；如需完全实时可设 `?refresh=true`。
- 本服务依赖页面 DOM 结构（`div.dou-list tr.item`、`span.rating_nums` 等）；若豆瓣改版，可能需要更新解析器。
- 请遵守豆瓣的 robots 协议与使用条款，仅用于学习、个人或内部场景；不要高频抓取。服务默认已开启缓存与并发合并，请保留这些保护措施。
- 缓存为单进程内存存储，重启后清空；如需多实例共享缓存，可把 `MovieService` 的存储替换为 Redis 等外部缓存。
- `info` 是页面原始信息行，不同条目的字段顺序和内容不完全一致；`year` 只是从中提取的首个四位年份，仅供参考。

## 后续扩展

- 支持更多榜单（如「一周口碑榜」「北美票房榜」），通过路径或 `list` 参数区分
- 用 Redis 或文件缓存替换内存缓存，支持多 worker / 多实例部署
- 增加定时预热任务，让首次请求也能直接命中缓存
- 增加 Prometheus 指标（抓取耗时、缓存命中率、上游失败次数）

## 豆瓣新片评分榜 Top 100

启动 `uvicorn app.main:app --reload` 后访问 <http://127.0.0.1:8000/top100> 。

页面调用 `GET /api/v1/movies/top100`（支持 `year`、`limit`、`refresh` 参数），通过豆瓣选电影接口按评分降序分页抓取指定年份最多 100 部影片。支持：

- 年份范围切换（当前年份 / 近两年 / 上一年）
- 片名、导演、主演实时搜索与评分阈值筛选（8.5+ / 8.0+ / 7.5+）
- 「榜单列表」与「海报墙」双视图切换
- 按年份范围独立缓存 10 分钟、并发合并与旧缓存兜底（`stale: true`）
