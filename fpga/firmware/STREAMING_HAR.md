# 常驻 HAR 流式测试

该镜像把程序、W1/W2、bias 和 64 个输入槽一起装入 8 KiB SRAM。CPU 启动后永久等待
主 SRAM 顶端的 mailbox，不再在每次输入后停机。后续每组新输入只写 64 字节，不需要
重新烧写 bitstream 或重新装载模型。

## 生成

在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe fpga\firmware\streaming_har.py `
  --output ..\fpga_workspace\firmware\streaming_har
```

输出包括：

- `firmware.bin`：通过 GDB 装载的完整 8192 字节镜像。
- `firmware.hex`：2048 个 32-bit 字，用于仿真。
- `firmware.S`：实际 RV32I 程序。
- `manifest.json`：镜像 SHA、代码大小、mailbox ABI 和模型来源 SHA。
- `vectors.json`：24 组输入的 hidden、6 个 score 和类别。
- `inputs/000.bin` 到 `inputs/023.bin`：每组 64 字节 INT8 输入。

## 地址和协议

| 区域 | 地址 |
| --- | --- |
| 程序 | `0x80000000` |
| W1 | `0x80001000` |
| W2 | `0x80001800` |
| bias1 / bias2 | `0x80001900` / `0x80001980` |
| 64 字节输入 | `0x80001a00` |
| 60 字节输出 | `0x80001b00` |
| mailbox | `0x80001fc0` |

mailbox 的 16 个字为：

| 偏移 | 字段 | 写入方 |
| ---: | --- | --- |
| 0 / 4 | magic `0x48415231` / ABI `1` | CPU |
| 8 / 12 | request_seq / response_seq | 主机 / CPU |
| 16 / 20 | command `1` / input_bytes `64` | 主机 |
| 24 / 28 | status / error | CPU |
| 32 / 36 / 40 | CPU cycles / execution count / class | CPU |
| 44 / 48 / 52 | output_bytes / input address / output address | CPU |
| 56 / 60 | package tag 低 32 位 / 高 32 位 | CPU |

状态值：`1=READY`、`2=BUSY`、`3=DONE`、`4=ERROR`。

输出区前 8 个字是 hidden，随后 6 个字是 INT22 score 的 32 位符号扩展，最后一个字是
类别。主机写输入时先写数据，再写 command 和长度，最后写非零且不同于上一轮的
`request_seq`。CPU 最后写 `response_seq`，所以主机只接受编号匹配的响应。

## 仿真

```powershell
.\.venv\Scripts\python.exe test\int8\run_streaming_har.py `
  --vsim D:\modeltech64_2019.2\win64\vsim.exe
```

测试使用完整 CPU/AXI/SRAM/DMA/NPU RTL，连续处理 `har_uci24.json` 的全部 24 组输入，
并检查 hidden、scores、class、重复序列不重跑、错误长度不启动 NPU 和执行计数。

## 板上测试

bitstream 使用现有空初值 runtime 版本，不需要重新生成。保持 OpenOCD 和 RISC-V GDB
连接。若 GDB 运行在 WSL，使用下面的 `/mnt/d/...` 路径；若直接运行 Windows GDB，
把 `/mnt/d` 换成 `D:` 即可。

```gdb
source /mnt/d/LiChade/PKU/major/AdvanceChip/chip_design/chip_design/fpga/load_soc_image.gdb
source /mnt/d/LiChade/PKU/major/AdvanceChip/chip_design/chip_design/fpga/streaming_har.gdb

monitor reset halt
maintenance flush register-cache
soc-load-bin /mnt/d/LiChade/PKU/major/AdvanceChip/chip_design/fpga_workspace/firmware/streaming_har/firmware.bin
soc-commit-image
monitor resume 0x00010000
shell sleep 1
soc-stream-result
```

启动后应立即看到：

```text
magic=0x48415231 version=1 request=0 response=0
status=1 error=0 cycles=0 executions=0 class=0
```

发送第 1 组固定输入：

```gdb
soc-stream-send /mnt/d/LiChade/PKU/major/AdvanceChip/chip_design/fpga_workspace/firmware/streaming_har/inputs/000.bin 1
shell sleep 1
soc-stream-result
```

预期类别为 `0`，输出区前两个 score 为：

```text
0x00001bed, 0x00000126
```

其中第一项是 `7149`，第二项是 `294`。完整 expected 数据见输出目录的
`vectors.json`。

成功请求的 `cycles` 必须非零。当前完整 SoC 仿真的 24 轮结果均为 `1255`，
对应 20 MHz 下约 `62.75 us`；该字段由已经使能的 `mcycle` 计数器产生。

后续请求使用递增且非零的序列号：

```gdb
soc-stream-send /mnt/d/LiChade/PKU/major/AdvanceChip/chip_design/fpga_workspace/firmware/streaming_har/inputs/001.bin 2
shell sleep 1
soc-stream-result
```

`soc-stream-result` 会停机并保留 CPU 上下文；下一次 `soc-stream-send` 会写入数据并
恢复运行。不要在两轮之间 reset，也不要把序列号写回旧值，否则 CPU 会把它视为重复
请求而不执行。若需要换模型，重新 reset、完整装载新镜像并提交启动。

## 关键判据

- `magic=0x48415231`、`version=1`。
- 成功请求的 `status=3`、`error=0`、`response=request`。
- `executions` 每完成一个新请求恰好加一。
- 成功请求的 `cycles` 必须非零。
- 64 字节输入后跟 60 字节输出；class 是整个结果提交的一部分。
- `cycles` 是 CPU 从接受请求到写完输出的 `mcycle` 差值，不包含 GDB 搬运动作。
