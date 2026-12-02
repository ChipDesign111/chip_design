# 当前设计说明

2026-11-19 FPGA：用户一键批测 **62/62 PASS**，3154 个结果字全部匹配，12 组完整 SoC 加速比齐全。HAR batch4 为 154660/3370 拍（45.89×），RAW full batch4 为 180229/12349 拍（14.59×）。板测完整周期含固件自检，与下方 BEGIN/END 应用区间口径不同；实际记录见[FPGA 板测报告](../fpga/results/board_20261119_172402/README.md)。

2026-11-19：不修改 CPU 的启动与调试修复已接入 unavailable 状态、Boot ROM
ready 条件回跳及调试 AXI 桥的系统复位。变更、验证范围及新旧周期区别见
[启动与调试修复](boot_debug_guard.md) 和 [源码与测试记录](boot_debug_guard.json)。
下方旧完整 SoC 周期、EDA/SDF 和板测记录属于各自归档的 RTL 基线。

全部前仿入口、覆盖范围、当前 RTL 同源证据、周期及历史待补专项集中在 [当前 RTL 前仿汇总](presim_summary.md)，其中列全 **42 条模型/输入配置的加速比**，并单列 **perf.py 的 batch=1/2/3/4 独立计时**。新增源码/输入/日志绑定见 [perf 记录](perf_validation.json) 和 [CPU/HAR 补测](speedup_supplement.json)。

当前 RAW 后端已接入 main 的 PyTorch FX 前端，保留原整数模型及 HAR 接口。新图与原整数基准分别测量，详见 [前端接入与26次SoC验证](raw_frontend.md) 和 [源码／固件／结果记录](raw_frontend_validation.json)。

RAW 编译器现默认启用 batch=2..4 的跨样本权重复用，四样本 `64→32` 从原逐样本的 15,919 拍降为 12,311 拍（1.293×），权重流量由 8 KiB 降至 2 KiB；跨块、边缘、多层及容量回退均已验证。见 [批处理调度与对照](raw_batch_reuse.md) 和 [最终验证记录](raw_batch_reuse.json)。

原训练模型 HAR 模式相对四项展开纯 CPU 的 batch=1/2/3/4 加速比分别为 **33.84× / 39.68× / 56.51× / 58.78×**；双方统一计算至全部结果写入 SRAM，详见 [HAR 加速比与测量口径](har_speedup.md)、[原始记录](har_speedup.json) 和 [batch=3 补测](speedup_supplement.json)。原默认 HAR 前仿仍为 2700/2695 拍，DMA/MAC 总重叠为 500 拍。

最新完整整合验证（287ae40）：保留main266bca3的16-MAC/INT22/取指缓存核心，接入公共复位、TT单元选择和WB/版图完成与签核流程。密度74.633%，Setup/Hold +0.350/+0.050ns；16组SDF及1组功能对照全过，全部阶段动态事件与负IOPATH截零0；WB64项0、LVS正确。参考流程DRC/ERC残项及TDO工具警告单列。[最终结果及来源SHA](../eda/results/main_266bca3_integration_20261113/README.md)。下列72.509%等值是整合前main历史基线。

main 现包含取指行缓冲、缩短后的 DMA 写响应，以及同一套 RTL 上的 reuse8 固件。共享 SRAM 事务复位仍在 RTL 里。下面的面积、SDF 和 FPGA 数字都属于各自的归档版本，不是这次合并新做的物理签核。该次验证缓存一致性与 DMA 优化的匹配数据、测试入口和面积/时序比较见 [优化报告](performance.md)。

2026-11-13：当前 RTL 将 NPU 共享乘法器由 32 个减为 16 个，FC1 改为四个 8 输出×2 lane 相位，并把 bias 内部存储收为 INT22。本地完整回归通过，batch=4 SoC testbench/硬件为 2700/2695 拍、NPU 为 952 拍、FC1/FC2 发射为 512/64。同源 34 步 EDA 完成，最终密度 72.509%，20 ns Setup/Hold 为 +0.335/+0.050 ns；最终数据库 MAXIMUM SDF 与 unit-delay 对照 11/11 功能通过，工作窗口动态时序违规 0。详见 [16-MAC 结果](../eda/results/int8_16mac_20261113/README.md)和[后仿结果](../eda/results/int8_16mac_20261113/postsim/README.md)。下文明确标注日期的 32-MAC 周期和 PPA 均是变更前证据。

