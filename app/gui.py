# -*- coding: utf-8 -*-
"""
微信步数助手 v1.0
流程化桌面程序：登录 Zepp 账号 -> 检查设备 -> 提交步数 -> 提示微信查看位置
底层协议参考开源项目 mimotion(TonyJiangWJ) 与 stepwong(redgreat)
"""
import os
import sys
import json
import time
import queue
import random
import string
import ctypes
import subprocess
import threading
import traceback
import hashlib
import datetime
import webbrowser
import tkinter as tk
from tkinter import ttk, messagebox

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
BASE_DIR = os.path.dirname(APP_DIR)
GUARD_VBS = os.path.join(BASE_DIR, "启动守护.vbs")
GUARD_LOCK = os.path.join(BASE_DIR, "state", "guard.lock")
sys.path.insert(0, APP_DIR)


def guard_alive():
    """判断定时守护是否还活着（心跳锁 + PID 探活）"""
    try:
        return store.guard_running()
    except Exception:
        return False


def ensure_guard():
    """只报告守护状态，不再自动拉起（用户要求：不强制拉起、不开机自启）"""
    return guard_alive()

import requests
import util.zepp_helper as zh
import store

UA = "MiFit6.14.0 (M2007J1SC; Android 12; Density/2.75)"
NODES = ["https://api-mifit-cn.huami.com",
         "https://api-mifit-cn2.huami.com",
         "https://api-mifit-cn3.zepp.com"]
YANWAN = "https://bs.yanwan.store/run4/"


def now():
    return datetime.datetime.now().strftime("%H:%M:%S")


