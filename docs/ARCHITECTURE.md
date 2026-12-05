# 整体架构与目录约定

## 运行方式

本项目使用 Python 标准库提供本机 HTTP 服务，浏览器通过同源接口读取数据、保存判定并启动导出。没有前端构建步骤，也没有第三方 Python 包依赖。原生目录选择窗口单独启动 tkinter 进程。

`launchers/` 中的脚本定位项目根目录后调用 `start.py`；`start.py` 检查 Python 版本、设置输出编码，再调用 `backend.app.main`。根目录 `app.py` 是兼容入口，同样经由 `start.py` 启动。

## 模块职责

| 位置 | 职责 |
| --- | --- |
| `frontend/index.html` | 筛选页布局、表单与弹窗 |
| `frontend/js/app.js` | 相机和耳标筛选、判定、对比、勾选、导出与本地偏好 |
| `frontend/css/style.css` | 单屏布局、进度显示、样式与适配 |
| `backend/app.py:Review` | 扫描拍摄文件、来源优先规则、SQLite 判定与历史、快照导出 |
| `backend/app.py:Workspace` | 数据集切换、各数据集进度隔离、运行设置、自定义原因、目录选择 |
| `backend/app.py:Handler` | 本机 HTTP 接口、请求验证、静态资源与图片响应 |
| `backend/folder_picker.py` | 独立进程内打开系统文件夹选择窗口，返回 JSON |
| `tests/unit/` | 临时合成数据上的后端回归 |
| `tests/ui/` | 使用 Node.js 内置 VM 和断言运行的前端逻辑回归 |
| `.github/workflows/tests.yml` | Windows / macOS / Linux 自动验证 |

代码按职责放置；业务量较小，后端暂集中在一个模块，后续新增模块仍归入 `backend/`。运行配置已集中在进度目录，不另建重复的配置文件。

## 数据流与存储

1. 页面选择数据目录后，`Workspace` 为该绝对路径定位独立进度数据库；`Review` 扫描文件并生成待筛选记录。
2. 浏览器通过 `/api/data` 读取拍摄、原因和判定，通过 `/api/image` 获取已有彩色、深度或红外预览。
3. 人工判定写入 SQLite 的 `decisions` 和 `events` 表；页面的筛选收起状态、勾选等偏好由浏览器保存。
4. 导出从判定快照生成独立结果目录，整组复制所选文件并校验 SHA-256；随后写入 CSV、JSON、HTML 报告。

| 数据 | 默认位置 | 版本控制 |
| --- | --- | --- |
| 原始 RGB-D 拍摄 | 用户选择的目录 | 不作为项目文件管理，程序只读 |
| 目录选择、自定义原因、输出偏好 | 项目根目录 `review_state/settings.json` | 忽略 |
| 各数据集判定与操作历史 | `review_state/datasets/<路径摘要>/review.sqlite3` | 忽略 |
| 旧版单数据集数据库 | `review_state/review.sqlite3`（若存在） | 兼容读取、保留 |
| 导出结果 | 项目上一级 `outputs/数据筛选结果/`，也可自行指定 | 不属于源码 |

`APP_DIR` 始终表示项目根目录，与当前工作目录无关。后端从 `backend/` 移动后，默认进度和导出路径仍沿用上述位置；原生选择器按后端文件自身位置查找。

## HTTP 与数据边界

HTTP 默认只监听 `127.0.0.1:8764`，可用 `--port` 修改。服务检查 Host；写入请求还检查会话 token 与数据集标识，防止旧页面修改切换后的数据集。

静态资源采用明确映射：`/` 对应 `frontend/index.html`，`/app.js` 对应 `frontend/js/app.js`，`/style.css` 对应 `frontend/css/style.css`。页面 URL 保持兼容；后端源码、文档与进度文件不通过静态路由提供。

原始、进度、导出目录必须互相独立。原始文件不允许符号链接，导出不覆盖已有结果文件夹。各数据集进度以原始绝对路径隔离，移动原始数据后需要重新选择，当前没有跨路径进度迁移功能。

## 维护约定

前端资源归入 `frontend/`，Python 业务归入 `backend/`，平台入口归入 `launchers/`，项目说明归入 `docs/`，后端与前端测试分别放入 `tests/unit/`、`tests/ui/`。

调整目录时同时检查入口导入、静态资源映射、选择器路径、测试引用、CI 和文档。删除前确认文件没有业务或用户数据用途；进度数据库和导出结果不能当作缓存清理。
