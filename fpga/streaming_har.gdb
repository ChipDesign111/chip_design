# Resident HAR mailbox operations. Source this file after connecting GDB to
# OpenOCD. The CPU must already be running the matching streaming_har image.

define soc-stream-send
  if $argc != 2
    printf "usage: soc-stream-send <64-byte-input.bin> <nonzero-request-seq>\n"
  else
    monitor halt
    maintenance flush register-cache
    set $soc_stream_status = *(unsigned int *)0x80001fd8
    if $soc_stream_status != 1 && $soc_stream_status != 3
      printf "streaming HAR is not READY/DONE: status=%u\n", $soc_stream_status
    else
      set {unsigned int}0x80001fd0 = 1
      set {unsigned int}0x80001fd4 = 64
      restore $arg0 binary 0x80001a00
      set {unsigned int}0x80001fc8 = $arg1
      maintenance flush register-cache
      monitor resume
      printf "request queued: seq=%u\n", $arg1
    end
  end
end

document soc-stream-send
Write one 64-byte INT8 vector and commit its sequence while the CPU is halted.
The request sequence is written last, then the CPU is resumed.
end

define soc-stream-result
  monitor halt
  maintenance flush register-cache
  set $soc_magic = *(unsigned int *)0x80001fc0
  set $soc_version = *(unsigned int *)0x80001fc4
  set $soc_req = *(unsigned int *)0x80001fc8
  set $soc_resp = *(unsigned int *)0x80001fcc
  set $soc_status = *(unsigned int *)0x80001fd8
  set $soc_error = *(unsigned int *)0x80001fdc
  set $soc_cycles = *(unsigned int *)0x80001fe0
  set $soc_runs = *(unsigned int *)0x80001fe4
  set $soc_class = *(unsigned int *)0x80001fe8
  printf "magic=0x%08x version=%u request=%u response=%u\n", $soc_magic, $soc_version, $soc_req, $soc_resp
  printf "status=%u error=%u cycles=%u executions=%u class=%u\n", $soc_status, $soc_error, $soc_cycles, $soc_runs, $soc_class
  printf "output: hidden[8] scores[6] class\n"
  x/15wx 0x80001b00
end

document soc-stream-result
Halt the CPU and print mailbox state plus all 15 output words.
Call soc-stream-send again to resume with the next request.
end

define soc-stream-npu
  monitor halt
  maintenance flush register-cache
  printf "npu status=0x%08x cycles=%u fc1_issue=%u fc2_issue=%u\n", *(unsigned int *)0x70000004, *(unsigned int *)0x7000000c, *(unsigned int *)0x70000028, *(unsigned int *)0x7000002c
end

document soc-stream-npu
Halt and print the last NPU status and counters. Call soc-stream-send to resume.
end
