# 验证指南

## 当前可运行的检查

在仓库根目录运行，使用 Python 3 标准库。

```sh
python3 tools/check_docs.py
git diff --check
git diff --cached --check
python3 -m unittest discover -s tests -v
```

第一项检查入口文件、仓库内 Markdown 相对链接和从首页的可达性。CI 在推送和拉取请求时执行同一脚本。脚本只处理普通行内链接，不校验网址、标题锚点或游戏行为。

这组 Python 检查无需本机游戏、SDK 或第三方数据。合成用例应输出 6 台设备和 A/B 净产量 60/20 每分钟，生成的内部蓝图经独立校验通过。

```sh
python3 -m coi_blueprint plan examples/minimal_request.json
python3 -m coi_blueprint generate examples/minimal_request.json
python3 -m coi_blueprint validate examples/minimal_blueprint.json
python3 -m coi_blueprint.server
```

打开默认首页复核合成用例。HTTP 回归覆盖静态资源、文件访问范围、`/health`、`/catalog`、`/plan`、`/generate` 和 `/validate`，包括畸形输入和非轴向线路。

## 可选本地规则包集成

准备 [README 的本地规则包](../README.md)。有匹配的 `prototypes.json` 时执行下列正例，文件留在被 git 忽略的本地目录。

```sh
coi_data_dir=local-data/coi/0.8.9.0
python3 -m coi_blueprint generate /dev/stdin --data-dir "$coi_data_dir" -o "$coi_data_dir/cement-result.json" <<'JSON'
{
  "targets": {"Product_Cement": 3},
  "external_supply": {"Product_Limestone": 9, "Product_Coal": 1.5},
  "rectangle": {"width": 64, "length": 16, "height": 1}
}
JSON
python3 -m coi_blueprint generate /dev/stdin --data-dir "$coi_data_dir" -o "$coi_data_dir/hydrogen-result.json" <<'JSON'
{
  "targets": {"Product_Hydrogen": 1},
  "locked_recipes": {"Product_Hydrogen": "WaterElectrolysis@ElectrolyzerT2"},
  "rectangle": {"width": 64, "length": 16, "height": 1}
}
JSON
python3 -c 'import json, sys; json.dump(json.load(sys.stdin)["blueprint"], sys.stdout)' \
  < "$coi_data_dir/hydrogen-result.json" | python3 -m coi_blueprint validate /dev/stdin
```

水泥例应含一台回转窑，制氢例应含 `LandWaterPump`、`ElectrolyzerT2` 和一条内部供水线路。
两例应返回 `report.valid: true` 和 `B` 开头的蓝图码。仅有社区包时仍可规划和预览，
`blueprint_code` 应为空并提示缺少快照。

- 水泥例改用 1 × 1 × 1 地块，应报告占格越界并阻止编码。CLI 在顶层几何报告无效时返回非零。
- 制氢例改为目标 `Product_Gravel=1`，锁定 `Product_Gravel` 为 `RockCrushing@Crusher`，外供 `Product_Rock=1`。该配方的原型入口在 `z=2`，单层布局应提示超出当前几何支持范围，且不生成代码。
- 在 `/?data=coi` 检查中文目录、预览、外接虚线和调试 JSON。数据目录缺失时先显示加载错误，恢复配置后在同一模式重试。默认首页始终可运行合成用例。
- 科技面板分别选探索、仅初始和指定节点，检查请求中进度字段缺省、空数组和节点列表。搜索并取消必要前置时检查受影响后继。设备阶段上限独立过滤，显式零预算与零外供参与计算。
- 可选本地图标通过 `/icons/products/...` 和 `/icons/machines/...` 读取。未知文件和路径穿越返回 404，缺失图标回退到内置图形。

## 可选开发工具与离线读回

更新原型需要 Linux 上的 .NET 8 SDK 和 ICU、本机 Steam 原版安装及对应 `appmanifest_1594320.acf`，以及自行准备的外置 `ValTest.dll`。设置 `COI_INSTALL`、`COI_MANIFEST` 和 `COI_VALTEST` 指向这些本地文件。需要自定义 Managed 目录时另设 `COI_MANAGED`。运行期仅消费 JSON。

```sh
bash tools/run_coi_sdk.sh
```

默认写入 `local-data/coi/0.8.9.0/prototypes.json`。同名文件存在时校对游戏版本和 Steam Build，
保留已有输出。可用 `--output` 指定新的本地路径。原型快照、游戏 DLL 和加载器均留本地。

准备同构建的原型快照后，可显式启用水泥与制氢的离线读回回归。默认 Python 回归无需本机数据或 SDK。

```sh
COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip -v
```

测试在临时目录保存输入与报告，通过原版 DLL 检查文本解析、版本、设备、配方和管道轨迹。端口由读回的设备锚点和原型快照独立还原，容量按读回的运输原型在快照中核对。如需验证实际导入、放置、通料和产量，可另行在游戏中复验，本轮验收无需进游戏。

验证其他自建蓝图时，可传入用例名到蓝图码的 JSON 映射，并指定尚不存在的输出路径。

```sh
bash tools/run_coi_sdk.sh \
  --validate local-data/coi/0.8.9.0/sdk-codes.json \
  --validate-output local-data/coi/0.8.9.0/sdk-report.json
```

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
`COI_LOCAL_INTEGRATION=1 npm --prefix frontend test`，追加真实规则目录和科技进度检查。

Playwright 在 `127.0.0.1:8767` 启动独立的临时服务，验证默认 6 台设备和 3 条内部线路、物料追踪与平衡、预算切换、过期结果与冲突布局的导出限制、蓝图文件往返及手机视图。按需复查缩放、拖动和侧栏调整，网络节点位置变化不应改变地块坐标。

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
