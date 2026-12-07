# relay-balance-cli

[![tests](https://github.com/w15713815447-sudo/relay-balance-cli/actions/workflows/test.yml/badge.svg)](https://github.com/w15713815447-sudo/relay-balance-cli/actions/workflows/test.yml)

查中转站余额和用量的小工具 —— 一个文件、零第三方依赖。

很多 LLM 中转站（TokenFuture、星驰 API 等基于 sub2api 的站点）都是
OpenAI 兼容接口，余额和用量藏在 `GET /v1/usage` 里。这个工具就是帮你
把余额、今日请求数、今日花费、今日 token 数一次性查出来，也可以列出
你的密钥能用的模型。

> ⚠️ 注意：中转站的 `/v1/user/balance` 接口在很多站点上会返回 404，
> 所以这里统一用 `/v1/usage`，亲测可用。

## 安装

要求 Python 3.8+，不需要装任何依赖：

```bash
git clone https://github.com/w15713815447-sudo/relay-balance-cli.git
cd relay-balance-cli
python3 relay.py --help
```

## 配置密钥

**密钥永远不要写进文件、不要贴到聊天记录、不要提交到 git。**
推荐用环境变量：

```bash
export RELAY_API_KEY=sk-你的密钥
```

也可以每个站用不同的环境变量（见下面的批量模式）。

## 用法

### 查单个站

```bash
# 密钥放命令行（会留在 shell 历史里，不推荐）
python3 relay.py usage --base-url https://tokenfuture.si --key sk-xxxx

# 密钥放环境变量（推荐）
export RELAY_API_KEY=sk-xxxx
python3 relay.py usage --base-url https://tokenfuture.si
```

输出示例：

```
== tokenfuture.si ==
balance: 42.00000000 USD
key valid: True
today (2026-12-06):
  requests: 12
  cost: 0.12345678 USD
  tokens: 54321
models today:
  gpt-6-luna: 12 requests, 0.12345678 USD
```

### 批量查多个站

```bash
cp stations.yaml.example stations.yaml   # 按注释改成你自己的站
export TOKENFUTURE_GPT_KEY=sk-xxxx
export XINGCHI_SOL_KEY=sk-xxxx
python3 relay.py usage --config stations.yaml
```

`stations.yaml` 里只写站名、`base_url` 和密钥对应的环境变量名，
密钥本身永远只存在环境变量里。`stations.yaml` 已被 `.gitignore` 忽略，
不会被提交。

### 列出可用模型

```bash
python3 relay.py models --base-url https://tokenfuture.si
```

### JSON 输出（方便接脚本 / 定时任务）

```bash
python3 relay.py usage --config stations.yaml --json
```

## 测试

纯标准库测试，不需要装依赖，本地跑：

```bash
python3 -m unittest discover -s tests -v
```

每次 push 和 PR 都会在 GitHub Actions 上自动跑（Python 3.9 / 3.11 / 3.12）。

## 已验证的站点

| 站点 | base_url |
| --- | --- |
| TokenFuture | `https://tokenfuture.si` |
| 星驰 API | `https://api.xingchiapi.com` |

其他 OpenAI 兼容的中转站只要提供 `/v1/usage` 和 `/v1/models`，
把 `base_url` 换掉就能用。

## 常见问题

- **401 报错**：密钥不对，检查环境变量里的密钥是不是该站的。
- **404 报错**：这个站没提供 `/v1/usage`（或 `/v1/models`），换个接口
  或联系站长。
- **余额是共享的**：同一钱包下多把密钥查到的余额是一样的，这是
  正常的。

## License

MIT License — 详见 [LICENSE](LICENSE)。

---

## English

**relay-balance-cli** — check the balance and usage of OpenAI-compatible
LLM relay stations (TokenFuture, Xingchi API, and other sub2api-based
stations) via `GET /v1/usage`. Single Python file, standard library only,
no third-party dependencies.

```bash
export RELAY_API_KEY=sk-xxxx
python3 relay.py usage --base-url https://tokenfuture.si
python3 relay.py models --base-url https://tokenfuture.si
python3 relay.py usage --config stations.yaml --json
```

API keys are passed via environment variables only and never stored in the
repo. See [stations.yaml.example](stations.yaml.example) for the batch
config format. MIT licensed.
