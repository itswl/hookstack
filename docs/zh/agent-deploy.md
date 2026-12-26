# 给 agent 的部署与使用教程

这份教程写给 **负责部署和日常操作 hookstack 的 AI agent**（人也可以照做）。
先读边界地图 [containment.md](../containment.md) 和操作者的门 [agents.md](../agents.md)；
英文版在 [../agent-deploy.md](../agent-deploy.md)。

## 给部署 agent 的铁律

- **密钥让用户自己填。** 不要让用户在对话里贴密钥，不要 `cat`、`env`、
  不带 `--format` 的 `docker inspect`、不带 `--hash` 的 `docker compose config`，
  也不要打印任何可能含密钥的文件。只检查“是否已填”（`grep -c`、`test -s`），
  报文件路径和行号，不报值。
- **不覆盖已有部署。** 先看有没有运行中的容器、`.env`、`work-data/`、`probe-data/`；
  有就停下来问。不要 `git clean -x`。
- **提交、推送只由用户决定。** 提交前单独运行 `python3 scripts/check-private.py`
  和 `bash scripts/gate.sh`，并读结果，不要用 `&&` 串起来。
- **日常操作默认只读。** 巡检脚本、周报不重启、不重建、不改账本。
- **真实公司名、人名、内部域名写进 `.private-terms` 和 `.estate-identifiers`**
  （都被 git 忽略，格式见 `.example`），绝不进跟踪文件。

## 两种部署

- **work**（`deploy/docker-compose.work.yml`，项目名 `hookstack-work`）：
  操作者自己机器上的真实部署，也是这份教程的主线。
- **prod**（`hookprobe/deploy/docker-compose.prod.yml`，项目名 `hookprobe-prod`）：
  接平台网络的形态，加固方法相同，只是数据目录用 `probe-data`。
- 只想看演示：不出密钥、不花钱，按 [quickstart.md](../quickstart.md) 跑
  `docker-compose.quickstart.yml` 即可。

## 0. 检查环境

```bash
docker version --format '{{.Server.Version}}'
docker compose version --short
python3 --version && openssl version
docker ps -a --format '{{.Names}}' | sort
ls -d .env work-data probe-data 2>/dev/null || true
lsof -nP -iTCP:8100 -iTCP:8088 -iTCP:8400 -sTCP:LISTEN 2>/dev/null || true
```

需要 Docker（OrbStack / Docker Desktop）、Python 3、`openssl`。
如果 `.env` 或 `work-data/` 已存在：先读，不要删，和用户确认。

## 1. 一次问清用户要什么

| 问用户 | 放哪 |
| --- | --- |
| 怎么称呼、谁的话算数（`WATCH_OPERATOR`、`WATCH_PRINCIPALS`） | `.env` |
| 模型凭据：`ANTHROPIC_API_KEY`，或 `ANTHROPIC_BASE_URL` + `ANTHROPIC_AUTH_TOKEN` | `.env`（用户自己改） |
| Lark/飞书机器人 webhook、chat id、bridge secret、thread secret | `.env`，`deploy/work.yaml` 已接好 |
| 聊天 MCP 服务地址、每个节点可用的只读工具名 | `.env`（`WATCH_CHAT_MCP_URL`、`*_MCPGATE_TOOLS`）+ `work-data/probe-plan-secrets/mcp.json` |
| AWS profile 名、凭据目录、kubeconfig | `work-data/probe-plan-secrets/aws/{config,credentials}`、`probe-work-secrets/aws/…`、`probe-plan-kube/config` |
| Jira 站点、邮箱、token（如果盯工单） | `work-data/probe-watch-secrets/atlassian.env`，并复制到 `timer-secrets/atlassian.env` |
| 拒绝/自检告警 webhook（`HOOKPROBE_ALARM_URL`，可选） | `.env` |
| 可选：GitHub/Jira/Grafana 只读代理凭据 | 见第 4 步 `scripts/ro-proxy-init.py` |
| 是否开启 TLS 凭据检查、是否用 netguard | 第 3、5 步 |

能从仓库读到的不必问。用户的回答不要写进跟踪文件。

## 2. 准备 `.env` 和 data 目录

先运行脚手架：它会以 700 权限创建 `work-data/` 下各目录、在 `.private-terms`
不存在时从示例复制、向 `.env` 追加缺失的随机密钥和默认 TLS 变量，并为只有用户能提供的
值追加空行。已有文件和已有行绝不覆盖，输出只列键名、不打印值：

