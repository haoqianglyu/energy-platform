#!/bin/sh
# 浏览器登录管理平台：blogin.sh <登录名> <钥匙串条目>（agent-browser 会话 $AGENT_BROWSER_SESSION）
agent-browser cookies clear >/dev/null 2>&1
agent-browser open https://control.keducloud.com.cn/ >/dev/null
sleep 1
agent-browser find label "用户名" fill "$1" >/dev/null 2>&1 || agent-browser fill 'input[autocomplete=username]' "$1" >/dev/null
agent-browser find label "密码" fill "$(security find-generic-password -s "$2" -w)" >/dev/null 2>&1
agent-browser find role button click --name "登录" >/dev/null
sleep 2
agent-browser get url
