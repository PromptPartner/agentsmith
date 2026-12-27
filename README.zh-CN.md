<div align="center">
  <img src="site/assets/promptpartner-mark-amber.svg" width="72" height="72" alt="PromptPartner mark">
  <p>
    <a href="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml"><img alt="Verification" src="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml/badge.svg?branch=master"></a>
    <a href="https://github.com/PromptPartner/agentsmith/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/PromptPartner/agentsmith"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-14213D.svg"></a>
  </p>
  <p>
    <a href="README.md">English</a> · <a href="README.de.md">Deutsch</a> · <a href="README.es.md">Español</a> · <a href="README.fr.md">Français</a> · <strong>简体中文</strong>
  </p>
</div>

# AgentSmith — 面向 Claude Code、Codex 等工具的开源智能体框架（agent harness）

**AI 负责干活，AgentSmith 让它像优秀员工一样工作。**

**先有证据，再说完成。**

**AI 说“完成了”。你怎么知道是真的？**

Claude Code 和 Codex 的名字容易让人误会：它们能做的远不止写代码。它们可以处理表格、撰写报价、做研究、准备营销活动，也能开发软件。它们速度快，语气也很肯定。但缺少的行、错误的来源和打不开的页面，仍然要你自己去发现，而且往往是在文件发出之后。

有了 AgentSmith，AI 会展示它是怎样工作的。它把你的规则交给智能体，说明每类工作怎样才算“完成”，并保留证据。你可以交出更大的工作，并在署上自己的名字之前看到哪些内容检查过。

## 为什么只有强大的模型还不够

世界上最优秀的新员工，第一天也不了解你的公司。更聪明的模型改变不了这一点。它不知道你的定价规则，不知道哪个错误会让你失去客户，也不知道你愿意为什么签字。

|  | 只用 AI 智能体 | 加上 AgentSmith |
|---|---|---|
| 你的规则 | 只知道你记得告诉它的内容 | 写一次，每次会话都会加载 |
| “完成” | 由智能体决定 | 由你决定，每类工作都有标准 |
| 证据 | 只有它的一句话 | 你能看到哪些检查过，哪些没有 |
| 错误 | 下周可能再次出现 | 变成由你批准的新规则或检查 |
| 有风险的操作 | 取决于工具的设置 | 必须停下来询问。可选的防护会拦截破坏性 Git 命令和对机密文件的读取 |

对于小而明确的任务，你可能并不需要它，[我们自己的测试](compatibility/evaluations/head-to-head/2026-12-02-results.md)也是这样说的。AgentSmith 适合那些出错会让你付出代价的工作。

## 工作方式

1. **你说明需求，** 用平常的话即可。
2. **AI 获得你的规则，** 并知道这类工作怎样才算“完成”。
3. **它完成工作并进行检查。** 有没有缺行？来源真实吗？软件真的能运行吗？
4. **你得到结果和证据：** 哪些检查过，哪些没有。

对于软件开发还可以更进一步：一个智能体负责实现，另一个负责检查，最后由人决定。

![AgentSmith 四步：你说明需求，AI 获得你的规则，它工作并检查，你得到结果和证据。错误会变成由人批准的新规则或检查。](docs/assets/agentsmith-explainer.zh-CN.svg)

## 三个循环：思考、工作、学习

优秀的员工不会马上动手，也不会停在第一稿。AgentSmith 让 AI 养成同样的习惯：

1. **思考。** AI 用真实来源做研究并写出计划。第二位审查者检查计划，然后由你批准。
2. **工作。** 它完成工作、检查、修正，然后再次检查。失败次数过多时，它必须停下来问你。
3. **学习。** 错误会变成新的规则或检查。由你批准，下一个任务就有更好的起点。

![三个循环。思考：问题、研究、计划、第二次审查、由你批准。工作：执行、检查、修正、再次检查。学习：错误变成新的规则或检查。](docs/assets/agentsmith-loops.zh-CN.svg)

小任务可以直接进入“工作”。研究和规划技能是可选的，可用 `--with-skills` 添加。更多内容：[Loops and earned autonomy](docs/39-loops-and-autonomy.md)（英文）。

## 自主权要靠表现赢得

你不会在第一天就把所有钥匙交给新员工，对 AI 也一样。先由你看着它工作，然后它只做报告，再执行小而安全的操作，最后才在明确的限制内独立工作。一旦出现意外，当天就回到第一步。

![通向更多自主权的四个步骤：你看着、只做报告、小而安全的操作、独立工作。出现意外就回到第一步。](docs/assets/agentsmith-autonomy.zh-CN.svg)

