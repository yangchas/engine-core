<div align="center">

<img src="docs/assets/hero-banner.svg" alt="Cobra engine_core：实时行情、编排、策略与情绪演化" width="100%">

![Python](https://img.shields.io/badge/Python-核心引擎-0F1B31?style=flat-square&logo=python&logoColor=38BDF8) ![C++](https://img.shields.io/badge/C%2B%2B17-tickd-0F1B31?style=flat-square&logo=cplusplus&logoColor=38BDF8) ![Go](https://img.shields.io/badge/Go-guardiand-0F1B31?style=flat-square&logo=go&logoColor=10B981) ![Storage](https://img.shields.io/badge/Redis%20%2B%20TDengine-数据底座-0F1B31?style=flat-square)

[系统架构](#1-系统全景架构与工程铁律) · [核心模块](#2-八大核心模块) · [策略与演化](#3-多柱策略与跨日演化) · [交易时钟](#4-交易时钟与双轨交付) · [存储与降级](#5-存储与降级) · [红队门禁](#6-五关红队门禁) · [构建运维](#7-仓库与运维)

</div>

`engine_core` 将 A 股行情采集、交易日编排、数据管道、市场情报和策略计算放在同一仓库。C++ 采集微观盘口，Go 调度交易日任务，Python 负责数据、因子、策略与报告；各层通过明确的数据和时间边界协作。

## 1. 系统全景架构与工程铁律

![数据流的 3D 光流概念图](docs/assets/dataflow-concept-3d.jpg)

*水晶涡轮 tickd → 双圆柱库与截停阀 / 琥珀道岔 guardiand → 热力立方、演化雷达与天平交易台 → 双轨终端。*

![五层系统架构：采集、编排、数据、策略与交付](docs/assets/system-architecture.svg)

- **时点一致性**：PIT 快照和跨日历史按可用时间读取；历史结果不能充当运行时输入。
- **Missing ≠ Zero**：缺失保留缺失语义，不能把未知行情当作零。
- **单账户组合**：统一组合用账本管理策略柱和持仓，避免把独立策略收益简单相加。
- **写入错峰**：盘口时序写入设置截止点，盘后重任务受负载门限和调度控制；具体写入行为以部署配置为准。
- **配置边界**：策略支持 `on`、`drain`、`off`，邮件开关独立；配置经解析与校验后生效。

> [!IMPORTANT]
> 降级可以更换数据来源，不能悄悄更改字段语义；确定性回放也不能证明生产批次具有相同输入完整度。

## 2. 八大核心模块

![八大模块图谱](docs/assets/module-constellation.svg)

| 子系统 | 入口与职责 | 数据边界 |
|---|---|---|
| 行情采集 | `native/tickd/`：Protobuf 解码、盘口与竞价计算、分钟环形缓冲 | 消费行情流，写热态视图与时序数据 |
| 编排 | `native/guardiand/`、`src/engine_core/guardian/`：日历、DAG、门禁、重试及 ladder | 调度任务；数据就绪与任务成功分别判断 |
| 数据底座 | `data_pipeline/`、`storage/`、`slices/`：数据读取、参考快照与归档 | Redis 热层、TDengine 与 PIT 参考数据 |
| 竞价与收盘 | `auction_panorama*.py`、`close_review.py`、`story_composer.py`、`tradability_funnel.py` | 形成竞价矩阵和复盘事实与展示 |
| 情绪因子 | `sentiment_review/factors/`：全市场、极值、梯队与题材竞争因子 | 基于可用事实计算，缺失仍为缺失 |
| 策略与组合 | `strategy_engine/engine.py`、`regime.py`、`selector.py`、`ledger.py`、`unified_portfolio.py` | 选择、执行模拟与单账户账本分层 |
| 跨日演化 | `strategy_engine/market_evolution.py`、`market_history.py` | 按交易日保存历史；前日收盘指标仅在完整时参与 |
| 交付与验证 | `strategy_engine/mailer.py`、`email_board.py`、`scripts/redteam_gate.py` | 策略与市场邮件分轨；红队校验运行配置及回归 |

规模按本工作树统计：`src/engine_core` 319 个 Python 文件；`native/tickd` 82 个 `.cpp/.h/.hpp` 文件；`native/guardiand` 递归 9 个 Go 文件；`tests` 有 439 个 `test_*.py` 文件。文件数不是功能数，也不是测试用例数。

## 3. 多柱策略与跨日演化

![三轴情绪演化和策略矩阵](docs/assets/evolution-matrix.svg)

| 策略 / 组合 | 作用与参考时点 |
|---|---|
| `unified_ab50_dtcool0` | 统一账户组合 |
| `egc45_expectation_gap` | 题材预期差容量，09:45 |
| `egc45_evo_gated` | 演化门控对照，09:45 |
| `b1_dual_green` | 双模绿灯，09:45 |
| `c6_300_ice_pos20_top5` | 冰点策略，09:30 |
| `dt_s3_seat_follow` | 龙虎榜席位跟随，09:30 |

表中是代码提供的策略，并非当前启用状态。`on` 允许运行，`drain` 仅处理退出，`off` 关闭；各策略邮件另有开关，实际状态以部署配置为准。

演化引擎把前序衰竭、旧王退位和盘中回流汇聚为出清评分与告警。`clean_div45` 排除上市不足 5 日的 N/C 新股，以降低新股对净分化的扰动；值达到 3.5 时产生 `DIV45_BLEED` 告警。相关输入缺失时不能假定分数完整；告警与策略决策是不同层次。

## 4. 交易时钟与双轨交付

![交易日时间线](docs/assets/trading-day-timeline.svg)

时间线展示关键参考节点，实际触发由日历、配置、依赖和数据就绪共同决定。

| 轨道 | 代码 | 主要内容与参考时点 |
|---|---|---|
| 策略执行 | `strategy_engine/mailer.py` | 策略选择、组合和账本；竞价、开盘及盘后时段由配置决定 |
| 市场情报 | `email_board.py` 与竞价、收盘渲染 | 09:26 竞价、09:35 / 09:45 开盘、17:40 收盘等视图 |

## 5. 存储与降级

| 层 | 职责与例子 |
|---|---|
| Redis | `q2:*` 实时快照、`core:auction:full:*` 竞价视图，以及热板和涨停池缓存 |
| TDengine | 五档 tick、竞价快照、日线及指标；参考快照支持 PIT 读取 |
| 运行总账 | 盘前市场历史、演化历史和 shadow 账本记录，用于跨日与组合状态 |

当 `tickd` 不可用，`guardiand` 的 ladder 可在主任务失败或超时后请求降级：竞价可由替代来源构造标准事实，开盘报告可使用热板与昨日高标，涨停池可按节点和预算使用替代来源。来源、覆盖与可用字段可能不同，消费方仍须识别缺失；盘后数据链路另受调度和负载约束。

## 6. 五关红队门禁

`scripts/redteam_gate.py` 运行策略、组合、静态数据、演化和门禁测试，并按以下五个检查面报告：

1. overnight and drain；
2. close recap fan-out；
3. switch matrix；
4. clean configuration；
5. guardian and static refresh。

`--check-live` 在测试通过后进一步只读检查部署配置、策略模式和 guardian 校验。五关共用测试套件结果；它们不是五次相互独立的测试运行。真实发布闸门另行执行，不由此脚本的 PASS 替代。

## 7. 仓库与运维

<details>
<summary>目录与构建、验证命令</summary>

```text
src/engine_core/       Python 核心、数据管道、策略、报告与 guardian 适配
native/tickd/         C++17 行情采集
native/guardiand/     Go 编排守护进程
examples/             运行入口与真实数据夹具捕获
scripts/              校验脚本
 tests/               测试及真实响应夹具
 docs/                设计文档与视觉资产
```

```bash
# Python 回归与线上配置只读校验
PYTHONPATH=src:. "$VENV_PYTHON" scripts/redteam_gate.py --check-live

# tickd 构建与自检
(cd native/tickd && CORE_DATA_ROOT="$CORE_DATA_ROOT" bash make.sh --self-test --out=build/tickd)

# guardiand 构建及配置校验
(cd native/guardiand && go build ./...)
"$CORE_DATA_ROOT/guardian-native/guardiand" validate "$CORE_DATA_ROOT/guardian-native/config.json"
```

在由 supervisor 管理且经运维授权的部署中，可使用 `kill -TERM "$(pgrep -x guardiand | head -n 1)"` 请求停止，由 supervisor 按其配置拉起；先确认进程和部署环境。

</details>

更多细节见 [架构文档](docs/ARCHITECTURE.md) 和 [tickd 说明](native/tickd/README.md)。
