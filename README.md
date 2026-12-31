# COI Blueprint Generator

面向《Captain of Industry》原版的离线蓝图生成器。填写每分钟目标净产量和外供上限，可选科技、设备阶段、锁定配方和电力预算。工作台自动安排设备与内部物流，无需指定地块尺寸。

**先满足目标和约束，再压缩占地。** 按生产设备、进出料仓、烟囱和运输线路的完整 XY 包围盒面积排序，面积相同时优先选择长宽更接近的方案，再比较线路总长。小型产线可以在固定生产网络和当前单层模型下证明面积最小。较大的布局显示搜索找到的结果。尚未验证游戏内实际放置、通料与持续产量。

## 在 Windows 或 WSL 中运行

已有 Windows 离线包时双击 `COI.cmd`，或使用桌面快捷方式。它启动本机服务并打开[中文工作台](http://127.0.0.1:8765/?data=coi)，关闭对应控制台窗口可停止服务。WSL 可在仓库根目录直接运行以下命令，然后用 Windows 浏览器打开同一地址。

```sh
python3 -m coi_blueprint.server
```

本地运行使用 Python 3.10 及以上版本的标准库和仓库内的前端产物。求解过程不需要网络、游戏进程、Mod、SDK 或大模型。

要使用并行树形动态规划、分组退火及共仓网络联合搜索，先构建可选的 [C++17 搜索器](tools/dense_tree.cpp)。[离线编译脚本](tools/build_dense.py)可用 g++、MinGW-w64 或 Zig，本机实测 Zig 0.14.1。以下命令分别生成 WSL 与 Windows x64 版本，可只构建所需平台。没有对应可执行文件时自动使用 Python 求解器，布局成绩可能不同。

```sh
python3 tools/build_dense.py
python3 tools/build_dense.py --windows
```

从源码构建本机 Windows x64 目录时，先准备下文的本地规则包和原型快照。下载 [Python 3.14.11 官方 Windows embeddable package (64-bit)](https://www.python.org/downloads/release/python-31411/)，在 WSL 中指定下载的 zip 和尚不存在的输出目录。脚本校验嵌入包 SHA-256，复制运行文件、本机规则数据及已构建的 Windows 搜索器。缺少 EXE 时会尝试本地编译，失败时提示仅启用 Python 搜索。生成目录含本地游戏数据和可选图标，仅供本机使用。

```sh
python3 tools/build_windows.py python-3.14.11-embed-amd64.zip /mnt/c/temp/COI-local
```

## 使用工作台

1. 在左栏添加目标输出和外部输入。未指定时，规划器按目录自动外供基础原料和可回收物，填零可关闭某项外供。选择配方可锁定生产方式。
2. 选择运输等级和搜索预算，点“生成蓝图”。默认深入档的基础预算为每种连接方案 30,000 次，另做子线拼接和分组搜索。树形搜索默认最多 8 个子进程，共仓网络最多 12 个，可用环境变量 `COI_DENSE_WORKERS` 调整。复杂工厂可能需要数分钟。小型用例可提前结束。预览显示设备、端口、内部连线和实际尺寸。点击设备可查看物料流量。管道和传送带可分层查看，箭头表示升降点，金色外圈提示需要向上外接的端口。实际外供与净出厂物料按种类共仓，多路进出用分合流器，单仓吞吐不足才增仓。内部铁水、钢水等直接周转。平板带和散料带可通过成对升降机跨越其他线路。原版无兼容仓时，蒸汽进出厂和外供废气入口按吞吐分管。未回收的废气接厂内烟囱。外接虚线提示仓库对外的接口，仍需在游戏中接通厂外物流。
3. 用“生产网络”和“物料平衡”检查内部消耗、净产量及需要处理的副产物。通过校验并生成游戏码后，可一键复制。更改参数会使旧结果过期。
4. 已有蓝图可在“导入压缩”粘贴 B 开头的游戏码或选择 TXT，点击“压缩蓝图”后复制或下载。也可在这里校验内部 JSON。压缩使用本机原型快照，保留设备配置、连接与创建版本，仓库位置可能改变。暂只支持库 7 中可识别的单图，含地表、贴花或文件夹的数据不支持。旧包需要先[更新原型快照](docs/VALIDATION.md)。

工作台有两个快捷示例。小麦外供 16/min、目标面包 24/min 时，另产动物饲料 2/min，三种物料各有一座仓。石灰石外供 27/min、煤外供 4.5/min、目标水泥 9/min 时，三台回转窑共用两座进料仓和一座出料仓，各接一座烟囱。

自动选址时，带仓工厂会尝试按不可抬升的物流串起工序，将重复设备排成多列，再按实际端口搜索跨层分流和合流位置。可在[整厂复测](docs/VALIDATION.md)查看离线复测命令，[上一版与新基线](docs/P0.md)记录人类方案的计量边界和未超越的工况。

用 `python3 tools/compare_layouts.py --regression --baseline buffered --jobs 1` 复测[三条带仓炼钢线](tools/layout_baseline_buffered.json)，需要本机构建的含仓库和升降机的快照及并行搜索器。

`plan` 只求生产计划。`generate` 可为直连额外并联设备，返回实际采用的生产计划、蓝图、`footprint` 和校验报告。`validate` 校验内部蓝图 JSON。直接访问[根路径](http://127.0.0.1:8765/)可在没有规则包时使用合成示例。

```sh
python3 -m unittest discover -s tests -v
python3 -m coi_blueprint plan examples/minimal_request.json
python3 -m coi_blueprint generate examples/minimal_request.json
python3 -m coi_blueprint validate examples/minimal_blueprint.json
```

## 与官网蓝图比较

全站样本按子图版本筛选。按[复测步骤](docs/VALIDATION.md)可将 0.8.8 系列和 0.8.9 的公开修订放入同一份离线对照报告。报告分开列出整厂仓储参考、逐图生产段与同一请求下人类最紧凑的生产段。

[实测记录](docs/P0.md)列出原图出处、每分钟工况、胜负和未覆盖的物流。准备本机 Build 27648622 快照后，用 `python3 tools/compare_layouts.py` 复跑独立生成对照。可追加 `iron bread --output local-data/comparison-1` 只跑两种工况并保存请求、布局和生成码。运行 `python3 tools/compare_layouts.py --complex` 复跑 17 个复杂工况。运行 `python3 tools/compare_layouts.py --regression --jobs 6 --output local-data/regression-1` 将全部 29 个工况与第三轮结果比较，按面积和长宽差判定退步。加 `--baseline original` 可比较初版。公开仓库只保留测量值，玩家原图及其整厂重排结果留在本机。

## 使用本地游戏规则包

更新数据时，`python3 tools/fetch_coi_data.py` 将固定提交的 COI 0.8.9.0 社区导出保存到
被 git 忽略的 `local-data/coi/0.8.9.0/`，并生成带 SHA-256 和来源提交的 `manifest.json`。
已有规则包可直接离线使用。命令行可用 `--data-dir` 选择本地目录。

```sh
python3 -m coi_blueprint plan request.json --data-dir local-data/coi/0.8.9.0
python3 -m coi_blueprint generate request.json --data-dir local-data/coi/0.8.9.0
```

2026-12-30 核验原版 0.8.9（b640，Steam Build 27648622），save 363、蓝图库 7。本机原型快照为 481/602 条规划配方提供周期、数量与功率，另外 121 条依赖构建未核实的社区导出。缺少原型快照时可规划和预览。匹配快照时可导出已支持的多设备蓝图，允许四向旋转、原型支持的镜像、相邻端口直连、分合流器、单格和带转弯的内部运输。原版模式需要带有 `storages` 的新快照。带有 `transport_geometry` 时，自动选址可尝试 Z=1 至 Z=5 的立管、平带和散货带，熔融槽保持地面。高位机器端口、跨越机器和真实地形尚未覆盖。[验证指南](docs/VALIDATION.md)包含原版快照导出和离线读回步骤。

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

例如，要求每分钟分别向外供应 120、60、30 件建筑材料 I、II、III。规划器需要把内部消耗另算，允许三条生产线共享设备。玩家可以比较候选布局，在 2D 编辑器中调整接口，用 3D 预览检查跨层运输，再复制蓝图。这个例子描述目标用法，具体可行性待验证。

## 从哪里开始

- [执行计划](docs/PLAN.md) 列出首条生产线、分工、依赖和里程碑。
- [调研记录](docs/P0.md) 区分官方资料、历史样本实验和待验证项。
- [产品需求](docs/REQUIREMENTS.md) 定义输入、输出和验收场景。
- [架构设计](docs/ARCHITECTURE.md) 定义模块边界和求解策略。
- [开发交接](docs/HANDOFF.md) 记录进度、证据和下一步。
- [Agent 入口](AGENTS.md) 提供任务导航与验证流程。
