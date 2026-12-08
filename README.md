# doc-command-audit

面向 OpenCode 的 Markdown 文档审查 Skill。用于排查安装指南、快速入门等操作文档中的命令错误、重复准备步骤、中英文不一致，以及权限、覆盖和恢复风险。支持单文档、全仓和显式配置的多仓扫描。

扫描器负责冻结输入、提取原文证据和管理任务；Agent 按 40 项基线审查并复核候选。静态提取完成不代表所有文档已审查或所有命令已验证。工具不执行文档命令，也不自动访问外链。

## 安装

需要 Python 3.11+ 和 Git。将仓库克隆到 OpenCode 的技能目录，目录名保持 `doc-command-audit`。以下为 Bash 示例；也可使用项目下的 `.opencode/skills/doc-command-audit`。

```bash
git clone https://github.com/vincent-wu1/doc-command-audit.git ~/.config/opencode/skills/doc-command-audit
cd ~/.config/opencode/skills/doc-command-audit/scripts
python -m pip install -r requirements.txt
```

重启 OpenCode 后，可直接说：“用 `doc-command-audit` 审查这份快速入门，输出 HTML 和 Excel”，或“扫描这个仓库的全部 Markdown，按问题给出原文和改写示例”。

## 命令行入口

在 Skill 的 `scripts/` 目录执行。将示例中的路径替换为实际路径，输出目录应独立于被扫描仓库。

```bash
# 单文档
python -B -m doc_audit --output-root /path/to/audit-output scan --file /path/to/guide.md

# 全仓：默认覆盖中英文安装指南与快速入门
python -B -m doc_audit --output-root /path/to/audit-output scan --repo /path/to/repo

# 全仓：显式扫描所有受 Git 跟踪的 Markdown
python -B -m doc_audit --output-root /path/to/audit-output scan --repo /path/to/repo --all-markdown
```

Git 输入读取已提交的 `HEAD`，不包含未提交修改；单文件若未纳入 `HEAD`，则冻结当前文件内容并记录 SHA-256。全仓模式可重复传入 `--prefix` 指定目录，不自动递归扫描子模块。多仓配置见 [扫描协议](references/protocol.md)。

## 审查与报告

初次 `scan` 会盘点、提取并创建审查任务。返回的 `run_id` 用于续跑。Agent 按 [SKILL.md](SKILL.md) 领取逐文档、重复归组和复核任务，通过 `ingest` 提交带版本和行号的证据。用 `validate` 检查完成门禁；退出码 `2` 表示门禁尚未满足。每个子命令前都需传入同一个 `--output-root`。

```bash
python -B -m doc_audit --output-root /path/to/audit-output next --run RUN_ID --stage audit --json
python -B -m doc_audit --output-root /path/to/audit-output report --run RUN_ID
```

结果位于输出目录的 `runs/RUN_ID/`：

| 文件 | 用途 |
| --- | --- |
| `report.html` | 查看问题描述、原文、用户影响、修改建议、改写示例和覆盖状态。 |
| `report.xlsx` | 筛选问题清单、原文证据和文档覆盖；与 HTML 放在同一目录即可用页面内的下载入口。 |
| `report.md` | 查看阶段进展、证据与剩余任务。 |
| `manifest.json`、`state.json` | 保存冻结输入清单、审查结果和续跑状态。 |

初次报告可以没有审查结论。只有通过复核的问题才应视为已确认发现；待验证项和静态重复候选不能直接计为缺陷。审查标准见 [40 项核查基线](scripts/baseline/baseline-v1.1.md)。

## 本地验证

在 `scripts/` 目录运行 `python -B -m unittest discover -s tests`。测试使用临时 Git 仓库与合成文档，不需要 CANN、NPU 或模型 API。
