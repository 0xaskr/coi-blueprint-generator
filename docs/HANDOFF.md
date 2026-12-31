# 开发交接

**2026-12-31 · 制造中心及通用最小割压缩。** Windows 和 WSL 已更新。工作台“导入压缩”支持库 7 单图。用户制造中心保留 1,481 个实体、1,783 对端口和 29 座仓库，152×96 收至 152×94。原图重排与独立生成分开计算。原版离线读回保留旧图 0.7.7 创建标记，严格版本检查有两项预期差异。另重新生成 37 个整厂，7 项缩小，30 项持平，集成钢 B 为 47×44。新归档在 `local-data/benchmark/challenge-v8` 和 `local-data/benchmark/compact-v8`。先运行 `COI_REPACK_ARCHIVE=local-data/benchmark/challenge-v8 COI_REPACK_BASELINE=local-data/benchmark/compact-v7 python3 -m unittest tests.test_repack -v`。下一步用原版游戏复核改道段和 7 座移位仓库，再对阻挡短坡段尝试多条线路联合改道。见[证据](P0.md)、[算法边界](ARCHITECTURE.md)和[复测命令](VALIDATION.md)。

**2026-12-31 · 通用整厂布线与压缩。** 已更新 WSL 和 Windows。当前 37 个[整厂工况](../tools/layout_baseline_v7.json)全部出码并通过 DLL 离线读回。31 个小于人类参考、3 个持平、3 个较大。集成钢 A 为 49×44，B 为 47×46。[原图分析和边界](P0.md)、[复测步骤](VALIDATION.md)。原归档不变，新归档在 `local-data/benchmark/compact-v7`。下一步运行 `COI_FACTORY_ARCHIVE=local-data/benchmark/compact-v7 python3 -m unittest tests.test_trunks -v`，用 4838.5、4838.7、4838.11 检查双排物流与短通道压缩。优先在游戏内复验 4874.31、4874.32、4879.0 的架高分合流、支承与外接。

**2026-12-31 · 官网 0.8.8 与 0.8.9 合并对照。** 取消上传日期过滤后，原版 SDK 读回 2,538 个公开修订里的 10,735 张子图。新增 552 张 0.8.8 系列子图，含当前 134 张和历史 418 张。原 0.8.9 的 13 张子图和 24 个独立请求保持不变。见[工况基线](../tools/official_088.json)、[测量口径](P0.md)及[复测命令](VALIDATION.md)。0.8.8 系列按独立生产段对人类最小图，252 胜、14 平、9 负、17 个未出码、4 个台数不同。34 个全仓整厂工况生成 25 个，13 个比原图小、12 个更大。厂界不同，只作参考。两版合计 350 个独立请求，320 份出码。合并归档在 `local-data/benchmark/official-0.8.8-0.8.9/`，Windows 桌面放单文件报告与测试集。下一步运行 `python3 tools/official_benchmark.py --archive local-data/benchmark/official-0.8.8-0.8.9 --report`，在报告的“对人类最佳”页筛选“负”，核查 4 个钢水段和 3 个熔融硅段的并排、对向排布与端口间距。

**2026-12-31 · 官网 0.8.9 全站对照。** 核对 1,696 件公开作品的 2,538 个修订，保存 7 件作品、8 个修订里的 13 张同版子图。见[工况基线](../tools/official_089.json)、[测量范围和结果](P0.md)及[复测命令](VALIDATION.md)。修正外接口凹口与内部引线后，22 份新码通过原版离线读回。全仓只生成了铸造厂，一级运输 2,255 格，原图 1,794 格。直管对照和 20 个生产段单列。下一步运行 `python3 tools/official_benchmark.py --report`，优先用 4876.0 比较成排设备的共用干线和当前分合流树，检查 48×49 对 25×52 的差距。原图、完整清单与对照档案保存在本机 `local-data/benchmark/official-0.8.9/`，Windows 桌面已放报告和测试集。

**2026-12-31 · 同料共仓。** 已更新 Windows 工作台和 WSL。每种边界物料先按吞吐最小化仓数，用真实分合流、平衡器或升降机连通，再压缩全部 XY。固定[旧版带仓请求和结果](../tools/layout_baseline_buffered.json)。三档 48、72、96 钢/min 分别为 6、6、7 座仓，面积 1365、2068、1520 格，见[实测记录](P0.md)。已逐项离线读回。桌面 `COI 共仓炼钢.html` 支持查看各层和复制游戏码。旧版 `buffered-steel-v1` 保留作历史对照，新规则重建请用 `buffered-steel-v2`。

**2026-12-30 · 进出厂仓库、烟囱与多层物流。** Windows 和 WSL 使用同一份带 13 种仓储原型的快照。实际外供和送出厂区的实物经仓库，未回收废气接烟囱，中间物流不额外设仓。全部实体与运输计入 XY。带仓炼钢 542.15、542.16、425.1 分别得到 100×17、17×105、150×17，存于 `local-data/benchmark/buffered-steel-v1`。原版读回核对仓内物料、设备、端口、连接和完整边界。管道、平带、散货带内部搜索最高 Z=5。固定[第五轮](../tools/layout_baseline_v5.json)的旧生产区对照另存 `local-data/benchmark/regression-v5-buffer-control`，29 项中 3 项改善、23 项持平、3 项仍无有效码。两种面积须分开比较。[调研记录](P0.md)列出实测限制。

