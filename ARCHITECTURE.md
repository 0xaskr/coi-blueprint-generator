# COI 蓝图生成器架构

## 1. 系统边界

Windows 与 WSL 共用 Python 离线核心和预构建的 React 工作台。以每分钟的目标净产量、外供上限和科技为输入，依次求解物料平衡、端口网络和空间布局。通过几何与原版契约校验后才可输出游戏码。游戏资源、个人进度和第三方蓝图留在本机。

## 2. 仓库结构

### 代码与测试入口

| 入口 | 职责与依赖 | 在仓库根目录验证 |
| --- | --- | --- |
| [CLI](coi_blueprint/cli.py)、[本地服务](coi_blueprint/server.py) | 解析输入，共用规划与生成接口 | `python3 -m unittest tests.test_cli tests.test_server` |
| [规则包](coi_blueprint/game_data.py)、[科技进度](coi_blueprint/progress.py) | 读取静态快照与本地进度，区分可用和未知 | `python3 -m unittest tests.test_game_data tests.test_progress` |
| [生产](coi_blueprint/production.py)、[网络](coi_blueprint/native.py)、[仓库](coi_blueprint/buffers.py) | 按科技求配方、设备、流量、端口和仓型 | `python3 -m unittest tests.test_production tests.test_native_layout tests.test_buffers` |
| [布局](coi_blueprint/layout.py)、[几何](coi_blueprint/geometry.py) | 搜索后重新验证。可选 C++ 搜索器只接收匿名几何 | `python3 tools/build_dense.py`，再运行 `python3 -m unittest tests.test_dense tests.test_geometry` |
| [编码](coi_blueprint/blueprint_code.py)、[单图压缩](coi_blueprint/repack.py) | 新建蓝图和保留原图配置的两条路径 | `python3 -m unittest tests.test_blueprint_code tests.test_repack` |
| [工作台](frontend/src/main.tsx) | 本地 HTTP 接口与用户交互 | 安装前端依赖后执行 `npm --prefix frontend run build` 和 `npm --prefix frontend test -- --workers=1` |
| [原版读回](tools/coi_sdk/Program.cs) | 独立开发工具，依赖本机游戏、.NET 与匹配构建 | 按[验证指南](docs/VALIDATION.md)配置后运行 `COI_SDK_INTEGRATION=1 python3 -m unittest tests.test_offline_roundtrip` |

### 文档与 Agent 入口

[Agent 入口](AGENTS.md)提供任务导航，[文档索引](docs/index.md)列出各主题的唯一维护位置。

## 3. 公共契约与不变量

[模块契约与求解策略](docs/ARCHITECTURE.md)逐项定义物料守恒、仓储和排放、坐标、占地排序、快照约束、接口及失败处理。[设计索引](docs/design-docs/index.md)收录专题取舍。生产可行、几何有效、原版可读、实机达产需要各自的证据。

## 4. 验证边界

在 Python 3.10 及以上运行 `python3 -m unittest discover -s tests -v`。合成样本验证局部规则，本地集成测试验证快照和历史工况。涉及导出时还须用原版读回，核对实际配置、几何与版本。界面改动需重建浏览器产物并走用户入口。详见[验证指南](docs/VALIDATION.md)与[验收记录规范](CONTRIBUTING.md#测试与验收)。

## 5. 发布与兼容性

[项目元数据](pyproject.toml)标识工具版本。游戏构建、蓝图库和存档版本独立核对。Windows 离线包由[打包工具](tools/build_windows.py)构建。更新前保留可用包，按[运行指南](README.md)检查服务、生成、导入与导出，回退时保留个人数据。
