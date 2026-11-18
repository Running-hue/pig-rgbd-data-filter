#!/bin/zsh
cd -- "${0:A:h}" || exit 1
/usr/bin/python3 app.py "$@"
printf '\n程序已停止。按回车关闭窗口。\n'
read -r
