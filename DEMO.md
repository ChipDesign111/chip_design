# 六轴识别 Demo：从这里开始

目标：把手机固定在腰部，实时采集加速度和角速度，在电脑上看到走路、上楼、下楼、坐、站、躺六类输出。

第一次接手按下面顺序操作，不需要先读寄存器表或训练模型。

| 手上的设备 | 从哪开始 | 计算在哪里执行 |
|---|---|---|
| Windows电脑、安卓兼容手机 | [教程一：从零部署电脑Demo](model/sensor_distilled/DEMO_TUTORIAL.md) | 电脑运行SoC RTL功能仿真，有图形窗口 |
| 再加A7-35T FPGA和FT232H | [教程二：从零接入FPGA](fpga/SENSOR_DEMO.md) | FPGA的CPU和NPU，有终端输出 |

建议先跑通教程一的USB采集，再接FPGA。教程二也提供不依赖手机的固定数据验板，可以独立完成。

**现有图形EXE不会因为插入FPGA自动改用板上计算。** 实板使用教程二的 `sensor_demo.py`，从板上SRAM读回结果，目前还没有接入图形窗口。

## 交接需要哪些文件

| 材料 | 内容 | 用法 |
|---|---|---|
| 桌面程序 | `SensorHAR_RTL.exe`、同名 `.json` 校验清单 | 直接运行，不需要Python或仿真器 |
| `fpga_sensor_demo`运行包 | `firmware.bin/json`、`replay160.json`、`fpga/`、`android/`、必要Python文件 | 含手机APK和ADB，解压后按教程使用 |
| 完整源码仓库 | `rtl/`、`fpga/`等 | 在Vivado中从零生成FPGA的 `.bit` 文件 |

源码仓库不自动包含EXE、APK和bitstream。运行包不含Vivado、OpenOCD和bitstream；教程二给出安装、构建及烧写步骤。固定验板数据已放进包内，接手者无需搭建训练环境或重新训练。

维护者用 `fpga/export_sensor_demo.py` 导出运行包，该入口需要已有的六类固件和桌面RTL构建资产；桌面EXE用 `model/sensor_distilled/build_desktop.py` 打包。更换版本应整套交付并保留校验清单。

## 当前状态

电脑端RTL回放已经核对过特征、隐藏层与分数。该次传感器Demo的实体FPGA与50Hz实时链路仍待上板验证，教程中的板上成功输出是验收目标。

单腰部传感器存在站坐混淆，手机快速动作也可能有采样缺口。先确认输入和计算正确，再评价分类效果；两个教程分别说明排查方法。
