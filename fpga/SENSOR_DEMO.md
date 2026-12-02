# 教程二：从零把六轴识别 Demo 跑在 FPGA 上

本文从未配置开发工具的 Windows 11 电脑开始，使用项目现有的 **A7-35T，器件 xc7a35tcsg324-1**。完成后，电脑向 FPGA 送六轴数据，板上 CPU 提特征、NPU 识别，电脑终端读回结果。

**该次传感器 Demo 尚待实体 FPGA 验收。** 操作按现有脚本和板级约束整理；下文“应看到”的输出是验收标准，不是已取得的板测记录。

## 0. 先认识要搭的系统

```text
手机 ──USB / Wi-Fi──→ Windows电脑：采集六轴，每秒50组
                            │
                            ▼
                     OpenOCD（在WSL Ubuntu运行）
                            │ USB
                            ▼
                         FT232H转接板
                            │ 4根信号线 + GND
                            ▼
FPGA开发板：           SoC调试口 → SRAM → CPU → NPU
                            │                 │
                            └── 识别结果 ←────┘

电脑 ──另一条USB线──→ FPGA开发板下载口（Vivado烧写硬件）
```

| 名称 | 在这里做什么 |
|---|---|
| Vivado | 把RTL硬件源码生成 `.bit` 文件，再写入FPGA |
| bitstream / `.bit` | FPGA硬件配置，建立CPU、NPU、SRAM和调试逻辑 |
| `firmware.bin` | FPGA的CPU运行的软件，已经包含模型权重 |
| FT232H | USB转JTAG转接板，电脑经它与SoC交换数据 |
| OpenOCD | 控制FT232H的电脑服务，Python经它访问板上SoC |
| WSL / Ubuntu | Windows内的Linux环境，本文用它运行OpenOCD |
| ADB | 电脑连接安卓兼容手机的工具，只用于手机一侧 |

烧 `.bit` 建立硬件，装 `firmware.bin` 运行模型。固件和权重每次启动会话装一次，之后持续送样本，不会每识别一次重装权重。

## 1. 准备材料、目录和命令窗口

### 1.1 硬件清单

| 材料 | 要求 |
|---|---|
| Windows 11 x64电脑 | 能安装Vivado、WSL，有足够USB接口 |
| 项目A7-35T开发板 | `xc7a35tcsg324-1`，板载100MHz输入时钟 |
| 板卡供电与下载线 | 按该板说明书使用 |
| FT232H转接板、杜邦线 | USB ID `0403:6014`，3.3V JTAG电平 |
| 安卓兼容手机、数据线 | 有加速度计和陀螺仪；固定回放阶段不需要手机 |

其他FPGA板需先适配器件、时钟和引脚，不能直接套用本引脚表。

### 1.2 文件放在哪里

取得完整源码仓库和配套的 `fpga_sensor_demo` 运行包。运行包解压后，**把包含 `firmware.bin` 的那层目录放到 `C:\work\sensor_demo`**，不要多套一层目录。下文固定使用这些路径：

```text
C:\work\
  har_soc\                        第2步克隆的完整源码
  fpga_workspace\                 第3步自动生成的Vivado工程
  sensor_demo\                    解压后的运行包
    firmware.bin                  8192字节
    firmware.json
    replay160.json
    fpga\sensor_demo.py
    fpga\config\cv32e40p.cfg
    android\sensor-stream-app.apk
    android\platform-tools\adb.exe
    model\sensor_distilled\...
```

源码、工程、运行包分开放。包内固件和Python文件整套使用，不只替换某一个旧文件。运行包不含Vivado、OpenOCD或bitstream，下面会逐一准备。

### 1.3 命令输入位置

| 标记 | 打开方法 |
|---|---|
| **普通PowerShell** | 开始菜单搜索PowerShell，直接打开 |
| **管理员PowerShell** | 搜索PowerShell，右键“以管理员身份运行” |
| **Ubuntu** | 安装WSL后从开始菜单打开Ubuntu-24.04 |
| **Vivado Tcl Console** | Vivado底部的Tcl Console标签 |

只复制代码框内命令，不输入 `PS C:\...>` 等提示符。PowerShell命令不能粘到Ubuntu或Vivado。下文每次切换都会说明；正在运行OpenOCD的窗口要保留。

## 2. 安装电脑软件

### 2.1 Git、Python和运行环境

