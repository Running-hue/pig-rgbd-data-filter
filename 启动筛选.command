#!/bin/sh
cd -- "$(dirname -- "$0")" || exit 1
sh ./start.sh "$@"
review_exit_code=$?
if [ "$review_exit_code" -ne 0 ]; then
    printf '\n启动失败，请查看上方提示。按回车关闭窗口。\n'
    read -r reply
fi
exit "$review_exit_code"
