# 验证指南

## 当前可运行的检查

在仓库根目录运行，使用 Python 3 标准库。

```sh
python3 tools/check_docs.py
git diff --check
git diff --cached --check
python3 -m unittest discover -s tests -v
```

第一项检查入口文件、仓库内 Markdown 相对链接和从首页的可达性。CI 在推送和拉取请求时执行同一脚本。脚本检查普通行内链接、项目使用的标题锚点和技能索引，不访问外部网址或启动游戏。

这组 Python 检查无需本机游戏、SDK 或第三方数据。合成用例应输出 6 台设备和 A/B 净产量 60/20 每分钟，生成的内部蓝图经独立校验通过。

```sh
python3 -m coi_blueprint plan examples/minimal_request.json
python3 -m coi_blueprint generate examples/minimal_request.json
python3 -m coi_blueprint validate examples/minimal_blueprint.json
python3 -m coi_blueprint.server
```

打开[根路径](http://127.0.0.1:8765/)复核合成用例。HTTP 回归覆盖静态资源、文件访问范围、`/health`、`/catalog`、`/plan`、`/generate`、`/validate` 和 `/repack`，包括畸形输入和非轴向线路。

### 科技树与本地进度

```sh
python3 -m unittest tests.test_progress tests.test_server tests.test_native_layout -v
npm --prefix frontend test -- --workers=1 -g '科技|运输等级|预算|示例'
```

- 合成存档覆盖同局未来分支、切换世界、存档失效、文件临时占用后重试、研究记录不一致、截断、前置缺失和重复研究。HTTP 接口拒绝外站与存档参数。浏览器测试覆盖首次生成前同步、前置补齐、任选分支、撤销、断开重连、重置后迟到的结果和恢复示例。
- 本机选测需含科技的原型快照。运行游戏和工作台，进入“科技树”，核对当前游戏日期与暂停状态，检查选中的存盘和模拟步差。检查默认选中“自动同步”，用“仅规划生产”核对请求中 `progress.completed_tech` 和 `preferences.transport_tier = "auto"`。首次在研项不应进入已完成清单。保持页面可见，在游戏内完成一项研究并保存，下一次刷新应使旧方案过期。单纯时钟变化应保留结果。
- 仅核验过存档格式 345（0.8.8d b633）及 363（0.8.9 b640）。关闭游戏时应能手动点选或重置，自动模式应保留现有进度并等待重连。个人存档、世界名、文件列表、截图和请求明细都留在本机。证据与限制见[调研记录](P0.md)。

### 紧凑布局与独立校验

```sh
python3 -m unittest tests.test_exact tests.test_native_layout tests.test_geometry tests.test_junctions tests.test_packing_search -v
python3 -m unittest tests.test_game_data tests.test_production -v
```

- 使用合成原型检查相向端口、单格转弯、旋转、端口竞争、线路交叉和外接首格阻塞。删除连接或篡改流量、运输原型、旋转或路径后，编码器应拒绝输出。
- 固定设备和物料连接后，小型网络按面积枚举矩形，用位图回溯检查摆放和路径。检查搜索预算耗尽时能保留已有候选，不能把未搜索完的结果标为已证明。并联设备增加后应按配方功率重算严格预算。
- 检查同名配方按机器区分、配方锁定、原版倍率后的产消量、动态产量排除、零功率和无快照回退。传入的规则与快照中的周期、数量或功率冲突时应报错。
- 运行 `COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_production tests.test_buffers.BufferTests.test_diesel_108_distillation_routes -v` 和 `npm --prefix frontend test -- --workers=1 -g '外供只抵扣需求'`。已解锁分段蒸馏、地下水泵和配套物流时，设柴油 108/min，煤、原油各 400/min，解除配方锁定。核对“仅规划生产”和“生成蓝图”均使用阶段 I、II 各 3 台。逐步添加中油外供，按[柴油对照](P0.md#外供与自动选方2027-01-02)核对上游减量。手动锁定初级路线应保留 4 台初级塔。
- 运行 `COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_buffers.BufferTests.test_ore_selection_reaches_furnace_and_slag_storage -v`。手动复测时，在已解锁高炉、装配机 II 和运输升降机的前期进度下，目标机械零件 12/min，铁矿石和煤外供上限分别为 30、12。核对自动规划和“配方”中手动锁定铁水的铁矿石路线，均应使用铁矿石 18.75/min、煤 7.5/min，并有矿渣出口。铁矿石上限改为 10，应显示缺口 8.75/min。切换到铁废料路线应改用铁废料仓，解除锁定后恢复自动选择。

- 运行 `python3 -m unittest tests.test_junctions tests.test_native_layout -v`，核对五条各需 1/3 的支路共用一个出口、真实缺口被拒绝、无法绑定的端口在预览中无重复。运行 `COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_buffers.BufferTests.test_maintenance_480_without_explicit_supply -v`，只选维护 I 480/min，核对四台木炭炉的煤出口、烟囱流量及五座厂界仓库。见[原版读回](P0.md#维护-i-多源物流2027-01-02)。

## 可选本地规则包集成

准备 [README 的本地规则包](../README.md)。有匹配的 `prototypes.json` 时，在 WSL 执行下列正例，文件留在被 git 忽略的本地目录。工作台默认不传 `rectangle`，由布局器求出所需尺寸。

```sh
coi_data_dir=local-data/coi/0.8.9.0
python3 -m coi_blueprint generate /dev/stdin --data-dir "$coi_data_dir" -o "$coi_data_dir/bread-result.json" <<'JSON'
{
  "targets": {"Product_Bread": 24},
  "external_supply": {"Product_Wheat": 16},
  "layout_iterations": 3000
}
JSON
python3 -m coi_blueprint generate /dev/stdin --data-dir "$coi_data_dir" -o "$coi_data_dir/cement-result.json" <<'JSON'
{
  "targets": {"Product_Cement": 3},
  "external_supply": {"Product_Limestone": 9, "Product_Coal": 1.5}
}
JSON
python3 -m coi_blueprint generate /dev/stdin --data-dir "$coi_data_dir" -o "$coi_data_dir/hydrogen-result.json" <<'JSON'
{
  "targets": {"Product_Hydrogen": 1},
  "locked_recipes": {"Product_Hydrogen": "WaterElectrolysis@ElectrolyzerT2"}
}
JSON
python3 -c 'import json, sys; json.dump(json.load(sys.stdin)["blueprint"], sys.stdout)' \
  < "$coi_data_dir/bread-result.json" | python3 -m coi_blueprint validate /dev/stdin
```

在 0.8.9（b640，Steam Build 27648622）的新快照上，面包例应有小麦进料仓、面包及饲料出料仓，水泥例应有煤和石灰石进料仓、水泥出料仓及烟囱，制氢例要缓冲氢和氧。三例均应返回
`report.valid: true` 和 `B` 开头的蓝图码。仅有社区包时仍可规划和预览，
`blueprint_code` 应为空并提示缺少快照。

工作台和 CLI 均忽略旧的 `preferences.buffer_io=false` 并给出诊断。下表仅供离线工序对照，使用 `tools.compare_layouts.comparison_request` 保留旧生产区边界。

| 用例 | 设备及内部连接 | 物料账与 XY 包围盒 |
| --- | --- | --- |
| 面包 | 地下水泵、食品磨坊、烘焙单元，内部供水 8/min、面粉 16/min | 净产面包 24/min、动物饲料 2/min，21 × 6，共 126 格 |
| 水泥 | 一台回转窑，无内部线路 | 净产水泥 3/min，14 × 4，共 56 格 |
| 制氢 | 地下水泵与二级电解槽相邻直连 | 净产氢气 1/min、氧气 2/min，12 × 6，共 72 格。运行功率合计 4520 kW |

验证 `footprint` 时，以设备格框（含仓库和烟囱）和内部线路的全部格子求最小轴对齐包围盒，不计外接虚线。工作台“缓冲仓”所示格数为各仓格框面积之和，已包含在整厂占地内。
在满足目标和约束的方案中先比较 `X × Y`，同面积时依次比较 `abs(X - Y)` 和线路总长。
`blueprint.metadata.search` 提供搜索方法、已用预算和可行候选数。输入的 `layout_iterations` 是每种连接方案的主搜索预算，另按十分之一安排对向拼接。拼接使用一次整图寻路或 64 个位图分支作为一个计量单位。界面显示 `total_iterations` 和 `total_feasible`，汇总实际搜索的所有连接方案。
`area_proven` 仅证明给定生产网络和当前几何规则下的最小面积，不能据此推断配方组合、线路总长或全游戏最优。

- CLI 仍接受显式 `rectangle` 作为尺寸上限。水泥例传入 `"rectangle": [1, 1, 1]` 后应报告占格越界并阻止编码。CLI 在顶层几何报告无效时返回非零。
- 制氢例改为目标 `Product_Gravel=1`，锁定 `Product_Gravel` 为 `RockCrushing@Crusher`，外供 `Product_Rock=1`。该配方的原型入口在 `z=2`，单层布局应提示超出当前几何支持范围，且不生成代码。
- Windows 打开[本地 COI 工作台](http://127.0.0.1:8765/?data=coi)，检查面包例、中文目录、XY 包围盒、外接虚线和复制蓝图码。数据目录缺失时先显示加载错误，恢复配置后在同一模式重试。根路径始终可运行合成用例。
- 分别选自动同步、手动点选和重置为初始科技，检查请求发送匹配进度、补齐前置的节点和空数组。取消必要前置时检查受影响后继。机器和原始配方都解锁后才能选择，科技回退时保留并标出失效的锁定项，可解除锁定。生成、规划和恢复示例均不发送 `max_machine_tier`。工作台应无机器阶段、运输等级与电力预算输入，零外供仍生效，计算次数按 300、3,000、30,000 三档传参。
- 可选本地图标通过 `/icons/products/...` 和 `/icons/machines/...` 读取。未知文件和路径穿越返回 404，缺失图标回退到内置图形。

## 可选开发工具与离线读回

更新原型需要 Linux 上的 .NET 8 SDK 和 ICU、本机 Steam 原版安装及对应 `appmanifest_1594320.acf`，以及自行准备的外置 `ValTest.dll`。设置 `COI_INSTALL`、`COI_MANIFEST` 和 `COI_VALTEST` 指向这些本地文件。需要自定义 Managed 目录时另设 `COI_MANAGED`。运行期仅消费 JSON。

```sh
bash tools/run_coi_sdk.sh
```

默认写入 `local-data/coi/0.8.9.0/prototypes.json`。同名文件存在时校对游戏版本和 Steam Build，
保留已有输出。刷新旧快照时，用 `--output` 导到新的本地路径，复核版本、机器配方绑定中的
`cycle`、产品类型和已知样例后，备份旧文件再切换。仅校对版本不会为旧快照补写新字段。
原型快照、游戏 DLL 和加载器均留本地。

准备同构建的原型快照后，可显式启用[原版离线读回](../tests/test_offline_roundtrip.py)。默认 Python 回归无需本机数据或 SDK。

```sh
COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip -v
```

前七例预期面积分别为单窑水泥 56 格、制氢 72 格、三台旋转回转窑 168 格、制氢供窑 144 格、
面包 126 格、木材制蒸汽 78 格和机制砂 496 格。机制砂使用 4 台大破碎机、2 个三通，检查 144 和 96/min 两段干线流量、3 条直连及 2 段运输。第八例选中原版镜像单窑，要求 56 格且读回反射标志和端口一致。存在并行搜索器时另测机制砂的 4 条直连和 1 段运输，面积不变。三窑例显式限定 12 × 16，检查同型号设备按不同锚点正确还原。

测试在临时目录保存输入与报告，通过原版 DLL 解析蓝图版本、设备、配方和运输轨迹。
用读回的锚点、旋转、镜像和原型快照独立还原端口，核对线路起止方向、折点、逐格占用及运输原型对应的额定容量。
最后从读回的设备格框和运输格重算包围盒，核对 `surfaces` 的原型、方向、高度标记、起点、边长和每块位置。游戏内放置、通料和产量须另行实测。

### 柴油发电与雨养农场

先导出含 `fixed_recipe` 和 `crop_slots` 的快照，准备共仓搜索器和原版读回环境。运行以下检查，对照[设备实测](P0.md#柴油发电机与雨养农场2027-01-02)。

```sh
python3 -m unittest tests.test_lifts tests.test_native_layout tests.test_production -v
COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_buffers.BufferTests.test_generator_tier_is_checked_separately_from_fuel_recipe -v
COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_fixed_generators_and_rainfed_crop_schedule -v
npm --prefix frontend test -- --workers=1 -g '发电功率'
```

在工作台用自动地块、30,000 次计算、无显式外供复测。手动锁定未解锁的柴油发电机 II 时应提示相关研究。对照组解锁后核对油耗、烟囱和废气管道。土生产线要检查破碎机 A 口与升降机同层相向，回退升降机科技后不能出码。单独检查农场实际地块的土层、天气、肥力和地表铺设。

### 混凝土铺面

运行 `python3 -m unittest tests.test_blueprint_code tests.test_repack -v` 覆盖控制模板、负坐标整图平移、旧字符串表、损坏地表和重复压缩。按上节配置本机 SDK 后，运行以下两项。第二项需要本地历史归档。

```sh
COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_concrete_edges_with_installed_blueprint_parser -v
COI_SDK_INTEGRATION=1 COI_LAYOUT_ARCHIVE=local-data/benchmark/compact-v8/results python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_archived_blueprints -v
```

第一项借用两座独立回转窑控制跨度。36 × 10 应生成 38 × 12 的普通混凝土。按游戏读回的实际占格核对每条边向外一格。253 × 253 的生产区应恰好铺成一块，254 × 254 应铺成不重叠的四块，511 × 259 应铺成六块。第二项重编码旧布局，逆向还原导出平移、旧地表和旧版缺少的仓储字段后逐字节比较完整库内容。实际交给原版读回的是带四边铺面的新码。

验证其他自建蓝图时，可传入用例名到蓝图码的 JSON 映射，并指定尚不存在的输出路径。

```sh
bash tools/run_coi_sdk.sh \
  --validate local-data/coi/0.8.9.0/sdk-codes.json \
  --validate-output local-data/coi/0.8.9.0/sdk-report.json
```

### 整厂缓冲、跨层运输和支柱

生成新的 `prototypes.json` 时，核对 `storages` 的可储物料和原版端口。检查 `transport_geometry` 中的垂直升降标志、坡段长度、支柱半径与限高。旧快照只走平地。自动地块、主预算至少 3,000 次时启用跨层搜索。指定单层地块时不抬高运输。

```sh
python3 -m unittest tests.test_prototypes tests.test_buffers tests.test_layer_search tests.test_elevated_code -v
COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_buffers tests.test_layer_search -v
COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_elevated_code tests.test_offline_roundtrip -v
```

仓储用例同时覆盖单位仓、散装仓与流体仓。核对旧请求、缺仓、出码后物料、仓库未接通及裁掉仓库时的诊断。对同料既外供又外销的用例，厂内消耗 80/min，进仓只接外供的 10/min，出仓只接外销的 20/min。本机集成测试按快照遍历三类仓库的全部可储物料，逐级隔离其他仓型，分别核对进料、出料的物料和端口方向。

受控的十字交叉案例不含生产配方名或分流器。在 5×5 内只允许有升降证据的管道跨带，压回地面后应报冲突。长管必须在支承半径内提供中间柱。实测用例核对 48、96 和 72 钢/min 的设备、投入、净输出和面积。SDK 另核对原版管道的三维主点、首尾方向、逐格占用及支柱。工作台切换地面和架高层，确认升降点和需要抬高外接的端口可辨识。

受控走廊逐层阻塞至 Z=5，再阻塞全部可用层时必须失败。原版读回检查平带与散货带在 Z=2、Z=5 的坡段主点、净空和支撑范围，并逐仓比对物料。设置 `COI_LAYOUT_ARCHIVE` 为含 `codes.json` 和对应 `*.out.json` 的本机目录，可重新编码并从原版读回结果复算整个 XY 包围盒。

### 仓库优先级

运行 `python3 -m unittest tests.test_buffers tests.test_repack -v`。检查同料跨越两个方向、同一副产物转为目标、请求偏好无法覆盖自动策略，以及导入压缩保留原始卡车配置。

准备好上文的原版 SDK 后，运行 `COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_buffered_factories_and_belt_ramps -v`。在工作台生成面包 24/min，分别点小麦、面包、动物饲料仓，按[原版对照](P0.md#厂界仓库优先级2027-01-02)核对优先级与库存方向。界面没有优先级输入项。游戏内复查卡车能够进出仓库，物料能持续通过管带。

### 共仓整厂回归

先按[构建步骤](../README.md)编译搜索器并从对应游戏安装导出含 `storages`、`lifts` 和 `balancers` 的快照。输出目录应为新路径。以下命令依次运行离线单测、重算带仓整厂、用已配置的原版 SDK 复核游戏码。

```sh
python3 -m unittest tests.test_buffers tests.test_lifts tests.test_compare_layouts -v
COI_DENSE_WORKERS=4 python3 tools/compare_layouts.py --regression --baseline buffered --jobs 3 --output local-data/benchmark/new-buffered
COI_SDK_INTEGRATION=1 COI_LAYOUT_ARCHIVE="$PWD/local-data/benchmark/new-buffered" python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_archived_blueprints -v
```

[带仓基线](../tools/layout_baseline_buffered.json)冻结外供、配方、等级、目标和原整厂测量值。此组三例的每种物料都能由一座仓满足。逐仓汇总流量，同一仓有多个外口时只计一次。核对烟囱数量、废气连接、实际 XY 和边长差。升降机须逐台匹配锚点、设备旋转和物理口，等高带需从首格到末格核查支撑。离线读回无法验证持续运转。

### 固定第五轮结果的 29 项生产区回归

先按[构建步骤](../README.md)生成与系统匹配的并行搜索器，并重新导出带 `reflections` 和 `transport_geometry` 的快照。可执行 `python3 -m unittest tests.test_dense tests.test_supply tests.test_branch_packing -v` 验证并发可重复、非法输入、镜像、通道分流和退化保护。无二进制时跳过两个原生搜索器测试。以下命令以工况和子树两级并行为例。

```sh
COI_DENSE_WORKERS=2 python3 tools/compare_layouts.py --regression --baseline v5 --jobs 6 --output local-data/regression-1
bash tools/run_coi_sdk.sh --validate "$PWD/local-data/regression-1/codes.json" --validate-output "$PWD/local-data/regression-1/readback.json"
```

[第五轮差异](../tools/layout_baseline_v5.json)逐级继承[第四轮差异](../tools/layout_baseline_v4.json)和[第三轮基线](../tools/layout_baseline_v3.json)，核验完整摘要并绑定 Steam 构建、请求摘要、净产出和 30,000 档搜索。原 26 项有效布局须继续出码，面积不得增大，同面积的长宽差不得增大。原 3 项无有效码的工况仍核对物料账，不以预览面积计分。台数变化单列。玩家对照另要求型号、数量和各配方的机器分配一致。原先配平的方案须保持配平。`--baseline original` 可复核[初版记录](../tools/layout_baseline.json)。逐项完成即写入本地，最后生成 `regression.json` 和 `codes.json`。可在命令行追加工况名复现子集。省略 `--baseline` 时兼容旧命令，仍使用第三轮。设置 `COI_LAYOUT_REGRESSION=1` 的长测试对照第五轮。历史工况固定关闭整厂缓冲，保持原玩家对照边界。

### 官网样本对照

在 Build 27648622 快照上执行以下命令。`--output` 指向尚不存在的目录。第二条复用上述可选 SDK 环境。

```sh
python3 tools/compare_layouts.py --output local-data/comparison-1
bash tools/run_coi_sdk.sh --validate "$PWD/local-data/comparison-1/codes.json" --validate-output "$PWD/local-data/comparison-1/readback.json"
```

脚本仅用数值复现独立生成。玩家原图的面积取自[调研记录](P0.md)中的本机测量。严格检查外部物料、含副产物的净输出、锁定配方、机器型号与数量、校验及出码。未配平项须单列，不参与胜负。基础组默认打印 13 行，两个面包工况来自同一张原图，两个铁厂共用一个生成结果。`--iterations` 调整搜索预算，`--jobs` 控制并行度。游戏版本改变后需重新读回原图和测量边界。

复杂组可先用 `COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_compare_layouts -v` 核对全部物料账，再用 `python3 tools/compare_layouts.py --complex` 跑 17 个布局。可传入 `--complex 1119.1 542.13` 只测指定子图。对比时保留未出码与额外设备的数量。

## 官网 0.8.9 公开修订对照

先按上节准备 SDK、本机原版和搜索器。抓取器是唯一需要网站的步骤，默认续传到 Git 忽略区。已有快照用 `--offline` 按缓存的站点地图和修订表重建清单。新的抓取或独立重跑请换空目录。原版工具拒绝覆盖已有输出。

```sh
A=local-data/benchmark/official-0.8.9
python3 tools/fetch_official_blueprints.py --archive "$A"
bash tools/run_coi_sdk.sh --catalog "$A/revisions.json" --validate-output "$A/catalog.json"
COI_DENSE_WORKERS=4 python3 tools/official_benchmark.py --archive "$A" --workers 3
bash tools/run_coi_sdk.sh --catalog "$A/results/codes.json" --validate-output "$A/results/readback.json"
python3 tools/official_benchmark.py --archive "$A" --report
python3 tools/official_report.py --archive "$A"
COI_OFFICIAL_ARCHIVE="$A" python3 -m unittest tests.test_official_benchmark -v
COI_SDK_INTEGRATION=1 COI_LAYOUT_ARCHIVE="$A/results" python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_archived_blueprints -v
```

`manifest.json` 记录网站修订、日期、来源和原文摘要。`catalog.json` 保留混合合集的所有子图版本，仅导出同版本的实体、占格和端口。`cases.json` 中一个样本对应一个修订编号和从零开始的子图序号。相同工况按请求摘要复用结果。求解阶段复用 `results` 已有的同请求文件，在新目录重算时可复制原有的 `manifest.json`、`raw` 和 `catalog.json`。首遍无 SDK 读回时不计分。第二遍生成 `results.json`，离线报告为 `index.html`。便携 ZIP 内含纳入测试的原始修订、CSV、请求、报告和已生成的游戏码。原始合集内的旧版本保留原样，不参加比较。

[冻结工况](../tools/official_089.json)只记录原文摘要、人工核对的边界、尺寸及独立请求的结果。全仓、补测运输等级、不可储存物料的原图直管、两道工序四种口径分别汇总。只有两道工序对照核对等台数、等配方和名义净流量后计胜负。两端可能还有其它外接生产设施，不能将局部差值相加推算全厂面积。

### 加入 0.8.8 全系列

保留前述 0.8.9 目录，另建合并归档。全站核验用 `--all-revisions`，不按公告发布日期截断。已有原文时追加 `--offline` 即可只读网站缓存。SDK 逐张匹配当前版本及指定的三段版本号，允许后接一个小写补丁字母。历史图也使用本机 0.8.9 的原型和配方。

```sh
A=local-data/benchmark/official-0.8.8-0.8.9
python3 tools/fetch_official_blueprints.py --archive "$A" --all-revisions
bash tools/run_coi_sdk.sh --catalog "$A/revisions.json" --include-series 0.8.8 --validate-output "$A/catalog.json"
COI_DENSE_WORKERS=1 python3 tools/official_benchmark.py --archive "$A" --workers 10
bash tools/run_coi_sdk.sh --catalog "$A/results/codes.json" --validate-output "$A/results/readback.json"
python3 tools/official_benchmark.py --archive "$A" --report
python3 tools/official_report.py --archive "$A"
COI_OFFICIAL_ARCHIVE="$A" python3 -m unittest tests.test_official_benchmark -v
COI_SDK_INTEGRATION=1 COI_LAYOUT_ARCHIVE="$A/results" python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_archived_blueprints -v
```

### 单图压缩及上轮整厂重放

合成回归覆盖可拆运输与刚性约束、长通道、不可接纳候选回退、多配方、错误支承和非预期端口连接。仅在本机指定私有归档时，追加用户整图和 37 个旧版独立生成结果。新算法应能在旧布局上复现 7 项改善并保住其余工况。只校验当前独立生成的结果时可使用下一节的 `COI_FACTORY_ARCHIVE`。

```sh
python3 -m unittest tests.test_repack -v
R=local-data/benchmark/challenge-v8
COI_REPACK_ARCHIVE="$R" COI_REPACK_BASELINE=local-data/benchmark/compact-v7 COI_OFFICIAL_ARCHIVE=local-data/benchmark/compact-v8 COI_LOCAL_INTEGRATION=1 python3 -m unittest tests.test_repack -v
COI_FACTORY_ARCHIVE=local-data/benchmark/compact-v8 python3 -m unittest tests.test_trunks.TrunkTests.test_current_factory_regression -v
```

单图归档的 `source.json` 和 `challenge.json` 各包含一个名称到游戏码的映射。各自配套 `-catalog.json` 和 `-readback.json`。配置本机 SDK 后，可在临时目录重读这两份码。两者的写入版本均为 363，创建标记为 0.7.7、save 234。`--validate` 的严格版本匹配会返回非零，测试逐项核对诊断，不能忽略其他错误。

```sh
R=local-data/benchmark/challenge-v8
D=$(mktemp -d)
cp "$R/source.json" "$R/challenge.json" "$D/"
for p in "$D/source" "$D/challenge"; do
  bash tools/run_coi_sdk.sh --catalog "$p.json" --include-series 0.7.7 --validate-output "$p-catalog.json" || exit 1
  bash tools/run_coi_sdk.sh --validate "$p.json" --validate-output "$p-readback.json" || test -s "$p-readback.json" || exit 1
done
COI_REPACK_ARCHIVE="$D" python3 -m unittest tests.test_repack.RepackTests.test_archived_factory -v
```

工作台实测请在真实数据页打开“导入压缩”，粘贴游戏码或选择 TXT。核对仓库计入的完整投影、下载内容及返回原图。原版读回核实每个实体的原型、仓内物料、配方、端口与 XY 占格，再按层核实每条运输的全部占格与柱脚支承。输入和下载结果都需在游戏内单独核对外接与吞吐。

### 当前整厂回归

使用上一步的已下载目录，新建一个空的复测目录。只复跑整厂可复用同一版原图的 303 份生产段结果，省略复制结果的 Python 块则会重跑全部工况。原归档的输入、生成码和报告保留。以下命令需要当前快照、已编译的原生搜索器和离线 SDK。

```sh
A=local-data/benchmark/official-0.8.8-0.8.9
F=local-data/benchmark/compact-rerun
mkdir -p "$F/results"
cp -r "$A/manifest.json" "$A/catalog.json" "$A/raw" "$F/"
python3 - "$A" "$F" <<'PYTHON'
import json, pathlib, shutil, sys
a, f = map(pathlib.Path, sys.argv[1:])
sections = {c['job'] for s in json.loads((a/'cases.json').read_bytes())['samples'].values()
            for c in s['cases'] if c['mode'] == 'section'}
for job in sections:
    shutil.copyfile(a/'results'/f'{job}.out.json', f/'results'/f'{job}.out.json')
PYTHON
COI_DENSE_WORKERS=10 python3 tools/official_benchmark.py --archive "$F" --workers 1
bash tools/run_coi_sdk.sh --catalog "$F/results/codes.json" --validate-output "$F/results/readback.json"
python3 tools/official_benchmark.py --archive "$F" --report
python3 tools/official_report.py --archive "$F"
COI_LOCAL_INTEGRATION=1 COI_FACTORY_ARCHIVE="$F" COI_OFFICIAL_ARCHIVE="$F" python3 -m unittest tests.test_trunks tests.test_official_benchmark -v
COI_SDK_INTEGRATION=1 COI_LAYOUT_ARCHIVE="$F/results" python3 -m unittest tests.test_offline_roundtrip.OfflineRoundtripTests.test_archived_blueprints -v
```

[整厂基线](../tools/layout_baseline_v7.json)固定当前修订的 37 个原工况、请求摘要和尺寸。每项须出码并核对 SDK 投影、生产账、仓储及直管流量，再按面积、长宽差检查退步。额外运输等级、旧直管对照和历史修订不重复计数。原有 `official_088.json` 和 `official_089.json` 的结果仍作为回归下限。

已完成的归档可直接从 `--report` 一步复算。重新求解请在空目录复制 `manifest.json`、`catalog.json` 和 `raw/`，再从 `--workers` 一步开始。用 `--prepare` 仅重建请求、原图尺寸与子图索引。两版生产段和 0.8.9 整厂沿用 30,000 的基础预算。0.8.8 整厂默认 3,000，可用 `--full-iterations` 增加，复算报告时也要传入同值。预算参数不等于内部实际移动次数。

[0.8.8 基线](../tools/official_088.json)按原文摘要和子图序号绑定整厂边界。原图几何和归属摘要、独立请求的尺寸与未计分原因用于回归。报告可按后缀和修订范围筛选。整厂包括出入厂仓储，特殊直管按单独请求列出。生产段保留逐图结果，另在选定范围内按相同请求选取人类面积最小、同面积长宽差最小的一段。两种统计都保留未出码和台数不一致的情况。`results.json` 的 `coverage` 包含分版、当前和历史汇总。便携包的 `核验清单.csv` 可逐修订核对原图版本、入选子图与原文 SHA-256。

## 前端构建与回归

日常运行使用现成的静态文件。改动 `frontend/src/`、依赖或 `examples/` 合成样本后，需要同步更新 `coi_blueprint/web/` 中的 JS、CSS 和许可汇总。以下步骤在 Node.js 22 和 npm 10 下验证过。首次安装依赖及 Chromium 需要网络或可用的本地缓存。

```sh
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix frontend exec -- playwright install chromium
npm --prefix frontend test
```

构建包含 TypeScript 检查。Linux 上浏览器测试还需要 Chromium 的系统库，Playwright 的 `install --with-deps chromium` 可一并安装，可能需要管理员权限。

默认 Playwright 回归用合成或模拟目录，无需本机规则包。已有本地包时可运行
`COI_LOCAL_INTEGRATION=1 npm --prefix frontend test`，追加真实规则目录、科技进度和从面包切换到多机水泥的检查。集成测试模拟同步结果，不读取个人存档。
确认切换后保留搜索预算、请求不带地块尺寸，结果可复制游戏蓝图码。

Playwright 在 `127.0.0.1:8767` 启动独立的临时服务，验证默认 6 台设备和 3 条内部线路、物料追踪与平衡、预算切换、过期结果与冲突布局的导出限制、蓝图文件往返及手机视图。按需复查缩放、拖动和侧栏调整，网络节点位置变化不应改变地块坐标。

用 `npm --prefix frontend test -- --workers=1 -g '刷新|草稿|默认示例不可行'` 复测刷新。编辑后直接刷新，核对首次生成请求中的多目标、零外供、锁定配方、计算次数和最新同步科技。删掉的行和暂时空白的数量应保持原样。点击“恢复示例目标”后再次刷新，应使用目录示例。浏览器禁止存储时仍可编辑和计算，页面应提示无法保存。

## 随实现补充的验证

每项功能落地时把实际测试命令补到此处。以[验收场景](REQUIREMENTS.md)为基础，优先使用可公开的合成数据。

- **编解码**。记录游戏构建号、样本来源、唯一改变的变量和预期。解码、重编码、再解码，比较建筑类型、相对坐标、朝向、配方和连接。将内部往返、原版 DLL 读回和后续同构建的实际导入分别记录。
- **生产与物流**。独立重算物料平衡和各段吞吐，覆盖循环、科技不足、共享中间品、端口方向、重叠、跨层、越界和断路。主动破坏一条连接，确认校验器能定位错误。
- **优化与规模**。小例子用穷举对照可行性与目标值。大例子固定输入、版本、种子、线程与预算，比较耗时、峰值内存和质量。单独测试超时分支。
- **界面与离线**。断网完成配置、规划、预览和导出。2D 编辑和 3D 检查在对应功能接入后复查。

交接时写清命令、环境、预期、实际结果及未验证项。游戏内证据注明构建号，避免提交个人存档和本机路径。

## P0 规划算法对照

以下为合成问题和预期结果，不引用任何版本的游戏数值。各项都要记录实际运行结果，不能把手算答案当作已跑过的测试。

| 用例 | 固定输入 | 可核对的结果 |
| --- | --- | --- |
| 共享生产线 | 甲机满载每分钟产 30 A，乙机消耗 20 A 产 10 B。目标为净输出 60 A 和 20 B。无外供 A、B，允许部分负载 | 乙机至少 2 台，需要 40 A。甲机需生产 100 A，至少 4 台。总数最少 6 台 |
| 科技变化 | 沿用上一例。新科技只增加每分钟产 60 A 的高级甲机，目标为设备数最少 | 完成科技后最少 4 台，取消后恢复 6 台，排队中的科技不能生效 |
| 循环回收 | 每分钟 10 A 生产 6 B 与 4 C。可将 4 C 回收为 4 A。目标为 12 B，C 禁止外排 | 每分钟加工 20 A，回收 8 A，需补充 12 A。关闭回收后无稳态解。启动原料另验 |
| 跨区容量 | 两个分区各需 40 A，共用一条容量 60 A/min 的唯一入口 | 至少缺 20 A/min。增加容量 20 的第二入口仅证明总容量够，仍要检查实际可达性 |
| 空间与超时 | 固定端口与矩形，分别设置已知通路、唯一通路被占、提前耗尽预算 | 有通路时给出路径。限制在固定布局下的阻塞须明确作用范围。预算耗尽且未找到候选时返回未解 |
| 规模扩展 | 复制首个生产问题 1、16、256 次。先禁止跨区共享，再允许共享并限制干线容量 | 独立区最少分别为 6、96、1536 台。共享后重算供需和边界，不能沿用独立区最优值 |

对照时分别记录生产求解、布局、布线、校验的耗时和峰值内存。固定硬件、线程、算法版本、种子与预算，先跑确定性基线，再在相同输入上比较候选算法。汇总成功数与总数、超时数、已证明不可行数、违规类型、占地、物流长度及跨层次数。对可穷举规模记录与最优值的差距。千设备用例仅测物料平衡时不能声称整厂可布线。

## 后续真实游戏复验

使用[样本矩阵](PLAN.md)逐项核实。记录最新稳定版、Steam 构建、游戏内版本、难度、规则来源、导入结果、实际放置结果和运行证据。给定足量原料、人员、电力和下游容量，预热后按完整生产周期计量，记录窗口长度、期初期末库存和对外净输出。分别标注解码成功、游戏接受、放置成功、连通和达到目标产量。任何未测环节保留未验证状态。
