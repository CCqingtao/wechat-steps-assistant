# -*- coding: utf-8 -*-
r"""
配置与每日步数记录

两大规则都在这里实现：
1. 多账号：config.json 里 accounts 列表，current 指向当前账号
2. 步数只增不减：state/daily.json 按账号记录"今天已刷到的最大值"，
   任何比它小的提交都会被抬到该值；等于也直接跳过（不重复提交）
"""
import os
import json
import ctypes
import datetime
from ctypes import wintypes

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                            wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]

APP_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(APP_DIR)
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
STATE_DIR = os.path.join(BASE_DIR, "state")
DAILY_PATH = os.path.join(STATE_DIR, "daily.json")
AUTO_STATE_PATH = os.path.join(STATE_DIR, "auto_state.json")
LOCK_PATH = os.path.join(STATE_DIR, "guard.lock")
LOG_DIR = os.path.join(BASE_DIR, "logs")

DEFAULT_ACC = {
    "user": "", "password": "", "note": "", "enabled": True,
    "auto_time": "07:30", "auto_step": 18888,
}


def _load(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def today_str():
    return datetime.datetime.now().strftime("%Y-%m-%d")


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------- 配置 ----------------
def normalize(cfg):
    """把旧格式（顶层 user/password）平滑迁移成 accounts 列表"""
    if not isinstance(cfg, dict):
        cfg = {}
    accs = cfg.get("accounts")
    if not isinstance(accs, list) or not accs:
        old_u = (cfg.get("user") or "").strip()
        old_p = (cfg.get("password") or "").strip()
        if old_u:
            accs = [{
                "user": old_u, "password": old_p, "note": "我", "enabled": True,
                "auto_time": cfg.get("auto_time") or "07:30",
                "auto_step": cfg.get("auto_step") or 18888,
            }]
        else:
            accs = [dict(DEFAULT_ACC, note="我")]
    clean = []
    for a in accs:
        if not isinstance(a, dict):
            continue
        d = dict(DEFAULT_ACC)
        for k in ("user", "password", "note", "enabled", "auto_time"):
            if k in a:
                d[k] = a[k]
        try:
            d["auto_step"] = int(a.get("auto_step") or 18888)
        except Exception:
            d["auto_step"] = 18888
        d["user"] = str(d.get("user") or "").strip()
        d["password"] = str(d.get("password") or "").strip()
        d["note"] = str(d.get("note") or "").strip()
        d["enabled"] = bool(d.get("enabled", True))
        d["auto_time"] = str(d.get("auto_time") or "07:30")
        clean.append(d)
    if not clean:
        clean = [dict(DEFAULT_ACC, note="我")]
    try:
        cur = int(cfg.get("current") or 0)
    except Exception:
        cur = 0
    cur = max(0, min(cur, len(clean) - 1))
    out = dict(cfg)
    out["accounts"] = clean
    out["current"] = cur
    out["auto_time"] = clean[cur]["auto_time"]
    out["auto_step"] = clean[cur]["auto_step"]
    try:
        out["last_step"] = int(out.get("last_step") or 18888)
    except Exception:
        out["last_step"] = 18888
    # 顶层镜像当前账号，兼容外部脚本/旧版守护
    out["user"] = clean[cur]["user"]
    out["password"] = clean[cur]["password"]
    return out


def load_cfg():
    return normalize(_load(CONFIG_PATH, {}))


def save_cfg(cfg):
    cfg = normalize(cfg)
    _save(CONFIG_PATH, cfg)
    return cfg


def current_account(cfg):
    return cfg["accounts"][cfg["current"]]


# ---------------- 每日最高步数 ----------------
def _daily_all():
    d = _load(DAILY_PATH, {})
    return d if isinstance(d, dict) else {}


def daily_get(user):
    """返回 {'date','max','last'}，跨天自动归零"""
    d = _daily_all().get(str(user or ""), {}) or {}
    if d.get("date") != today_str():
        return {"date": today_str(), "max": 0, "last": 0}
    try:
        return {"date": d.get("date"), "max": int(d.get("max") or 0), "last": int(d.get("last") or 0)}
    except Exception:
        return {"date": today_str(), "max": 0, "last": 0}


def daily_bump(user, step, result="ok"):
    """提交成功后记录当天最大值（只增不减）"""
    all_ = _daily_all()
    cur = daily_get(user)
    rec = {
        "date": today_str(),
        "max": max(cur["max"], int(step)),
        "last": int(step),
        "result": result,
        "ts": now_str(),
    }
    all_[str(user or "")] = rec
    _save(DAILY_PATH, all_)
    return rec


def clamp_step(user, step):
    """步数只能多不能少。

    返回 (要提交的步数, 说明)；若今天已经跑过同样的值，返回 (None, 说明) 表示跳过。
    """
    step = int(step)
    cur = daily_get(user)
    hi = cur["max"]
    if hi and step < hi:
        return hi, "今天已经刷到 %s 步，不能往下调 → 按 %s 步提交" % ("{:,}".format(hi), "{:,}".format(hi))
    if hi and step == hi:
        return None, "今天已经是 %s 步了，不用重复提交（想更高就输入大于它的数字）" % "{:,}".format(hi)
    return step, ""


# ---------------- 定时任务状态 ----------------
def load_auto_state():
    d = _load(AUTO_STATE_PATH, {})
    if not isinstance(d, dict):
        d = {}
    d.setdefault("accounts", {})
    return d


def save_auto_state(state):
    _save(AUTO_STATE_PATH, state)


# ---------------- 进程探活 ----------------
def pid_alive_python(pid):
    """这个 PID 现在是活的 python 进程吗（防止 PID 复用误判）"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    h = _k32.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED + SYNCHRONIZE
    if not h:
        return False
    try:
        if _k32.WaitForSingleObject(h, 0) != 0x102:  # 0x102 = WAIT_TIMEOUT，仍活着
            return False
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return "python" in buf.value.lower()
        return True
    except Exception:
        return False
    finally:
        try:
            _k32.CloseHandle(h)
        except Exception:
            pass


def guard_running():
    """守护是否真的在跑：心跳新鲜 + PID 是活着的 python"""
    try:
        d = _load(LOCK_PATH, {}) or {}
        pid = int(d.get("pid") or 0)
        ts = float(d.get("ts") or 0)
    except Exception:
        return False
    if not pid or (datetime.datetime.now().timestamp() - ts) > 180:
        return False
    return pid_alive_python(pid)


# ---------- 代理容错 ----------
# 现象：系统开着 127.0.0.1:7890 类代理（HTTP_PROXY/HTTPS_PROXY 环境变量），
# 但代理软件没开时，requests 会直接 ProxyError 失败。这里在失败后自动清空
# 代理变量改用直连重试一次。
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy",
              "NO_PROXY", "no_proxy")


def looks_like_proxy_error(e):
    s = ("%s %s" % (type(e).__name__, e)).lower()
    for k in ("proxyerror", "unable to connect to proxy", "10061",
              "connection refused", "newconnectionerror", "proxy"):
        if k in s:
            return True
    return False


def run_without_proxy(fn):
    """清空代理环境变量后执行 fn()，结束后恢复。"""
    saved = {}
    for k in PROXY_KEYS:
        if k in os.environ:
            saved[k] = os.environ.pop(k)
    try:
        return fn()
    finally:
        for k, v in saved.items():
            os.environ[k] = v


def proxy_env_summary():
    got = [k for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy") if os.environ.get(k)]
    return ",".join("%s=%s" % (k, os.environ[k]) for k in got) or "无"