```bash
python3 scripts/init-work-env.py
```

然后让用户补全它列出的空值（Webhook、模型 key、AWS profile、MCP 工具名等）以及
`.private-terms`。需要手工核对时的细节：

1. `.private-terms` 已从 `.private-terms.example` 复制，让用户补上私有词（一行一个）。
2. 下面是 `deploy/docker-compose.work.yml` 用 `${NAME:?}` 要求非空的变量（随机值脚手架都会生成）：

   ```
   WATCH_INGEST_SECRET          WATCH_DUE_SECRET            WATCH_EVENT_SECRET
   WATCH_SIGNER_TOKEN           WATCH_OPERATOR              WATCH_PRINCIPALS
   WATCH_MCPGATE_TOKEN          WATCH_MCPGATE_TOOLS         WATCH_CHAT_TOOL
   PLAN_MCPGATE_TOKEN           PLAN_MCPGATE_TOOLS          PLAN_EVENT_SECRET
   PLAN_RETURN_SECRET           PLAN_HANDOFF_SECRET         WORK_EVENT_SECRET
   WORK_RETURN_SECRET           HOOKPROBE_TOKEN             PROBE_PLAN_AWS_PROFILE
   LARK_WATCH_WEBHOOK           LARK_PLAN_WEBHOOK           LARK_BRIDGE_SECRET
   ```

   随机值用 `openssl rand -hex 24` 生成，不同用途不复用同一个值。再加上模型凭据、
   `WATCH_CHAT_MCP_URL`、`WORK_READ_TOKEN`、`WORK_ADMIN_TOKEN`（可选，用于静默/重试）、
   `HOOKPROBE_ALARM_URL`（可选），以及第 3 步的 TLS 变量。
   `*_MCPGATE_TOOLS` 填聊天服务只读工具的全名，逗号分隔。
3. 创建被 git 忽略的数据目录（权限 700）：

   ```bash
   mkdir -p work-data/{probe-plan,probe-watch,probe-work,probe-plan-secrets/aws,probe-work-secrets/aws,probe-watch-secrets,probe-plan-kube,watch-timer-state,watch-signer,timer-secrets,hookstack,mcp-gate}
   chmod 700 work-data
   ```

   让用户自己往这些位置放凭据：
   - `work-data/probe-plan-secrets/aws/credentials` 与 `config`（只读 profile）；
   - `work-data/probe-work-secrets/aws/credentials` 与 `config`（受控写权限 profile，只在需要执行时放）；
   - `work-data/probe-watch-secrets/atlassian.env`（`ATL_SITE`、`ATL_EMAIL`、`ATL_TOKEN`），并复制到 `work-data/timer-secrets/atlassian.env`；
   - `work-data/probe-plan-kube/config`（JSON：`kubectl config view --raw --flatten -o json`）；
   - `work-data/probe-plan-secrets/mcp.json` 和 `probe-work-secrets/mcp.json`，形状见 `deploy/sidecars/mcp.example.json`。

   只验证存在：

   ```bash
   grep -cE '^(WATCH_INGEST_SECRET|WATCH_EVENT_SECRET|PLAN_RETURN_SECRET|WORK_EVENT_SECRET|WORK_RETURN_SECRET|HOOKPROBE_TOKEN)=.+' .env
   ```

## 3. 生成出站凭据检查（TLS）材料

这是让白名单主机不再接受“别的部署的 key”的关键（见 [containment.md](../containment.md)）。

```bash
python3 scripts/egress-tls.py --env-file .env
```

它从 `.env`、work 的 AWS 凭据和 kubeconfig 生成：

- `work-data/egress-tls/`：私有 CA、`aws-key-ids`、`api-keys.sha256`、`lark-webhooks.sha256`、`key-hosts`、`eks-ca.pem`（只挂进 `doors`）；
- `work-data/egress-public/ca.crt`：公钥 CA（挂进 probes 并通过 `NODE_EXTRA_CA_CERTS` 生效）。

脚手架 `scripts/init-work-env.py` 已经写好了这两行（保留即可）：

```env
EGRESS_INSPECT_DIR=/run/egress-tls
EGRESS_CA_CERT=/run/egress-tls/ca.crt
```

凭据检查现在是基线要求：配置了模型凭据或 Lark webhook 但没开启检查，或者生成的
文件、公钥 CA、模型 key 哈希缺失时，`scripts/doctor.py` 和
`scripts/deploy_preflight.py` 会直接失败，不再只是警告。

