# hookstack

[English](README.md) · **中文**

**让 agent 值班，但不把钥匙交出去。**

一条信号进来：告警、聊天消息、工单、定时任务。管道给它签名、路由、计价。agent 只读地调查它，并在启动时证明自己是只读的。报告作为一张卡片到人手里，人可以直接裁定。

agent 也可以握住控制权：一个令牌，一扇门，每一个动作都记在它自己名下，停在人给它的档位上。人保留原有的每一条路径 —— 以及最后一句话。

| 服务 | 做什么 |
| --- | --- |
| [`hookrelay`](hookrelay) | **管道。** 接任意 webhook，路由，投递到聊天，每一跳都记进同一本账。 |
| [`hookjudge`](hookjudge) | **判官。** 便宜地判断是否需要有人马上处理。大多数事件用不着调模型。 |
| [`hookprobe`](hookprobe) | **调查员。** 每个事件跑一次只读的 agent 调查，对外是 OpenClaw 兼容的 HTTP 契约。也能单独使用。 |
| [`hookstack`](hookstack) | **操作者的门。** agent 用一个令牌操作整个栈，一次一项权限；缰绳握在决定这一切的人手里。 |

调查员是产品本身，管道和判官是给没有告警平台的团队准备的最小前端。一套部署就是一个团队：它不是工作管理平台，不是多租户 SaaS，也不是 agent 框架。

## 从这里开始

- **30 秒：**[docs/quickstart.md](docs/quickstart.md) 开头就讲清了它的形状 —— 三个服务，一张图。
- **10 分钟，不要 key，不花钱：** 管道 + 判官 + 桩模型 + 跑排练的调查员 + 可读的接收端，只要有 Docker。

  ```bash
  curl -fsSLO https://raw.githubusercontent.com/itswl/hookstack/main/docker-compose.quickstart.yml
  docker compose -f docker-compose.quickstart.yml up -d
  bash <(curl -fsSL https://raw.githubusercontent.com/itswl/hookstack/main/scripts/demo.sh)
  ```

  演示会跑完整条闭环：告警被判定，一次录好的调查经过真实的只读门回放，报告变成卡片，按下批准后跑两条允许清单里的命令，告警恢复。[docs/quickstart.md](docs/quickstart.md)
  里有其余内容 —— 换成真实模型、三块看板、半天的路径。
- **十分钟，让 agent 上控制台：**[docs/agents.md](docs/agents.md) —— 先在影子档位建一个 agent，读它本来会做什么，再放开一项权限。这扇门从 0.12.0 起就在发布的快速上手版本里；从源码 `docker compose up` 启动同样有它。
- **给负责部署的 agent：**[docs/zh/agent-deploy.md](docs/zh/agent-deploy.md)（英文：[docs/agent-deploy.md](docs/agent-deploy.md)）—— 一步步的部署与使用教程：该问什么、密钥放哪、出站 TLS 凭据检查、只读代理、netguard、验证和日常运维。
- **半天，真上：**[STACK.md](STACK.md) 从源码一步步跑起四个服务；[docs/containment.md](docs/containment.md) 是指向真实集群**之前**要读的边界地图。
- **完整功能清单：**[docs/what-you-get.md](docs/what-you-get.md)（英文）。

![hookprobe 的控制台：一次在 GLM-5.3 上的真实调查，结论在最前面，看到的事实和只能推断的分开写，花费在顶部](docs/img/zh/hookprobe-sessions.png)

![三块看板装在手机上，都像一个 App，底部是毛玻璃标签栏：hookrelay 的现在页，大标题下那句话泛着琥珀色的光，因为有三件事等你处理；hookprobe 的运行页，一个有人批准过的处置步骤和每条命令的输出；hookjudge 的概览](docs/img/zh/hookstack-phones.png)

三块看板都能装到手机上当 App 用，能切换中英文，并跟随系统的浅色或深色；[完整介绍](OVERVIEW.md)（英文）里有全部截图，取自本地真实运行，不是效果图。

## 怎么串起来

```
上游 ──► hookrelay ──► hookjudge ──► hookrelay ──► 聊天桥 / webhook
             │
             └──► hookprobe ──► hookrelay ──► 同样的通道
                  （critical/high；没有模型时跑排练）

agent ──► hookstack :8400 ──► 每个服务自己的门，一次一项权限
人 ◄── hookrelay /hook/operator ◄── agent 交出来的东西
```

同一条管道也搬运操作者自己的工作信号，交给规划器，再经人按下交接后由执行节点去做（[两种部署形状，一份代码](docs/deployments.md)）。

## 延伸阅读

以下文档都是英文。

- [docs/quickstart.md](docs/quickstart.md)：应该从这里读的第一页
- [docs/agents.md](docs/agents.md)：agent 与人 —— agent 上控制台，人保留最后一句话
- [docs/zh/agent-deploy.md](docs/zh/agent-deploy.md)：给 agent 的部署与使用教程
- [docs/what-you-get.md](docs/what-you-get.md)：完整功能清单
- [OVERVIEW.md](OVERVIEW.md)：完整介绍，含全部截图
- [STACK.md](STACK.md)：在本地一步步跑起整个栈
- [hookrelay](hookrelay/README.md)、[hookjudge](hookjudge/README.md)、[hookprobe](hookprobe/README.md)、[hookstack](hookstack/README.md)：每个服务的详细说明
- [docs/containment.md](docs/containment.md)：安全边界
- [docs/bridge-protocol.md](docs/bridge-protocol.md)：卡片怎么送到聊天平台
- [CONTRIBUTING.md](CONTRIBUTING.md)：gate 与开发流程

## 开发

`bash scripts/gate.sh` 会跑每个服务的 gate 和整个栈的检查。提交前读它的结论。管道的源码上限是 7,600 行，判官 4,000 行，操作者的门 5,300 行，调查员不设上限。

MIT 协议。
