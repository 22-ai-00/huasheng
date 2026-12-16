![huasheng banner](assets/hero-banner.png)

# huasheng — 华盛通 AI 股票查询与交易技能

让 AI 一句话查港美A股/期权/期货行情、看持仓算盈亏、安全预演并下单；全量封装华盛通官方 OpenAPI（**54 个 HTTP 接口 + 6 类实时推送**），本地网关直连，零密钥托管。

---

## 它能做什么

| 你想做的事 | 对 AI 这样说 | 对应 CLI 命令 |
|---|---|---|
| **查行情 / 期权** | “帮我看下腾讯、苹果和茅台现价，再查下苹果本周看涨期权” | `huasheng quote 00700.HK AAPL.US 600519.SH` / `huasheng options chain AAPL.US` |
| **看持仓 / 资产** | “查一下我华盛通账户总资产、可用购买力和实时盈亏” | `huasheng portfolio --market all --base HKD` |
| **安全下单 / 改撤单** | “按 400 港元先预演买 100 股腾讯，确认后再提交” | `huasheng order buy 00700.HK --qty 100 --price 400 --dry-run` |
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
2. **直接把下面这句话发给你的 AI**（AI 会自动装好 CLI、运行 `huasheng doctor` 诊断卡点，并一步步引导你完成授权）：
   > 帮我配置并授权华盛通账号，完成后查一下我的持仓和 `00700.HK` 实时股价。

<details>
<summary>还没装 Skill？直接把下面这整句复制发给 AI，全自动从零搞定</summary>

```text
请先执行 `npx skills add 22-ai-00/huasheng -g -y` 安装 huasheng 技能，再按技能指引安装 huasheng CLI 并运行 `huasheng --format json doctor`，根据诊断状态一步步引导我完成华盛通账号授权，准备好后查一下我的持仓。
```

</details>

---

### 方式二：手动安装与授权（3 步极简指引）

> **前置条件**：已开通华盛通账号并通过 [OpenAPI 权限申请](https://passport.hstong.com/login?target=https%253A%252F%252Fquant-open.hstong.com%252Fdeveloper%252Fapply)（见[官方开通指引](http://quant-open.hstong.com/api-docs/introduction/guidelines.html)），本机安装 Python `>= 3.11`。

1. **安装 CLI**：
   ```bash
   uv tool install git+https://github.com/22-ai-00/huasheng.git
   # 或使用 pip：pip install --user git+https://github.com/22-ai-00/huasheng.git
   ```
2. **一键生成密钥、自动下载安装并启动本地网关**：
   ```bash
   huasheng setup keygen                                           # 生成 RSA-1024 PKCS#8 密钥，把公钥与出口 IP 填到华盛开发者后台
   huasheng setup gateway-config --trade-source HKG                # 生成 gateway-config.xml 并同步 CLI 配置（国际/香港源 HKG，大陆源 CHN）
   huasheng setup gateway-install                                  # 自动下载官方 HSOpenAPIGateway 并关联 config.xml（macOS 下载 .dmg）
   huasheng setup gateway-config --force --trade-source HKG --mobile-prompt  # 本机终端隐藏输入登录手机号
   huasheng setup gateway-start                                    # 启动网关并完成首次短信设备绑定（建议在 tmux/screen 中运行）
   ```
3. **本机终端登录并验收**：
   ```bash
   huasheng auth login            # 终端隐藏输入 6 位交易密码
   huasheng doctor                # 返回 ready: true 即可正常使用
   ```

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

全量离线校验（内置 HTTP + TCP Protobuf 仿真网关，无需实盘账号）：
```bash
uv sync --dev && uv run ruff check src tests && uv run mypy src && uv run pytest -q
```

- [官方 54 接口覆盖对照表](docs/API_COVERAGE.md) · [AI Skill 定义](skills/huasheng/SKILL.md) · [安全策略](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [MIT License](LICENSE)

</details>

---

**免责声明**：本项目为依据华盛通公开 OpenAPI 文档与 SDK 规范封装的独立开源工具，非华盛证券/新浪官方产品；自动化交易存在市场风险，实盘下单前请务必先执行 `--dry-run` 核验。开源协议：[MIT License](LICENSE)。