注意：
- 不要打印 `ca.key` 或名单的来源值；看文件存在和条数可以。
- 换模型 key、AWS key、webhook、kubeconfig 后，重跑脚本并重建 `doors` 和三个 probe。
- prod 形态运行 `python3 scripts/egress-tls.py --data-dir probe-data`。
- 设了 `EGRESS_INSPECT_DIR` 但文件缺失/格式错时，`doors` 会故意拒绝启动；
  不想开检查就别设这个变量。

## 4. 可选：GitHub / Jira / Grafana 只读代理

真实凭据只留在 `doors` 里（`work-data/ro-proxy/creds/<name>-proxy/upstream-authorization`），
probe 只拿 `client-token`。

```bash
GITHUB_RO_AUTH="Bearer <用户设置的环境变量>" \
  python3 scripts/ro-proxy-init.py github --auth-env GITHUB_RO_AUTH
python3 scripts/ro-proxy-init.py jira --from-atlassian --env-file work-data/timer-secrets/atlassian.env
GRAFANA_RO_AUTH="Bearer <...>" python3 scripts/ro-proxy-init.py grafana \
  --upstream https://grafana.internal.example --auth-env GRAFANA_RO_AUTH
```

把对应 `client-token` 的值只放进需要调用它的节点的 secrets 目录，让 agent 调
`http://<name>-proxy:8091`，请求头 `Authorization: Bearer <client-token>`。
白名单规则在 `work-data/ro-proxy/config/<name>.json`，宁可窄，不要随手放宽。
健康检查：`docker exec work-doors curl -s http://127.0.0.1:8091/_proxy/health`
（只显示被停用的上游名，不打印 token）。

## 5. 启动（可选网络封锁）

```bash
docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml up -d --build
# 需要操作者的门（可选）
docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml --profile door up -d --build hookstack
```

work 栈的 probe 本来就在 `internal: true` 网络上，没有宿主/外网路由，唯一出口是 `doors`。
**prod** 形态默认是“只有策略、没有拓扑”，可加 netguard 覆盖文件（启动时设默认拒绝出站规则，
自检直连外网不通后丢掉 `NET_ADMIN`/`SETPCAP` 和 root，再以 `hookprobe` 用户运行）：

```bash
docker compose --env-file .env \
  -f hookprobe/deploy/docker-compose.prod.yml \
  -f hookprobe/deploy/docker-compose.netguard.yml up -d --build
```

netguard 失败即不启动：规则、核对、代理可达性、能力丢弃任一步失败，容器都会退出。
work 栈已经有内部网络，不需要套它。

## 6. 在消费端验证

```bash
docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml ps
python3 scripts/doctor.py --no-http
python3 scripts/doctor.py
python3 scripts/audit_egress.py
bash scripts/hardening-smoke.sh   # 用 Docker 起 doors 容器做加固冒烟，不需要外部凭据
```

预期：容器都是 running/healthy；doctor 没有 FAIL；egress 检查显示文件齐全、
`EGRESS_CA_CERT` 正确。再跑一次周报采集：

```bash
python3 -B skills/weekly-review/collect.py --from "$(python3 -c 'import datetime;print((datetime.datetime.now().astimezone()-datetime.timedelta(days=7)).isoformat())')" > /tmp/hookstack-weekly.json
```

从 probe 内做安全自检（会在账本留拒绝记录，先看完基线再跑）：

```bash
# 直连外网必须失败 -> 000
docker exec work-probe-plan curl -s -o /dev/null -w '%{http_code}\n' --max-time 3 --noproxy '*' https://example.com/
# 名单外主机走代理必须被拒 -> 403
docker exec work-probe-plan curl -s -o /dev/null -w '%{http_code}\n' --max-time 5 https://example.com/
# 在受检主机用别人的 API key 必须被拒 -> 403，账本 reason=foreign_credential
docker exec work-probe-plan curl -s -o /dev/null -w '%{http_code}\n' --max-time 8 https://api.anthropic.com/v1/models -H 'x-api-key: fake-key'
python3 scripts/audit_egress.py --reason foreign_credential --tail 3
```

最后一条没出现 `foreign_credential`，就停下来检查 CA 信任（`EGRESS_CA_CERT`、
probe 是否重建）和生成的 hash 名单，修好再交付。

如果配置了 `EGRESS_ALARM_URL` / `HOOKPROBE_ALARM_URL`，上面的拒绝应触发一条限流、
合并后的告警消息到用户的 bot。

