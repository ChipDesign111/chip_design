# 六轴动作识别 demo：交给 FPGA 同学的接入说明

适用版本：六类、单处六轴输入、64→32→6、8KiB SRAM。双处传感器尚未实现。当前桌面SensorHAR EXE运行的是完整SoC RTL仿真，不能插上FPGA后自动切换计算后端。本文附带的`sensor_demo.py`是新增的实体FPGA命令行入口；结果必须来自板上SRAM。尚未做本次传感器demo板测，不能引用旧HAR板测作为本次通过证据。

**不要混用main中另一套`fpga/firmware/streaming_har.py`。** 那套接口接收64字节INT8特征，使用原HAR模型和`HAR1`邮箱；本文手机demo接收六个INT16原始测量，使用新传感器模型和CPU特征提取。两者都常驻、都可走原NPU，但模型、输入和邮箱字段不同。`streaming_har.gdb`的`soc-stream-send/result`不能用来操作本文固件。本文使用交付包`firmware.bin + firmware.json + sensor_demo.py`这一组匹配文件。

## 1. 跑通后应该看到什么

```text
手机：真实加速度计＋陀螺仪
    │ USB 或加密Wi-Fi
    ▼
电脑：两路时间戳对齐到50Hz，可选个人方向/零偏校准，转换Q8
    │ OpenOCD → FT232H → 实体JTAG → Debug SBA
    ▼
FPGA：SoC CPU维护128组滑窗、提取64维整数特征和归一化
      DMA搬权重，NPU执行FC1、量化/ReLU、FC2和Argmax
    │ 从SRAM邮箱/分数区读回
    ▼
电脑终端：physical-fpga、walking/upstairs/downstairs/sitting/standing/lying及6个分数
```

先加载一次固件和权重，然后持续送样本；不逐帧重装权重，不逐样本halt。首窗128组=2.56秒，之后每16组=0.32秒出新结果；无新结果的样本不能算作一次新识别。当前FPGA入口显示终端结果，不是原桌面图形界面的FPGA模式。

## 2. 同学负责的板级部分

