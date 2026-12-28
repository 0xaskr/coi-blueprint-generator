# COI Blueprint Generator

面向《Captain of Industry》原版的本地 Web 蓝图生成器。项目目标是根据玩家指定的当前科技、可供应的原料、矩形地块和目标净产量，自动安排生产线与物流，输出可在游戏中导入的蓝图。

**当前提供可运行的离线原型。** 规划器支持合成样例和本地 COI 规则包，可预览地块、检查占格和线路，并在支持的布局上生成游戏蓝图码。本轮在游戏外验收规划、校验、预览与编码。游戏内导入、运行和实测产量仍待复验。

## 在 WSL 中运行

本地服务使用 Python 3.10 及以上版本的标准库和仓库内的前端构建产物，运行时无需联网、游戏安装、Mod、SDK 或大模型。在仓库根目录执行下列命令，最后一条会启动[本地工作台](http://127.0.0.1:8765/)。

```sh
python3 -m unittest discover -s tests -v
python3 -m coi_blueprint plan examples/minimal_request.json
python3 -m coi_blueprint generate examples/minimal_request.json
python3 -m coi_blueprint validate examples/minimal_blueprint.json
python3 -m coi_blueprint.server --host 127.0.0.1 --port 8765
```

`plan` 输出设备数、利用率、物料流、缺口和诊断。`generate` 返回生产方案、内部蓝图和顶层 `report`，几何冲突会阻止生成游戏蓝图码。`validate` 读取内部蓝图 JSON，输出可定位到实体、端口或线路的检查结果。

## 使用工作台

打开页面会自动计算“甲材料”和“乙材料”的合成示例。可在左栏调整每分钟净产量、外部供应、地块尺寸、科技和电力预算，再点“生成蓝图”。手机上点左上角菜单打开参数栏。

- **生产网络**可拖动节点，点击物料或连线追踪流向。拖动只改变示意图。
- **地块布局**显示单层坐标和内部线路，点击设备查看端口和流量。外接虚线表示供料和净输出边界，不随蓝图码写入。
- **物料平衡**列出自产、外供、内部消耗和净输出。选“仅规划生产”可跳过布局。

“导入校验”接受内部蓝图 JSON 或 `generate` 的完整输出。生成游戏蓝图码时，“导出”提供 `B<长度>:<Base64>` 字符串和用于调试的内部 JSON。

## 使用本地游戏规则包

更新数据时，`python3 tools/fetch_coi_data.py` 将固定提交的 COI 0.8.9.0 社区导出保存到
被 git 忽略的 `local-data/coi/0.8.9.0/`，并生成带 SHA-256 和来源提交的 `manifest.json`。
已有规则包可直接离线使用。命令行可用 `--data-dir` 选择本地目录。

```sh
python3 -m coi_blueprint plan request.json --data-dir local-data/coi/0.8.9.0
python3 -m coi_blueprint generate request.json --data-dir local-data/coi/0.8.9.0
```

打开[本地 COI 工作台](http://127.0.0.1:8765/?data=coi)加载规则包和中文目录，生成后默认显示
蓝图预览。目录加载失败时，修复本地规则包后点“重试加载”。社区包提供配方数量与周期，可选的
`prototypes.json` 提供原版占格、端口、运输能力和科技直接解锁。没有快照时仍可规划和预览。

原版快照实读游戏 0.8.9、Steam Build 27648622、save 363 和蓝图库 7。蓝图码限匹配快照的
单机或两机一条平地直连，要求无旋转和镜像且通过几何检查。社区包是否来自同一构建仍待核实。
[验证指南](docs/VALIDATION.md)提供水泥、制氢和反例，以及可选的快照更新与离线解析命令。

### 本地图标

规则包的 `icon_path` 会映射到本地缓存的产品和机器图标。仓库不提交游戏资产，
可用 CaptainArchitect 工作树填充被忽略的图标目录：

```sh
python3 tools/fetch_coi_icons.py \
  --output local-data/coi/0.8.9.0 --force
```

脚本会生成 `local-data/coi/0.8.9.0/icons/manifest.json`，记录来源提交、哈希、
映射数量和版本风险。当前参考图标来自 CaptainArchitect 的 0.8.8 数据集，和
0.8.9.0 规则包配对时仍需视为未核实资产。没有图标或图标加载失败时，界面使用
内置矢量回退，服务端只暴露已登记的 `/icons/products/...` 和 `/icons/machines/...`。
bpforge 用作蓝图格式和界面参考。
如果已有 CaptainArchitect 工作树，可加 `--source-dir /path/to/CaptainArchitect`，
不加该参数时脚本从清单中的固定提交下载源码压缩包。

前端改编自 [Sextant](https://github.com/joshrp/sextant/tree/1e62af244c12d35278cb3a49b7a7ceda55eea0db)，遵循 [GPL-3.0](frontend/LICENSE)。[来源与改动](frontend/NOTICE.txt)及[构建与回归步骤](docs/VALIDATION.md)可供二次开发参考。

## 希望解决的问题

像 [Calen 的 Manufacturing Hub](https://coigame.com/Blueprint/329/Manufacturing-Hub) 这样的综合工厂可以分阶段建设。但玩家手里的科技、场地和外部供应各不相同。我们希望直接按当前条件设计工厂。

例如，在 120 × 80 的区域内，要求每分钟分别向外供应 120、60、30 件建筑材料 I、II、III。规划器需要把内部消耗另算，允许三条生产线共享设备。玩家可以比较候选布局，在 2D 编辑器中调整接口，用 3D 预览检查跨层运输，再复制蓝图。这个例子描述目标用法，具体可行性待验证。

## 从哪里开始

- [执行计划](docs/PLAN.md) 列出首条生产线、分工、依赖和里程碑。
- [调研记录](docs/P0.md) 区分官方资料、历史样本实验和待验证项。
- [产品需求](docs/REQUIREMENTS.md) 定义输入、输出和验收场景。
- [架构设计](docs/ARCHITECTURE.md) 定义模块边界和求解策略。
- [开发交接](docs/HANDOFF.md) 记录进度、证据和下一步。
- [Agent 入口](AGENTS.md) 提供任务导航与验证流程。
