# 2026-11-04：INT22 历史冻结版本

> 历史验证记录：数据仅适用于报告注明的输入版本；“当前”指该次运行时的状态。公开副本经过环境标识脱敏，校验范围见公开材料说明。

本版本对应当时的 `rtl-dev` INT22 RTL 和无预装 JTAG 流程。Vivado 已在
20 MHz 下完成综合、实现、布线和 bitstream 生成；RTL、SoC 回归和 A7-35T
板级自检均已通过。

| 项目 | 当前结果 |
|---|---|
| RTL 逻辑基线 | `9970d6f` |
| 验证快照 | `1c265c0` |
| FPGA 模式 | 无预装，JTAG 装载固件 |
| 系统时钟 | 20 MHz |
| Setup WNS | `+0.407 ns` |
| Hold WHS | `+0.034 ns` |
| Slice LUT | `17,625 / 20,800`，84.74% |
| Slice Register | 13,855 |
| DSP48E1 | 40 |
| Block RAM Tile | 2 |
| 布线与 routed DRC | 全布通，0 errors |
| 板级状态 | PASS |

## 产物身份与报告

- Bitstream：外部 `archives/20261104_rtl-1c265c0_int22/artifacts/fpga_top.bit`
  - SHA-256：`bdf36e5888703ebc6905f3cd87a4f42b8256168484147baf97b966e9d47d326e`
- 当时 canonical 固件：外部 `archives/20261104_rtl-1c265c0_int22/firmware/int8_selftest.bin`
  - SHA-256：`b639ab3ca002e73de3f79bd945d1760ec7111f05dfdb9c27efd7b05796303486`
- 38 个镜像清单：[image_manifest.json](firmware/image_manifest.json)
- 机器可读版本信息：[VERSION.json](VERSION.json)
- 完整测试报告：[TEST_REPORT.md](TEST_REPORT.md)

原综合日志 `logs/synth_runme.log` 明确记录（日志不在当前仓库报告子集中）：

```text
Command: synth_design ... -generic SRAM_INIT_FILE=
Parameter SRAM_INIT_FILE bound to: 0
Synthesis finished with 0 errors, 0 critical warnings
```

因此本 bitstream 不包含预装固件。刷新固件后无需重新构建该 `impl_2`
bitstream；若另建预装版本，则必须在固件刷新后重新综合。

## 固件兼容性

本版本固件由当时的 `test/int8` 生成，当前生成器及 16-MAC RTL 已继续更新。旧版本固件在 `0x420` 仍检查
FC2 为 `batch*8`，而当前 RTL 输出 `batch*16`；同时 INT22 bias 和整数参考值
也已更新，所以上一版 `.hex/.bin` 不得用于本 bitstream。

当前 canonical 镜像 SHA-256：

```text
3f1dcd0eaf725269e52cd39e9e6917138e8f8ed932fa0d4f61fa81fe4175ee4b
```

## 验证结果

当前快照完成 38/38 单元用例、24 条训练输入、完整 SoC 回归和 A7-35T
板级自检，同时通过 LED、连续复位、重复重配置和长时间运行回归。板上
NPU 为 975 拍，FC1/FC2 为 256/64 拍，完整 SoC 为 6368 拍。完整证据、
前仿/后仿对比和测试边界见 [TEST_REPORT.md](TEST_REPORT.md)。
