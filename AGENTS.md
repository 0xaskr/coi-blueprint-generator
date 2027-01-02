# Agent 入口

中文交流。先运行 `git status --short --branch`，保留已有改动。任务优先从对应索引进入。

| 目标 | 阅读 |
| --- | --- |
| 安装与运行、需求和验收场景 | [README](README.md)、[产品需求](docs/REQUIREMENTS.md) |
| 接续开发、确认依赖与阻塞 | [最新交接](docs/HANDOFF.md)、[执行计划](docs/exec-plans/index.md) |
| 修改契约、算法或跨模块接口 | [架构](ARCHITECTURE.md)、[设计文档](docs/design-docs/index.md) |
| 核对游戏版本、数据和实验结论 | [开发文档](docs/development-docs/index.md)、[原版证据](docs/P0.md) |
| 选择检查、贡献、审查和交付 | [验证指南](docs/VALIDATION.md)、[贡献流程](CONTRIBUTING.md) |
| 导航、文档模板、多人协作 | [文档索引](docs/index.md)、[协作约定](docs/multi-agent.md) |

## 核心约束

1. 先明确输入、输出和验收场景。复杂任务在执行计划中分步验证，重要选择写入相应设计。多人协作时明确文件范围和共享契约的维护者。
2. 每项约定只在一处维护，其他入口通过链接引用。区分用户要求、工程提案和已验证的游戏事实。涉及游戏数据时重新核对最新稳定原版及构建，查不到时记录未知项，不用旧版或社区蓝图补全规则。
3. 保持规划器离线、无大模型依赖。先用确定性小用例验证核心逻辑，再接 UI。修改约束时同步更新校验和回归。沿用现有模式，避免无关重构。
4. 公开仓库只收录可公开的最小样本。个人存档、游戏文件和第三方蓝图原文留在本地。未获明确授权不提交、不建分支、不推送、不回退已有改动。
5. 运行 `python3 tools/check_docs.py` 和 `git diff --check`，按验证指南补充相关检查，说明通过、失败和未执行项。更新交接顶部，给出可直接执行的下一步。完成后写回长期结论并归档计划。

## Skills

仅在用户手动调用时使用 [distill-knowledge](.agents/skills/distill-knowledge/SKILL.md)，从反复验证过的经验中提炼可复用流程。