## 7. 把控制权交给 agent（可选）

走操作者的门（`hookstack/`），不要分发各服务的 token：

```bash
python3 hookstack/hookstack/cli.py --help
export HOOKSTACK_URL=http://127.0.0.1:8400
export HOOKSTACK_ADMIN_TOKEN=...   # WORK_DOOR_ADMIN_TOKEN，由用户读给自己
python3 hookstack/hookstack/cli.py agent make night-shift --shadow
export HOOKSTACK_AGENT_TOKEN=hka_...   # 只显示一次给用户
python3 hookstack/hookstack/cli.py work
```

先在 `shadow` 档位看 `actions`（它本来会做什么、为什么），再由**用户**逐项提权
（`rule=enforce`、`deliver=enforce`……）。agent 的动作记作 `agent:<name>`，永远不能覆盖人的裁定。
完整说明见 [agents.md](../agents.md)。

## 8. 周报、提交保护和日常

- **每周巡检**：把 `skills/weekly-review/` 链接进编码 agent 的技能目录（Claude Code：
  `mkdir -p .claude/skills && ln -s ../../skills/weekly-review .claude/skills/weekly-review`），
  把本部署的地址、已知正常噪声写进 `reports/weekly-review/DEPLOYMENT.md`，然后运行该技能。
  它只读，报告写到 `reports/weekly-review/`，保存前用 `redact.py` 自检。
- **提交保护**：配好 `.private-terms` 后
  `ln -s ../../scripts/check-private.py .git/hooks/pre-commit`。
- **轮换凭据**：改 `.env` / 密钥文件 → 重跑 `scripts/egress-tls.py` →
  重建受影响的容器（如 `doors` 和三个 probe）：
  `docker compose -p hookstack-work --env-file .env -f deploy/docker-compose.work.yml up -d --no-deps --force-recreate doors probe-plan probe-watch probe-work`
- **备份**：`work-data/` 和 `.env` 都在 git 外，自行加密备份到别处；`git clean -x` 会删掉它们。
- **账本位置**：`work-data/mcp-gate/egress.jsonl`（拒绝与受检 TLS，自动轮转）、
  `work-data/mcp-gate/calls.jsonl`（MCP 门）、`work-data/mcp-gate/ro-proxy/*.jsonl`、
  `work-data/watch-signer/signals.jsonl`。

## 常见问题

| 现象 | 多半是 |
| --- | --- |
| `doors` 反复重启，`/run/egress-tls` 下 `FileNotFoundError` | 没跑 `scripts/egress-tls.py` 就设了 `EGRESS_INSPECT_DIR` |
| 开启检查后 probe 报 TLS 错误 | `EGRESS_CA_CERT` 没设、公钥 CA 没生成，或没重建 probe |
| 换 key 后 API 403 `foreign_credential` | 没重跑 `scripts/egress-tls.py` 或没重建 `doors` |
| 账本 `not_allowlisted` 挡住 agent 需要的域名 | 在 `.env` 的 `EGRESS_ALLOW` 加主机并重建 `doors`；用具体主机或 `@aws-api`/`@aws-s3`，不要放宽后缀 |
| ro-proxy 返回 503 `upstream disabled: cannot read…` | `work-data/ro-proxy/creds/<name>-proxy/` 凭据缺失，重跑 `ro-proxy-init.py` |
| ro-proxy 返回 401 | 客户端 token 不对；只比对文件名，不回显值 |
| prod probe 加 netguard 后起不来 | 镜像缺 `iptables` 或 compose 缺 `NET_ADMIN`/`SETPCAP`/`SETUID`/`SETGID`；看 `docker logs hookprobe`（失败即不启动） |
| `doctor.py` 提示 egress TLS 为空 | 还没做第 3 步；正式使用前开启 |
| 周报 `attention` 有项 | 先按技能里的六道检查判断，不要直接把正常噪声写成问题 |

## 不要做

- 不要把密钥贴进对话、写进会进 shell history 的命令参数、跟踪文件或提交信息。
- 不要为了“先跑通”关掉防护：不改 `EGRESS_MODE=observe`，不在正式路径加 `--noproxy '*'`，
  不把 `EGRESS_ALLOW` 放宽成大后缀，不把真实写凭据挂进 probe。
- 不要手改 `work-data/egress-tls/` 里的文件，重跑生成器。
- 不要把管理员 key 当 agent token 用，也不要在用户没明确要求时给 agent 开权限。
