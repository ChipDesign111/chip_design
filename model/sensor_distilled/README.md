# 传感器六类模型

**第一次部署请按[电脑Demo从零教程](DEMO_TUTORIAL.md)操作。** 接实体FPGA请按[FPGA从零教程](../../fpga/SENSOR_DEMO.md)操作，使用单独的OpenOCD命令行入口；现有桌面EXE不会自动从RTL仿真切换到板上计算。本页保留模型、实现与历史验证细节。

**当前交互程序默认使用完整SoC RTL功能仿真。** `live_pc.py --phone`与独立EXE均运行由当前`rtl/filelist.f`编译出的SoC，真实CPU执行整数特征提取与归一化，真实NPU执行FC/隐藏量化/ReLU/Argmax，通过SRAM读回分数。此前的即时窗口是Python整数参考，仍可显式指定`--backend reference`，标题会标明“Python参考”，不会自动回退或混用为RTL结果。

### 双击EXE与硬件仿真范围

开发者用[build_soc_sim.py](build_soc_sim.py)编译当前RTL，用[build_desktop.py](build_desktop.py)打包`SensorHAR_RTL.exe`。EXE内置Python、NumPy、Tk、ADB工具、临时传感器采集器、编译后的RTL执行程序及8KiB固件镜像；运行者无需安装Python、Verilator或商业仿真器。开发构建需要PyInstaller与C++/Verilator工具，原命令行接口保留。

```bash
# 全新开发检出：先按原流程生成RV32镜像，再编译/打包；工具路径可用脚本参数指定。
python model/sensor_distilled/run_onchip.py --out tools/local/sensor6_desktop_fw --samples 160 --prepare-only
python model/sensor_distilled/android/build.py --d8 tools/local/android/r8.jar
python model/sensor_distilled/build_soc_sim.py --firmware tools/local/sensor6_desktop_fw
python model/sensor_distilled/build_desktop.py --out tools/local/desktop_dist/SensorHAR_RTL.exe
```

本地RTL仿真比50Hz采集慢，因此交互模式采用**最新128组快照**：每个快照通过Debug SBA逐组六轴写入，模拟CPU维护128组历史后计算特征，模拟NPU输出6个分数。每次快照重启并装载同一固件，旧的待算快照会被最新快照替换；界面显示跳过数、窗口结束采样位置、结果落后当前采样的时间和RTL墙钟耗时。这不等于芯片要求每次识别重新装载权重，也不代表连续运行吞吐；连续160组及快照重启的数值等价另有集成测试。采样间空闲时间被压缩，当前为双态RTL功能仿真，不是门级SDF、物理USB/JTAG或FPGA板测。

桌面适配器仅驱动Debug SBA边界，SoC硬件源码没有变化。构建清单绑定RTL/驱动源码、仿真程序和固件SHA。当前本地Verilator4.225使用`COMMON_CELLS_ASSERTS_OFF`跳过其不支持的FIFO SVA解析，并使用`Wno-BLKANDNBLK`兼容CPU计数器的不同位段赋值；它不是完整断言/时序验收工具。NPU启动次数、DMA描述/字节、CPU栈、窗口调度、Argmax和邮箱有效性另由运行驱动检查。旧完整ModelSim/PVT验收仍分别绑定其注明版本。

EXE自检使用公开HAPT的160组输入，核对3帧全部64特征、32隐藏值及6分数；已与独立参考逐值一致。还使用此前采集的Mate60真实六轴、经过个人校准的160组输入核对3帧，同样一致；这只是计算正确性检查，没有真实动作标签，不是识别准确率。自检：`SensorHAR_RTL.exe --self-test output.json`。开发集成：`python -m unittest discover -s test/int8 -p test_soc_sensor_runtime.py`。

独立EXE的个人校准、记录和诊断保存在`%LOCALAPPDATA%/AdvancedChipStudy/SensorHAR/`，不会写入单文件EXE的临时解压目录。个人参数与记录不包含在分发EXE中。默认打开USB手机模式；`--windows`选电脑传感器，`--backend reference`才启用明确标注的Python参考。校准仍是电脑端固定前处理，SoC CPU从校准后的六轴输入开始计算；当前固件没有执行这一步几何校准。

### Wi-Fi 手机输入

手机和电脑先连接允许设备互访的同一局域网，也可让电脑连接手机热点。`Wi-Fi`/`--wifi`是免安装的临时进程方式：在Mate60/HarmonyOS4.2已验证数据确实走Wi-Fi，但实际拔USB会退出，**不能将它当作拔线成功方案**。没有无线调试开关也无需更改该设置。

