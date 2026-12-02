`timescale 1ns/1ps
// Multi-request HAR mailbox test. The host model uses the Debug Module SBA
// boundary; CPU, AXI arbitration, SRAM, DMA and NPU all execute the real RTL.
module tb_streaming_har;
    localparam integer ROUNDS = 24;
    localparam [31:0] BASE = 32'h80000000;
    localparam [31:0] INPUT_ADDRESS = BASE + 32'h1a00;
    localparam [31:0] OUTPUT_ADDRESS = BASE + 32'h1b00;
    localparam [31:0] MAILBOX = BASE + 32'h1fc0;

    reg clk=0,rst_n=0;
    always #5 clk=~clk;
    wire tdo;
    my_soc_top dut(
        .clk_i(clk),.rst_ni(rst_n),
        .tck_i(1'b0),.tms_i(1'b0),.td_i(1'b0),.td_o(tdo)
    );

    reg load_req=0,load_we=0;
    reg [3:0] load_be=15;
    reg [31:0] load_addr=0,load_data=0;
    reg [31:0] image[0:2047];
    reg [31:0] inputs[0:ROUNDS*16-1];
    reg [31:0] expected[0:ROUNDS*15-1];
    reg [31:0] expected_class[0:ROUNDS-1];
    reg [31:0] observed,response_seq,status,error_code;
    integer i,w,r,timeout,request_seq,npu_starts,starts_before;
    integer min_cycles,max_cycles;

    always @(posedge clk) begin
        if(dut.ndmreset_n && !dut.boot_ready && dut.instr_req)
            $fatal(1,"CPU fetched before streaming image commit");
        if(dut.i_npu_subsystem.i_npu_core.start)
            npu_starts<=npu_starts+1;
    end

    task sba_write(input reg [31:0] address,value,input reg [3:0] be);
        integer t;
        begin
            @(negedge clk);
            load_req=1;load_we=1;load_addr=address;load_data=value;load_be=be;t=0;
            @(posedge clk);
            while(!dut.dm_master_gnt && t<1000) begin
                @(posedge clk);t=t+1;
            end
            if(t>=1000) $fatal(1,"SBA write grant timeout at %h",address);
            @(negedge clk);load_req=0;t=0;
            while(!dut.dm_master_r_valid && t<1000) begin
                @(posedge clk);t=t+1;
            end
            if(t>=1000) $fatal(1,"SBA write response timeout at %h",address);
            @(negedge clk);
        end
    endtask

    task sba_read(input reg [31:0] address,output reg [31:0] value);
        integer t;
        begin
            @(negedge clk);
            load_req=1;load_we=0;load_addr=address;load_be=15;t=0;
            @(posedge clk);
            while(!dut.dm_master_gnt && t<1000) begin
                @(posedge clk);t=t+1;
            end
            if(t>=1000) $fatal(1,"SBA read grant timeout at %h",address);
            @(negedge clk);load_req=0;t=0;
            while(!dut.dm_master_r_valid && t<1000) begin
                @(posedge clk);t=t+1;
            end
            if(t>=1000) $fatal(1,"SBA read response timeout at %h",address);
            value=dut.dm_master_r_rdata;
            @(negedge clk);
        end
    endtask

    task await_response(input integer seq,input reg [31:0] expected_status,
                        input reg [31:0] expected_error);
        integer t;
        begin
            // GDB will sleep before reading.  Let the autonomous weight DMA
            // and 805-cycle batch-one NPU task finish without competing SBA
            // reads, which can backpressure the shared AXI crossbar.
            repeat(2000) @(negedge clk);
            t=0;response_seq=0;
            while(response_seq!==seq && t<10000) begin
                sba_read(MAILBOX+12,response_seq);
                t=t+1;
            end
            if(response_seq!==seq)
                $fatal(1,"Response timeout seq=%0d PC=%h",seq,dut.instr_addr);
            sba_read(MAILBOX+24,status);
            sba_read(MAILBOX+28,error_code);
            if(status!==expected_status || error_code!==expected_error) begin
                $display("NPU_DEBUG busy=%b error=%b done=%b loads=%0d next_w1=%0d next_w2=%0d pending=%b received=%h",
                         dut.i_npu_subsystem.i_npu_core.busy,
                         dut.i_npu_subsystem.i_npu_core.error,
                         dut.i_npu_subsystem.i_npu_core.done,
                         dut.i_npu_subsystem.i_npu_core.loads,
                         dut.i_npu_subsystem.i_npu_core.next_w1,
                         dut.i_npu_subsystem.i_npu_core.next_w2,
                         dut.i_npu_subsystem.i_npu_core.pending,
                         dut.i_npu_subsystem.i_npu_core.received);
                $fatal(1,"Wrong response seq=%0d status=%h error=%h",seq,status,error_code);
            end
            $display("STREAM_RESPONSE seq=%0d status=%0d error=%0d",
                     $unsigned(seq),status,error_code);
        end
    endtask

    initial begin
        npu_starts=0;
        min_cycles=32'h7fffffff;
        max_cycles=0;
        force dut.dm_master_req=load_req;
        force dut.dm_master_we=load_we;
        force dut.dm_master_add=load_addr;
        force dut.dm_master_wdata=load_data;
        force dut.dm_master_be=load_be;
        $readmemh("firmware.hex",image);
        $readmemh("tb_inputs.hex",inputs);
        $readmemh("tb_expected.hex",expected);
        $readmemh("tb_classes.hex",expected_class);

        #1;rst_n=0;repeat(12) @(negedge clk);rst_n=1;
        repeat(30) @(negedge clk);
        for(i=0;i<2048;i=i+1)
            sba_write(BASE+i*4,image[i],15);
        if(dut.boot_ready) $fatal(1,"Boot started before image commit");
        sba_write(32'h0001003c,32'hb007c0de,15);

        timeout=0;status=0;
        while(status!==1 && timeout<2000) begin
            sba_read(MAILBOX+24,status);
            timeout=timeout+1;
        end
        if(status!==1) $fatal(1,"Streaming HAR did not become READY");
        sba_read(MAILBOX,observed);
        if(observed!==32'h48415231) $fatal(1,"Mailbox magic mismatch: %h",observed);
        sba_read(MAILBOX+4,observed);
        if(observed!==1) $fatal(1,"Mailbox ABI mismatch");
        sba_read(MAILBOX+48,observed);
        if(observed!==INPUT_ADDRESS) $fatal(1,"Input address mismatch");
        sba_read(MAILBOX+52,observed);
        if(observed!==OUTPUT_ADDRESS) $fatal(1,"Output address mismatch");
        sba_read(32'h70000004,observed);
        $display("STREAM_NPU_INITIAL status=%h",observed);
        if(observed[2]) $fatal(1,"NPU configuration error before first request");

        // Sequence zero is not a commit and must not launch the NPU.
        sba_write(MAILBOX+8,0,15);
        repeat(100) @(negedge clk);
        if(npu_starts!=0) $fatal(1,"Zero request sequence launched NPU");

        request_seq=1;
        for(r=0;r<ROUNDS;r=r+1) begin
            for(w=0;w<16;w=w+1)
                sba_write(INPUT_ADDRESS+w*4,inputs[r*16+w],15);
            sba_write(MAILBOX+16,1,15);
            sba_write(MAILBOX+20,64,15);
            sba_write(MAILBOX+8,request_seq,15);
            await_response(request_seq,3,0);

            for(w=0;w<15;w=w+1) begin
                sba_read(OUTPUT_ADDRESS+w*4,observed);
                if(observed!==expected[r*15+w])
                    $fatal(1,"Output mismatch round=%0d word=%0d actual=%h expected=%h",
                           r,w,observed,expected[r*15+w]);
            end
            sba_read(MAILBOX+40,observed);
            if(observed!==expected_class[r])
                $fatal(1,"Class mismatch round=%0d actual=%0d expected=%0d",
                       r,observed,expected_class[r]);
            sba_read(MAILBOX+36,observed);
            if(observed!==r+1) $fatal(1,"Execution count mismatch: %0d",observed);
            sba_read(MAILBOX+32,observed);
            if(observed==0 || ^observed===1'bx)
                $fatal(1,"Invalid CPU cycle count round=%0d value=%h",r,observed);
            if(observed<min_cycles) min_cycles=observed;
            if(observed>max_cycles) max_cycles=observed;
            if(npu_starts!=r+1)
                $fatal(1,"Wrong NPU start count: %0d expected %0d",npu_starts,r+1);

            // Repeating the current sequence is idempotent.
            starts_before=npu_starts;
            sba_write(MAILBOX+8,request_seq,15);
            repeat(300) @(negedge clk);
            sba_read(MAILBOX+36,observed);
            if(observed!==r+1 || npu_starts!=starts_before)
                $fatal(1,"Duplicate request re-executed round=%0d",r);

            if(r==0) begin
                sba_write(MAILBOX+8,request_seq+1,15);
                sba_write(MAILBOX+20,63,15);
                await_response(request_seq+1,4,2);
                if(npu_starts!=starts_before)
                    $fatal(1,"Bad length launched NPU");
                request_seq=request_seq+1;
            end
            request_seq=request_seq+1;
        end

        $display("STREAMING_HAR_PASS rounds=%0d npu_starts=%0d cycles_min=%0d cycles_max=%0d image_MB=2",
                 ROUNDS,npu_starts,min_cycles,max_cycles);
        $finish;
    end

    initial begin
        #50000000;
        $fatal(1,"Streaming HAR global watchdog");
    end
endmodule
