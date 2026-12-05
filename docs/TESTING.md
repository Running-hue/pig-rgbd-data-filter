# 测试说明

所有命令在项目根目录执行。需要 Python 3.9 或以上版本；前端逻辑验证需要 Node.js，仅使用其内置模块，无需 npm 安装。

## 后端

```sh
python -B -m unittest discover -s tests -v
```

也可仅指定后端目录：`python -B -m unittest discover -s tests/unit -v`。

测试使用临时合成拍摄数据，覆盖原始目录保护、强制拍摄回退、判定和重置、进度恢复、旧版数据库、切换数据集、自定义原因、导出范围、文件校验及快照隔离。HTTP 回归会启动临时本机端口，检查页面、脚本、样式、图片与接口，并确认后端及进度文件不能作为静态资源读取。原生目录选择器使用模拟返回值验证成功、取消和异常分支。

## 前端

```sh
node --check frontend/js/app.js
node tests/ui/test_export_ui.cjs
node tests/ui/test_reason_ui.cjs
node tests/ui/test_auto_advance_ui.cjs
```

三组测试分别检查勾选与范围导出、自定义原因删除、完成耳标后自动前进。它们使用 Node.js VM 与模拟 DOM，不包含真实浏览器布局或系统弹窗的人工验收。

## 启动器

```sh
python -B start.py --help
python -B app.py --help
python -B -m backend.app --help
```

Windows：`launchers\start.bat --help`。

macOS / Linux：`sh launchers/start.sh --help`，以及 `sh launchers/启动筛选.command --help`。

还应在其他工作目录使用完整路径调用启动器，确认能定位项目根目录。`--help` 不加载用户数据、不启动服务。实际启动冒烟测试应显式指定临时 `--state`、`--output`，使用 `--no-browser --port 0`，避免接触真实进度。

## 持续集成与限制

GitHub Actions 配置在 Windows、macOS、Linux 上分别使用 Python 3.9 与 3.13，检查后端、启动器、JavaScript 语法和前端逻辑。跨平台结果以实际 Actions 运行记录为准。

本机系统弹窗、macOS 双击权限与真实浏览器视觉效果需要在对应环境检查。部分 Python 版本下现有 SQLite 用法会产生未关闭连接的 `ResourceWarning`；该警告在目录整理前的基线测试中已存在，测试可正常结束。