**2026-12-30 · 跨层管道与重复分支。** 已接入 Windows 工作台和离线 CLI。默认真实规则预算 30,000 次。自动选址允许管道从地面升到 Z=1，避开机器，跨过地面运输。以[第四轮结果](../tools/layout_baseline_v4.json)回归 29 项，4 项改善、22 项持平、3 项未出码。与 23 张同条件玩家图对比，19 胜、4 平，另 6 张未配平。26 份可用码共 900 个实体，原版 DLL 已离线读回。游戏内放置与吞吐仍待实测。结果和码见 `local-data/benchmark/regression-v5-final`。Windows 桌面 `COI 跨层炼钢对照.html` 可分层查看并复制两份 732 格炼钢码，4 个高炉排气口要向上外接。三组分支的炼钢线和整棵生产树的玻璃线也缩小了。详见[实测记录](P0.md)。

**2026-12-30 · 三级医疗用品与并行搜索。** [固定第三轮结果](../tools/layout_baseline_v3.json)后，新版在同构生产树上并行运行 C++ 动态规划和分组退火。原来落后的七个工况中，三条医疗线、精炼铜与二级炉炼铁已反超。384/min 三级医疗线在 Windows 上得到 164×24（3,936 格），原版 DLL 已读回 176 个实体。542.15、542.16 均为 806 格，仍高于玩家的 744 格。29 项中 11 项改善、15 项持平、3 项未出码。23 张可比玩家图中 17 胜、4 平、2 负。26 份码通过 SDK 离线读回。Windows 桌面 `COI 医疗线与算法优化.html` 和本地 `local-data/benchmark/regression-v4-final` 保留报告、布局与可复制码。该轮只生成单层物流。[调研与对照](P0.md)记录测量边界。

**2026-12-30 · 第三轮基线。** [固定旧版基线](../tools/layout_baseline.json)共 29 项。旧版 24 项有效布局中，16 项面积缩小、8 项持平，新增两条医疗线。26 份码均通过本机构建的原版 DLL 离线读回。Windows 桌面 `COI 算法回归对比.html` 可对照新旧布局和玩家作品并复制生成码。第三轮本地结果保存在 `local-data/benchmark/regression-v3`。

**Windows 工作台。** 运行 `python3 -m coi_blueprint.server`，打开[真实目录](http://127.0.0.1:8765/?data=coi)。Windows 本机安装可用桌面快捷方式或 `COI.cmd`。输入外供、目标净产量，选配方、科技与预算后生成，默认面包 24/min。根路径保留合成用例。开发期实测数据、原图和带蓝图码的对照报告均保存在 Git 忽略区或 Windows 本机。

本机原版 0.8.9 b640、Steam public Build 27648622、save 363、蓝图库 7。原型快照覆盖 88 种机器、13 种仓库、500 条机器配方绑定、12 种运输、4 种 MiniZip、4 种平衡器、24 种升降机、226 个研究节点，提供 481 条规划配方的数量与周期。其余 121 条仍依赖社区导出。实测、样本链接及局限见[调研记录](P0.md)。

## 复现与下一步

1. 按[验证指南](VALIDATION.md)准备原型镜像和可选 C++ 搜索器。先运行 `COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_buffers tests.test_lifts tests.test_layer_search -v`。配置 SDK 后运行 `COI_LAYOUT_ARCHIVE=local-data/benchmark/buffered-steel-v2 COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip -v` 复验带仓结果。游戏内放置、供料和稳定产量待实测。
2. 优先检查 758.27 的同种物料兼有内部与外部需求，以及 1204.1、1037.0 涉及的高位端口。旧版结果作为对照保留，求解器不读取样本坐标和答案。
3. 复验 542.15 和 542.16 的实际放置、管道支承和全部外线同时接通。检查 758.15、758.24、636.4 的额外设备。保留生产区、内部运输、整厂仓储三种不同边界。整厂平移实验不作为从零生成的证据。
4. 开始新一批游戏数据工作前核实最新稳定构建。规则、原型、游戏 DLL、个人存档和第三方蓝图原文留在本地。模块契约见[架构](ARCHITECTURE.md)，长期依赖见[执行计划](PLAN.md)。

## 实现范围

- `game_data.py`、`prototypes.py` 和 SDK 区分社区目录与同构建原版周期、功率、占格和静态解锁。规划器运行时只读取本地文件。
- `production.py` 负责净产量、外供、配方锁定与预算。`native.py` 选择有快照的生产候选，匹配互斥端口，并在并联设备增加后复核负载和预算。
- `exact.py` 和 `compact.py` 实现小例枚举、位图回溯、重复子线旋转拼接、束搜索、A* 和模拟退火。`junctions.py` 展开分合流树，`tree_search.py` 保留不同跨度的子树布局，`packing_search.py` 用位图与斜切寻找可互嵌的成对子线。`dense.py` 和 `tools/dense_tree.cpp` 并行搜索整树和重复子树，`branch_packing.py` 处理对称分支，`supply.py` 尝试共用外供。默认不限地块，先按面积再按长宽差排序。最小面积证明仅对固定生产网络和当前模型有效。
- `layout.py`、`geometry.py` 及 `blueprint_code.py` 配合 `layer_search.py` 和 `elevation.py` 搜索并校验地面设备、进出厂仓库、跨层管道和传送带，失败时不导出。外接虚线只提示连接位置。工作台可复制游戏码，支持内部 JSON 校验与导出。