独立无线采集另提供[六轴只读App源码](android/app/MainActivity.java)、[后台服务](android/app/SensorService.java)和[权限清单](android/app/AndroidManifest.xml)。**安装和打开前必须取得用户明确授权；编译脚本、电脑EXE均不自动安装。** App仅声明联网和前台服务权限，无文件、位置、相机、麦克风或通讯录权限。每次仍先接USB，在电脑选择`Wi-Fi App`/`--wifi-app`传入一次性会话，再由用户在手机页面点击“开始”；随后页面退出，可继续正常使用手机。运行时显示可停止的持续通知，最长30分钟，不开机自启、不重启服务、不持久保存配对密钥或六轴数据；关闭电脑数据连接会停止服务。该App的拔线结果须以实际验证记录为准，不能沿用免安装方式的数值自检替代。

[wifi_input.py](wifi_input.py)使电脑主动连接手机Wi-Fi接口上的随机端口，避免要求电脑接受入站连接；自动选择直接共享网段，兼容Mate60的`wlan1`热点。每次会话生成证书和256位令牌，仅经USB传给采集器；电脑验证证书及SHA-256指纹，手机检查电脑来源地址和令牌，六轴流走TLS 1.2以上。密钥不写盘、不写诊断；不开网络ADB，不改网络/防火墙/手机设置。输出错误、独立15秒输出停滞监测和30分钟上限均终止采集。网络抖动仍按传感器原时间戳对齐到50Hz，缺失数据不补零。未接USB时点击重连会保留已有连接，避免误关正在使用的无线流。

Wi-Fi只替换输入传输，后续校准、记录和SoC RTL执行规则相同。开发打包另需`cryptography`；用户EXE已内置。验证：`python -m unittest discover -s test/int8 -p test_wifi_input.py`，覆盖热点选路、证书/指纹/令牌拒绝和消息长度限制。实际手机热点测试结果保存在[desktop_results.json](desktop_results.json)，不包含个人传感器原始值。

App构建需官方Android SDK platform31/build-tools34和现有D8：`python model/sensor_distilled/android/app/build.py --sdk tools/local/android/sdk --d8 tools/local/android/r8.jar`。只在忽略目录生成APK、签名校验和来源清单，不接触手机。构建使用本地演示签名键，禁止作为正式商用发布签名。

采集稳定性修复：App回调只复制物理事件到512项有界队列，独立线程生成完整JSON行并通过缓冲流写入TLS；回调不再格式化或等待网络。队列满会明确报错并停止，不隐瞒丢样。包内附回调序号与同一手机时基的回调时间，诊断仅记录缺口、回调延迟及队列峰值，不记录六轴值。电脑200ms收不到样本时撤销旧预测并使在途RTL结果失效，但保留已有真实滑窗；恢复后时间戳连续即可继续。超过60ms的测量时间戳缺口、回调序号丢失、非法数值仍清空滑窗重新预热，不扩大插值范围。原来的未结束JSON行被误报为“超过长度”，现单列为连接中途关闭。新增回归覆盖真实JVM队列和真实SoC RTL的延迟恢复；该修复的手机动作稳定性以实机更新后的记录为准。

实际修复版40项回归通过，但**快速坐下的源时间戳缺口尚未解决**：两段实机流分别观察到1次111ms和2次121ms的加速度缺口，发送队列峰值2、对应事件回调延迟约9.5～10.0ms，未记录数值越界或回调序号丢失。不能把这些缺口归为Wi-Fi堆积，也不能将软件改动通过等同于动态采集稳定性通过。测试期间在失效后手动停止或重连，相关EOF不计作自主网络故障。可用[SensorTiming.java](android/SensorTiming.java)临时比较type1/4/35通道时间戳（不读取values），经`android/build.py --source ... --out ...`构建；45秒统计需全程保持USB。现有一次通道对照仅收到ready，缺少统计，不据此选定替代通道。

## 当前默认：64→32→6，一次原生NPU

当前类别为：**走路、上楼、下楼、坐姿、站姿、躺姿**，类别ID依次为1～6。模型结构与现有专用NPU完全一致，每帧只启动一次NPU；两层FC、隐藏量化、ReLU以及最终Argmax均在NPU执行，没有权重补齐或CPU FC。CPU负责逐组六轴输入、128组滑窗、64维整数特征和结果读取。

六类模型在单张A100上重新训练教师、普通学生和蒸馏学生，并非截取原12类权重。默认入口`run_onchip.py`使用 [export6](export6/provenance.json)，`model.py`的`build_model()`也返回64→32→6。原来的12类模型与结果保留在`export/`等历史文件中；原项目`model/training`及`model/export`没有被覆盖。

训练仍为17人、验证4人、测试9人，归一化和校准只用训练人员。标签7～12的姿态转换不参加六类训练和准确率统计；完整回放仍送入所有原始样本，转换和空白时段不计分。模型没有“其他动作”或拒识类别，不能把这部分强制六分类结果当作正确识别。

