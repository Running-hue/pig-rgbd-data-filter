# 启动器

| 文件 | 平台 | 用法 |
| --- | --- | --- |
| `start.bat` | Windows | 双击，或在项目根目录执行 `launchers\start.bat --port 8766` |
| `start.sh` | macOS / Linux | 在项目根目录执行 `sh launchers/start.sh --port 8766` |
| `启动筛选.command` | macOS | 双击；也可以执行 `sh launchers/启动筛选.command --port 8766` |

各脚本会定位项目根目录，检查 Python 3.9 或以上版本，再调用根目录的 `start.py`；从其他工作目录用脚本的完整路径启动也可。命令行参数会完整传给程序。

Windows 优先使用 `py -3`，随后尝试 `python`；Unix 依次尝试 `python3`、`python`。macOS 双击若提示权限问题，可以改用终端的 `sh` 命令。

原先位于根目录的这三个平台启动器现已集中到此文件夹。根目录仍保留 `python start.py` 与 `python app.py` 两种启动方式，后端业务代码位于 `backend/`。

具体参数与运行条件见 [使用指南](../docs/USAGE.md)。
