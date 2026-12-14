# -*- coding: utf-8 -*-
r"""
一次性刷步（无界面，给计划任务/手动调用）

用法：
  pythonw auto_step.py                 # 按每个账号自己的 auto_step 刷一遍
  pythonw auto_step.py --step 28888    # 临时把所有账号刷到指定步数（仍受"只增不减"限制）

结果写进 logs\auto_YYYYMMDD.log
"""
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
import store
import guard


def main():
    step = None
    if "--step" in sys.argv:
        try:
            step = int(sys.argv[sys.argv.index("--step") + 1])
        except Exception:
            step = None

    cfg = store.load_cfg()
    state = store.load_auto_state()
    rc = 0
    for a in cfg["accounts"]:
        if not (a.get("user") or "").strip():
            continue
        acc = dict(a)
        if step:
            acc["auto_step"] = step
        ok = guard.do_submit(acc)
        state["accounts"][acc["user"]] = {"last_date": store.today_str(),
                                          "last_result": "ok" if ok else "fail",
                                          "last_run": store.now_str()}
        if not ok:
            rc = 2
    store.save_auto_state(state)
    return rc


if __name__ == "__main__":
    sys.exit(main())