这是一份指南，每一步都由你决定。目前无人值守运行只适用于软件工作，带有预算、停止开关和独立的检查者，最后由人合并结果。

## 可以交出哪些工作

| 工作 | 例如 | “完成”之前 |
|---|---|---|
| 数据与表格 | 清理列表、制作月报 | 没有丢失行，合计一致，一条记录从头追踪到尾 |
| 文档与报价 | 提案、报告、手册 | 事实与来源一致，链接可用，已打开成品文件 |
| 研究 | 市场、竞争对手、尽职调查 | 每个重要论点都有能支持它的来源 |
| 营销 | 营销活动、新闻简报、网页 | 事实和受众已核对，由人批准发送 |
| 日常办公 | 分类、计划、总结 | 没有遗漏，位置正确，必要时获得批准 |
| 设计 | 幻灯片、图表、图像 | 已查看成品文件，符合品牌 |
| 软件与 IT | 功能、修复、服务器 | 测试通过，并且实际运行过 |
| 安全审查 | 系统与访问权限 | 问题已复现，修复已复测 |

其中一些检查是自动运行的命令，另一些是由智能体和你完成的审查步骤。详情见[工作配置文件](#工作配置文件)。

## 从错误中学习，由你掌控

出现问题时，`agentsmith new-feedback` 会建立一份五步记录：发生了什么、为什么会发生、最小的修正、修正放在哪里，以及如何确认它有效。最好的修正是一项检查，因为智能体不会忘记检查。这不是会自我改写的 AI：每项更改都由人批准。

PromptPartner 使用自己的版本已超过 12 个月，并且每个月都在改进。公开仓库始于 2026 年 7 月。

## 支持哪些智能体

| 智能体 | 目前可以得到什么 |
|---|---|
| Claude Code、Codex | 全部功能。使用真实程序的测试记录[已公开](compatibility/evaluations) |
| 另外 16 种，例如 Cursor、GitHub Copilot 和 Gemini CLI | 把规则放在各工具读取的位置。尚未用真实程序测试 |
| OpenClaw、Hermes | 实验性：在一个工作区中提供规则、技能，以及阻止危险操作的防护。[目前可用的功能](docs/37-personal-assistants.md) |

## 常见问题

### 只用 Claude Code 和 Codex 还不够好吗？

对于小而明确的任务，通常够用。我们测试了五个小型编程任务，两个模型在没有 AgentSmith 时表现也差不多，我们[公布了结果](compatibility/evaluations/head-to-head/2026-12-02-results.md)。但再强的模型也不知道你的规则，它说“完成”时，你只有它的一句话。AgentSmith 在它周围补上规则、检查和证据。

### 下一代模型会不会让它变得多余？

有些规则会变得多余，我们会删掉它们。针对 Opus 5.5 和 GPT-6.2，我们[在测试之后](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md)把默认规则减少到约 100 行。留下的是任何模型都无法知道的内容：你怎样工作，“完成”对你意味着什么，以及哪些事需要你批准。

### Claude Code 本身不就是 agent harness 吗？

是的。Claude Code 和 Codex 都是 harness：它们为模型提供工具、文件和工作环境。AgentSmith 是上面的一层，加入你的规则、检查和证据。更换工具或模型时，这些内容仍然保留。

### 为什么 AI 没做完却说“完成了”？

语言模型会写出看起来合适的文字。即使没有运行任何测试，也很容易写出“所有测试通过”。所以 AgentSmith 不只是询问智能体。`agentsmith verify` 会把你的检查作为真实命令运行，并保存结果。

### 我自己写一个 CLAUDE.md 或 AGENTS.md 不就行了吗？

可以，这是很好的开始。AgentSmith 会替你写好这些文件，并补上文本文件做不到的事：真正运行的检查、每个结果的回执，以及把错误变成新检查的固定方法。

### 我不写代码，适合我吗？

适合。它有面向数据、文档、研究、营销、运维和设计的工作配置文件。设置时你只需打开一次终端，或者让你的 AI 智能体来完成。目前软件工作的自动检查最多，其他工作中有更多检查是由智能体和你完成的审查步骤。

### 结果会更好吗？费用会更高吗？

我们还没有证明结果更好，也如实说明这一点。在我们的编程测试中，Claude 使用完整规则通过 30 项中的 29 项，不使用时通过 27 项，差距太小，无法下结论。Codex 两种情况下全部通过。完整规则的消耗也更高：Claude 的费用多 54%，Codex 的 token 多 75%。现在默认的精简规则比完整规则[少用 19% 和 7%](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md)。

### 有什么隐藏条件吗？

设置需要一些时间，规则和检查也会多用一些 token。AgentSmith 本身免费，采用 MIT 许可证，在你的电脑上运行，不需要账户。你照常为 AI 工具付费，它处理你数据的方式也和以前一样。设置程序会先显示计划再写入内容，你也可以[卸载](INSTALL.md)。PromptPartner 为自己的工作开发了它，并且一直在使用自己的版本。

## 当前版本包含什么

> **状态：2026 年 12 月。** 针对 Claude Code 中的 **Claude Opus 5.6** 和 Codex 中的 **GPT-6.3** 调整。默认的 **lean**（精简）规则只包含前沿模型无法知道、或不应独自决定的内容；其余由项目自身的检查来保证。[变化内容与原因](docs/33-rule-tiers.md)。
>
> **原因：** 当前的前沿模型已经会按照大多数流程规则的要求工作。在一项使用 Claude Opus 5.5 和 GPT-6.2、事先确定判定规则、基于五项小型编程任务的测试中，精简规则并不逊于完整规则（Claude 29/30 对 30/30，Codex 30/30 对 30/30），成本分别降低 19% 和 7%。较旧或较小的模型可以通过 `--tier guided` 保留完整规则。[结果](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md)。

你的智能体能够完成工作，AgentSmith 让它证明结果。它运行项目自身的检查，为每个结果记录凭证，并在无人值守的运行中，在“智能体说完成了”和“真正完成”之间设置一个独立的检查者。它还会测量：有无这些规则时，规则实际改变了什么。

- **面向前沿模型的精简规则。** 约 100 行：你是谁、何时停下来询问、秘密信息、破坏性的 Git 操作、提交身份，以及你的工作类型中“完成”的含义。当前模型已经会遵循的流程规则已被移除。
- **用检查代替提醒。** `agentsmith verify` 运行 `.harness/verify.conf` 中的检查并写入凭证；可选的 pre-commit 钩子会阻止看起来包含秘密信息的提交。
- **以测量为准，而非假设。** 对照评估在精简规则、引导规则和无规则三种条件下运行相同任务，并按事先确定的规则评判。目前这些任务都是编程任务。我们公开结果，包括“未显示差异”。
- **受监督的软件工厂。** 从一份已批准的规格说明到一项经过检查的修改：一个智能体负责实现，运行你的检查，再由独立的检查者审查证据。运行配有沙箱、预算上限和尝试次数上限，禁用网络，并由人来合并。此部分支持 Claude Code 和 Codex，需要从源代码安装；独立应用目前还不能运行。
- **数据与办公文件检查。** `agentsmith check` 可发现数据文件中缺失的行、错误的合计和失效的键，Excel 工作簿中的错误，以及 Word 和 PowerPoint 文件中遗留的批注和占位文字。此功能为实验性功能。
- **OpenClaw 与 Hermes（实验性）。** AgentSmith 可在一个助手工作区中安装规则、技能和工具调用防护，目前还不能在其中运行经过检查的工作。[目前可用的功能](docs/37-personal-assistants.md)。
- **为其他模型提供引导层级。** `--tier guided` 为经测量确实需要的较小模型或本地模型加入完整的流程规则。

**用一项任务体验区别。** [运行可丢弃的演示](docs/02-your-first-hour.md)：复现失败，做出范围明确的修复，再检查证据。或者[查看现有证据包](docs/demos/first-verified-loop/README.md)，包括失败的测试、验证、真实流程输出、结果凭证，以及交接与恢复记录。

当检查足够可信时，可以探索[有限轮次的创建者／检查者运行](docs/21-autonomous-runs.md)，并采用已批准的范围和明确限制。

## 设置 AgentSmith

请选择以下两种方式之一。它们使用相同的引导式设置，并生成相同的项目文件。

### 1. 手动设置

1. 从[最新版本](https://github.com/PromptPartner/agentsmith/releases/latest)下载适用于 macOS、Windows 或 Linux 的独立应用。macOS 和 Windows 版本目前未签名，因此您的操作系统可能会在运行前要求您确认。
2. 打开终端并运行 `agentsmith`。
3. 回答向导中的问题。AgentSmith 会在写入任何内容之前显示完整计划。

向导既可以配置现有项目，也可以为新项目创建空文件夹并初始化 Git。独立应用已经包含运行环境，无需安装 Python。

### 2. 让您的智能体安装

将以下内容粘贴到 Claude Code、Codex 或其他受支持的智能体中：

```text
Install AgentSmith for this project. Follow the official agent guide at
https://github.com/PromptPartner/agentsmith/blob/master/AGENT-INSTALL.md
Inspect the project first, explain your profile recommendation in plain language,
show me the exact installation plan, and ask once before applying it.
```

智能体会检查仓库，但不会运行项目代码；它会根据检查结果推荐配置文件、预览由 AgentSmith 管理的文件、安装 AgentSmith，并运行诊断检查。

> 从源代码构建 AgentSmith 适用于贡献者和高级自动化场景。请参阅[安装参考](INSTALL.md)。

## 新项目还是现有项目？

| 起点 | AgentSmith 会做什么 | AgentSmith 不会做什么 |
|---|---|---|
| 现有项目 | 检查文件、推荐配置文件、保留不属于 AgentSmith 的内容，并添加托管规则和验证结构。 | 检查时不会运行项目，也不会替换现有项目配置。 |
| 新项目 | 创建或验证一个空文件夹，初始化 Git，然后添加 AgentSmith。 | 不会选择或生成应用框架。设置完成后，您的智能体可以继续构建应用。 |

默认使用项目级设置，因为规则会随仓库一起保存，协作者也可以审查这些规则。面向当前用户所有项目的全局核心规则位于 **高级选项** 中。分层设置会将该全局核心规则与简短的项目专用配置文件组合起来。请参阅[项目级、用户全局和分层设置](INSTALL.md#where-the-rules-live)。

## 工作配置文件

配置文件会告诉智能体，当前工作达到什么标准才算“完成”。向导会推荐一个配置文件，并显示支持该建议的文件证据。您可以接受建议，也可以查看完整列表。

| 配置文件 | 适用工作 | 主要证明 |
|---|---|---|
| `software-dev` | 功能开发、问题修复、重构、应用、库和产品界面 | 构建、检查、测试、安全审查、实际运行 |
| `devops-setup` | 安装程序、CI、容器、配置和部署 | 试运行、幂等性、回滚、实际部署流程 |
| `marketing-outreach` | 营销活动、电子邮件、新闻简报、落地页文案和 CRM 工作 | 受众与事实审查、链接、渲染、发送审批 |
| `document-creation` | 报告、提案、规格说明、手册和 Wiki | 来源准确性、结构、链接、成品文件审查 |
| `data-crunching` | 数据清理、分析、SQL、指标和 ETL | 可复现性、汇总结果、边界情况、输出检查 |
| `general-admin` | 分类处理、日程安排、组织整理、总结和日常运营 | 完整性、输出忠实度、目标位置和审批检查 |
| `deep-research` | 尽职调查、市场研究和带引用的调研 | 来源质量、论点覆盖、引用、综合结论审查 |
| `creative-design` | 图表、演示文稿、品牌素材、图像和视频 | 需求简报、视觉与导出审查、无障碍、品牌一致性 |
| `security-audit` | 威胁建模、安全审查、渗透测试和 IAM 审计 | 复现、严重性证据、修复、复测 |

`autonomous-loops` 是用于定时任务或无人值守工作的高级修饰配置。请将它与主要工作配置文件组合使用，不要单独使用。请参阅[配置文件指南](docs/07-how-to-pick-a-profile.md)，了解容易混淆的情况、配置切换和叠加方式。

## 安装的内容

- `AGENTS.md` 是项目的标准工作约定，除非选择 `--tier guided`，否则使用精简层级。Claude Code 还会获得自动生成的 `CLAUDE.md`，它导入 `AGENTS.md`，因此只有一套规则。
- `.harness/verify.conf` 定义该项目要执行的实际检查。
- `.agentsmith/state.json` 只记录 AgentSmith 管理的设置，因此更新或移除 AgentSmith 时会保留其他内容。
- 可选的技能、MCP 服务器和钩子位于默认折叠的高级步骤中。

默认采用谨慎的权限模式。AgentSmith 绝不会把已连接的外部服务视为写入授权。

## 查看证据

[第一个已验证循环](docs/demos/first-verified-loop/README.md)记录了修复前失败的测试、修复后通过的验证、一次真实命令运行、结果凭证，以及可恢复工作的交接记录。[支持注册表](config/agents.json)区分了指令支持和经过测试的原生行为。

## 文档与社区

- [安装参考](INSTALL.md)
- [文档索引](docs/README.md)
- [验证如何成为证据](docs/03-verify-means-evidence.md)
- [智能体兼容性](docs/22-compatibility-contract.md)
- [参与贡献](CONTRIBUTING.md)和[获取支持](SUPPORT.md)
- [安全政策](SECURITY.md)和[行为准则](CODE_OF_CONDUCT.md)

采用 MIT 许可证。由 [PromptPartner](https://promptpartner.ai/) 构建。
