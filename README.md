# 微信步数助手（wxbushu）

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6) ![Python](https://img.shields.io/badge/python-3.10%2B-3776AB) ![License](https://img.shields.io/badge/license-MIT%20%2B%20Apache--2.0-green)

Windows 桌面 GUI 小工具：给 Zepp Life（原小米运动）账号刷步数，刷完后微信里「Amazfit 华米」公众号排行榜会同步显示。

- 图形界面（tkinter），双击即用，不用命令行
- 多账号独立管理，各自独立定时
- 本地记住「今天已经刷到多少步」，**只增不减**，避免同一天反复提交
- 全部请求走本机直连，配置和数据都在本地，不上传任何服务器

> 本项目是在开源项目 [TonyJiangWJ/mimotion](https://github.com/TonyJiangWJ/mimotion)（Apache-2.0）的协议实现基础上，加了一层本地 GUI + 守护进程 + 多账号状态管理。`app/` 目录保留上游 `LICENSE`（Apache-2.0）。

---

## 一、它做了什么

复刻 Zepp Life 官方 App 的上报链路，只替换其中的「日期」和「步数」两个字段：

1. AES-128-CBC 加密登录（账号 + 密码）
2. 换取 access token / refresh token
3. 查询账号资料，确认绑定状态
4. 查询已绑定设备列表
5. 无设备时自动挂一个虚拟手环：`deviceId = "DA" + MD5(user_id) 前 14 位（大写）`，`deviceSource = 24`
6. 拉取当天的 `band_data.json`，**只替换 date 与步数**后原样回传

步数上限 98,800；超过 50,000 会弹窗二次确认（有被判异常的风险）。

---

## 二、快速开始

### 1. 环境

- Windows 10/11，Python 3.10+
- 依赖：`requests` `pytz` `pycryptodome` `python-dotenv`（见 `app/requirements.txt`）

```powershell
cd app
python -m venv ..\venv
..\venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. 填账号

**不要**直接改代码。程序自己的配置文件是 `app/config.json`（首次运行自动生成），结构：

```json
{
  "accounts": [
    { "name": "我自己", "user": "你的Zepp账号", "pwd": "你的密码" }
  ],
  "current": 0
}
```

也可以走界面：双击 `启动微信步数助手.vbs` → 右上角「账号设置」→「＋ 新增账号」→ 填备注/账号/密码 → 「保存账号」。

> 仓库里**不含**任何真实账号密码，`app/config.json` 与 `app/encrypted_tokens.data` 已被 `.gitignore` 忽略。

### 3. 跑起来

| 操作 | 做法 |
|---|---|
| 手动刷一次 | 双击 `启动微信步数助手.vbs`，填步数，点「一键刷步」 |
| 每天定时刷 | 双击 `启动守护.vbs`（后台无窗口常驻，默认每天 07:30） |
| 看定时状态 | `venv\Scripts\python.exe app\guard.py --status` |
| 手动补刷一次 | `venv\Scripts\python.exe app\guard.py --once` |

守护进程不写注册表、不建计划任务，重启电脑后需再双击一次。

---

## 三、界面与行为

- 中间大数字 = 这次要刷成的步数（自动记住上次填的）
- 右上角小字 = 当前账号 + 今日已刷最高步数
- 快捷数字：18,888 / 20,000 / 28,888 / 38,888 / 48,888；`−1000` / `+1000` 微调
- **只增不减**：输入值低于今日已刷值 → 自动抬到已刷值；刚好相等 → 跳过不提交；第二天 0 点自动清零
- 代理容错：系统代理连不上时自动改直连重试一次
- 日志：`logs/auto_<日期>.log`（`.gitignore` 忽略）

步数建议：稳妥 15,000–25,000，激进 30,000–45,000，一天一次，同一小时别反复改。

---

## 四、常见问题

| 现象 | 处理 |
|---|---|
| 提示密码错误 | Zepp Life 里「忘记密码」重设后再填 |
| 提示没查到设备 | 程序会自动重挂虚拟手环，一般自愈 |
| 提交成功但微信不动 | 微信取关「Amazfit 华米」→ Zepp Life 我的 → 第三方接入 → 微信 → 重新绑定 → 重新关注 → 再刷 |
| 定时没生效 | 确认 `启动守护.vbs` 那个后台进程还在；`guard.py --status` 查 |

**千万别取关「Amazfit 华米」公众号** —— 取关即解绑微信，步数不再同步。

---

## 五、目录结构

```
wxbushu/
├─ app/
│  ├─ gui.py            # tkinter 界面（主入口）
│  ├─ main.py           # 单次刷步核心流程（上游 mimotion 改造）
│  ├─ guard.py          # 定时守护：按账号各自时间/步数触发
│  ├─ store.py          # 多账号配置 + 每日已刷步数持久化
│  ├─ util/
│  │  ├─ zepp_helper.py # 登录/token/设备/上报链路
│  │  ├─ aes_help.py    # AES-128-CBC 加解密
│  │  └─ push_util.py   # 可选通知推送（PushPlus/企微/TG）
│  ├─ local/decrypt_data.py
│  ├─ requirements.txt
│  ├─ .env.example      # 环境变量方式配置（可选，替代 config.json）
│  └─ LICENSE           # Apache-2.0（上游 mimotion）
├─ 启动微信步数助手.vbs   # GUI 启动器
├─ 启动守护.vbs          # 定时守护启动器
└─ 使用说明.txt          # 面向非技术用户的操作说明
```

运行时生成（不入库）：`venv/`、`app/config.json`、`app/encrypted_tokens.data`、`state/daily.json`、`logs/`。

---

## 六、边界

- 只改步数上报，不涉及支付、不抓取他人数据
- 账号密码只存在本机 `app/config.json`（或环境变量），不经过任何第三方
- 账号因异常行为被平台限制的风险由使用者自己承担

## 许可证

- `app/` 目录：Apache-2.0（继承上游 mimotion）
- 本目录新增的 GUI / 守护 / 打包部分：MIT
