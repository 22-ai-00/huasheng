![huasheng banner](assets/hero-banner.png)

# huasheng — 华盛通 AI 股票查询与交易技能

让 AI 一句话查港美A股/期权/期货行情、看持仓算盈亏、安全预演并下单；全量封装华盛通官方 OpenAPI（**54 个 HTTP 接口 + 6 类实时推送**），本地网关直连，零密钥托管。

---

## 它能做什么

| 你想做的事 | 对 AI 这样说 | 对应 CLI 命令 |
|---|---|---|
| **查行情 / 期权** | “帮我看下腾讯、苹果和茅台现价，再查下苹果本周看涨期权” | `huasheng quote 00700.HK AAPL.US 600519.SH` / `huasheng options chain AAPL.US` |
| **看持仓 / 资产** | “查一下我华盛通账户总资产、可用购买力和实时盈亏” | `huasheng portfolio --market all --base HKD` |
| **安全下单 / 条件单 / 改撤单** | “按 400 港元先预演买 100 股腾讯；查下美股支持的条件单并挂止损单” | `huasheng order types` / `order buy --dry-run` / `order take-profit\|stop-loss\|trailing-stop` |
| **算法单 / 期货 / 实时流** | “下一笔美股 TWAP 拆单 / 看恒指主连持仓 / 监听实时成交” | `huasheng algo place` / `huasheng futures positions` / `huasheng stream watch` |

> 支持标准 `<CODE>.<MARKET>` 格式：`00700.HK`（港股）、`AAPL.US`（美股/期权）、`600519.SH` / `000001.SZ`（A 股通）、`HSI2506.HK` / `MNQ2506`（港美期货）。完整 54 个接口清单见 [docs/API_COVERAGE.md](docs/API_COVERAGE.md)。

---

## 3 步跑通

![huasheng 3-step workflow](assets/workflow-guide.png)

### 方式一：交给 AI 一句话自动安装与授权（推荐）

1. **一行装入 Skill**（支持 Antigravity / Claude Code / Gemini CLI / Codex / Cursor 等）：
   ```bash
   npx skills add 22-ai-00/huasheng -g -y
   ```
2. **直接把下面这句话发给你的 AI**（AI 会自动调用 `huasheng setup bootstrap` 一次完成密钥、公网 IP 探测、默认国际源 `HKG` 配置与网关安装，再发给你一张极简指引卡片）：
   > 帮我配置并授权华盛通账号，完成后查一下我的持仓和 `00700.HK` 实时股价。

<details>
<summary>还没装 Skill？直接把下面这整句复制发给 AI，全自动从零搞定</summary>

```text
请先执行 `npx skills add 22-ai-00/huasheng -g -y` 安装 huasheng 技能，再按技能指引安装 huasheng CLI 并运行 `huasheng --format json setup bootstrap`，把公钥、公网出口 IP 和终端向导命令发给我，等我完成后查一下我的持仓。
```

</details>

---

### 方式二：本机一条命令傻瓜式向导（推荐终端用户）