class ZeppFlow:
    """把整个流程封装成可被 GUI / 命令行复用的方法"""

    def __init__(self, user, password, log=None):
        self.user = (user or "").strip()
        self.password = (password or "").strip()
        self.log = log or (lambda m: None)
        self.app_token = None
        self.user_id = None
        self.device_id = None
        self.device_name = ""

    # ---------- 1. 登录 ----------
    def login(self):
        u = self.user
        if not u or not self.password:
            raise RuntimeError("请先填写账号和密码")
        account = u if u.startswith("+86") or "@" in u else "+86" + u
        is_phone = account.startswith("+86")
        self.log("正在登录 Zepp 账号（%s）…" % ("手机号" if is_phone else "邮箱"))
        at, msg = zh.login_access_token(account, self.password)
        if not at:
            raise RuntimeError("登录失败：%s\n（密码错误，或账号需先在 Zepp Life App 里注册/改密）" % (msg or "未知原因"))
        dev_id = "".join(random.choices(string.ascii_uppercase + string.digits, k=16))
        lt, app_token, uid, msg2 = zh.grant_login_tokens(at, dev_id, is_phone)
        if not app_token:
            raise RuntimeError("换取 app_token 失败：%s" % (msg2 or "未知原因"))
        self.app_token, self.user_id = app_token, str(uid)
        self.log("登录成功，用户ID %s（%s注册）" % (self.user_id, "手机号" if is_phone else "邮箱"))
        return self.user_id

    # ---------- 2. 检查资料完整度 ----------
    def profile_check(self):
        try:
            r = requests.get(f"{NODES[0]}/huami.health.getUserInfo.json",
                             headers={"apptoken": self.app_token, "User-Agent": UA},
                             params={"userid": self.user_id, "app_name": "com.xiaomi.hm.health",
                                     "app_version": "6.14.0", "app_platform": "android_phone",
                                     "country": "CN", "device_id": "x", "device_model": "phone",
                                     "grant_type": "access_token", "third_name": "email",
                                     "lang": "zh_CN", "source": "com.xiaomi.hm.health:6.14.0:50818",
                                     "timezone": "Asia/Shanghai", "v": "2.0"}, timeout=10).json()
            d = r.get("data", {}) or {}
            hv = [k for k in ("height", "weight", "gender", "birthday") if d.get(k)]
            empt = [k for k in ("height", "weight") if not d.get(k)]
            if empt:
                self.log("⚠ 账号资料不完整（缺 %s）→ 微信有可能收不到数据，建议在 Zepp Life App「我的-个人信息」里填全"
                         % ",".join(empt))
            else:
                self.log("账号资料已填全（%s）" % ",".join(hv))
        except Exception as e:
            self.log("（资料检查跳过：%s）" % e)

    # ---------- 3. 查设备 ----------
    def list_devices(self):
        h = {"apptoken": self.app_token, "User-Agent": UA}
        for node in NODES:
            for q in ("?enable=true", ""):
                try:
                    r = requests.get(f"{node}/users/{self.user_id}/devices{q}", headers=h, timeout=10)
                    if r.status_code != 200:
                        continue
                    items = (r.json() or {}).get("items", []) or []
                    if items:
                        return items
                except Exception:
                    continue
        return []

    def pick_device(self, items=None):
        items = items if items is not None else self.list_devices()
        good = [i for i in items if i.get("applicationTime") and str(i.get("deviceId", "")).startswith("DA")]
        if not good:
            return None
        good.sort(key=lambda i: (i.get("activeStatus") == 1, i.get("priority")), reverse=True)
        d = good[0]
        self.device_id = d.get("deviceId")
        self.device_name = d.get("displayName") or "未知设备"
        self.log("账号已绑定设备：%s（%s，来源 %s）" % (self.device_name, self.device_id, d.get("deviceSource")))
        return self.device_id

    def register_virtual_device(self):
        """给从未绑过手环的账号挂一台虚拟手环（等价于 yanwan 网站做的事）"""
        did = "DA" + hashlib.md5(self.user_id.encode()).hexdigest()[:14].upper()
        mac = ":".join(did[i:i + 2] for i in range(2, 14, 2))
        body = {"deviceId": did, "macAddress": mac, "deviceType": 0, "deviceSource": 24,
                "displayName": "小米手环 2", "bindingStatus": 1, "activeStatus": 1,
                "priority": "1", "sort": -1, "additionalInfo": "{\"priority\":\"1\"}",
                "applicationTime": int(datetime.datetime.now().timestamp()),
                "lastStatusUpdateTime": int(datetime.datetime.now().timestamp())}
        h = {"apptoken": self.app_token, "User-Agent": UA, "Content-Type": "application/json"}
        for node in NODES:
            try:
                r = requests.post(f"{node}/users/{self.user_id}/devices", headers=h,
                                  data=json.dumps(body), timeout=12)
                if r.status_code in (200, 201) and '"deviceId"' in r.text.replace(" ", ""):
                    got = did
                    try:
                        got = (r.json() or {}).get("deviceId") or did
                    except Exception:
                        pass
                    self.device_id, self.device_name = got, "小米手环 2（虚拟）"
                    self.log("已为你挂载虚拟手环：%s" % got)
                    return got
                self.log("（节点 %s 挂载返回 %s：%s）" % (node, r.status_code, r.text[:120]))
            except Exception as e:
                self.log("（节点 %s 挂载异常：%s）" % (node, e))
        return None

    # ---------- 4. 提交步数 ----------
    def submit(self, step):
        step = int(step)
        if not (1 <= step <= 98800):
            raise RuntimeError("步数需在 1~98800 之间（微信上限）")
        ok, msg = zh.post_fake_brand_data(str(step), self.app_token, self.user_id,
                                          device_id=self.device_id)
        if ok:
            self.log("✅ 已提交 %d 步（服务器返回 success）" % step)
        else:
            self.log("❌ 提交失败：%s" % msg)
        return ok

    # ---------- 全流程 ----------
    def run_all(self, step=None, min_step=15000, max_step=25000):
        self.login()
        self.profile_check()
        items = self.list_devices()
        if not self.pick_device(items):
            self.log("没查到已绑定设备 → 尝试自动挂载虚拟手环")
            if not self.register_virtual_device():
                raise RuntimeError("自动挂载失败。请用手机浏览器打开 %s 跑一次同步（它会帮你绑虚拟设备），再回来点一次。" % YANWAN)
        if step is None:
            step = random.randint(int(min_step), int(max_step))
            self.log("本次随机步数：%d" % step)
        return self.submit(step)


