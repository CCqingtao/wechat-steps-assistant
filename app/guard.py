# -*- coding: utf-8 -*-
r"""
定时刷步守护（免管理员权限，支持多账号）

- 由 HKCU\...\Run 在登录后自动启动，后台常驻，无窗口
- 每个账号各自有自己的定时时间/步数（config.json → accounts[i].auto_time / auto_step）
- 到点自动刷；当天错过（关机）会在登录后立刻补跑一次，一天每个账号只跑一次
- 步数只增不减：自动值比"今天已刷的最大值"小时，一律抬到该值
- 日志：projects\wxbushu\logs\auto_YYYYMMDD.log
- 手动：python guard.py --once [--user 手机号]   状态：python guard.py --status
"""
import os
import sys
import time
import ctypes
import datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
import store

MAX_ATTEMPTS = 8      # 当天失败最多重试次数
RETRY_GAP = 900       # 两次重试最小间隔（秒）


def log(msg):
    os.makedirs(store.LOG_DIR, exist_ok=True)
    path = os.path.join(store.LOG_DIR, "auto_%s.log" % datetime.datetime.now().strftime("%Y%m%d"))
    with open(path, "a", encoding="utf-8") as f:
        f.write("[%s] %s\n" % (datetime.datetime.now().strftime("%H:%M:%S"), msg))


def target_minutes(acc):
    t = str(acc.get("auto_time") or "07:30")
    try:
        hh, mm = t.split(":")
        return int(hh) * 60 + int(mm)
    except Exception:
        return 7 * 60 + 30


def do_submit(acc):
    user = (acc.get("user") or "").strip()
    pwd = (acc.get("password") or "").strip()
    if not user or not pwd:
        log("❌ 账号信息不全，跳过")
        return False
    try:
        step = int(acc.get("auto_step") or 18888)
    except Exception:
        step = 18888

    fixed, tip = store.clamp_step(user, step)
    if fixed is None:
        log("%s → %s" % (user, tip))
        return True
    if fixed != step:
        log("%s → %s" % (user, tip))
        step = fixed

    log("==== 定时刷步：%s，目标 %d 步 ====" % (user, step))
    try:
        from gui import ZeppFlow

        def attempt():
            return ZeppFlow(user, pwd, log=log).run_all(step=step)

        try:
            ok = attempt()
        except Exception as e1:
            if not store.looks_like_proxy_error(e1):
                raise
            log("⚠ 代理不可用（%s），改直连重试…" % str(e1)[:80])
            ok = store.run_without_proxy(attempt)
        if ok:
            store.daily_bump(user, step, "ok")
            log("结果：成功（今天最高 %d 步）" % step)
        else:
            log("结果：失败")
        return bool(ok)
    except Exception as e:
        import traceback
        log("❌ 异常：%s" % e)
        log(traceback.format_exc(limit=4))
        return False


# ---------- 单实例锁 ----------
def _alive(pid):
    return store.pid_alive_python(pid)


def acquire_lock():
    d = store._load(store.LOCK_PATH, {}) or {}
    pid, ts = d.get("pid"), d.get("ts")
    try:
        fresh = ts and (time.time() - float(ts) < 180)
    except Exception:
        fresh = False
    if pid and fresh and _alive(pid):
        return False
    if pid:
        log("上一个守护（PID %s）已经不在了，本次接管定时任务" % pid)
    store._save(store.LOCK_PATH, {"pid": os.getpid(), "ts": time.time()})
    return True


def heartbeat():
    store._save(store.LOCK_PATH, {"pid": os.getpid(), "ts": time.time()})


def tick():
    """跑一轮检查：到点且今天没跑过的账号就提交。返回本轮提交成功的账号列表。"""
    heartbeat()
    cfg = store.load_cfg()
    now = datetime.datetime.now()
    today = store.today_str()
    now_min = now.hour * 60 + now.minute
    state = store.load_auto_state()
    changed = False
    fired = []
    for acc in cfg["accounts"]:
        user = (acc.get("user") or "").strip()
        if not user or not acc.get("enabled", True):
            continue
        rec = state["accounts"].get(user) or {}
        same_day = rec.get("last_date") == today
        if same_day and rec.get("last_result") == "ok":
            continue
        if now_min < target_minutes(acc):
            continue
        if same_day:
            # 今天到点试过但失败了（网络/代理没起来等）→ 限次重试
            tries = int(rec.get("attempts") or 1)
            if tries >= MAX_ATTEMPTS:
                continue
            try:
                gap = time.time() - float(rec.get("ts") or 0)
            except Exception:
                gap = RETRY_GAP
            if gap < RETRY_GAP:
                continue
        ok = do_submit(acc)
        if ok:
            fired.append(user)
        state["accounts"][user] = {
            "last_date": today,
            "last_result": "ok" if ok else "fail",
            "last_run": now.strftime("%Y-%m-%d %H:%M:%S"),
            "attempts": ((int(rec.get("attempts") or 0) + 1) if same_day else 1),
            "ts": time.time(),
        }
        changed = True
    if changed:
        store.save_auto_state(state)
    return fired


def run_loop():
    if not acquire_lock():
        log("已有守护在跑，本次启动退出（避免重复刷步）")
        return
    log("守护已启动，多账号定时刷步待命中（每 60 秒自检一次）")
    while True:
        try:
            tick()
        except Exception as e:
            log("守护循环异常：%s" % e)
        time.sleep(60)


def status():
    cfg = store.load_cfg()
    st = store.load_auto_state()
    print("守护进程：%s" % ("在线" if _alive((store._load(store.LOCK_PATH, {}) or {}).get("pid") or 0) else "未运行"))
    for i, a in enumerate(cfg["accounts"]):
        user = a.get("user") or "（空）"
        d = store.daily_get(user)
        rec = st["accounts"].get(user) or {}
        print("[%d] %s %s 每天 %s 刷 %s 步 | 今日最高 %s 步 | 定时记录 %s %s"
              % (i, a.get("note") or "账号%d" % (i + 1), user, a.get("auto_time"),
                 a.get("auto_step"), d["max"], rec.get("last_date", "-"), rec.get("last_result", "")))


def main():
    if "--status" in sys.argv:
        status()
        return 0
    if "--once" in sys.argv:
        cfg = store.load_cfg()
        want = None
        if "--user" in sys.argv:
            want = sys.argv[sys.argv.index("--user") + 1]
        state = store.load_auto_state()
        today = store.today_str()
        rc = 0
        for acc in cfg["accounts"]:
            user = (acc.get("user") or "").strip()
            if not user or (want and want != user):
                continue
            rec = state["accounts"].get(user) or {}
            if rec.get("last_date") == today and rec.get("last_result") == "ok":
                log("%s → 今天已经成功刷过，--once 跳过（避免重复提交）" % user)
                continue
            ok = do_submit(acc)
            state["accounts"][user] = {"last_date": today,
                                       "last_result": "ok" if ok else "fail",
                                       "last_run": store.now_str(),
                                       "attempts": int(rec.get("attempts") or 0) + 1,
                                       "ts": time.time()}
            rc = 0 if ok else 2
        store.save_auto_state(state)
        return rc
    run_loop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