仓库现成配置为A7-35T、`xc7a35tcsg324-1`、100MHz输入→20MHz SoC，见[板级总说明](https://github.com/ChipDesign111/chip_design/blob/main/fpga/README.md)、[board.json](config/board.json)、[约束](src/fpga_top.xdc)。其他型号需自行适配时钟、引脚、BRAM和调试链路，不能直接使用此引脚表。

| 外接FT232H | 板上信号/引脚 |
|---|---|
| ADBUS0 | TCK/E15 |
| ADBUS1 | TDI/E16 |
| ADBUS2 | TDO/D15 |
| ADBUS3 | TMS/C15 |
| GND | 共地 |

按本板LVCMOS33和适配器电平接线。板上USB下载口用于烧bitstream；SoC调试TAP还需要上表外接JTAG，普通USB线/串口不能自动替代它。当前SoC没有供本demo使用的UART/SPI传感器输入协议。

先取得完整当前main仓库，在仓库根目录按原流程重建runtime bitstream，完整命令见`fpga/README.md`。交付包仅带运行所需文件，以下构建命令须在完整仓库执行：

```powershell
python fpga/run.py doctor
python fpga/run.py prepare --workspace ../fpga_workspace --compiler-python <已有PyTorch环境的python.exe>
python fpga/run.py build --workspace ../fpga_workspace --mode runtime --jobs 4
```

在Vivado Hardware Manager烧外部工作区`final_project/final_project.runs/impl_2/fpga_top.bit`，之后释放Vivado对下载线的占用。使用空SRAM的runtime模式，不能用预装旧自检程序的preload模式。`prepare`生成的旧HAR自检固件不等于本demo的传感器常驻固件。

用项目验证过的riscv-openocd版本/配置启动服务（WSL/Linux或已配置好FTDI驱动的Windows）：

```bash
openocd -f /path/to/fpga_workspace/config/cv32e40p.cfg
```

脚本通过Tcl端口6666连接，可用`--host/--port`指定WSL或其他电脑的实际可达地址。GDB端口3333不是这里要连的端口。运行期间不要同时开GDB内存窗口或另一套批测程序操作同一个SoC。

**吞吐必须实测。** 默认配置`adapter speed 10`表示10kHz，只适合低速调试，不能假定能承载50Hz实时闭环。现有TCK约束周期1000ns，修改频率需板级同学核对时序和实际稳定性；不能只调大数字就宣称实时。必要时另做UART到总线的板级桥，但这不是当前已有功能。脚本强制`riscv set_mem_access sysbus`，避免默认progbuf访问干扰运行中的CPU，参见[OpenOCD官方说明](https://openocd.org/doc-release/html/Architecture-and-Core-Commands.html)。

## 3. 交付包和首次板上回放

`fpga_sensor_demo`交付包包含：8192字节`firmware.bin`、对应`firmware.json`符号地址/校验、公开160组输入和3帧期望结果`replay160.json`、命令行入口、手机采集APK/ADB及必要Python源码。无个人校准、私人录制或训练数据；Vivado/OpenOCD/板卡bitstream另行准备。开发者可用`fpga/export_sensor_demo.py --out <仓库外目录>`重新导出，需要已有匹配的桌面RTL资产。

同学解压后进入包根目录，先不连接手机。此步骤只需Python标准库：

```powershell
python fpga/sensor_demo.py --package . --source replay --host 127.0.0.1 --port 6666
```

此命令**会复位板上SoC、覆盖SRAM并运行固件**。它按地址顺序装入全部8KiB，提交启动，CPU运行期间通过SBA送160组样本，核对3帧的全部64个特征、32个隐藏值、6个分数和类别。最后应输出`passed: true`、`backend: physical-fpga`、`samples:160`、`inferences:3`、`all_tensors_match:true`。没有板卡时不可用Python参考或仿真程序冒充该通过结果。

低速JTAG下回放可以慢于真实时间，仍可检查计算正确性；这不等于50Hz实时通过。记录打印的`max_transaction_ms`。默认单次ACK超时30秒，可用`--timeout`调整低速bring-up等待；增大超时不能提高吞吐。

## 4. 再接真实手机输入

电脑Python环境安装NumPy；首次回放不依赖它。可先使用USB手机输入：

```powershell
python -m pip install numpy
python fpga/sensor_demo.py --package . --source phone-usb --seconds 60
```

手机应开启并授权USB调试，只连接一台已授权手机；程序用临时后台采集器读取加速度计和陀螺仪，不安装App。此模式手机USB线需保留；板卡JTAG连接也需保持。

Wi-Fi模式：在手机机主批准后安装包内`android/sensor-stream-app.apk`，手机和电脑同一可互访局域网或电脑连接手机热点。每次启动先接USB完成会话配置：

```powershell
python -m pip install cryptography
python fpga/sensor_demo.py --package . --source phone-wifi --seconds 120
```

手机出现“六轴只读采集”页面后，机主点“开始本次采集并返回”；出现手机ready后可拔掉**手机**USB线，板卡/JTAG线仍保留。脚本不自动安装APK、不改手机设置。若App版本不匹配，按交付包版本更新，不绕过校验。

已有个人校准可显式加`--calibration <本机calibration.json>`；不填时用未校准输入。旧桌面EXE个人参数默认位于`%LOCALAPPDATA%/AdvancedChipStudy/SensorHAR/calibration.json`，不随交付包分享。校准在电脑端，特征与FC在板上。部署另一人/另一手机要重新验证校准和识别质量。

正常帧输出示意：`{"backend":"physical-fpga","sample":128,"new_prediction":true,"label":5,"activity":"standing","scores":[...]}`。分数是原始INT22累加值，负值合法，不是概率。`transaction_ms`包含主机调试链路和计算等待；`service_cycles`是板上CPU记录区间，两者不能混算。

手机模式发现源缺口或超过200ms传输积压会停止并报错，避免掉点后仍称为连续50Hz。恢复后重新运行命令，会重新加载/清空滑窗。不要沿用桌面仿真“最新128组快照、跳过中间窗口”的调度方式做板上连续性能验收。

## 5. 给板级同学的精确接口

启动：复位/暂停CPU→boot寄存器`0x0001003c=0`→从`0x80000000`起按升序完整写2048个32位小端字→boot读回`0x800`→向同一寄存器写`0xb007c0de`→读回`0x2800`→从`0x00010000`resume→等待`0x80001fd4=1`。

输入是`[ax,ay,az,gx,gy,gz]`，加速度单位g、角速度rad/s，乘256取最近偶数整数，单轴限[-4095,4095]；不传摄像头图片或64维浮点特征。`sensor_sample`地址必须查配套`firmware.json`，不要照抄其他固件地址。三个32位字依次打包`ax|ay<<16`、`az|gx<<16`、`gy|gz<<16`，每项先取16位补码。写完输入后再发布请求序号。

| 地址 | 含义 |
|---|---|
| `0x80001fc8` | REQUEST，从1开始，每组加1 |
| `0x80001fcc` | ACK，必须等于REQUEST后才能覆盖输入 |
| `0x80001fd0` | 最近样本service cycles |
| `0x80001fd4` | 1就绪、2忙、`0xdeadbeef`错误 |
| `0x80001fd8 / 1fdc` | 最近样本特征/网络周期 |
| `0x80001fe0` | 推理次数，不是旧自检PASS标志 |
| `0x80001fe4` | 类别1走路、2上楼、3下楼、4坐、5站、6躺 |
| `0x80001fe8` | 已处理样本数 |
| `0x80001fec` | 输出有效；有效不表示本样本产生新结果 |
| `0x80001ff0` | 结果对应的窗口结束样本序号 |

输出分数地址也查`firmware.json`的`output_scores`，读取6个有符号INT32，数值为INT22结果的符号扩展。CPU忙时不改输入、不跳请求序号。错误后不继续喂新样本，需要复位/重装。FPGA顶层原自检LED读取`0x80001fe0`当PASS，此固件把它用作推理计数，因此LED不是本demo识别成功标志。

## 6. 验收与已知限制

依次验收：当前main bitstream→启动8KiB检查→160样本全张量一致→链路每20ms可完成一次含推理峰值的事务并留余量→60秒以上真实流无积压→再评价动作准确率。20MHz下旧RTL记录的最慢请求约7.84ms，仅是片上计算依据，不证明JTAG端到端够快；本次板上周期要重新测。

当前单腰部IMU模型站坐可混淆，不能以“板上分数一致”代替识别准确率。Mate60/HarmonyOS4.2还观测到快速坐下时111～121ms的加速度源时间戳缺口；软件发送已解耦，源连续性仍未解决。不要用补零、扩大插值或放大超时掩盖它。首先用公开回放验证板级计算，可将这类手机采集问题与FPGA问题分开定位。

交接回传：bitstream来源提交/时钟/引脚、OpenOCD版本及adapter speed、回放终端输出、实时模式最大transaction_ms和是否积压、实际手机源缺口次数。没有实测的项目标记“待测”。
