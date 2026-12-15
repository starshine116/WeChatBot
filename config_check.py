# -*- coding: utf-8 -*-
"""
config.py 自检脚本（部署到服务器后，改完配置跑一次）

用途：
    这个项目里最容易把程序搞崩的一步，是「直接编辑 config.py 里的 AUTO_MESSAGE」
    —— 那是个多行字符串，如果只把第一行改成完整字符串、下面还留着缩进的续行，
    Python 会在启动时直接抛 IndentationError: unexpected indent（bot.py 里
    `from config import *` 就会失败，程序起不来）。

用法：
    python config_check.py                  # 检查同目录的 config.py
    python config_check.py 路径\\config.py    # 检查指定文件

退出码：
    0 = 一切正常；1 = 有问题（会打印具体行号和修法）
"""

import ast
import io
import os
import sys

# 必须与 bot.py 里的 AUTO_MESSAGE_SKIP_TOKEN 保持一致
REQUIRED_TOKEN = '[不发送]'


def main(path):
    print(f'检查文件: {os.path.abspath(path)}')
    if not os.path.exists(path):
        print(f'  [错误] 文件不存在: {path}')
        return 1

    raw = io.open(path, encoding='utf-8', errors='replace').read()
    problems = []

    # ① 语法检查（这一步就能抓到 IndentationError）
    try:
        tree = ast.parse(raw)
        print('  [OK] Python 语法正常')
    except SyntaxError as e:
        problems.append(f'语法错误：第 {e.lineno} 行 {e.msg}')
        problems.append('      该行内容: ' + repr((raw.splitlines()[e.lineno - 1] if e.lineno and e.lineno <= len(raw.splitlines()) else '')[:120]))
        if 'unexpected indent' in str(e.msg):
            problems.append('      → 典型原因：AUTO_MESSAGE 被改成了一条完整字符串，但下面还留着')
            problems.append('        缩进的续行（形如 4 个空格 + 单引号开头的那种行）。')
            problems.append('        修法：删掉那些多出来的续行，只保留「完整的那一行」；')
            problems.append('        或者把它们用括号包起来：AUTO_MESSAGE = ( ... )')
        print('  [错误] Python 语法有问题')
        tree = None

    # ② 变量是否存在 + 取值是否符合预期（只有语法 OK 才能取到）
    if tree is not None:
        ns = {}
        try:
            exec(compile(tree, path, 'exec'), ns)
            print('  [OK] 文件可以正常执行')
        except Exception as e:
            problems.append(f'执行失败：{type(e).__name__}: {e}')
            print('  [错误] 文件执行失败')
            ns = None

        if ns:
            am = ns.get('AUTO_MESSAGE')
            if am is None:
                problems.append('缺少 AUTO_MESSAGE 配置项')
                print('  [错误] 找不到 AUTO_MESSAGE')
            else:
                lines = am.replace('\r\n', '\n').replace('\r', '\n').split('\n')
                print(f'  [OK] AUTO_MESSAGE 存在：{len(am)} 字符 / {len(lines)} 行')
                if REQUIRED_TOKEN not in am:
                    problems.append(f'AUTO_MESSAGE 里没有找到 {REQUIRED_TOKEN} 这个判定标记')
                    print(f'  [警告] 没找到 {REQUIRED_TOKEN}：AI 将没有“不发送”的出口，等于到点必发')
                else:
                    print(f'  [OK] 含判定标记 {REQUIRED_TOKEN}')
                # 判定标记是否出现在「不该出现」的地方（描述之外的杂散提及无妨，这里只提示）
                if am.count(REQUIRED_TOKEN) > 2:
                    print(f'  [提示] {REQUIRED_TOKEN} 出现了 {am.count(REQUIRED_TOKEN)} 次，确认其中只有一处是“不发时只输出它”')

            for key, want in [
                ('ENABLE_AUTO_MESSAGE', None),
                ('ENABLE_AUTO_MESSAGE_AI_JUDGE', None),
                ('AUTO_MESSAGE_SKIP_RETRY_HOURS', None),
                ('MIN_COUNTDOWN_HOURS', None),
                ('MAX_COUNTDOWN_HOURS', None),
            ]:
                if key not in ns:
                    problems.append(f'缺少新增配置项 {key}（判定功能需要它）')
                    print(f'  [警告] 缺少 {key}')
                else:
                    print(f'  [OK] {key} = {ns[key]!r}')

    # ③ 汇总
    print()
    if problems:
        print('发现 %d 个问题：' % len(problems))
        for p in problems:
            print('  - ' + p)
        return 1
    print('全部检查通过，可以启动 bot.py。')
    return 0


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.py')
    sys.exit(main(target))
