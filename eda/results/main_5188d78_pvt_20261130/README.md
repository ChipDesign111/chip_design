# 当前 main 四角完整验证

> 历史验证记录：数据仅适用于报告注明的输入版本；“当前”指该次运行时的状态。公开副本经过环境标识脱敏，校验范围见公开材料说明。

**后续状态（2026-12-10）：按新要求重新检查，旧DRC/ERC残项不再豁免，恢复原LVS容差后出现42项属性不一致，本版不满足当前验收。见[严格复验](../zero_residual_baseline_20261210/README.md)。下文保留当时规则和结果，不改写历史数值。**

基于 main `5188d78`，实测源码 `067017e`，工作分支 `feat/pvt-signoff-20261129`。完整功能回归、全新综合及34步实现、四角SDF、同DB逐角SRAM STA与Lab5均已通过；结构化结果和输入SHA见 [summary.json](summary.json)。

## 修复与代价

- POR/NDM各增加一级上升沿重定时，保留两级下降沿请求采样及下降沿释放。请求须保持两个下降沿及随后的上升沿，最坏识别延迟2.5周期；独立JTAG TAP复位保持原接口。SS初始复位动态事件由2054条降为0。
- 组合单元由仅检查TT表改为检查四角原生表并集，Genus、Innovus及CTS统一避开219种组合单元。FF−40/FF0原有40/46条负IOPATH截零均归零，未改库、SDF或时序约束，自动门控保留。
- 增加原生引脚二极管及仅对残余违规网络的高层重布；实际修复两个引脚，其中一个需要重布。独立检查点试验及正式流程均核对天线/DRC。
- 优化目标Setup/Hold为0.20/0.07ns，验收仍为0.10/0.05ns，周期20ns。

综合单元面积 **2.231744mm²**，含一个原生8KiB SRAM；71807个单元、430个自动门控、零数据锁存器。相较该次修复前5188d78四角实现的2.086844mm²增加约 **0.144901mm²**，主要来自保守的四角单元筛选。最终Density **83.666%**（此前77.761%），后续增加算子须重新评估空间。Die **1940×1940µm / 3.7636mm²**；Seal Ring外框 **1980×1980µm**。

## 四角静态时序

| 标准单元/IO/SRAM匹配角 | Setup WNS | Hold WNS |
| --- | ---: | ---: |
| TT 1.80V / 25°C | 3.545ns | 0.158ns |
| SS 1.62V / 125°C | 0.194ns | 0.332ns |
| FF 1.98V / 0°C | 5.001ns | 0.076ns |
| FF 1.98V / −40°C | 5.169ns | 0.069ns |

总TNS与违规路径均为0；max-cap、max-transition、max-fanout、max-length违规均为0。四角RC实际温度读回一致，使用同一供应的typical RC表，不代表独立min/max RC、SI或IR/EM签核。原生输入和最终物理数据库在只读PVT审计及Lab5前后SHA一致。

## 功能、后仿及SRAM

41组计算、8组DMA、完整SoC、启动/调试回归通过；POR/NDM各80个复位相位及各320个活动SRAM场景通过，1282次接受写入与实际写入一致；32组RAW及DMA故障/模式切换/流水线失效检查通过。SoC **2706拍，硬件计数2701拍，NPU952拍**，与该次main基线一致。

四角分别 **26组SDF＋1组unit-delay对照**，合计104组SDF与4组对照均通过。每角初始复位、工作、最终复位动态时序事件均0；回标error、缺失实例、缺失检查、负IOPATH截零及负路径调整失败均0。10组BEGIN→END benchmark在四角周期一致。原生PAD零时刻信息及其他SDF warning原文保留，不宣称所有日志warning为0。

| 同DB逐角SRAM STA的最差值 | Setup | Hold |
| --- | ---: | ---: |
| 输入半周期 | 2.410ns | 9.765ns |
| 输出半周期 | 0.291ns | 10.905ns |
| 共同复位→请求 | 5.048ns | 10.919ns |

## Lab5与交付

LVS正确；Antenna **62项0违规**，Wire Bond **64项0违规**。post-dummy DRC原始2426项，参考流程排除后无剩余非零规则；ERC仍为7项层次/977项展开、**ERC Clean=false**，逐对象核对的原生PAD/外衬底参考流程残项保留，不称完整foundry签核。

Lab5首次启动被20GB项目存储门禁阻止，未执行检查。完整后仿及历史轮次逐文件SHA校验后无损压缩归档，再从同一物理DB新建Lab5目录，最终通过；门禁未改动。失败记录与新成功回执均保留。

- 物理：`/home/USER/Desktop/fullstack_chipdesign/uploads/20261130_061714_067017e`
- Lab5：`/home/USER/Desktop/fullstack_chipdesign/uploads/20261130_081951_layout_signoff_067017e`
- 最终GDS：上述Lab5目录的 `soc-stu/layout/workspace/my_soc_top_postDummy.gds`，SHA见summary；网表、DEF、SPEF/SDF与DB保留在物理目录。
- 本地完整轻量证据：`lab5/native_pvt_layer_rebuild_20261130`（仓库外）；已逐文件SHA校验回传。
- 原后仿上传目录留`ARCHIVED.json`，可按`uploads/cold_archives`内SHA清单恢复完整记录；授权模型留服务器。

未新增临时工具脚本到源码目录；正式四角、映射与天线修复工具保留。自动审批拒绝本地缓存删除，6个忽略的`__pycache__`暂留，核心源码与结果已整理。