2026-11-09 前一轮：源码已集成 CPU 取指缓存并修复单样本 Argmax；功能回归及同固件拍数对照见 [性能报告](performance.md) 和 [证据索引](ifetch_20261109/summary.json)。以下较早日期的面积、SDF、FPGA 数据仅代表对应归档版本。

2026-10-29：为满足 A7-35T 容量，NPU 最大 batch 调整为 4 个样本共享一个权重 tile，输入、累加器和输出全部驻留寄存器，没有新增 NPU 内部 SRAM。32 组随机单/双/四样本和 6 组训练模型四样本批次逐值通过，完整 CPU SoC batch=4 自检通过。

同日完成调度优化：移除 tile 间固定交接气泡；FC2 改为每 8 行、每行 6 输出打包为 48 B，并在 W1 尾部跨层预取 W2。共享 MAC bank 最终收为 32 个乘法器，FC1 分两个 16 输出相位。上一版把 FC2 改为每拍 2 输入行，并把 FINISH 分类改为每拍比较一个候选；该版本地回归通过，batch=1/2/4 NPU 为 1401/1431/1541 拍，完整 SoC 为 6369 拍。2026-11-04 归档版本把内部累加器收窄为 INT22，并完成该版本的同源 34 步 EDA 和 MAXIMUM SDF 后仿：NPU 面积降至 0.896961 mm²，20 ns 下 Setup/Hold WNS 为 +0.032/+0.019 ns，后仿 11/11 功能通过且工作窗口时序事件为 0。详见 [INT22 完整结果](../eda/results/int22_20261104/README.md) 和 [SDF 后仿](../eda/results/int22_20261104/postsim/README.md)。

本页下方的旧面积、时序和 SDF 数字属于 batch=2 的历史物理结果。当前 batch=4 + INT22 的同源 34 步结果见 [INT22 验证记录](int22_validation.json)，不能与下方旧 PPA 混用。

当前 development 的 SRAM 复位修正版已完成独立EDA与SDF：含PAD **3.795639mm²**，20ns下Setup/Hold **+0.371/+0.019ns**，16组SDF所有阶段动态时序违规0条，半周期路径检查通过。见[修正内容](reset_fix.md)、[新版物理结果](../eda/results/sram_reset_20261027/README.md)和[后仿与main对比](../eda/results/sram_reset_20261027/postsim/README.md)。17条负IOPATH与时间0 PAD模型消息保留为限制。以下为旧版 e15483c 的历史数字。

2026-10-26 后仿补充：16组完整SoC MAXIMUM SDF及无SDF对照通过功能自检，回标error/缺失实例/缺失检查均0，工作窗口动态违规0；复位事件及19条负IOPATH截零限制仍保留。详见[与现有main结果对比](../eda/results/postsim_ntc_20261026/README.md)。下方“未后仿”描述对应原物理交付时点。

最新完成：含PAD **3.79564mm²**，规划85%、实际密度 **67.575%**，20ns下Setup/Hold **+0.226/+0.019ns**，完整34步及三个阶段通过。详见[该次验证结果与逐步报告](../eda/results/int8_3p8_20261024/README.md)；下方3.9856mm²为上一轮基线。

上一轮已完成实测：含 PAD **3.9856 mm²**，系统 **20 ns**，最终 Setup/Hold **+0.042 / +0.021 ns**，34/34 及三个阶段通过。详见[该次验证结果与逐步报告](../eda/results/int8_20261023/README.md)；SDF 已导出，尚未执行回标后仿。

从 [架构](architecture.md) 理解信号与数据通路，再看 [NPU](npu.md)、[MMIO](mmio.md)、[DMA](dma.md)、[性能对比](performance.md) 和 [SRAM/启动](sram.md)。[开发与验证](development.md) 说明复现功能测试的方法；物理实现从 [EDA 操作指南](../eda/README.md) 开始。

功能回归使用 `python test/int8/run.py --count 32 --trained --soc`。当前 INT22 版本的随机参考已覆盖 22 位补码边界和回绕；训练数据按 6 个四样本批次覆盖 24 条 UCI 固定输入。该次集成的完整 SoC 已在 Xcelium 复验，详情见上述性能报告。

功能仿真不是物理签核；实际 EDA 状态及最终面积以该次上传的 evidence 和最终视图为准，不能引用旧 development/rtl 结果。
