# 生猪 RGB-D 数据筛选工作台

在本机浏览器中按耳标和相机筛选拍摄数据，支持图片对比、人工判定、进度恢复和整组导出。原始数据目录只读，筛选过程无需联网。

## 启动

需要 Python 3.9 或以上版本，无需安装第三方 Python 包。系统原生目录选择窗口需要 Python 自带的 tkinter（Tcl/Tk）。

| 系统 | 启动方式 |
| --- | --- |
| Windows | 双击 `launchers/start.bat` |
| macOS | 双击 `launchers/启动筛选.command`，或运行 `sh launchers/start.sh` |
| Linux | 在项目根目录运行 `sh launchers/start.sh` |
| 命令行 | 在项目根目录运行 `python start.py`，也兼容 `python app.py` |

默认打开 `http://127.0.0.1:8764`。保持终端开启，在页面选择数据目录；导出前可选择保存位置。完整操作、命令行参数和备份方法见 [使用指南](docs/USAGE.md)。

## 目录

```text
pig-rgbd-data-filter/
├── app.py                     # 兼容启动入口
├── start.py                   # Python 版本检查与启动
├── frontend/
│   ├── index.html             # 筛选页面
│   ├── js/app.js              # 页面交互
│   └── css/style.css          # 页面样式
├── backend/
│   ├── app.py                 # 扫描、HTTP 服务、进度和导出
│   └── folder_picker.py       # 系统文件夹选择窗口
├── launchers/                 # Windows / macOS / Linux 启动器
├── tests/
│   ├── unit/                  # 后端回归测试
│   └── ui/                    # Node.js 前端逻辑回归
├── docs/                      # 架构、操作、测试与变更日志
├── review_state/              # 本机进度与运行配置，Git 忽略
└── .github/workflows/         # 跨平台持续集成
```

运行配置与筛选进度统一保存在 `review_state/`。默认导出位置为项目上一级的 `outputs/数据筛选结果/`，可通过页面或命令行更改。迁移目录时请保留整个项目及 `review_state/`。

## 文档与验证

- [文档索引](docs/README.md)
- [整体架构与目录约定](docs/ARCHITECTURE.md)
- [使用、部署与备份](docs/USAGE.md)
- [测试说明](docs/TESTING.md)
- [变更日志（北京时间）](docs/CHANGELOG.md)

在项目根目录执行：

```sh
python -B -m unittest discover -s tests -v
node --check frontend/js/app.js
node tests/ui/test_export_ui.cjs
node tests/ui/test_reason_ui.cjs
node tests/ui/test_auto_advance_ui.cjs
```
