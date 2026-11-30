# -*- coding: utf-8 -*-
"""
MG4 车机应用注入 · 图形控制台（gui.py）

放在仓库根目录（与 proxy_server.py / store_rules.json / pki / apk 同级）。
本文件既是 GUI，也可用参数自调用成无界面子进程：
    MG4-Injector-Console.exe --mode proxy      启动拦截代理
    MG4-Injector-Console.exe --mode selftest   运行 53 项端到端自检
"""

import os
import sys
import json
import queue
import shutil
import threading
import subprocess

# ===================== 路径与无界面分派 =====================

def app_dir():
    """exe 或源码所在目录 —— pki / apk / store_rules.json 都在这里。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _patch_upstream_dns(pm):
    """替换 proxy_server.dns_resolve：先系统解析器，再多个公共 DNS 兜底。

    原因：proxy_server 把回源 DNS 写死成 223.5.5.5，很多网络（校园网、运营商
    专线、开了 13 端口的家宽）把 UDP 53 出站封了，于是所有回源请求都
    `DNS resolve failed ... timed out`，车机商店直接「网络异常」。
    这里改成：系统解析器（走本机网络实际可用的 DNS）优先 → 再依次试公共 DNS。
    """
    import socket

    orig = pm.dns_resolve
    hijack_hints = ("192.168.137.", "127.0.0.1", "0.0.0.0", "169.254.")
    candidates = ("223.5.5.5", "119.29.29.29", "114.114.114.114", "180.76.76.76")

    def patched(hostname, timeout=5.0):
        last = None
        # 1) 系统解析器：Windows 会用它实际可用的 DNS，最稳
        if os.environ.get("MG4_DNS_SYSTEM", "1") != "0":
            try:
                for item in socket.getaddrinfo(hostname, 443,
                                               socket.AF_INET,
                                               socket.SOCK_STREAM):
                    ip = item[4][0]
                    # 跳过 hosts 劫持出来的网关地址，避免自己解析到自己
                    if not ip.startswith(hijack_hints):
                        pm.log("回源 DNS: 系统解析器 -> %s = %s" % (hostname, ip))
                        return ip
            except Exception as e:
                last = e
        # 2) 公共 DNS 逐个兜底
        for srv in candidates:
            try:
                pm.UPSTREAM_DNS = srv
                ip = orig(hostname, timeout)
                pm.log("回源 DNS: %s -> %s = %s" % (srv, hostname, ip))
                return ip
            except Exception as e:
                last = e
        raise OSError("DNS resolve failed for %s: %s" % (hostname, last))

    pm.dns_resolve = patched
    pm.log("回源 DNS: 已启用多路回退（系统解析器 + 4 个公共 DNS）", "INFO")


def _patch_debug_dump(pm):
    """把代理解析到的每个 JSON 响应体落盘到 debug/，用于查真实字段路径。

    排查「patch 未命中」时用：跑一次商店详情页，就能看到服务端返回的
    完整结构（appName / appActualSize 到底在哪一层、还带了哪些 md5/size 校验字段）。
    """
    if os.environ.get("MG4_DEBUG_JSON", "1") == "0":
        return
    dump_dir = os.path.join(app_dir(), "debug")
    try:
        os.makedirs(dump_dir, exist_ok=True)
    except OSError:
        return

    real = pm.json
    state = {"n": 0}
    lock = threading.Lock()

    def walk(o, prefix=""):
        if isinstance(o, dict):
            for k, v in o.items():
                yield from walk(v, "%s.%s" % (prefix, k) if prefix else str(k))
        elif isinstance(o, list):
            for i, v in enumerate(o):
                yield from walk(v, "%s[%d]" % (prefix, i))
        else:
            yield prefix, o

    class _JsonProxy(object):
        def loads(self, s, *a, **k):
            obj = real.loads(s, *a, **k)
            try:
                if len(s) > 3000000:
                    return obj
                with lock:
                    state["n"] += 1
                    n = state["n"]
                    name = "resp_%03d.json" % n
                    with open(os.path.join(dump_dir, name), "w", encoding="utf-8") as f:
                        json.dump(obj, f, ensure_ascii=False, indent=2)
                    with open(os.path.join(dump_dir, "paths.txt"), "a", encoding="utf-8") as f:
                        f.write("# %s\n" % name)
                        for p, v in walk(obj):
                            t = str(v)
                            if len(t) < 160:
                                f.write("%s = %r\n" % (p, v))
                        f.write("\n")
                    pm.log("调试: 已落盘 debug/%s" % name)
            except Exception:
                pass
            return obj

        def __getattr__(self, name):
            return getattr(real, name)

    pm.json = _JsonProxy()
    pm.log("调试: JSON 抓取已开启 -> %s" % dump_dir, "INFO")


def _headless(mode):
    base = app_dir()
    os.environ["MG4_BASE"] = base          # 让 proxy_server / selftest 用真实目录
    os.environ["PYTHONUTF8"] = "1"
    os.chdir(base)
    if base not in sys.path:
        sys.path.insert(0, base)

    if not os.path.exists(os.path.join(base, "store_rules.json")):
        print("[ERROR] 在 %s 下找不到 store_rules.json。" % base, flush=True)
        print("[ERROR] 请把 exe 放到仓库根目录（与 pki/、apk/、store_rules.json 同级）。",
              flush=True)
        sys.exit(3)

    try:
        if mode == "proxy":
            import proxy_server
            _patch_upstream_dns(proxy_server)
            _patch_debug_dump(proxy_server)
            proxy_server.main()
        elif mode == "selftest":
            import selftest
            sys.exit(selftest.main())
        else:
            print("未知模式: %s" % mode, flush=True)
            sys.exit(2)
    except SystemExit:
        raise
    except Exception as e:
        print("[ERROR] %s 运行异常: %s: %s" % (mode, type(e).__name__, e), flush=True)
        sys.exit(1)


if "--mode" in sys.argv:
    idx = sys.argv.index("--mode")
    _headless(sys.argv[idx + 1] if len(sys.argv) > idx + 1 else "proxy")
    sys.exit(0)


# ===================== GUI =====================

import tkinter as tk
from tkinter import filedialog, messagebox

BASE = app_dir()
RULES_PATH = os.path.join(BASE, "store_rules.json")
APK_DIR = os.path.join(BASE, "apk")
LOG_PATH = os.path.join(BASE, "proxy.log")

C = {
    "bg":       "#0b0f1a",
    "panel":    "#141a28",
    "panel2":   "#1a2233",
    "border":   "#222c42",
    "text":     "#e7ecf6",
    "muted":    "#8a97b0",
    "accent":   "#5b8cff",
    "accent2":  "#7ba3ff",
    "green":    "#2fd07a",
    "amber":    "#f2b23f",
    "red":      "#f0575c",
    "log":      "#0d121d",
}

UI_FONT = ("Microsoft YaHei UI", 10)
UI_FONT_S = ("Microsoft YaHei UI", 9)
UI_FONT_B = ("Microsoft YaHei UI", 10, "bold")
TITLE_FONT = ("Microsoft YaHei UI", 19, "bold")
SUB_FONT = ("Microsoft YaHei UI", 9)
MONO_FONT = ("Consolas", 9)


def is_admin():
    try:
        return ctypes_windll_IsUserAnAdmin()
    except Exception:
        return False


def ctypes_windll_IsUserAnAdmin():
    import ctypes
    return ctypes.windll.shell32.IsUserAnAdmin() != 0


def human_size(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%.0f %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024.0


def load_rules():
    try:
        with open(RULES_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


class FlatButton(tk.Button):
    """扁平按钮，带 hover 效果。kind: primary / ghost / danger / success"""

    PALETTE = {
        "primary": ("#2a3f6b", "#5b8cff"),
        "ghost":   ("#1c2537", "#2a3852"),
        "danger":  ("#3a1f27", "#f0575c"),
        "success": ("#123a26", "#2fd07a"),
        "ghost2":  ("#1c2537", "#334260"),
    }

    def __init__(self, master, text, command, kind="ghost2", width=None, **kw):
        bg, hov = self.PALETTE.get(kind, self.PALETTE["ghost2"])
        fg = C["accent2"] if kind == "primary" else (
            C["red"] if kind == "danger" else (
                C["green"] if kind == "success" else C["text"]))
        super().__init__(
            master, text=text, command=command, bd=0, relief="flat",
            bg=bg, fg=fg, activebackground=hov,
            activeforeground="#ffffff", font=UI_FONT_S,
            cursor="hand2", padx=13, pady=7, width=width, **kw)
        self._bg, self._hov = bg, hov
        self.bind("<Enter>", lambda e: self.config(bg=self._hov))
        self.bind("<Leave>", lambda e: self.config(bg=self._bg))


class Card(tk.Frame):
    """左侧带强调色竖条的分区卡片"""

    def __init__(self, master, index, title, desc=""):
        super().__init__(master, bg=C["panel"], highlightthickness=1,
                         highlightbackground=C["border"], highlightcolor=C["border"])
        bar = tk.Frame(self, bg=C["accent"], width=3)
        bar.pack(side="left", fill="y")

        body = tk.Frame(self, bg=C["panel"])
        body.pack(side="left", fill="both", expand=True, padx=14, pady=11)

        head = tk.Frame(body, bg=C["panel"])
        head.pack(fill="x")
        tk.Label(head, text=index, bg=C["accent"], fg="#0b0f1a",
                 font=("Consolas", 9, "bold"), padx=6, pady=1).pack(side="left")
        tk.Label(head, text=title, bg=C["panel"], fg=C["text"],
                 font=UI_FONT_B).pack(side="left", padx=8)
        if desc:
            tk.Label(body, text=desc, bg=C["panel"], fg=C["muted"],
                     font=UI_FONT_S, justify="left", anchor="w",
                     wraplength=330).pack(fill="x", pady=(5, 0))

        self.body = body
        tk.Frame(body, bg=C["panel"], height=8).pack()

    def row(self):
        f = tk.Frame(self.body, bg=C["panel"])
        f.pack(fill="x", pady=(0, 6))
        return f


class App:
    def __init__(self):
        self.win = tk.Tk()
        self.win.title("MG4 车机应用注入 · 控制台")
        self.win.configure(bg=C["bg"])
        self.win.geometry("1120x740")
        self.win.minsize(980, 660)

        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        self.logq = queue.Queue()
        self.proc = None          # 当前代理进程
        self.task_proc = None     # 当前一次性任务进程
        self.proxy_running = False

        self._build()
        self.win.after(80, self._drain)
        self.win.after(900, self._tick)
        self.refresh_rules()
        self.log("控制台就绪，工作目录：%s" % BASE, "head")

    # ---------- 布局 ----------
    def _build(self):
        root = tk.Frame(self.win, bg=C["bg"])
        root.pack(fill="both", expand=True, padx=18, pady=16)

        # 头部
        header = tk.Frame(root, bg=C["bg"])
        header.pack(fill="x")
        left = tk.Frame(header, bg=C["bg"])
        left.pack(side="left", anchor="w")
        tk.Label(left, text="MG4 车机应用注入", bg=C["bg"], fg=C["text"],
                 font=TITLE_FONT).pack(anchor="w")
        tk.Label(left, text="本地热点 · 应用商店详情改写与 APK 直投", bg=C["bg"],
                 fg=C["muted"], font=SUB_FONT).pack(anchor="w", pady=(3, 0))

        right = tk.Frame(header, bg=C["bg"])
        right.pack(side="right", anchor="e")
        self.pill = tk.Label(right, text="  ●  代理未启动  ", bg=C["panel2"],
                             fg=C["muted"], font=UI_FONT_S, padx=10, pady=5)
        self.pill.pack(side="right")
        self.admin_lbl = tk.Label(right, text="", bg=C["bg"], fg=C["muted"],
                                  font=UI_FONT_S)
        self.admin_lbl.pack(side="right", padx=(0, 12))

        div = tk.Frame(root, bg=C["accent"], height=2)
        div.pack(fill="x", pady=(14, 14))

        # 主体：左控制区 / 右日志
        main = tk.Frame(root, bg=C["bg"])
        main.pack(fill="both", expand=True)

        leftwrap = tk.Frame(main, bg=C["bg"], width=430)
        leftwrap.pack(side="left", fill="y")
        leftwrap.pack_propagate(False)

        # ① 环境准备
        c1 = Card(leftwrap, "1", "环境准备",
                  "写入 hosts 与 443 入站防火墙规则（需管理员）。")
        c1.pack(fill="x", pady=(0, 10))
        r = c1.row()
        FlatButton(r, "一键准备", lambda: self.run_setup(["-All"]), "primary").pack(side="left")
        FlatButton(r, "仅 hosts", lambda: self.run_setup(["-Hosts"])).pack(side="left", padx=6)
        FlatButton(r, "还原 hosts", lambda: self.run_setup(["-Restore"]), "danger").pack(side="left")

        # ② APK 与规则
        c2 = Card(leftwrap, "2", "APK 与替换规则",
                  "选择要投递的 APK，自动同步 store_rules.json 的大小与字段。")
        c2.pack(fill="x", pady=(0, 10))
        self.info_lbl = tk.Label(c2.body, text="", bg=C["panel"], fg=C["muted"],
                                 font=UI_FONT_S, justify="left", anchor="w",
                                 wraplength=340)
        self.info_lbl.pack(fill="x")
        tk.Frame(c2.body, bg=C["panel"], height=6).pack()
        r2 = c2.row()
        FlatButton(r2, "选择 APK", self.pick_apk, "primary").pack(side="left")
        FlatButton(r2, "编辑规则", self.edit_rules).pack(side="left", padx=6)
        FlatButton(r2, "APK 目录", self.open_apk_dir).pack(side="left")

        # ③ 启动代理
        c3 = Card(leftwrap, "3", "启动注入代理",
                  "监听 192.168.137.1:443，车机连热点后即可命中规则。")
        c3.pack(fill="x", pady=(0, 10))
        r3 = c3.row()
        self.btn_start = FlatButton(r3, "启动代理", self.start_proxy, "success")
        self.btn_start.pack(side="left")
        self.btn_stop = FlatButton(r3, "停止代理", self.stop_proxy, "danger")
        self.btn_stop.pack(side="left", padx=6)

        # ④ 自检
        c4 = Card(leftwrap, "4", "端到端自检",
                  "代理运行时执行 53 项校验（需 APK 就位、上游可达）。")
        c4.pack(fill="x")
        r4 = c4.row()
        FlatButton(r4, "运行自检", self.run_selftest, "primary").pack(side="left")
        FlatButton(r4, "打开日志", self.open_log).pack(side="left", padx=6)

        # 右侧日志
        rightwrap = tk.Frame(main, bg=C["panel"], highlightthickness=1,
                             highlightbackground=C["border"])
        rightwrap.pack(side="left", fill="both", expand=True, padx=(14, 0))
        bar = tk.Frame(rightwrap, bg=C["panel2"])
        bar.pack(fill="x")
        tk.Label(bar, text="运行日志", bg=C["panel2"], fg=C["text"],
                 font=UI_FONT_B, padx=12, pady=7).pack(side="left")
        FlatButton(bar, "清空", self.clear_log, "ghost").pack(side="right", padx=8, pady=4)

        txtwrap = tk.Frame(rightwrap, bg=C["log"])
        txtwrap.pack(fill="both", expand=True)
        self.logbox = tk.Text(txtwrap, bg=C["log"], fg=C["text"], bd=0,
                              font=MONO_FONT, wrap="word", padx=12, pady=10,
                              insertbackground=C["accent"], state="disabled")
        sb = tk.Scrollbar(txtwrap, command=self.logbox.yview, bd=0,
                          troughcolor=C["log"], bg=C["panel2"],
                          activebackground=C["accent"], width=10)
        self.logbox.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.logbox.pack(side="left", fill="both", expand=True)
        self.logbox.tag_configure("info", foreground="#c9d3e6")
        self.logbox.tag_configure("ok", foreground=C["green"])
        self.logbox.tag_configure("warn", foreground=C["amber"])
        self.logbox.tag_configure("err", foreground=C["red"])
        self.logbox.tag_configure("head", foreground=C["accent2"],
                                  font=("Consolas", 9, "bold"))
        self.logbox.tag_configure("dim", foreground=C["muted"])

        # 底栏
        foot = tk.Frame(root, bg=C["bg"])
        foot.pack(fill="x", pady=(12, 0))
        tk.Label(foot, text="仅限本人车辆与设备，在自建热点内使用；切勿用于他人设备。",
                 bg=C["bg"], fg=C["muted"], font=UI_FONT_S).pack(side="left")
        self.foot_btn = FlatButton(foot, "以管理员身份重启", self.relaunch_admin, "ghost")
        self.foot_btn.pack(side="right")

        self.update_admin_ui()

    # ---------- 通用 ----------
    def log(self, msg, tag="info"):
        self.logq.put((msg, tag))

    def _drain(self):
        try:
            while True:
                msg, tag = self.logq.get_nowait()
                self.logbox.configure(state="normal")
                self.logbox.insert("end", msg.rstrip() + "\n", tag)
                self.logbox.see("end")
                self.logbox.configure(state="disabled")
        except queue.Empty:
            pass
        self.win.after(80, self._drain)

    def clear_log(self):
        self.logbox.configure(state="normal")
        self.logbox.delete("1.0", "end")
        self.logbox.configure(state="disabled")

    def _classify(self, line):
        up = line.upper()
        if "[ERROR]" in up or "FAIL" in up or "失败" in line or "异常" in line:
            return "err"
        if "[WARN]" in up or "WARNING" in up:
            return "warn"
        if line.startswith("[") and "[INFO]" in line:
            return "info"
        if "通过" in line or "[OK]" in up or "PASS" in up:
            return "ok"
        return "info"

    def _self_cmd(self, mode):
        if getattr(sys, "frozen", False):
            return [sys.executable, "--mode", mode]
        return [sys.executable, os.path.abspath(__file__), "--mode", mode]

    def _spawn(self, cmd, header, extra_env=None):
        env = dict(os.environ)
        env["MG4_BASE"] = BASE
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if extra_env:
            env.update(extra_env)
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.log("—" * 52, "dim")
        self.log(header, "head")
        p = subprocess.Popen(cmd, cwd=BASE, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, bufsize=1, text=True,
                             encoding="utf-8", errors="replace",
                             creationflags=flags)

        def pump():
            try:
                for line in p.stdout:
                    self.log(line, self._classify(line))
            except Exception as e:
                self.log("读取输出失败: %s" % e, "err")
            finally:
                p.wait()
                self.log("进程结束，返回码 %s" % p.returncode,
                         "ok" if p.returncode == 0 else "warn")
                if p is self.task_proc:
                    self.task_proc = None
        threading.Thread(target=pump, daemon=True).start()
        return p

    # ---------- 环境 ----------
    def update_admin_ui(self):
        if is_admin():
            self.admin_lbl.config(text="●  管理员权限", fg=C["green"])
            self.foot_btn.pack_forget()
        else:
            self.admin_lbl.config(text="●  普通权限", fg=C["amber"])
            self.foot_btn.pack(side="right")
            self.foot_btn.pack_configure()

    def relaunch_admin(self):
        try:
            import ctypes
            if getattr(sys, "frozen", False):
                params = ""
            else:
                params = '"%s"' % os.path.abspath(__file__)
            rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, params, None, 1)
            if rc > 32:
                self.win.after(300, self.win.destroy)
        except Exception as e:
            messagebox.showerror("提权失败", "无法以管理员身份重启：\n%s" % e)

    def run_setup(self, args):
        if self.task_proc and self.task_proc.poll() is None:
            self.log("已有任务在运行，请等待结束。", "warn")
            return
        ps = os.path.join(BASE, "setup.ps1")
        if not os.path.exists(ps):
            self.log("找不到 setup.ps1，请确认 exe 与仓库文件在同一目录。", "err")
            return
        if not is_admin():
            self.log("当前非管理员，写入 hosts / 防火墙会失败。", "warn")

        try:
            tmp = self._prepare_ps1(ps)
        except Exception as e:
            self.log("准备脚本失败：%s" % e, "err")
            return

        flags = " ".join(args)
        ps_cmd = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                  "& $env:MG4_PS1_TMP %s; exit 0") % flags
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-Command", ps_cmd]
        self.task_proc = self._spawn(cmd, "执行 setup.ps1 %s" % flags,
                                     {"MG4_PS1_TMP": tmp})

    def _prepare_ps1(self, ps_path):
        """给 setup.ps1 打两个运行时补丁，避开 PowerShell 5.1 的两个坑：

        1) 编码：原文件是 UTF-8 无 BOM，5.1 会按 GBK 读 → 中文乱码 + 解析报错
           （MissingArrayIndexExpression）。这里转成 UTF-8 with BOM 的临时文件。
        2) 类型：`$fixed.AddRange($block)` 中 $block 是 Object[]，
           List[string].AddRange 无法隐式转换 → 改成逐个 Add。
        """
        import tempfile
        with open(ps_path, "r", encoding="utf-8") as f:
            text = f.read()

        patches = [
            # 1) List[string].AddRange(Object[]) 类型转换失败
            ("$fixed.AddRange($block)",
             "foreach ($b in $block) { $fixed.Add([string]$b) }"),
            # 2) 体检里直接调 openssl，机器没装 openssl 时在 Stop 模式下会中断
            (r"$exp = & openssl x509 -in pki\chain.pem -noout -enddate 2>$null",
             r"$exp = $null; if (Get-Command openssl -ErrorAction SilentlyContinue) "
             r"{ $exp = & openssl x509 -in pki\chain.pem -noout -enddate }"),
        ]
        applied = 0
        for old, new in patches:
            if old in text:
                text = text.replace(old, new, 1)
                applied += 1
        if applied == 0:
            self.log("[提示] 未匹配到任何补丁点，脚本可能已更新，按原样执行。", "warn")
        else:
            self.log("[提示] setup.ps1 运行时补丁 %d 处已应用。" % applied, "dim")

        tmp = os.path.join(tempfile.gettempdir(), "mg4_setup_%d.ps1" % os.getpid())
        with open(tmp, "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(text)
        return tmp

    # ---------- 规则 ----------
    def refresh_rules(self):
        rules = load_rules()
        if not rules:
            self.info_lbl.config(
                text="未读取到 store_rules.json，请确认文件与程序同目录。",
                fg=C["red"])
            return
        apk = rules.get("apk_path", "")
        apk_abs = apk if os.path.isabs(apk) else os.path.join(BASE, apk)
        exists = os.path.exists(apk_abs)
        real = os.path.getsize(apk_abs) if exists else 0
        size = rules.get("apk_size", 0)
        name, pkg = "—", "—"
        for p in rules.get("patch", []):
            s = p.get("set", {})
            name = s.get("data.appName", name)
            pkg = s.get("data.appPackage", pkg)
        txt = ("应用名：%s\n包名：%s\nAPK：%s（%s）\n规则体积：%s / 实际：%s"
               % (name, pkg, apk or "—",
                  "存在" if exists else "缺失",
                  human_size(size), human_size(real) if exists else "—"))
        color = C["muted"]
        if not exists:
            color = C["amber"]
        elif size and real != size:
            color = C["amber"]
            txt += "\n⚠ 规则体积与实际不一致，建议重新选择 APK"
        self.info_lbl.config(text=txt, fg=color)

    def pick_apk(self):
        path = filedialog.askopenfilename(
            title="选择要投递的 APK",
            filetypes=[("Android 安装包", "*.apk"), ("所有文件", "*.*")])
        if not path:
            return
        if not path.lower().endswith(".apk"):
            if not messagebox.askyesno("确认", "所选文件不是 .apk，仍要继续？"):
                return
        rules = load_rules() or {}
        cur_name, cur_pkg = "", ""
        for p in rules.get("patch", []):
            s = p.get("set", {})
            cur_name = s.get("data.appName", cur_name)
            cur_pkg = s.get("data.appPackage", cur_pkg)
        dlg = ApkDialog(self.win, cur_name or "自定义应用", cur_pkg or "com.example.app")
        self.win.wait_window(dlg.top)
        if not dlg.ok:
            return
        try:
            size, rel = self.apply_apk(path, dlg.name, dlg.pkg)
        except Exception as e:
            messagebox.showerror("写入规则失败", str(e))
            return
        self.log("已更新 APK：%s（%s）→ %s" % (rel, human_size(size), dlg.name), "ok")
        self.refresh_rules()

    def apply_apk(self, src, app_name, app_pkg):
        os.makedirs(APK_DIR, exist_ok=True)
        with open(src, "rb") as f:
            magic = f.read(4)
        if magic != b"PK\x03\x04":
            raise RuntimeError("不是有效的 APK/ZIP（文件头不是 PK\\x03\\x04）")
        dst = os.path.join(APK_DIR, os.path.basename(src))
        if os.path.abspath(src) != os.path.abspath(dst):
            shutil.copy2(src, dst)
        size = os.path.getsize(dst)
        rel = os.path.relpath(dst, BASE).replace("\\", "/")

        rules = load_rules()
        if rules is None:
            raise RuntimeError("找不到 store_rules.json")
        rules["apk_path"] = rel
        rules["apk_size"] = size
        for s in rules.get("serve", []):
            s["file"] = rel
        patches = rules.get("patch", [])
        if patches:
            st = patches[0].get("set", {})
            st["data.appName"] = app_name
            st["data.appPackage"] = app_pkg
            st["data.appActualSize"] = str(size // 1024)
            st["data.appDisplaySize"] = "%dM" % (size // 1048576)
            patches[0]["set"] = st
        with open(RULES_PATH, "w", encoding="utf-8") as f:
            json.dump(rules, f, ensure_ascii=False, indent=2)
        return size, rel

    def edit_rules(self):
        if not os.path.exists(RULES_PATH):
            messagebox.showwarning("提示", "store_rules.json 不存在")
            return
        try:
            os.startfile(RULES_PATH)
            self.log("已在默认编辑器打开 store_rules.json，改完点『刷新』。", "info")
        except Exception as e:
            self.log("打开失败：%s" % e, "err")

    def open_apk_dir(self):
        os.makedirs(APK_DIR, exist_ok=True)
        os.startfile(APK_DIR)

    # ---------- 代理 ----------
    def start_proxy(self):
        if self.proc and self.proc.poll() is None:
            self.log("代理已在运行。", "warn")
            return
        if not os.path.exists(os.path.join(BASE, "pki", "chain.pem")):
            self.log("缺少 pki/chain.pem，无法启动（证书文件必须与程序同目录）。", "err")
            return
        if not os.path.exists(RULES_PATH):
            self.log("缺少 store_rules.json。", "err")
            return
        self.proc = self._spawn(self._self_cmd("proxy"), "启动代理 192.168.137.1:443")
        self.proxy_running = True

        def watch():
            self.proc.wait()
            self.proxy_running = False
        threading.Thread(target=watch, daemon=True).start()

    def stop_proxy(self):
        if not (self.proc and self.proc.poll() is None):
            self.log("代理未在运行。", "warn")
            return
        try:
            self.proc.terminate()
            self.log("已发送停止信号。", "warn")
        except Exception as e:
            self.log("停止失败：%s" % e, "err")

    def run_selftest(self):
        if self.task_proc and self.task_proc.poll() is None:
            self.log("已有任务在运行。", "warn")
            return
        if not (self.proc and self.proc.poll() is None):
            self.log("代理未运行，自检会大量超时 —— 建议先启动代理。", "warn")
        self.task_proc = self._spawn(self._self_cmd("selftest"), "运行 selftest.py")

    def open_log(self):
        if os.path.exists(LOG_PATH):
            os.startfile(LOG_PATH)
        else:
            self.log("还没有 proxy.log。", "warn")

    def _tick(self):
        if self.proxy_running and self.proc and self.proc.poll() is None:
            self.pill.config(text="  ●  代理运行中  ", fg=C["green"], bg="#123a26")
        else:
            self.pill.config(text="  ●  代理未启动  ", fg=C["muted"], bg=C["panel2"])
        self.update_admin_ui()
        self.win.after(1200, self._tick)

    def run(self):
        self.win.mainloop()


class ApkDialog:
    """填写应用名 / 包名的小窗口"""

    def __init__(self, parent, name, pkg):
        self.ok = False
        self.top = tk.Toplevel(parent, bg=C["panel"])
        self.top.title("应用信息")
        self.top.geometry("420x210")
        self.top.resizable(False, False)
        self.top.transient(parent)
        self.top.grab_set()

        tk.Label(self.top, text="车机上显示的应用名称与包名",
                 bg=C["panel"], fg=C["text"], font=UI_FONT_B).pack(
            anchor="w", padx=20, pady=(18, 12))

        f1 = tk.Frame(self.top, bg=C["panel"])
        f1.pack(fill="x", padx=20, pady=(0, 10))
        tk.Label(f1, text="应用名", bg=C["panel"], fg=C["muted"],
                 font=UI_FONT_S, width=7, anchor="w").pack(side="left")
        self.e1 = tk.Entry(f1, bg=C["panel2"], fg=C["text"], bd=0,
                           insertbackground=C["accent"], font=UI_FONT)
        self.e1.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 2))
        self.e1.insert(0, name)

        f2 = tk.Frame(self.top, bg=C["panel"])
        f2.pack(fill="x", padx=20, pady=(0, 14))
        tk.Label(f2, text="包名", bg=C["panel"], fg=C["muted"],
                 font=UI_FONT_S, width=7, anchor="w").pack(side="left")
        self.e2 = tk.Entry(f2, bg=C["panel2"], fg=C["text"], bd=0,
                           insertbackground=C["accent"], font=UI_FONT)
        self.e2.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 2))
        self.e2.insert(0, pkg)

        btns = tk.Frame(self.top, bg=C["panel"])
        btns.pack(fill="x", padx=20)
        FlatButton(btns, "取消", self._cancel, "ghost").pack(side="right")
        FlatButton(btns, "应用", self._ok, "primary").pack(side="right", padx=8)

    def _ok(self):
        self.name = self.e1.get().strip() or "自定义应用"
        self.pkg = self.e2.get().strip() or "com.example.app"
        self.ok = True
        self.top.destroy()

    def _cancel(self):
        self.top.destroy()


if __name__ == "__main__":
    App().run()
