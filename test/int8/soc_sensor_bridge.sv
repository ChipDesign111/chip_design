// Untimed simulation adapter at the Debug SBA master boundary. SoC RTL is
// unchanged; CPU, AXI, SRAM, DMA and NPU remain inside the simulated DUT.
module soc_sensor_bridge (
    input logic clk_i, rst_ni,
    input logic host_req, host_we,
    input logic [31:0] host_addr, host_data,
    output logic host_gnt, host_valid,
    output logic [31:0] host_rdata,
    output logic [31:0] npu_starts, dma_descriptors, dma_bytes, cpu_sp
);
    wire tdo;
    my_soc_top dut(.clk_i(clk_i),.rst_ni(rst_ni),.tck_i(1'b0),
                   .tms_i(1'b0),.td_i(1'b0),.td_o(tdo));
    always_comb begin
        force dut.dm_master_req=host_req;
        force dut.dm_master_we=host_we;
        force dut.dm_master_add=host_addr;
        force dut.dm_master_wdata=host_data;
        force dut.dm_master_be=4'hf;
    end
    assign host_gnt=dut.dm_master_gnt;
    assign host_valid=dut.dm_master_r_valid;
    assign host_rdata=dut.dm_master_r_rdata;
    assign cpu_sp=dut.i_cpu.core_i.id_stage_i.register_file_i.mem[2];
    always_ff @(posedge clk_i) begin
        if (!rst_ni) begin
            npu_starts<=0; dma_descriptors<=0; dma_bytes<=0;
        end else begin
            if(dut.i_npu_subsystem.i_npu_core.start) npu_starts<=npu_starts+1;
            if(dut.auto_start) begin
                dma_descriptors<=dma_descriptors+1;
                dma_bytes<=dma_bytes+dut.auto_words*4;
            end
        end
    end
endmodule