# ============================ GUI ============================
GREEN = "#07c160"
DARKGREEN = "#04994b"
BG = "#f4f5f7"
CARD = "#ffffff"
GREY = "#6b7280"
INK = "#111827"


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        root.title("微信步数助手")
        try:
            _ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
            if os.path.exists(_ico):
                root.iconbitmap(default=_ico)
        except Exception:
            pass
        W, H = 620, 480
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry("%dx%d+%d+%d" % (W, H, (sw - W) // 2, max(40, (sh - H) // 3)))
        root.minsize(580, 470)
        root.configure(bg=BG)
        try:
            root.tk.call("tk", "scaling", 1.25)
        except Exception:
            pass

        self.cfg = store.load_cfg()
        self.acc_i = self.cfg["current"]
        last = str(self.cfg.get("last_step") or "18888")
        self.var_step = tk.StringVar(master=root, value=last)

        # ---------- 顶栏 ----------
        top = tk.Frame(root, bg=CARD, height=54)
        top.pack(fill="x")
        top.pack_propagate(False)
        tk.Label(top, text="微信步数助手", font=("Microsoft YaHei UI", 15, "bold"),
                 bg=CARD, fg=INK).pack(side="left", padx=18)
        tk.Button(top, text="账号设置", relief="flat", bd=0, bg=CARD, fg="#2563eb",
                  activebackground=CARD, activeforeground="#1d4ed8", cursor="hand2",
                  font=("Microsoft YaHei UI", 9), command=self.toggle_acc).pack(side="right", padx=(0, 14))
        self.lbl_acc = tk.Label(top, text="", font=("Microsoft YaHei UI", 9), bg=CARD, fg=GREY)
        self.lbl_acc.pack(side="right", padx=(0, 10))

        # 账号面板（默认收起，支持多账号）
        self.acc = tk.Frame(root, bg="#e8eef7")
        inner = tk.Frame(self.acc, bg="#e8eef7")
        inner.pack(fill="x", padx=16, pady=8)

        # 第 1 行：账号下拉 + 新增/删除
        r1 = tk.Frame(inner, bg="#e8eef7")
        r1.pack(fill="x")
        tk.Label(r1, text="选择账号", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        self.cb_acc = ttk.Combobox(r1, state="readonly", width=26, font=("Microsoft YaHei UI", 9))
        self.cb_acc.pack(side="left", padx=(6, 10))
        self.cb_acc.bind("<<ComboboxSelected>>", self.on_pick_acc)
        tk.Button(r1, text="＋ 新增账号", relief="flat", bg="#2563eb", fg="white", cursor="hand2",
                  font=("Microsoft YaHei UI", 9), command=self.add_acc).pack(side="left", padx=(0, 6))
        tk.Button(r1, text="删除当前", relief="flat", bg="#e5e7eb", fg="#b91c1c", cursor="hand2",
                  font=("Microsoft YaHei UI", 9), command=self.del_acc).pack(side="left")

        # 第 2 行：名称 / 账号 / 密码 / 保存
        r2 = tk.Frame(inner, bg="#e8eef7")
        r2.pack(fill="x", pady=(8, 0))
        tk.Label(r2, text="备注", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        self.e_note = tk.Entry(r2, font=("Microsoft YaHei UI", 9), width=7, relief="flat")
        self.e_note.pack(side="left", padx=(4, 10))
        tk.Label(r2, text="账号", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        self.e_user = tk.Entry(r2, font=("Consolas", 10), width=14, relief="flat")
        self.e_user.pack(side="left", padx=(4, 10))
        tk.Label(r2, text="密码", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        self.e_pwd = tk.Entry(r2, font=("Consolas", 10), width=12, relief="flat", show="●")
        self.e_pwd.pack(side="left", padx=(4, 10))
        tk.Button(r2, text="保存账号", relief="flat", bg=GREEN, fg="white", cursor="hand2",
                  font=("Microsoft YaHei UI", 9), command=self.save_acc).pack(side="left")

        # 第 3 行：该账号的定时设置
        r3 = tk.Frame(inner, bg="#e8eef7")
        r3.pack(fill="x", pady=(8, 0))
        tk.Label(r3, text="每天", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        self.e_time = tk.Entry(r3, font=("Consolas", 10), width=6, relief="flat", justify="center")
        self.e_time.pack(side="left", padx=(4, 8))
        tk.Label(r3, text="自动刷", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        self.e_auto = tk.Entry(r3, font=("Consolas", 10), width=8, relief="flat", justify="center")
        self.e_auto.pack(side="left", padx=(4, 6))
        tk.Label(r3, text="步", font=("Microsoft YaHei UI", 9), bg="#e8eef7", fg=GREY).pack(side="left")
        tk.Button(r3, text="保存定时", relief="flat", bg="#e5e7eb", fg="#111827", cursor="hand2",
                  font=("Microsoft YaHei UI", 9), command=self.save_auto).pack(side="left", padx=(10, 0))

        # ---------- 主区 ----------
        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(16, 12))

        tk.Label(body, text="今天刷多少步？", font=("Microsoft YaHei UI", 11), bg=BG, fg="#374151").pack(anchor="w")

        mid = tk.Frame(body, bg=BG)
        mid.pack(pady=(8, 0))
        self.e_step = tk.Entry(mid, textvariable=self.var_step, justify="center",
                               font=("Consolas", 26, "bold"), width=8, relief="flat",
                               bg=CARD, fg=INK, insertbackground=INK,
                               highlightthickness=2, highlightbackground="#d8dce3",
                               highlightcolor=GREEN)
        self.e_step.pack(side="left", ipady=8)
        tk.Label(mid, text=" 步", font=("Microsoft YaHei UI", 11), bg=BG, fg="#374151").pack(side="left")

        pre = tk.Frame(body, bg=BG)
        pre.pack(pady=(12, 0))
        tk.Button(pre, text="−1000", width=6, relief="flat", bg="#e3e6eb", fg="#374151",
                  activebackground="#d5d9e0", cursor="hand2", font=("Microsoft YaHei UI", 9),
                  command=lambda: self.bump(-1000)).pack(side="left", padx=3)
        tk.Button(pre, text="+1000", width=6, relief="flat", bg="#e3e6eb", fg="#374151",
                  activebackground="#d5d9e0", cursor="hand2", font=("Microsoft YaHei UI", 9),
                  command=lambda: self.bump(1000)).pack(side="left", padx=3)
        tk.Frame(pre, width=16, bg=BG).pack(side="left")
        for n in (18888, 20000, 28888, 38888, 48888):
            tk.Button(pre, text="{:,}".format(n), width=7, relief="flat", bg="#e3e6eb", fg="#374151",
                      activebackground="#d5d9e0", cursor="hand2", font=("Microsoft YaHei UI", 9),
                      command=lambda v=n: self.var_step.set(str(v))).pack(side="left", padx=3)

        self.b_go = tk.Button(body, text="一 键 刷 步", font=("Microsoft YaHei UI", 15, "bold"),
                              bg=GREEN, fg="white", activebackground=DARKGREEN, activeforeground="white",
                              relief="flat", bd=0, cursor="hand2", command=self.go_all)
        self.b_go.pack(fill="x", pady=(18, 0), ipady=10)

        self.lbl_state = tk.Label(body, text="已就绪", font=("Microsoft YaHei UI", 10), bg=BG, fg=GREY)
        self.lbl_state.pack(pady=(12, 0))
        tk.Label(body, text="刷完 1~3 分钟去微信看：公众号「Amazfit 华米」→ 产品中心 → 排行榜",
                 font=("Microsoft YaHei UI", 9), bg=BG, fg="#9ca3af", wraplength=500).pack(pady=(4, 0))

        # ---------- 日志（默认收起） ----------
        self.show_log = tk.BooleanVar(master=root, value=False)
        tk.Checkbutton(body, text="显示运行日志（排查用）", variable=self.show_log,
                       bg=BG, fg=GREY, activebackground=BG, selectcolor=CARD,
                       font=("Microsoft YaHei UI", 9), command=self.toggle_log).pack(anchor="w", pady=(8, 0))
        self.logbox = tk.Frame(body, bg=BG)
        self.txt = tk.Text(self.logbox, height=9, wrap="word", font=("Consolas", 9),
                           relief="flat", bg=CARD, fg="#374151")
        sb = tk.Scrollbar(self.logbox, command=self.txt.yview)
        self.txt.config(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True, pady=(6, 0))
        sb.pack(side="right", fill="y", pady=(6, 0))

        self.fill_acc_form()
        self.log("程序已就绪。账号已保存，直接填步数点「一键刷步」即可。")
        try:
            n = len(self.cfg["accounts"])
            a = self.cfg["accounts"][self.acc_i]
            if guard_alive():
                self.log("定时守护：运行中 —— 共 %d 个账号，%s 每天 %s 自动刷 %s 步。" % (
                    n, self.acc_name(self.acc_i), a.get("auto_time") or "07:30", a.get("auto_step") or 18888))
            else:
                self.log("定时守护：未运行 —— 手动刷步不受影响。想让它到点自动刷，双击项目里的「启动守护.vbs」启动一次即可（常驻到关机）。")
        except Exception as e:
            self.log("定时任务状态检查异常：%s" % e)
        self.root.after(120, self.pump)

    # ---------- 账号管理（多账号） ----------
    @staticmethod
    def mask(u):
        u = (u or "").strip()
        if not u:
            return "未设置"
        if "@" in u:
            n, _, d = u.partition("@")
            return (n[:2] + "****@" + d) if len(n) > 2 else u
        return (u[:3] + "****" + u[-4:]) if len(u) > 7 else u

    def acc_name(self, i):
        a = self.cfg["accounts"][i]
        return a.get("note") or ("账号%d" % (i + 1))

    def rebuild_acc_combo(self):
        items = []
        for i, a in enumerate(self.cfg["accounts"]):
            tag = "" if a.get("enabled", True) else "（已暂停）"
            items.append("%s ｜ %s%s" % (self.acc_name(i), self.mask(a.get("user")), tag))
        self.cb_acc["values"] = items
        self.cb_acc.current(self.acc_i)

    def fill_acc_form(self):
        a = self.cfg["accounts"][self.acc_i]
        vals = ((self.e_note, a.get("note")), (self.e_user, a.get("user")), (self.e_pwd, a.get("password")),
                (self.e_time, a.get("auto_time")), (self.e_auto, a.get("auto_step")))
        for e, v in vals:
            e.delete(0, "end")
            e.insert(0, "" if v is None else str(v))
        self.rebuild_acc_combo()
        self.refresh_acc_label()

    def on_pick_acc(self, _evt=None):
        i = self.cb_acc.current()
        if not (0 <= i < len(self.cfg["accounts"])):
            return
        self.acc_i = i
        self.cfg["current"] = i
        self.cfg = store.save_cfg(self.cfg)
        self.acc_i = self.cfg["current"]
        self.fill_acc_form()
        self.set_state("已切换到 %s" % self.acc_name(self.acc_i), GREY)
        self.log("已切换到账号：%s" % self.cb_acc.get())

    def collect(self):
        try:
            step = int(self.e_auto.get().strip() or 18888)
        except Exception:
            step = 18888
        return {"note": self.e_note.get().strip(), "user": self.e_user.get().strip(),
                "password": self.e_pwd.get().strip(),
                "auto_time": self.e_time.get().strip() or "07:30", "auto_step": step}

    def persist(self, extra=None):
        self.cfg["accounts"][self.acc_i].update(self.collect())
        self.cfg["current"] = self.acc_i
        if extra:
            self.cfg.update(extra)
        self.cfg = store.save_cfg(self.cfg)
        self.acc_i = self.cfg["current"]
        self.rebuild_acc_combo()
        self.refresh_acc_label()

    def save_acc(self):
        self.persist()
        a = self.cfg["accounts"][self.acc_i]
        if not a.get("user") or not a.get("password"):
            self.set_state("账号或密码还是空的，填完再保存", "#dc2626")
            return
        self.set_state("账号已保存：%s" % self.mask(a.get("user")), GREY)
        self.log("账号已保存：%s（%s）" % (self.acc_name(self.acc_i), self.mask(a.get("user"))))

    def save_auto(self):
        t = self.e_time.get().strip() or "07:30"
        try:
            hh, mm = t.split(":")
            if not (0 <= int(hh) < 24 and 0 <= int(mm) < 60):
                raise ValueError
        except Exception:
            self.set_state("时间格式要写成 07:30 这样", "#dc2626")
            return
        try:
            step = int(self.e_auto.get().strip() or 18888)
            if not (1 <= step <= 98800):
                raise ValueError
        except Exception:
            self.set_state("自动步数要在 1 ~ 98800 之间", "#dc2626")
            return
        self.persist()
        self.set_state("定时已保存：每天 %s 自动刷 %s 步" % (t, "{:,}".format(step)), DARKGREEN)
        self.log("定时已更新：%s → 每天 %s 刷 %s 步" % (self.acc_name(self.acc_i), t, "{:,}".format(step)))
        try:
            ensure_guard()
        except Exception:
            pass

    def add_acc(self):
        n = len(self.cfg["accounts"]) + 1
        self.cfg["accounts"].append({"user": "", "password": "", "note": "朋友%d" % (n - 1),
                                     "enabled": True, "auto_time": "07:30", "auto_step": 18888})
        self.acc_i = len(self.cfg["accounts"]) - 1
        self.cfg["current"] = self.acc_i
        self.cfg = store.save_cfg(self.cfg)
        self.acc_i = self.cfg["current"]
        self.fill_acc_form()
        self.set_state("已新增账号，填好账号密码后点「保存账号」", GREY)
        self.log("已新增一个空账号：在下面填它的 Zepp 账号和密码，点「保存账号」即可。")

    def del_acc(self):
        if len(self.cfg["accounts"]) <= 1:
            self.set_state("至少要保留一个账号", "#dc2626")
            return
        a = self.cfg["accounts"][self.acc_i]
        if not messagebox.askokcancel("删除账号", "确定删除「%s」吗？" % self.acc_name(self.acc_i)):
            return
        self.cfg["accounts"].pop(self.acc_i)
        self.cfg["current"] = max(0, self.acc_i - 1)
        self.cfg = store.save_cfg(self.cfg)
        self.acc_i = self.cfg["current"]
        self.fill_acc_form()
        self.set_state("账号已删除", GREY)
        self.log("已删除账号：%s" % (a.get("note") or a.get("user")))

    def refresh_acc_label(self):
        a = self.cfg["accounts"][self.acc_i]
        d = store.daily_get(a.get("user"))
        tail = (" · 今日 %s 步" % "{:,}".format(d["max"])) if d["max"] else ""
        self.lbl_acc.config(text="%s %s%s" % (self.acc_name(self.acc_i), self.mask(a.get("user")), tail))

    def toggle_acc(self):
        if self.acc.winfo_ismapped():
            self.acc.pack_forget()
        else:
            self.acc.pack(fill="x", after=self.root.winfo_children()[0])
            self.fill_acc_form()
        self.apply_geometry()

    def apply_geometry(self):
        h = 505
        if self.acc.winfo_ismapped():
            h += 155
        if self.show_log.get():
            h += 200
        self.root.geometry("620x%d" % h)

    def toggle_log(self):
        if self.show_log.get():
            self.logbox.pack(fill="both", expand=True)
        else:
            self.logbox.pack_forget()
        self.apply_geometry()

    def bump(self, d):
        try:
            v = int(self.var_step.get().strip())
        except Exception:
            v = 18888
        v = max(1, min(98800, v + d))
        self.var_step.set(str(v))

    def log(self, msg):
        self.q.put(("log", msg))

    def set_state(self, text, color=GREY):
        self.q.put(("state", (text, color)))

    def pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.txt.insert("end", "[%s] %s\n" % (now(), payload))
                    self.txt.see("end")
                elif kind == "done":
                    self.set_busy(False)
                elif kind == "refresh":
                    self.refresh_acc_label()
                else:
                    text, color = payload
                    self.lbl_state.config(text=text, fg=color)
        except queue.Empty:
            pass
        self.root.after(120, self.pump)

    def set_busy(self, b):
        self.busy = b
        self.b_go.config(state="disabled" if b else "normal",
                         text="正在提交…" if b else "一 键 刷 步",
                         bg="#9aa3af" if b else GREEN)

    # ---------- 动作 ----------
    def go_all(self):
        if self.busy:
            return
        raw = self.var_step.get().strip().replace(",", "").replace("，", "")
        try:
            step = int(raw)
        except Exception:
            self.set_state("请填一个数字，例如 18888", "#dc2626")
            return
        if not (1 <= step <= 98800):
            self.set_state("步数要在 1 ~ 98800 之间", "#dc2626")
            return
        if step > 50000:
            if not messagebox.askokcancel("注意", "超过 5 万步有被判异常的风险，微信可能不更新。\n仍要提交 %d 步吗？" % step):
                return

        self.persist({"last_step": step})
        acc = self.cfg["accounts"][self.acc_i]
        user = (acc.get("user") or "").strip()
        password = (acc.get("password") or "").strip()
        if not user or not password:
            self.set_state("先在「账号设置」里填好账号和密码", "#dc2626")
            return

        # ---- 步数只能多不能少 ----
        fixed, tip = store.clamp_step(user, step)
        if fixed is None:
            self.set_state(tip, "#b45309")
            self.log(tip)
            return
        if fixed != step:
            self.log(tip)
            self.set_state(tip, "#b45309")
            step = fixed
            self.var_step.set(str(step))

        self.set_busy(True)
        self.set_state("正在登录并提交 %s 步…" % "{:,}".format(step), GREY)
        self.log("———— 开始为「%s」刷 %s 步 ————" % (self.acc_name(self.acc_i), "{:,}".format(step)))

        def work():
            try:
                def attempt():
                    return ZeppFlow(user, password, log=self.log).run_all(step=step)

                try:
                    ok = attempt()
                except Exception as e1:
                    if not store.looks_like_proxy_error(e1):
                        raise
                    self.log("⚠ 代理连不上（%s），改直连重试一次…" % str(e1)[:80])
                    ok = store.run_without_proxy(attempt)
                if ok:
                    store.daily_bump(user, step, "ok")
                    self.q.put(("refresh", None))
                    self.set_state("✅ 已提交 %s 步 · 去微信看数字" % "{:,}".format(step), DARKGREEN)
                else:
                    self.set_state("❌ 提交没成功，展开日志看原因", "#dc2626")
            except Exception as e:
                self.log("出错：%s" % e)
                self.log(traceback.format_exc(limit=4))
                self.set_state("❌ %s" % str(e)[:40], "#dc2626")
            finally:
                self.q.put(("done", None))

        threading.Thread(target=work, daemon=True).start()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