| 六类独立测试，13,521窗口 | 准确率 |
| --- | ---: |
| 教师FP32 | 88.7878% |
| 普通学生FP32 | 88.6991% |
| 蒸馏学生FP32 | 88.3810% |
| 原生NPU规则＋浮点特征 | 88.4624% |
| 片内整数特征＋原生NPU | 88.4550% |

选择蒸馏学生依据验证集macro F1（87.6082%，普通学生87.2405%），没有按测试集挑模型；该次测试中蒸馏没有超过普通学生。片内整数版macro F1为88.4810%。六类与12类任务不同，不把准确率差值解释为同任务的算法提升。

权重实存2,240 B、bias 152 B，原始滑窗1,536 B；完整代码、参数、状态、256 B栈及64 B邮箱均放在原8 KiB内，剩余1,260 B。网络阶段短流实测1,533拍，每帧36个DMA描述、2,240 B片内权重搬运。特征定义、50 Hz逐样本输入、2.56秒首窗和0.32秒更新间隔保持不变。六类验收证据见 [six_results.json](six_results.json)。

六类完整流验收通过：18,026组原始样本、1,119帧识别，连同恢复用例共1,122次识别、1,122次NPU启动、40,392个DMA描述。每帧特征、隐藏值、六个分数和硬件Argmax均与整数参考一致。ModelSim与Verilator的6帧短流周期逐项相同，镜像逐字节相同；栈最高使用192 B。特征阶段最多154,599拍，网络固定1,533拍，每个请求含SBA测试读回最多156,728拍，按20 MHz为7.8364 ms，低于20 ms预算。

完整流[通过日志](validation6/full.log)和[逐帧周期表](validation6/raw_cycles.csv)、Verilator短流[周期表](validation6/smoke_cycles.csv)随源码保留。构建目录中的镜像、临时脚本和仿真工作库不纳入版本管理。

连续记录中724个基础活动窗口参与评分，六类准确率85.0829%；转换及空白395个窗口不计分。坐姿仅4/107（3.74%）召回，仍需改善真实人员上的识别质量。该次验证14项原编译器回归、5项前处理单测及仓库/硬件来源检查通过；RTL没有变化，未新增EDA或板测结论。

```bash
# 当前默认六类：编译＋短流SoC验证
python model/sensor_distilled/run_onchip.py --out test/int8/runs/six_NEW --samples 160 --simulate
# 同一份RTL/testbench的完整原始记录验证
python model/sensor_distilled/run_onchip.py --out test/int8/runs/six_FULL_NEW --samples 0 --verilator
# 重训六类；仅暴露一张空闲GPU
CUDA_VISIBLE_DEVICES=<one-GPU-UUID> CUBLAS_WORKSPACE_CONFIG=:4096:8 python model/sensor_distilled/train.py --data model/data/sensor_distilled/hapt --out tools/local/six_retrain --classes 6
```

仍通过Debug SBA主端测试原始数据输入，没有修改RTL、扩充SRAM或新增SPI/I2C；真实FPGA/传感器接口吞吐尚未实测。旧版12类如需复现，显式使用`--artifacts model/sensor_distilled/export`；重训旧版显式指定`--classes 12`。

## 显式参考模式：本电脑实时传感器窗口

运行`python model/sensor_distilled/live_pc.py --backend reference`，窗口显示真实六轴测量、连续采样数、滑窗预热、六个INT22分数和预测类别。需要Python、NumPy与Tkinter；读取器自动调用Windows PowerShell 5.1的WinRT接口，无需安装WinRT Python包。`--probe`只检查可用设备，`--headless 5`读取5秒真实传感器消息。

该窗口使用与完整SoC回放逐值核对过的**整数功能参考模型**，不运行CPU指令、RTL或SDF，不报告硬件实时吞吐。输入是包含重力的加速度g与角速度rad/s；读取器将Windows陀螺仪的deg/s换算为rad/s。要求两个运动传感器都存在并支持50Hz；缺失轴不补零，断流清空滑窗并撤销旧预测。此电脑实际探测到光照传感器，但加速度计和陀螺仪均为null：窗口只显示真实光照诊断，停止动作预测。光照不能替代六轴输入。

