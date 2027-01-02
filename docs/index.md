# 文档与模板索引

按任务选一行。优先更新已有记录，只保留适用字段。复制模板后替换 `{占位内容}`，从新位置核对链接。新增设计、参考资料与技能应从本页或对应归属页可达。

| 要做什么 | 从哪里开始 | 记录放在哪里 |
|---|---|---|
| 初始化或接入项目 | [README](../README.md)、[根入口](../AGENTS.md)、[架构契约](../ARCHITECTURE.md) | 使用说明、工作约定和项目结构分别维护 |
| 定义交付或报告问题 | [需求](../.github/ISSUE_TEMPLATE/feature_request.md)、[缺陷或验收失败](../.github/ISSUE_TEMPLATE/bug_report.md) | 现有任务系统或 GitHub Issue |
| 确定技术方案与接口契约 | [核心约束](../AGENTS.md#核心约束)、[设计模板](templates/design.md) | [设计文档](design-docs/index.md)按主题维护现行方案、选择理由与归档记录 |
| 查阅实现细节与实验结论 | [开发文档索引](development-docs/index.md)、[维护约定](../CONTRIBUTING.md#设计与开发文档) | 按功能或技术主题持续更新实现细节、验证结果与复现方法 |
| 规划或接手复杂任务 | [执行计划索引](exec-plans/index.md)、[计划模板](templates/plan.md) | 在 [active/](exec-plans/active/) 按任务维护计划，结束后移至 [completed/](exec-plans/completed/) |
| 验证改动 | [验证边界](../ARCHITECTURE.md#4-验证边界)、[测试与验收](../CONTRIBUTING.md#测试与验收) | 在 PR 或关联报告中逐项记录结果 |
| 交付和审查 | [PR 模板](../.github/pull_request_template.md)、[审查与复核](../CONTRIBUTING.md#审查与复核) | 在同一 PR 中跟踪问题和复核结果 |
| 协调并行工作 | [分派与回传](multi-agent.md) | 在原任务中跟踪分工、进度和交付结果 |
| 提炼可重复操作 | [技能约定](#skills按需读取) | `.agents/skills/<name>/SKILL.md`，在下方链接 |

本项目按 [Agent First 模板 6a29e56](https://github.com/0xaskr/agent-first-template/tree/6a29e56fc3f866bc78d89c61b2414000f4d7f342) 接入。[Claude](../CLAUDE.md) 和 [Gemini](../GEMINI.md) 共用根入口。先核对[产品需求](REQUIREMENTS.md)、[当前交接](HANDOFF.md)与[项目检查](VALIDATION.md)。

## Skills（按需读取）
- [从验证经验提炼技能](../.agents/skills/distill-knowledge/SKILL.md)

新增技能时，让 `name` 与目录同名，用 `description` 写清触发场景和用途。正文说明前提、操作步骤和验证方法。检查客户端能否发现技能，再用一个应触发的案例和一个相似但不应触发的反例验证。