从 [Git官网](https://git-scm.com/downloads/win)安装Git for Windows，从 [Python官网](https://www.python.org/downloads/windows/)安装Python 3.12 x64，勾选加入PATH。安装后重新打开**普通PowerShell**：

```powershell
git --version
py -3.12 --version
New-Item -ItemType Directory -Force C:\work
git clone https://github.com/ChipDesign111/chip_design.git C:\work\har_soc
Set-Location C:\work\har_soc
git rev-parse HEAD
```

**成功检查：** 前两条打印版本，仓库有 `rtl`、`fpga` 目录。保存最后打印的提交号，作为bitstream来源。仓库要求登录时先完成访问授权。

创建独立Python环境，不需要激活环境或改PowerShell执行策略：

```powershell
py -3.12 -m venv C:\work\sensor_demo\python
& C:\work\sensor_demo\python\Scripts\python.exe -m pip install numpy cryptography
& C:\work\sensor_demo\python\Scripts\python.exe C:\work\sensor_demo\fpga\sensor_demo.py --help
```

**成功检查：** 帮助列出 `replay`、`phone-usb`、`phone-wifi`。回放只用标准库，两个依赖用于手机模式。接手运行此Demo无需PyTorch、训练环境、GDB或商业仿真器。

### 2.2 Vivado

从 [AMD官方下载页](https://www.xilinx.com/support/download/index.html/content/xilinx/en/downloadNav/vivado-design-tools/archive.html)获取Vivado。项目工程流程曾用 **2019.1** 验证，首次优先沿用；更换版本需重新检查IP和实现结果。

安装时选择支持Artix-7的版本，包含 **7 Series / Artix-7器件支持**和下载线驱动。示例安装目录为 `C:\Xilinx\Vivado\2019.1`，细节见 [AMD UG973 2019.1](https://docs.amd.com/api/khub/documents/4YHOnQCYSuqK0XjafSA6uw/content)。

在**普通PowerShell**设置实际安装路径：

```powershell
$env:VIVADO = 'C:\Xilinx\Vivado\2019.1\bin\vivado.bat'
Test-Path $env:VIVADO
```

**成功检查：** 输出 `True`。若为 `False`，先修改引号里的路径。环境变量只在当前窗口有效，重开窗口要重新设置。

### 2.3 WSL Ubuntu和USB转发

在**管理员PowerShell**执行：

```powershell
wsl --install -d Ubuntu-24.04
```

按提示重启，第一次打开 **Ubuntu-24.04**，设置Linux用户名和密码。输密码时不显示字符是正常现象。已有该发行版则直接打开，不重复安装。[微软WSL安装说明](https://learn.microsoft.com/en-us/windows/wsl/install)

回到管理员PowerShell：

```powershell
wsl --update
wsl --list --verbose
winget install --interactive --exact dorssel.usbipd-win
```

Ubuntu-24.04的VERSION应为 `2`；若为 `1`，执行 `wsl --set-version Ubuntu-24.04 2`。安装后重新打开PowerShell，运行 `usbipd --version` 确认命令存在。usbipd负责把FT232H交给Ubuntu，手机与板卡下载口留在Windows。[微软USB转发说明](https://learn.microsoft.com/en-us/windows/wsl/connect-usb)

### 2.4 在Ubuntu安装指定OpenOCD

在 **Ubuntu** 逐条执行；某条报错先解决，再继续下一条：

```bash
sudo apt update
sudo apt install -y build-essential git pkg-config autoconf automake libtool libusb-1.0-0-dev libftdi1-dev libhidapi-dev texinfo usbutils
mkdir -p ~/fpga-tools
cd ~/fpga-tools
git clone https://github.com/riscv-collab/riscv-openocd.git
cd riscv-openocd
git checkout 10b7a647da03cb64fd25db76261712c388ad6468
git submodule update --init --recursive
./bootstrap
./configure --enable-ftdi --disable-werror --prefix="$HOME/.local/riscv-openocd"
make -j2
make install
"$HOME/.local/riscv-openocd/bin/openocd" --version
```

**成功检查：** 版本包含 `0.12.0+dev-04406-g10b7a647d`。这是原板级流程使用的 [riscv-openocd版本](https://github.com/riscv-collab/riscv-openocd/commit/10b7a647da03cb64fd25db76261712c388ad6468)。不要替换成任意系统版本，新旧版RISC-V命令有差异。这些是安装步骤，传感器Demo仍需后续验板。

## 3. 从源码生成FPGA硬件

回到设置了 `VIVADO` 的**普通PowerShell**：

```powershell
Set-Location C:\work\har_soc
& C:\work\sensor_demo\python\Scripts\python.exe fpga/run.py doctor --workspace C:\work\fpga_workspace
& C:\work\sensor_demo\python\Scripts\python.exe fpga/run.py build --workspace C:\work\fpga_workspace --mode runtime --jobs 4
```

第一条检查路径，第二条自动创建工程、时钟IP，运行综合、布局布线并生成 `.bit`。期间终端可能很久没新文字，可在另一个窗口查看 `C:\work\fpga_workspace\logs` 最新目录下的 `vivado.log`。

这里直接构建 **runtime空SRAM**。脚本支持从空工作区执行，不必先运行生成旧HAR测试固件的 `prepare`。

**成功检查：** 打印 `FPGA_BITSTREAM_PASS`，再执行：

```powershell
Test-Path C:\work\fpga_workspace\final_project\final_project.runs\impl_2\fpga_top.bit
```

应输出 `True`。Vivado打开 `C:\work\fpga_workspace\final_project\final_project.xpr`，在Design Runs中选中 `impl_2` → **Open Implemented Design**，查看 **Report Timing Summary** 和 **Report DRC**。确认setup/hold无负裕量、没有阻止生成bitstream的错误。仅存在 `.bit` 不能代替时序检查。SoC时钟为20MHz。

构建失败看日志最后的 `ERROR`，常见是Vivado路径、器件支持或时钟IP问题。不要用旧 `.bit` 的存在判断新构建成功。

## 4. 接线并烧写硬件

### 4.1 接好两类USB和JTAG信号

**断电接线。** 按板卡手册查排针与FPGA管脚对应关系；E15等是FPGA管脚名称，不是排针第15脚，未确认映射时不要猜。

| FT232H | 方向（相对FT232H） | 板上信号 | FPGA管脚 |
|---|---|---|---|
| ADBUS0 | 输出 | TCK | E15 |
| ADBUS1 | 输出 | TDI | E16 |
| ADBUS2 | 输入 | TDO | D15 |
| ADBUS3 | 输出 | TMS | C15 |
| GND | 共地 | GND | 开发板GND |

信号为3.3V，对应LVCMOS33。适配器电平按其说明书设置；开发板按手册供电，不将FT232H的5V输出接到FPGA信号或电源脚。电脑分别连接**板卡下载USB口**和 **FT232H USB口**，再上电；手机暂时不接。

### 4.2 Vivado写入bitstream

Vivado → **Open Hardware Manager** → **Open Target → Auto Connect**，确认出现 `xc7a35t`。在底部 **Tcl Console** 输入：

```tcl
source C:/work/har_soc/fpga/connect_fpga.tcl
har_program_fpga C:/work/fpga_workspace/final_project/final_project.runs/impl_2/fpga_top.bit
```

**成功检查：** 没有错误，打印 `Programmed ... with ...fpga_top.bit`。找不到器件时查供电、下载口和下载线驱动，此阶段尚未使用FT232H。

烧完关闭Hardware Manager，避免工具争用。此方式写入FPGA易失配置，断电后要重新烧写；本文没有配置上电自动加载Flash。

## 5. 连接板上SoC

### 5.1 把FT232H交给Ubuntu

保持 **Ubuntu窗口打开**。在**管理员PowerShell**：

```powershell
usbipd list
```

找到VID:PID为 **0403:6014** 的行，记下BUSID。下面 `2-2` 是示例，**先换成实际BUSID**：

```powershell
usbipd bind --busid 2-2
usbipd attach --wsl --busid 2-2
usbipd list
```

应显示该设备已Attached。只转发FT232H，不转发手机和板卡下载口。拔插后BUSID可能变化，需重新查询。

在 **Ubuntu**：

```bash
lsusb -d 0403:6014
```

**成功检查：** 打印一行FT232H设备。没有则先解决转发，不检查模型。

### 5.2 启动OpenOCD并检查端口

在 **Ubuntu**：

```bash
sudo "$HOME/.local/riscv-openocd/bin/openocd" -f /mnt/c/work/sensor_demo/fpga/config/cv32e40p.cfg
```

Windows的 `C:\work` 在Ubuntu对应 `/mnt/c/work`。输入Linux密码，启动后应看到RISC-V调试目标、`Ready for Remote Connections` 和Tcl端口6666监听信息。

**保留窗口运行。** 不返回提示符是正常现象；不要再开另一套OpenOCD、GDB或批测操作同一SoC。

在**普通PowerShell**：

```powershell
Test-NetConnection 127.0.0.1 -Port 6666
```

**成功检查：** `TcpTestSucceeded : True`。6666是Python连接端口，3333是GDB端口。Ubuntu已监听而Windows连不上时，先按 [WSL网络说明](https://learn.microsoft.com/en-us/windows/wsl/networking)检查localhost转发，连通后再继续。

## 6. 首次验板：固定160组输入

此时不需要手机。在**普通PowerShell**：

```powershell
Set-Location C:\work\sensor_demo
& .\python\Scripts\python.exe fpga/sensor_demo.py --package . --source replay --host 127.0.0.1 --port 6666 2>&1 | Tee-Object replay_board.log
```

它会复位SoC、完整装入8KiB固件，送入160组公开数据，核对3次识别的全部64个特征、32个隐藏值、6个分数和类别。正常结束会暂停CPU。低速JTAG下可能等待较久。

**目标输出格式示意**：

```json
{"passed":true,"backend":"physical-fpga","samples":160,"inferences":3,"all_tensors_match":true,"max_transaction_ms":12.3,"real_time_50hz_verified":false}
```

`12.3`仅为说明字段的示例，实际延迟由测试产生。前五项应为通过、实体FPGA、160组、3次、全部张量一致。保存 `replay_board.log`；报错或没有末尾通过行不能算通过。

### 6.1 再检查实时速度

**固定回放允许慢于真实时间。** 默认 `adapter speed 10` 是10kHz，只面向低速调试。回放通过不证明50Hz实时通过。

50Hz意味着平均每20ms完成一组，含触发识别的峰值事务也应在预算内并留余量。回放额外读中间张量，其 `max_transaction_ms` 用于保守排查；实时模式仍需单独计时。

链路太慢时，由板级集成者调整运行包本地 `fpga/config/cv32e40p.cfg` 的 `adapter speed`，停止并重启OpenOCD，再回放。当前XDC的TCK周期为1000ns，不能未经约束与稳定性验证超过对应1MHz。增大 `--timeout` 只延长等待，不能提高速度。

若当前链路仍不满足，需要另行实现更快数据通路；当前没有可直接改接COM口的UART输入桥。

## 7. 接真实手机，先用USB

手机准备见[教程一第2节](../model/sensor_distilled/DEMO_TUTORIAL.md#2-准备手机并确认-usb-连接)。保留板卡及FT232H连接，用数据线把手机接到Windows；手机不交给WSL。

在**普通PowerShell**，目录仍为 `C:\work\sensor_demo`：

```powershell
& .\android\platform-tools\adb.exe devices
```

只应出现一台状态为 `device` 的USB手机，然后执行：

```powershell
& .\python\Scripts\python.exe fpga/sensor_demo.py --package . --source phone-usb --seconds 60 2>&1 | Tee-Object phone_usb_board.log
```

程序先启动板上固件，再把临时采集器放到手机临时目录，后台读取加速度与角速度。不安装App、不占手机前台；退出时尝试停止、清理临时采集器。操作前应获得手机所有者授权。

手机固定在腰部、方向保持一致。接通后首窗积累128组，理论采样需2.56秒，之后每16组、即0.32秒产生新结果。终端应持续出现以下**格式示意**：

```json
{"backend":"physical-fpga","sample":128,"new_prediction":true,"label":5,"activity":"standing","scores":[-120,30,22,200,400,-9],"transaction_ms":8.0}
```

示例分数和8.0ms均不是实测结果。类别1～6依次为走路、上楼、下楼、坐、站、躺。分数是整数原始输出，可为负，最大值对应预测类别，不是概率。

2.56秒是首窗采样时间，并非计算延迟。`transaction_ms` 是电脑送一组并等待板卡完成的端到端时间；`feature_cycles`、`network_cycles` 是板上计时，20MHz下20,000周期为1ms。仅新窗口执行网络。

源缺口或超过200ms积压会报错退出。修复后重新运行命令，清空旧窗口重新积累；不能掉点后仍宣称连续实时通过。

## 8. USB稳定后换成Wi-Fi

1. 手机与电脑进入可互访的同一局域网，或电脑连接手机热点，手机USB暂时保留。
2. 经手机所有者同意，在**普通PowerShell**安装包内App：

   ```powershell
   Set-Location C:\work\sensor_demo
   & .\android\platform-tools\adb.exe install -r .\android\sensor-stream-app.apk
   ```

   手机上若弹安装确认，亲自完成；ADB打印 `Success` 后继续。App仅声明联网和前台服务相关权限，不读取相册、联系人、摄像头。

3. 启动会话：

   ```powershell
   & .\python\Scripts\python.exe fpga/sensor_demo.py --package . --source phone-wifi --seconds 120 2>&1 | Tee-Object phone_wifi_board.log
   ```

4. 手机打开“六轴只读采集”页面，点页面下方的“开始”按钮。等电脑显示 **Wi-Fi App已接通**并有输出，再拔**手机USB**；板卡供电与FT232H USB仍保留。
5. 会话到时停止，也可从手机通知栏停止。下次会话仍需先接手机USB配置一次。

本文使用App方式。旧免安装Wi-Fi方式在已测手机上拔线会退出，不能替代以上流程。

### 8.1 使用个人校准

先按[电脑教程第4节](../model/sensor_distilled/DEMO_TUTORIAL.md#4-固定手机并做站立校准)生成。板上入口没有校准按钮，需显式传入同一佩戴方式的文件：

```powershell
& .\python\Scripts\python.exe fpga/sensor_demo.py --package . --source phone-usb --seconds 60 --calibration "$env:LOCALAPPDATA\AdvancedChipStudy\SensorHAR\calibration.json"
```

电脑先做方向/零偏校准；CPU特征提取和NPU网络仍在FPGA。做同输入比较时保持同一模型、校准与数据。

## 9. 结束和下次启动

到时自动结束；提前结束在Python的PowerShell按 `Ctrl+C`。等退出后，在Ubuntu的OpenOCD窗口按 `Ctrl+C`。需把FT232H交还Windows时先查BUSID，再执行 `usbipd detach --busid 2-2`，替换示例值。

下次不用重新安装工具。未断电且硬件没变时从第5节启动OpenOCD、第6节回放开始；板卡断电后先重做第4.2节烧写；RTL变化才需重做构建。每次运行 `sensor_demo.py` 都会重装固件、重置滑窗。

## 10. 按现象排查

| 现象 | 检查与处理 |
|---|---|
| Vivado找不到器件 | 查板卡供电、下载口、下载驱动；此时还没用FT232H |
| lsusb没有0403:6014 | 重新查BUSID，确认只attach了FT232H |
| 无法打开FTDI | 查USB转发、占用和sudo权限 |
| JTAG/TAP扫描错误 | 断电查共地、四条信号、电平、已烧硬件；保持低速 |
| RISC-V命令不存在 | 按第2.4节检查OpenOCD版本 |
| Python连接被拒绝 | OpenOCD保持运行，先让6666端口检查通过 |
| `Use runtime bitstream` | 重做runtime构建、烧写，不能用preload |
| `8KiB image not accepted` / `Boot commit failed` | 查bitstream版本及JTAG写入，不跳过装载校验 |
| `Board replay mismatch` | 固件、fixture和RTL需配套；先低速重新回放 |
| `ACK timeout` | 查CPU启动、固件和链路；低速调试可延长timeout |
| `FPGA link backlog >200ms` | 返回第6.1节检查链路吞吐；加长超时无效 |
| `Source gap` / `Input timestamp gap` | 查手机来源，先做USB对照，恢复后重启会话 |
| 手机unauthorized | 解锁手机亲自授权USB调试 |
| App来源校验失败 | 整套更新包和APK，不绕过校验 |
| 一直站/坐中的一类 | 查佩戴、校准和模型；计算一致不等于准确识别 |

已测手机快速坐下曾有111～121ms加速度源缺口，来源问题尚未解决；单腰部IMU也可能无法区分静止站坐。重新积累128组不一定是FPGA故障。

## 11. 跑完交回哪些材料

保存源码提交号、bitstream的SHA256、Vivado时序摘要、OpenOCD版本和JTAG频率，以及 `replay_board.log`、60秒以上手机日志；标注手机型号、传输方式与校准是否启用即可。

验收依次为：固定张量一致 → 实时无积压和缺口 → 六类动作效果。未测项注明待测，不沿用旧HAR板测。需要改底层驱动时再读[接口参考](SENSOR_DEMO_INTERFACE.md)；另一套 `streaming_har.py` 接收64维特征，不能混用。
