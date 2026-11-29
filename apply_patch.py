# -*- coding: utf-8 -*-
"""
让 proxy_server.py / selftest.py 支持用环境变量 MG4_BASE 指定数据目录。

原因：这两个脚本用 __file__ 推导 BASE（pki/、apk/、store_rules.json 所在目录）。
被打包进 exe 后 __file__ 指向临时解压目录，找不到配置 —— 必须改成优先读环境变量。
本脚本幂等，重复运行无副作用。
"""

import os
import sys

OLD = 'BASE = os.path.dirname(os.path.abspath(__file__))'
NEW = 'BASE = os.environ.get("MG4_BASE") or os.path.dirname(os.path.abspath(__file__))'

TARGETS = ["proxy_server.py", "selftest.py"]


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    changed = 0
    for name in TARGETS:
        path = os.path.join(root, name)
        if not os.path.exists(path):
            print("[SKIP] 找不到 %s（请把本脚本放到仓库根目录运行）" % name)
            continue
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        if NEW in text:
            print("[OK]   %s 已打过补丁" % name)
            continue
        if OLD not in text:
            print("[WARN] %s 中没找到预期的那行 BASE 定义，请手动检查" % name)
            continue
        text = text.replace(OLD, NEW, 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print("[FIX]  %s 已写入 MG4_BASE 支持" % name)
        changed += 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
#（注：内容由AI生成）
