# INT8 HAR SoC

面向人体活动识别的 RISC-V SoC 实验平台，集成 CV32E40P、AXI、JTAG Debug、8 KiB 主 SRAM、DMA 和共享16个INT8 MAC的NPU。专用网络为64→32→6，内部使用INT22累加；通用RAW路径支持分块FC和CPU算子回退。

仓库提供RTL、模型与整数参考、PyTorch部署工具、功能测试、FPGA流程和版本绑定的EDA记录。不同模型、固件和硬件版本的结果分别记录，不合并解释为同一版本的验收。

**首次部署 Demo：请从[零基础操作入口](DEMO.md)开始。** 分别提供电脑图形窗口和实体FPGA教程，包括文件准备、软件安装、接线、构建烧写、手机输入及故障排查。

## 功能与运行入口

| 入口 | 能力 | 说明 |
|---|---|---|
| [硬件设计](rtl/README.md) | CPU、存储、DMA、NPU与调试接口 | 统一源文件表为`rtl/filelist.f` |
| [编译器](compiler/README.md) | PyTorch静态图、量化、FC分块、CPU回退 | 支持范围以已注册算子与整数契约为准 |
| [原HAR模型](model/README.md) | 固定64维INT8特征输入 | 与六轴模型的权重和前处理不可混用 |
| [六轴传感器示例](model/sensor_distilled/README.md) | 50 Hz输入、CPU特征提取、原生NPU推理 | 单处IMU，站坐识别和动态采集仍有限制 |
| [FPGA接入](fpga/README.md) | A7-35T构建、JTAG装载与板测 | [传感器接入](fpga/SENSOR_DEMO.md)使用独立命令行后端 |
| [验证记录](report/presim_summary.md) | RTL功能检查及覆盖范围 | 商业工具结果不由CI替代 |
| [物理实现](eda/README.md) | 综合、布局布线、STA与SDF | 工艺库与商业工具需单独授权 |

## 验证状态

- **2026-12-10起采用[零真实违规版图验收](eda/docs/零残项签核计划.md)：原生无条件提醒单列，其余Lab/参考流程报错不豁免。[严格复验](eda/results/zero_residual_baseline_20261210/README.md)仍有2424项DRC阻断项、7项ERC及42项LVS属性错误，未达到新标准。**

- RTL功能、整数参考和完整SoC检查见[前仿汇总](report/presim_summary.md)。
- 物理实现记录中，输入源码`067017e`的四角结果见[版本报告](eda/results/main_5188d78_pvt_20261130/README.md)：34步实现、TT/SS125/FF0/FF−40后仿、同数据库SRAM STA及版图检查。最差Setup/Hold为0.194/0.069 ns，密度83.666%，对应SoC自检2706拍。
- 该记录中动态时序事件和负IOPATH截零为0，LVS一致，Wire Bond与天线检查无违规；DRC/ERC仍有报告列明的参考流程残项，不据此声明完整代工厂制造签核通过。
- 六类传感器固件已完成18,026组连续输入的SoC RTL回放。手机实时示例有采样时间戳缺口，单腰部输入存在站坐混淆；传感器FPGA入口尚待实板验证。
- 历史结果的输入提交、工具、工艺角和限制见各自报告。后续软件或文档更新不等于重新完成EDA、后仿或板测。

## 本地检查

```bash
python tools/project.py doctor
python tools/project.py check
python test/int8/run.py --count 32 --trained
```

完整SoC另需ModelSim；模型训练与编译器依赖分别见`model/requirements.txt`和`compiler/requirements.txt`。FPGA生成物放仓库外工作区，授权依赖及临时产物放被忽略的本地目录。

远程流程使用可配置的SSH别名：`eda-server`用于EDA，`compute-server`用于训练/编译。部署前配置实际账号、路径和授权环境，或使用命令行参数覆盖；仓库不提供服务器凭据。

## 公开材料与许可

[公开材料说明](report/PUBLIC_RELEASE.md)解释脱敏、证据边界及校验值的含义。历史日志和压缩报告为公开脱敏副本；原始测试数值、限制和来源哈希保留，副本校验值另行记录。RTL和模型/测试向量二进制未因文字整理改变。

第三方版权、数据来源与许可见[组件声明](report/THIRD_PARTY_NOTICES.md)及[许可范围](report/LICENSES.md)。仓库未声明覆盖所有文件的统一开源许可；可公开浏览不等于获得所有组件的再分发权。
