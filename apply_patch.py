# -*- coding: utf-8 -*-
"""
让 proxy_server.py / selftest.py 支持用环境变量 MG4_BASE 指定数据目录。

原因：这两个脚本用 __file__ 推导 BASE（pki/、apk/、store_rules.json 所在目录）。
被打包进 exe 后 __file__ 指向临时解压目录，找不到配置 —— 必须改成优先读环境变量。
本脚本幂等，重复运行无副作用。
注意：输出全部使用 ASCII，避免 Windows 控制台 GBK 代码页下 UnicodeEncodeError。
"""

import os
import sys

OLD = 'BASE = os.path.dirname(os.path.abspath(__file__))'
NEW = 'BASE = os.environ.get("MG4_BASE") or os.path.dirname(os.path.abspath(__file__))'

TARGETS = ["proxy_server.py", "selftest.py"]


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    for name in TARGETS:
        path = os.path.join(root, name)
        if not os.path.exists(path):
            print("[SKIP] not found: %s (run this script in the repo root)" % name)
            continue
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        if NEW in text:
            print("[OK]   %s already patched" % name)
            continue
        if OLD not in text:
            print("[WARN] %s: expected BASE line not found, check manually" % name)
            continue
        text = text.replace(OLD, NEW, 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print("[FIX]  %s patched for MG4_BASE" % name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
#（注：内容由AI生成）