> **前置条件**：已开通华盛通账号并通过 [OpenAPI 权限申请](https://passport.hstong.com/login?target=https%253A%252F%252Fquant-open.hstong.com%252Fdeveloper%252Fapply)（见[官方开通指引](http://quant-open.hstong.com/api-docs/introduction/guidelines.html)），本机安装 Python `>= 3.11`。

1. **安装 CLI**：
   ```bash
   uv tool install git+https://github.com/22-ai-00/huasheng.git
   # 或使用 pip：pip install --user git+https://github.com/22-ai-00/huasheng.git
   ```
2. **运行一条命令交互向导**（可随时中断并用 `huasheng onboard` 续跑）：
   ```bash
   huasheng onboard
   ```
   向导会自动完成：生成 RSA 密钥 + 探测公网出口 IP → 提示你贴到华盛开发者后台 → 隐藏输入登录手机号（默认国际/香港交易源 `HKG` + 开启 `rememberPassword=1`）→ 自动下载安装 `HSOpenAPIGateway`（Linux / Windows 全自动解压运行，macOS 自动下载 `.dmg` 引导 GUI 安装）→ 引导完成首次短信设备绑定 → 交易密码登录并验收。
3. **日常网关守护与免重复输入交易密码**：
   ```bash
   huasheng gateway start -d         # 首次绑定后，后台一键拉起网关（支持 systemd / tmux / nohup）
   huasheng gateway status           # 查看网关运行状态、端口连通与交易登录状态
   huasheng gateway logs -n 50       # 查看脱敏后的网关日志
   huasheng gateway stop             # 优雅停止托管的后台网关
   huasheng gateway service-install  # Linux 一键安装用户级 systemd 自启服务（无需 sudo）
   huasheng auth save-pin            # 可选：本地加密保存交易密码（钥匙串/AES-256-GCM 0600），只读查询自动续登
   huasheng auth clear-pin           # 随时清除已保存的加密交易密码
   ```

<details>
<summary>常见问题（IP 白名单 / 国际源 HKG / 短信免重复验证）</summary>

1. **IP 白名单填什么？**
   填**运行 `HSOpenAPIGateway` 那台机器的公网出口 IPv4**。`huasheng onboard`、`huasheng setup bootstrap`、`huasheng doctor --detect-ip` 均会自动探测并打印；云服务器建议在云控制台绑定**静态外部 IP**，避免关机重启后 IP 变化导致鉴权失败。**不要**填 `127.0.0.1` 或 `192.168.x.x` / `10.x.x.x` 等内网地址。
2. **`--trade-source`（交易源）与 `--country-code`（手机号区号）怎么选？**
   两者相互独立：`--trade-source` 决定交易网关路由，国际/港美股交易走 **`HKG`**（已设为默认；内地源传 `CHN`）；`--country-code` 是你注册华盛通账号的手机号归属区号（中国大陆 `+86` 为 `CHN`，中国香港 `+852` 为 `HKG`）。
3. **每次重启都要重新收短信验证码吗？**
   不用。默认开启 `<rememberPassword>1</rememberPassword>`，首次在 `huasheng onboard` 中完成一次短信设备绑定后，后续重启直接执行 `huasheng gateway start -d`（Linux 也可执行 `huasheng gateway service-install` 设为开机自启）+ `huasheng auth login` 即可恢复。

</details>

---

## 为什么放心交给 AI 操作

- **下单二次确认门禁**：所有实盘写入命令必须经过 `--dry-run` 预演拿到签名校验，否则在未传 `--confirm <TOKEN>` / `--yes` 时以退出码 `10` 直接拦截，绝不绕过确认发真实委托。
- **防重复下单保护**：全部 12 个资金/委托写接口严格限制为单次请求，遇到超时或断连立即返回对账提示（`AmbiguousOrderError`），绝不盲目重试。
- **零密钥托管**：私钥与网关配置以 `0600` 权限仅保存在本地 `~/.config/huasheng/`，交易密码永不落盘，也不会在聊天或报错日志中明文回显。

---

<details>
<summary>开发者与进阶：Python SDK、离线测试与文档索引</summary>

```python
from huasheng import HuashengClient

with HuashengClient() as client:
    client.session.trade_login("YOUR_TRADE_PIN")  # 或读取环境变量 HUASHENG_TRADE_PIN
    quotes = client.market_service.quotes(["700.HK", "AAPL.US", "600519.SH"])
    summary = client.portfolio_service.portfolio_summary(base_currency="HKD")
    preview = client.trading_service.preview_order(
        symbol="00700.HK", side="buy", quantity=100, price=400.0, entrust_type="limit"
    )
```

从本地源码安装/重装与全量离线校验（内置 HTTP + TCP Protobuf 仿真网关，无需实盘账号）：
```bash
uv tool install --reinstall .
uv sync --dev && uv run ruff check src tests && uv run mypy src && uv run pytest -q
```

- [官方 54 接口覆盖对照表](docs/API_COVERAGE.md) · [AI Skill 定义](skills/huasheng/SKILL.md) · [安全策略](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [MIT License](LICENSE)

</details>

---

**免责声明**：本项目为依据华盛通公开 OpenAPI 文档与 SDK 规范封装的独立开源工具，非华盛证券/新浪官方产品；自动化交易存在市场风险，实盘下单前请务必先执行 `--dry-run` 核验。开源协议：[MIT License](LICENSE)。
