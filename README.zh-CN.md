# TrialScout Pipeline

[English](README.md) · 简体中文 · [查看报告样例](examples/report.md)

> 本项目基于 Love Ahnström 在卡罗琳斯卡医学院开发的 [TrialScout](https://github.com/lahnstrom/trialscout)。
> TrialScout Contributors 独立维护本衍生版本。本版本不代表原作者或其所在机构的官方立场。

TrialScout Pipeline 帮助研究者从临床试验注册号查找关联论文，核对论文报告的结局与注册计划是否一致。候选清单、审核决定、PDF 提取文本和证据引文都保存在本地工作区。

**从一个问题开始。** 某试验注册了四项主要结局，论文却只把一项列为主要结局。你可以[直接对照两边的证据](examples/report.md#1-primary-outcomes)，也可以在本地生成这份报告。

## 运行离线演示

安装 [uv](https://docs.astral.sh/uv/) 和 Make 后，在仓库根目录运行：

```sh
make demo
```

首次运行可能需要联网下载 Python（3.12.13 或更新版本）和锁定版本的依赖。演示过程在本地完成，无需 Node.js、API Key 或模型服务。以后可以用 `make demo-offline` 禁止 uv 联网。

没有 Make 时可直接运行以下命令，PowerShell 也适用。

```sh
uv run --project pipeline --locked --no-dev python scripts/demo.py
```

每次运行都会新建一个 `workspace/demo/run-*/` 目录。打开终端最后一行 **Report** 指向的英文报告，再查看本次目录里的 `article.pdf`，就能逐条核对引文。

| 核对内容 | 预期结果 |
| --- | --- |
| 主要结局 | 发现 1 处差异。论文仅保留任务完成情况，未将反应时间、回忆得分和日常活动列为主要结局。 |
| 次要结局、结局定义、测量方法、评估时间、安全性 | 5 项证据不足。缺失的信息无法证明两边一致。 |

演示会导入[虚构的检索结果](examples/trial.json)，按预设决定确认论文关联，生成并解析模拟 PDF，校验[预设判断](examples/assessment.json)中的引文，最后生成 Markdown 报告。这个例子用于理解审核流程，不能用来评估模型准确率。

## 使用自己的试验数据

在线检索还需要 Node.js 22.13+ 和 npm。在 macOS、Linux 或 WSL 的仓库根目录运行：

```sh
make setup
make doctor
```

安装命令按锁文件配置 Python 和 Node.js 环境，只补齐缺少的配置文件，保留已有设置。只想生成配置时用 `make config`。检查命令只查看本地设置，不访问服务商，也不验证密钥有效性。按需填写下表中的配置，再运行一次 `make doctor`。

| 功能 | 需要配置的内容 |
| --- | --- |
| 在线检索 | 编辑 `tool/.env`，填写 `LLM_API_KEY` 和 `SERPER_API_KEY`，确认 `LLM_PROVIDER`、`LLM_BASE_URL` 和 `LLM_MODEL` 对应支持 Responses API 的服务。`PUBMED_API_KEY` 可选。 |
| 人工审核、PDF 提取、从已有结果生成报告 | 处理已有本地材料无需密钥。 |
| AI 一致性分析 | 在 `pipeline/configs/provider.toml` 填写 Chat Completions 服务地址、路径和模型名。在终端环境中设置 `api_key_env` 指定的变量，默认为 `TRIAL_PIPELINE_API_KEY`。 |
| 托管 RegCheck | 需要单独[配置并提交材料](pipeline/README.md#hosted-regcheck-backend)。默认评分规则仅供示例，使用前请审核。 |

没有 Make 时，可依次执行以下命令。

```sh
uv sync --project pipeline --locked
npm ci --prefix tool
uv run --project pipeline --locked python scripts/settings.py init
uv run --project pipeline --locked python scripts/settings.py check
```

完成检索配置后，将 `YOUR_REGISTRY_ID` 替换为真实注册号。建议每项试验使用独立的工作区。在线搜索和模型调用可能产生费用。

```sh
uv run --project pipeline --locked trial-pipeline discover YOUR_REGISTRY_ID --workspace workspace/my-trial
uv run --project pipeline --locked trial-pipeline status --workspace workspace/my-trial
```

检索支持 ClinicalTrials.gov、旧版欧盟临床试验注册平台、DRKS 和 ChiCTR。WHO ICTRP 有[独立查询入口](tool/README.md)。即使一篇论文报告了试验结果，也要核实它是否对应目标试验。确认关联后，再导入 PDF 并按[完整操作指南](pipeline/docs/quickstart.md)生成报告。

## 常见问题和进阶用法

- **新电脑无法离线运行**　首次请联网执行一次 `make demo`，让 uv 获取所需依赖。
- **提示缺少密钥**　分别检查[检索配置](tool/.env.example)和[比对配置](pipeline/configs/provider.example.toml)。Python 从终端环境读取密钥。
- **扫描版 PDF 无法提取文本**　请先做 OCR，或换用带文本层的 PDF。
- **批量处理**　参阅[流水线指南](pipeline/README.md)与[合成 CSV 样例](examples/trials.csv)。在线检索前请替换所有示例编号。
- **开发与 Agent**　安装后运行 `make test`。使用 Agent 时参阅[工作流说明](.agents/skills/trialscout-workflow/SKILL.md)。

请将私有文件保存在 Git 已忽略的 `workspace/` 下。在线检索和模型服务可能接收注册信息、摘要或论文全文，托管比对还可能上传 PDF。只提交获准共享的材料，并在作出研究判断前核对原始证据。

## 致谢与许可

| 来源 | 主要贡献 |
| --- | --- |
| Love Ahnström · 原版 TrialScout | Node.js 检索引擎，ClinicalTrials.gov、旧版欧盟注册平台和 DRKS 接入，PubMed 与 Google Scholar 检索，模型筛选、提示词、缓存和批处理 |
| TrialScout Contributors · 本衍生版本 | 扩展检索引擎，新增 ChiCTR 接入、WHO ICTRP 单独查询、本地文献库、Python 审核流程、PDF 提取、六维比对、Agent Skill、合成示例和安全检查 |

本仓库保留[上游基线](https://github.com/lahnstrom/trialscout/commit/9bc5fe91d8d7f6597bbc9ae47c120bffc764cdc5)及此前的提交。
原版研究数据和分析仍存在于 Git 历史中，当前文件树和发布 ZIP 均不包含这些材料。
仅需工具时可使用发布 ZIP。详见[来源声明](NOTICE)和 [MIT 许可证](LICENSE)。

## 参与开发、发布与引用

请参阅[贡献指南](CONTRIBUTING.md)、[安全政策](SECURITY.md)、[隐私说明](PRIVACY.md)、
[更新记录](CHANGELOG.md)和[发布检查清单](docs/RELEASING.md)。归档和引用流程见 [GitHub 和 Zenodo 发布指南](docs/PUBLISHING.md)。

在已提交所有修改的 Git 仓库中执行 `make package-skill`，即可生成
`dist/trialscout-workflow.zip`。将压缩包内的完整目录解压至兼容的 Agent 技能目录，
按随附的 `SKILL.md` 初始化。每次安装都需单独配置依赖和凭据。

科研使用时请按照[本项目引用信息](CITATION.cff)注明实际使用的提交编号或版本，
使用完整流程时请同时引用上游 TrialScout 和本衍生版本。建议同时记录注册信息获取日期、检索策略、
模型标识、评分规则版本和审核流程，便于他人解释及复现结果。