电脑方向与腰部佩戴坐标未校准，移动电脑可检查数据链路，不能据此认定六类动作识别准确。传感器API依据[Microsoft加速度计说明](https://learn.microsoft.com/en-us/windows/apps/develop/devices-sensors/use-the-accelerometer)与[陀螺仪说明](https://learn.microsoft.com/en-us/windows/apps/develop/devices-sensors/use-the-gyrometer)。功能测试：`python -m unittest discover -s test/int8 -p test_live_sensor.py`。

### USB手机后台六轴输入

经设备所有者授权后，`python model/sensor_distilled/live_pc.py --phone --backend reference`在已授权USB调试的Android兼容手机上运行临时采集进程。该参考模式实测Mate 60、HarmonyOS 4.2.0（Android API 31），两种物理传感器约49.97Hz；有限流测试收到315组六轴输入并完成12次参考预测，结束后临时文件删除验证通过。这些历史即时预测是Python整数功能模型，不是SoC指令/RTL执行；当前默认RTL入口与验收在页首另列。

采集器源码在[android/SensorStream.java](android/SensorStream.java)。它仅订阅包含重力的加速度计与陀螺仪，经ADB标准输出传回电脑；不安装APK，不启动手机界面，不读取个人文件或更改系统设置。传感器工作和后台进程会消耗少量资源；没有唤醒锁，手机休眠导致断流时窗口撤销旧结果。电脑按两种传感器的原始时间戳插值到统一50Hz，不补齐缺失轴，也不外推未来测量。模型使用g和rad/s，Android加速度m/s²除以9.80665；佩戴方向仍需匹配训练场景。

仅向手机`/data/local/tmp/chipdesign_sensor_<随机名>.zip`写入该次临时采集器，退出时取消自己的订阅并删除自己的文件。关闭电脑窗口会停止采集；USB断开后进程通过输出心跳检查退出，该次采集另有30分钟自动结束上限。进程结束后再次采集需重新打开窗口。采集器和依赖留在忽略目录`tools/local/android/`，不随Git分发。

本地构建需要JDK及[Google D8/R8](https://r8.googlesource.com/r8)（该次验证9.5.34），USB连接使用[Google Platform-Tools](https://developer.android.com/tools/releases/platform-tools)（该次验证ADB 37.0.3）。准备依赖后执行：

```bash
python model/sensor_distilled/android/build.py --d8 tools/local/android/r8.jar
python model/sensor_distilled/live_pc.py --phone --backend reference
python -m unittest discover -s test/int8 -p test_phone_input.py
```

默认ADB路径是`tools/local/android/platform-tools/adb.exe`；也可用`--adb`和`--dex`指定本地工具。连接前需要用户在手机开启USB调试并授权电脑，程序不会代为修改这些设置。

采集恢复修复：旧程序会把两路最近收到的时间戳相差超过60ms视为永久错误；Android按传感器分批回调时也可能触发这个条件，曾在1548组停止。现在允许两路连续时间戳的有界分批到达；真正的源时间戳间断、低采样率或缓冲超限会撤销旧预测并自动重新预热，不跨缺失数据插值。USB进程结束时仍停止预测，可用窗口的“重新连接手机”按钮恢复。主机诊断只记录时间与错误原因，不保存轴数据或手机标识，保存在忽略目录`tools/local/android/phone_diagnostics.jsonl`，上限约256KiB。

修复后42秒手机实测收到2074组六轴输入、122次预测，致命错误和采样重置均0；另有分批回调与顺序回调逐值相等、真正断流后恢复、慢采样保护等7项单测。PC特征加网络计算中位1.082ms、最大1.613ms，源数据对齐等待中位11.634ms、最大20.044ms；这些测量不代表完整USB端到端延迟。GUI每50ms处理一次事件，窗口另显示电脑收到数据至处理结束的耗时。

采样窗口覆盖过去2.56秒，每0.32秒输出一次；动作变化后要到约2.56～2.88秒后，某次输出窗口才会全部由新动作数据组成。模型可能提前改变类别，也可能仍然误判，不能把0.32秒更新间隔或1ms计算耗时称作动作识别延迟。腰部固定且方向一致也不能消除现有模型的站坐混淆：独立测试坐姿召回77.71%，连续回放坐姿仅4/107，103次错成站姿；这次采集修复没有修改模型权重。

### 可选站立校准与本地带标签验证

窗口新增“站立校准（7秒）”：手机固定在腰部，由用户确认实际站立，先准备2秒，再收集5秒/250组静止六轴数据。程序检查重力模长0.85～1.15g、加速度动态RMS≤0.04g、角速度RMS≤0.08rad/s；不满足条件不替换原参数。通过后将重力方向以一个固定的正交旋转对齐到[训练人员的站立参考](standing_reference.json)，并估计陀螺零偏。参考只使用17名训练人员的3362个低运动站立窗口，没有使用验证/测试人员或实时预测标签。

旋转采用Q15、陀螺零偏采用Q8，与当前输入整数尺度一致；加速度与角速度使用同一个旋转，保留重力、变化方向和姿态间夹角。它不会逐帧重新扶正，也不会按已知姿态强制修改FC分数或类别。单个站立姿态只能确定倾角，绕重力轴的旋转仍不确定；加速度零偏和比例也不能从单个姿态求出。不能保证校准后站坐就能区分，设备/佩戴改变须重新校准。

默认参数保存到忽略目录`tools/local/sensor_distilled/calibration.json`，绑定模型与参考SHA；可用`--calibration`指定本地文件，窗口中可勾选/关闭固定校准并重新预热。此校准是电脑端前处理，原神经网络权重、SoC固件和RTL没有改动；当前没有新增校准版本的芯片全流程或识别准确率结论。

分别点击“记录站立（10秒）”“记录坐姿（10秒）”，由用户保持对应姿态，准备2秒后收集8秒/400组数据。显式参考模式在同一片段内从空窗口分别运行原输入和已保存校准，显示各自判对次数；片段包含18个相互重叠的推理窗口，不能当作18次独立测试或整体准确率。RTL模式只保存真实带标签片段供后续离线RTL对照，不会显示Python分数冒充硬件结果。原始Q8六轴、时间戳、用户标签及校准参数保存在校准文件旁的`calibration_samples/`，参考模式另存两组参考分数；程序不执行上传，文件不提交Git。采集断流会取消片段，不保存不完整片段。

若仍混淆，后续用多段不同时间的真实带标签片段做个人化微调，并混入原六类训练样本防止遗忘；训练/验证按整段采集隔离，不能随机拆分重叠窗口。保持64→32→6及原NPU布局，先比较校准前后，再决定是否重训。单测：`python -m unittest discover -s test/int8 -p test_sensor_calibration.py`；当前几何、定点变换、质量保护和窗口隔离单测通过，不代表真实识别率已经改善。

### 离线RTL回放与双姿态候选

[evaluate_recordings.py](evaluate_recordings.py)读取本地带标签片段，以原始输入、片段保存的校准、统一指定的校准分别重放；相同变换的数据只算一次。每个窗口都通过当前完整SoC RTL执行，不使用实时模式的快照跳过；独立整数参考只用于逐值核对CPU特征、隐藏值和分数。报告保存实际RTL类别、每段类别计数、采样质量和拟合片段标记。个人记录和报告默认不进入Git，也不上传服务器。

[fit_two_pose.py](fit_two_pose.py)可从同一佩戴/校准会话的静止站立与坐姿两段记录估计一个额外的刚体旋转候选。训练参考来自[two_pose_reference.json](two_pose_reference.json)中17名训练人员的低运动窗口，不使用验证/测试人员。两条重力方向需夹角7～70°，两段都须通过静止质量检查。它保留个人姿态间夹角，使用同一个旋转处理加速度与角速度，不缩放姿态差异、不修改FC权重或按标签改写预测。

候选保存到单独文件，工具拒绝直接命名为`calibration.json`，不会自动覆盖现用参数。其`fit_recordings`记录用于拟合的文件名；同一段坐姿既参与校准又被正确分类，只能说明拟合可用，不能算独立验证。启用前须用新采集、未参与拟合的坐姿/站姿片段做RTL验收，其他动作效果仍需另测。

```bash
python model/sensor_distilled/evaluate_recordings.py --recordings <本地片段目录> --profile <现用校准文件> --out <本地报告路径>
python model/sensor_distilled/fit_two_pose.py --standing <站立片段.npz> --sitting <坐姿片段.npz> --out <本地双姿态候选.json>
python model/sensor_distilled/evaluate_recordings.py --recordings <本地片段目录> --profile <本地双姿态候选.json> --out <候选报告路径> --only-profile
```

## 历史记录：十二类与两遍原生NPU

### 片内CPU特征＋不补齐的两遍NPU计算

该历史12类版本也通过 [run_onchip.py](run_onchip.py) 复现，须显式指定`--artifacts model/sensor_distilled/export`。电脑只编码并逐组传递原始六轴测量值；真正的滑窗、64维特征和归一化由芯片CPU执行 [runtime.c](runtime.c)。Python/PyTorch只在电脑编译及核对时使用，不在芯片内运行。

```text
每20ms传入一组六轴INT16测量值
  → CPU维护128组滑窗
  → 首次128组后，每新增16组提取一次64维整数特征并量化
  → NPU执行两遍64→32→6，第二层各取6行权重
  → CPU合并12个INT22分数并取全局最大类别
```

两遍共用一份2,048 B第一层权重，第二层共384 B，**没有K/N补零，也没有CPU计算FC**。隐藏层量化与ReLU也在原生NPU内执行。现有控制器会重算第一层，所以每次识别有两次NPU启动、72个DMA描述、4,480 B片内权重搬运；主机只在启动时加载一次镜像。

本路径使用原生NPU的一次隐藏量化：MULT=45029、SHIFT=24；输出保留INT22分数，不再量化成INT8。它是明确的新整数版本，不能宣称与前版两次舍入的INT8图逐值相同。浮点蒸馏权重保持不变，新CPU整数参考与芯片逐值一致。9名独立测试人员、14,835个窗口：相同原生NPU规则搭配浮点特征为 **84.8062%**，片内整数特征为 **84.6781%**，macro F1 **73.1951%**。

| 当前8 KiB占用 | 字节 |
| --- | ---: |
| 代码与对齐 | 2080 |
| 权重／bias | 2432／176 |
| 特征归一化参数 | 512 |
| 128组六轴INT16滑窗 | 1536 |
| 输入、特征、分数及其他状态 | 172 |
| 栈预留／实测最高使用 | 256／192 |
| 控制邮箱／剩余空间 | 64／964 |

完整18,026组原始数据、360.52秒记录已按顺序送入完整SoC RTL，生成1,119帧特征；加上复位恢复，共核验1,122次推理、2,244次原生NPU执行。全部特征、隐藏值、12个分数和类别逐值一致。ModelSim另跑512组连续数据及恢复；两种仿真器的6帧短流周期逐项相同，编译镜像逐字节相同。

完整记录中，特征阶段140,735～154,516拍，网络阶段2,834拍；每个请求含SBA测试读回最多157,994拍，按FPGA的20 MHz为 **7.8997 ms**，低于20 ms采样预算。首窗仍需积累2.56秒，之后每0.32秒更新一次类别。仿真压缩空闲时间，不代表已测真实USB/JTAG链路。跳号、重复请求、非法测量值、特征处理中复位及重新预热均有检查。原41组计算、8组DMA、完整SoC及启动调试回归通过，原专用程序保持硬件计数2701拍。

结果和来源哈希见 [onchip_results.json](onchip_results.json)。该段有标注记录准确率82.2441%，坐姿召回仅2/107（1.87%）；功能正确不代表识别质量已稳定。

```bash
# 编译并进行512组逐样本完整SoC验证，编译使用compute-server上的Clang
python model/sensor_distilled/run_onchip.py --out test/int8/runs/onchip_NEW --samples 512 --simulate

# 完整记录：需要compute-server项目目录内已安装Verilator，仍是同一份RTL和testbench
python model/sensor_distilled/run_onchip.py --out test/int8/runs/onchip_FULL_NEW --samples 0 --verilator

python -m unittest discover -s test/int8 -p test_onchip_features.py
```

输入协议：`manifest.json`的`sensor_sample`地址接收`[ax,ay,az,gx,gy,gz]`六个INT16，物理单位为g/rad/s，编码为物理值×256后取最近偶数整数，范围[-4095,4095]。先写3个32位字，再发布`0x80001fc8`连续请求序号；等`0x80001fcc`确认后才可覆盖输入。运行时应使用OpenOCD sysbus访问，不能逐样本halt。`0x80001fe0`为推理次数、`1fe4`为1～12类别、`1fe8`为样本数、`1fec`为结果有效、`1ff0`为结果窗口结束样本序号；无新推理的样本保留上一结果，可用次数及窗口序号识别。`1fd4`为1就绪、2忙、`0xdeadbeef`错误；错误撤销有效标志，须复位并重新装载。

输入假定为50 Hz，尚未增加传感器驱动、重采样或SPI/I2C/UART。测试在Debug SBA主端送入原始样本，不验证JTAG逐位速度；真实FPGA/传感器联调仍需实测链路是否满足20 ms。**RTL和8 KiB SRAM均未修改，没有新增EDA/SDF或板测结论。**

## 历史对照：主机特征与补零路径

下面保留前版的训练、主机特征和补零性能记录；当前执行方案以页首的片内CPU＋一次原生六类NPU为准。

本目录与原 `training/`、`export/` 并列。原 64→32→6 HAR 模型和硬件保持不变；这里新增真实公开六轴数据训练的小模型，以及假装采集传感器的连续回放。没有连接实物传感器，也没有做新的 FPGA 板测。

## 模型和数据

来源：Reyes-Ortiz、Anguita、Oneto、Parra（2015），[UCI HAPT，DOI 10.24432/C54G7M](https://archive.ics.uci.edu/dataset/341/smartphone+based+recognition+of+human+activities+and+postural+transitions)，CC BY 4.0。数据由腰部手机的加速度计和陀螺仪以 50 Hz 采集，加速度单位 g、角速度 rad/s。`export/deployment.npz` 中测试特征和 `export/replay.npz` 中回放数据均由该数据集派生，保留此署名。

12 类为：走路、上楼、下楼、坐姿、站姿、躺姿、站→坐、坐→站、坐→躺、躺→坐、站→躺、躺→站。它们属于这个数据集的腰部佩戴场景，不代表任意动作、佩戴位置或传感器都已验证。

输入严格使用过去 128 个样本（2.56 秒），每 16 个样本（0.32 秒）产生一次输出。64 维特征包含六轴统计、前后段均值、轴间相关和模长统计；不使用未来数据或居中滤波。归一化只在训练人员上拟合，再裁剪到 ±6。特征提取在主机侧完成，该次验证没有测片上特征提取或传感器驱动的开销。

标签为窗口最后一个样本的活动，区间按 1 起始、闭区间解释。未标注区间不参与训练或准确率统计，也没有擅自当作“其他动作”训练；回放时仍产生 12 类分数，尚无背景/拒识能力。窗口可包含之前的活动，这是连续使用时实际会出现的情况。

沿用官方按人划分的 9 名测试人员；其余 21 人中，5、16、23、29 号单独用于验证，剩余 17 人训练。所有模型按验证集 macro F1 选轮次，测试人员不用于校准或选模型。重叠窗口按人员隔离，不跨训练/测试集合。

教师是 64→128→64→12，小模型是 64→32→12（2,476 个参数）。同一初值分别训练纯交叉熵基线和蒸馏学生；蒸馏使用温度 3、CE/KL 各 0.5。类别平衡采样、AdamW、180 轮、固定种子 20261130。训练实际使用 `compute-server` 上一张 A100，路径 `~/advanced_chip_study_sensor_distilled`；训练结束后释放 GPU。完整训练指标在 [metrics.json](export/metrics.json)。

| 独立测试，14,835 个窗口 | 准确率 | macro F1 |
| --- | ---: | ---: |
| 教师 FP32 | 84.77% | 74.47% |
| 普通小模型 FP32 | 82.76% | 70.19% |
| 蒸馏小模型 FP32 | 84.87% | 73.41% |
| 蒸馏小模型，现有编译器 INT8 | 85.24% | 73.77% |

INT8 相比 FP32 的小幅提高是这个测试集上的量化结果，不是普遍保证。新旧模型的数据、类别和窗口规则不同，不用旧六类准确率作直接增益比较。

## 片上数据流

```text
主机逐个接收模拟六轴样本 → 128 样本滑窗 → 64 维特征/INT8
  → Debug SBA 更新输入和请求序号
  → NPU 执行第一层 32×64 → CPU 加 bias、量化、ReLU
  → 第二层 12×32 补零为 32×64，由 NPU 计算
  → CPU 加 bias、量化，仅保留 12 个有效输出 → 更新完成序号
  → SBA 读回 12 个 INT8 分数 → 主机取最大类别
```

程序、权重在启动时装入 SRAM，一段连续记录中不按样本重装。“主机不重装权重”不表示取消片内搬运。当前默认选择新增加的 `tail_policy='npu'`：两层 FC 的全部乘加都走 NPU，每次识别有 2 次 RAW 启动、64 个 64 B DMA 描述，共搬 4,096 B 权重。bias、INT32 归约、量化和 ReLU 仍由 CPU 完成，保留原图每个整数边界。

常驻镜像占用：代码 1,184 B、数据 4,732 B、保留区 64 B，空闲 2,212 B。有效量化权重共 2,432 B、bias 176 B，补齐后实际存储分别为 4,096 B、256 B；数据占用还包括张量、描述和累加暂存。无需增加 SRAM 或修改 RTL。

也保留原 CPU 尾块方案（`--tail-policy cpu`）：第一层上 NPU，第二层在 CPU，数据 2,956 B、空闲 3,988 B，每次片内权重 DMA 2,048 B。两条路径与纯 CPU 使用相同权重、输入、尺度和每一步舍入规则，比较实际周期后选择。

把 12 个输出拆成两次 6 输出，在数学上同样可行。但原专用 64→32→6 通路只有一次中间量化；当前模型图的 Linear 与 ReLU 各有独立 INT8 舍入边界。直接合并会改变 14,835 条测试中的 14,688 条分数向量、240 条类别，不能当作等价优化。已有规则甚至在累加值 1510/1511 相邻处从激活 3 跳到 5，单个线性 requant 无法完整表达这个阶梯。专用两遍方案要另行冻结并验证适配它的模型整数规则，不能为了省周期静默改变当前模型。该项是主机整数适配检查，没有伪装成已通过的等价 SoC 性能结果。

新接口是编译器生成的 SRAM 软件邮箱，不是新增硬件 MMIO。`resident=True` 默认为关闭，原单次固件保持兼容。协议详见 [compiler](../../compiler/README.md)。

## 同输入性能比较

从完整回放均匀选取相同的 64 个输入，保留同一模型、尺度和整数规则；以下为真实完整 SoC RTL 的 BEGIN/END 区间，包含 CPU 配置、NPU 等待、归约、量化和激活，不含主机特征提取。SBA 完成轮询会参与总线竞争。

| 执行方案 | 平均周期 | 最大周期 | 每次 NPU 启动 | 每次权重 DMA |
| --- | ---: | ---: | ---: | ---: |
| 纯 CPU | 49,683.06 | 49,687 | 0 | 0 B |
| 第一层 NPU、第二层 CPU | 15,856.67 | 15,861 | 1 | 2,048 B |
| 两层 FC 都用 NPU，尾块补零 | 9,742.67 | 9,747 | 2 | 4,096 B |

选用的全 FC NPU 路径比同输入纯 CPU 快 5.10 倍，比原 CPU 尾块路径减少约 38.56% 周期。按已签核目标 50 MHz 折算，平均约 0.195 ms；这是片上计算区间的换算，不是实测板级端到端延迟。真实数据需要先积累 2.56 秒，之后每 0.32 秒出一帧，窗口等待与计算时间必须分开看。

## 完整连续记录验收

选官方测试人员 2 的首段实验 03，按原顺序回放全部 18,026 个六轴样本（360.52 秒），生成 1,119 个窗口，没有挑选容易分类的片段。所有窗口均通过实际 SoC CPU/NPU 计算，使用 SBA 读回并逐值核对输入、两个中间张量及 12 个输出分数。另加一次完全重复的输入和复位后的三个窗口，共核验 1,123 次推理、2,246 次 NPU 启动、71,872 个 DMA 描述，全部通过。重复请求序号不会执行；非法跳号被拒绝，复位后可重新装载并识别。

完整记录的计算周期为 9,727～9,748 拍，最大值按 50 MHz 折算 0.19496 ms。普通连续处理只启动并装载一次镜像；第二次装载是错误后的复位恢复测试，不是每个样本重装。测试压缩了传感器空闲时间，没有等待实际 360 秒采样，也没有把桌面仿真速度当作实时芯片吞吐。

该段有标注的 811 个窗口准确率为 82.49%，其余 308 个窗口不计分。坐姿仅 3/107（2.80%）召回，不能把总体测试准确率 85.24% 理解成每个人、每类动作都可靠。逐帧时间、标签和经过 SoC 整数核验的预测见 [replay_timeline.csv](replay_timeline.csv)；分类预测来自整数参考，已经由对应帧的 SBA 全张量逐值比较确认相等。

原专用用例回归仍为 41 组计算、8 组 DMA、24 条训练模型样本及完整 SoC/启动调试通过；专用程序硬件计数 2,701 拍、测试台计数 2,706 拍保持不变。另有原编译器 14 项主机回归、新传感器 4 项测试（含三个完整 SoC 尾块场景）通过。RTL 相对基线没有变动，该次验证没有新增 EDA 或 SDF 运行，也不将原签核结果冒充为新程序后仿结果。

## 复现

已保留训练后的三份 state_dict、归一化/校准/独立测试特征和一整段原始回放，均位于 `export/`。完整数据和训练中间文件留在服务器项目目录，不提交进仓库。

```bash
# 获取冻结的公开原始数据；大文件放忽略目录
python model/sensor_distilled/fetch_data.py --out model/data/sensor_distilled

# compute-server：只暴露一张 A100；也可使用当前空闲卡的 UUID
CUDA_VISIBLE_DEVICES=GPU-UUID CUBLAS_WORKSPACE_CONFIG=:4096:8 PYTHONDONTWRITEBYTECODE=1 python model/sensor_distilled/train.py --data model/data/sensor_distilled/hapt --out tools/local/sensor_retrain

# 无需重新训练，使用保留权重做全量软件评估和连续 SoC RTL 回放
python model/sensor_distilled/deploy.py --artifacts model/sensor_distilled/export --out test/int8/runs/sensor_replay_NEW

# 快速验证：4 个连续窗口，加重复输入与复位/协议检查
python model/sensor_distilled/deploy.py --artifacts model/sensor_distilled/export --out test/int8/runs/sensor_smoke_NEW --max-frames 4

python -m unittest discover -s test/int8 -p test_sensor_resident.py
```

另设 `SENSOR_TAIL_SOC=1` 后运行上述 unittest，可在完整 SoC 上验证 `1→1`、`17→7/batch2`、`63→31/batch3` 的补零尾块；默认只运行主机合同测试。

训练环境为 Python 3.10.12、PyTorch 2.1.0+cu121、NumPy 1.21.5；本地编译环境使用现有 compiler PyTorch 环境。运行 RTL 还需要 ModelSim。默认 NPU 回放完整记录，CPU 性能基线取同一记录均匀选出的 64 个输入；`--cpu-frames 0` 可运行完整 CPU 基线。仿真空闲时间压缩，保留采样时间戳与实际计算周期分别核对，不把桌面仿真耗时当作芯片实时性能。

最终 SoC 回放和同输入性能结果见 [results.json](results.json)。完整原始日志留在其记录的本地运行目录；结果只证明当前 RTL 的 CPU/NPU 计算及 SBA 主端交接，不证明真实 JTAG 链路速度或物理传感器采集。
