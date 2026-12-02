# 教程一：从零部署电脑六轴识别 Demo

目标：手机固定在腰部，电脑显示真实六轴曲线和六类动作预测。本教程先用USB跑通，再做校准，最后改成Wi-Fi。暂时不用FPGA。

**此路线使用电脑运行完整SoC RTL功能仿真。** 仿真中的CPU提取特征，NPU计算64→32→6网络；它不是实体FPGA，也不是摄像头识别。接实体FPGA另按[教程二](../../fpga/SENSOR_DEMO.md)操作。

## 1. 准备电脑、手机和文件

准备Windows x64电脑、有加速度计和陀螺仪的安卓兼容手机、可传数据的USB线，以及以下交付文件：

```text
C:\work\
  sensor_desktop\
    SensorHAR_RTL.exe
    SensorHAR_RTL.json          EXE校验清单
  sensor_demo\                 配套运行包解压目录
    android\
      sensor-stream-app.apk     仅Wi-Fi模式需要安装
      platform-tools\adb.exe
      platform-tools\AdbWinApi.dll
      platform-tools\AdbWinUsbApi.dll
```

将桌面EXE与清单放到 `C:\work\sensor_desktop`；将运行包中包含 `firmware.bin` 的那层放到 `C:\work\sensor_demo`。不要直接从ZIP预览窗口运行。文件由维护者提供；源码仓库不会自动包含这些生成文件。

EXE已包含Python、NumPy、采集工具、模型固件和RTL仿真程序，**运行者不需要安装Python、PyTorch、Vivado或Verilator**。HarmonyOS 4.2的已有手机曾跑通；其他手机需实际确认Android兼容性和六轴传感器，不适用于iPhone。

### 1.1 先做不接手机的自检

开始菜单搜索 **PowerShell** 并打开，逐条输入：

```powershell
Set-Location C:\work\sensor_desktop
$manifest = Get-Content .\SensorHAR_RTL.json -Raw | ConvertFrom-Json
(Get-FileHash .\SensorHAR_RTL.exe -Algorithm SHA256).Hash -eq $manifest.sha256
$test = Start-Process .\SensorHAR_RTL.exe -ArgumentList '--self-test', 'desktop_selftest.json' -PassThru -Wait
$test.ExitCode
Get-Content .\desktop_selftest.json
```

**成功检查：** 校验比较为 `True`，进程退出码为 `0`，JSON包含：

```json
{"passed":true,"backend":"soc-rtl","samples":160,"inferences":3,"all_features_hidden_scores_match":true}
```

实际JSON还有耗时等字段。这个测试不访问手机，用160组公开样本核对特征、隐藏值和分数。先通过它，再排查手机输入。

校验为False时重新取得匹配EXE/清单；自检失败先保存JSON，不把错误归到手机。Windows拦截未知发布者时先核对文件来源和哈希，再由电脑所有者决定是否运行，不关闭系统防护。

## 2. 准备手机并确认 USB 连接

1. 解锁手机，在设置中找到“关于手机”，连续点击版本号开启开发者选项。不同品牌入口不同，以手机官方说明为准。
2. 在开发者选项中手动打开 **USB调试**。若手机有单独的ADB连接授权选项，按设备提示完成；不需要Root。
3. 用可传数据的线接电脑。仅充电线不能用于此流程；必要时按手机提示选择可建立数据连接的USB模式。
4. 电脑PowerShell执行：

   ```powershell
   & C:\work\sensor_demo\android\platform-tools\adb.exe devices
   ```

5. 手机上若弹“允许USB调试”，确认是正在使用的电脑后亲自授权，再执行同一命令。

**成功检查：** 应只出现一台USB手机，末尾状态是 `device`：

```text
List of devices attached
PHONE_SERIAL    device
```

这里序列号是示意，无需与示例相同。`unauthorized` 表示未授权；空列表先换线、换USB口、查手机驱动；多台设备时先断开其他调试手机。不要把手机USB转发给WSL。

采集会读取加速度与角速度。USB模式将临时程序放到手机临时目录并后台运行，不安装App、不占前台，不修改手机设置；会有少量功耗。使用他人的手机应先征得同意，首次调试设置由所有者操作。

## 3. 启动图形窗口，先确认输入

双击 `C:\work\sensor_desktop\SensorHAR_RTL.exe`。默认尝试USB手机采集。

依次检查：

1. 窗口标题包含 **SoC RTL**。若显示Python参考，则不是这里要验收的计算路径。
2. 状态显示USB已接通，采样计数不断增长。
3. 有两组六轴曲线：加速度X/Y/Z、角速度X/Y/Z。轻轻改变手机方向，数值和曲线应变化。
4. 积累到128组后出现动作输出与六个分数。

首窗采样长度128组，按50Hz为2.56秒；之后每16组、即0.32秒有一个可推理的新窗口。**电脑仿真可能比采集慢**，界面使用最新128组快照并跳过中间窗口，屏幕刷新时间不等于实体硬件推理耗时。

六类是走路、上楼、下楼、坐、站、躺。分数是有符号整数原始输出，负数合法；预测取最大者，不把数值当成百分比。

计数增长但无动作时，先等首窗和仿真完成。计数不增长则先查USB状态，不先修改模型。

## 4. 固定手机并做站立校准

模型训练场景为腰部佩戴，不是手持手机。将手机稳固放在腰部，每次保持相同位置和方向，避免松动；移动电脑不是这个模型的有效输入方式。

1. 站立静止，保持手机固定。
2. 点 **“站立校准（7秒）”**，按界面倒计时等待，期间不挪手机。
3. 确认提示校准成功，并确认 **“启用固定校准”** 已勾选。
4. 等待重新积累完整窗口，再分别做站立、坐下、行走观察输出。

校准修正安装方向和陀螺零偏，不重新训练网络，也不能凭空增加区分站坐的信息。手机换位置、方向或使用者后，应重新校准。

要保存带标签片段，可在相应姿势稳定后点 **“记录站立（10秒）”** 或 **“记录坐姿（10秒）”**。记录仅在电脑保存，不自动上传。

个人文件位置：在文件资源管理器地址栏输入：

```text
%LOCALAPPDATA%\AdvancedChipStudy\SensorHAR
```

其中 `calibration.json` 为个人校准，`calibration_samples` 为本地片段；启动异常可查看 `startup_error.log`。共享程序不需要共享这些个人记录。记录时显示的前后比较不能代替独立测试准确率。

## 5. 改用Wi-Fi，拔掉手机USB

### 5.1 安装只读采集App（只做一次）

手机与电脑在可互访的同一Wi-Fi，或电脑连接手机热点，手机USB先保留。经手机所有者同意，在PowerShell执行：

```powershell
& C:\work\sensor_demo\android\platform-tools\adb.exe install -r C:\work\sensor_demo\android\sensor-stream-app.apk
```

如有手机安装确认，亲自完成。成功时ADB输出 `Success`。App名为“六轴只读采集”，使用联网和前台服务相关权限，无相机、麦克风、通讯录或文件读取权限。

### 5.2 每次无线会话的操作

1. 保持手机USB连接，打开桌面EXE。
2. 窗口下方传输方式选择 **Wi-Fi App**，点 **“重新连接手机”**。
3. 手机上出现采集页面后，点页面下方的 **“开始”按钮**。
4. 电脑显示 **Wi-Fi App已接通**且计数增长后，拔掉手机USB，保持网络连接。
5. 持续观察计数和输出。已连通时不用再次点重连；开始下一次会话才接回USB重新配置。

不要选下拉框里的旧 **Wi-Fi** 项：它是免安装临时进程方式，已测手机拔线会退出。可拔线流程使用 **Wi-Fi App**。

App只在手动开始后订阅传感器，页面可退出，通知栏可停止，可继续正常使用手机；每次最长30分钟。关闭电脑连接也会停止采集，不开机自启。程序使用加密会话，不启用网络ADB，不替使用者修改网络或防火墙设置。

## 6. 停止、重启与常见问题

关闭电脑窗口结束采集；也可在手机通知栏停止。下次USB模式直接接线开EXE；Wi-Fi模式先接USB，再按第5.2节启动。重新连接会建立新采集会话，需要重新积累窗口。

| 现象 | 操作 |
|---|---|
| EXE打不开 | 先做第1.1节自检，查看启动日志，保存错误 |
| 一直等待手机 | 先让 `adb devices` 只显示一台device |
| 曲线不动 | 检查采样计数、USB线与手机传感器，先不用Wi-Fi |
| 拔USB后停止 | 确认使用Wi-Fi App，等接通后再拔；不是旧Wi-Fi项 |
| 同一Wi-Fi仍连不上 | 网络可能隔离设备；用手机热点做对照 |
| App来源校验失败 | 使用与EXE匹配的APK，整套更新，不绕过校验 |
| 快动作后“输入无效” | 保留状态提示和诊断，先别反复重连；区分源缺口与传输延迟 |
| 重新积累128组 | 发生缺口、校准切换或主动重连后清空了旧窗口 |
| 一直躺、站坐混淆 | 查腰部固定和校准；模型本身也有限制 |
| 负的几万分 | 原始整数分数允许负值，比较大小，不按正负判断正常 |

已测手机快速坐下时出现过111～121ms加速度源时间戳缺口，当前尚未解决。程序不补零伪造连续输入。单腰部IMU在静止站坐时也可能信息不足；校准改善不代表全部动作已达到可靠识别。

## 7. 下一步接FPGA

先保留电脑自检JSON，确认手机USB输入和校准操作可用。然后按[FPGA从零教程](../../fpga/SENSOR_DEMO.md)搭建工具、构建硬件、接线和固定验板。

切到FPGA后关闭此图形EXE，使用实体命令行入口，避免两个采集器同时读手机。图形窗口仍是电脑RTL仿真，插上板卡不会自动切换。

需要修改或重新构建EXE的维护者，另读[模型与构建说明](https://github.com/ChipDesign111/chip_design/blob/main/model/sensor_distilled/README.md)。使用者部署已有包无需重新训练或构建工具链。
