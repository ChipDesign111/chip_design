`timescale 1ns/1ps
// Full SoC. Host transport starts at Debug SBA master (not JTAG bit timing).
module tb_resident_stream;
    reg clk=0,rst_n=0;
    always #5 clk=~clk;
    wire tdo;
    my_soc_top dut(.clk_i(clk),.rst_ni(rst_n),.tck_i(1'b0),.tms_i(1'b0),.td_i(1'b0),.td_o(tdo));
    reg load_req=0,load_we=0;
    reg [3:0] load_be=15;
    reg [31:0] load_addr=0,load_data=0;
    reg [31:0] image[0:2047],protect[0:2047];
    reg [31:0] config_words[0:7];
    reg [31:0] inputs[0:65535],expected[0:131071];
    reg [31:0] addresses[0:2047],masks[0:2047];
    reg [31:0] observed;
    integer tick=0,begin_tick=-1,end_tick=-1,starts=0,descriptors=0;
    integer f,j,k,n,fd,frames,input_words,read_words,expected_tiles,total_frames=0;
    integer before_starts,before_dma,csr_cycles,frame_tick,done_tick;
    reg active=0;
    reg [31:0] magic=0;

    task sba_write(input reg [31:0] address,value);
        integer timeout;
        begin
            @(negedge clk);load_req=1;load_we=1;load_addr=address;load_data=value;
            @(posedge clk);timeout=0;
            while(!dut.dm_master_gnt && timeout<1000) begin @(posedge clk);timeout=timeout+1;end
            if(timeout>=1000) $fatal(1,"SBA write grant timeout");
            @(negedge clk);load_req=0;timeout=0;
            while(!dut.dm_master_r_valid && timeout<1000) begin @(posedge clk);timeout=timeout+1;end
            if(timeout>=1000) $fatal(1,"SBA write response timeout");
            @(negedge clk);
        end
    endtask

    task sba_read(input reg [31:0] address,output reg [31:0] value);
        integer timeout;
        begin
            @(negedge clk);load_req=1;load_we=0;load_addr=address;
            @(posedge clk);timeout=0;
            while(!dut.dm_master_gnt && timeout<1000) begin @(posedge clk);timeout=timeout+1;end
            if(timeout>=1000) $fatal(1,"SBA read grant timeout");
            @(negedge clk);load_req=0;timeout=0;
            while(!dut.dm_master_r_valid && timeout<1000) begin @(posedge clk);timeout=timeout+1;end
            if(timeout>=1000) $fatal(1,"SBA read response timeout");
            value=dut.dm_master_r_rdata;
            @(negedge clk);
        end
    endtask

    task wait_word(input reg [31:0] address,value);
        integer timeout;
        reg [31:0] actual;
        begin
            timeout=0;actual=~value;
            while(actual!==value && timeout<20000) begin
                sba_read(address,actual);timeout=timeout+1;
            end
            if(actual!==value) $fatal(1,"Mailbox timeout %h actual=%h expected=%h pc=%h",address,actual,value,dut.instr_addr);
        end
    endtask

    task boot;
        integer word_id;
        begin
            @(negedge clk);rst_n=0;repeat(8) @(negedge clk);rst_n=1;
            repeat(30) @(negedge clk);
            for(word_id=0;word_id<2048;word_id=word_id+1)
                sba_write(32'h80000000+word_id*4,image[word_id]);
            sba_write(32'h0001003c,32'hb007c0de);
            wait_word(32'h80001fd4,1);wait_word(32'h80001fcc,0);
        end
    endtask

    always @(posedge clk) begin
        tick=tick+1;
        if(!dut.ndmreset_n) begin active=0;begin_tick=-1;end_tick=-1;end
        if(dut.ndmreset_n && !dut.boot_ready && dut.instr_req) $fatal(1,"Fetch before boot commit");
        if(dut.boot_ready && dut.sram_req && dut.sram_we) begin
            if((dut.sram_be & protect[(dut.sram_addr>>2)&2047][3:0])!=0)
                $fatal(1,"Resident program/weight/descriptor overwritten at %h",dut.sram_addr);
            if(dut.sram_addr==32'h80001fc0 && dut.sram_be==15) begin
                if(dut.sram_wdata==1) begin
                    if(active) $fatal(1,"Overlapping requests");
                    active=1;begin_tick=tick;
                end else if(dut.sram_wdata==2) begin
                    if(!active) $fatal(1,"END without BEGIN");
                    active=0;end_tick=tick;
                end else $fatal(1,"Invalid marker");
            end
            if(dut.sram_addr==32'h80001fcc && dut.sram_wdata!=0 && active)
                $fatal(1,"Completion before END");
        end
        if(dut.i_npu_subsystem.i_npu_core.start) begin
            if(!active || !dut.i_npu_subsystem.i_npu_core.raw_mode) $fatal(1,"Invalid NPU request");
            starts=starts+1;
        end
        if(dut.auto_start) descriptors=descriptors+1;
        if(dut.boot_ready && expected_tiles==0 && (dut.npu_req || dut.auto_start || dut.npu_busy))
            $fatal(1,"CPU-only program used NPU");
    end

    initial begin
        $readmemh("config.hex",config_words);frames=config_words[0];input_words=config_words[2];
        read_words=config_words[3];expected_tiles=config_words[4];
        if(frames<1 || frames*input_words>65536 || frames*read_words>131072) $fatal(1,"Invalid dimensions");
        $readmemh("firmware.hex",image);$readmemh("protect.hex",protect);
        $readmemh("inputs.hex",inputs);$readmemh("expected.hex",expected);
        $readmemh("addresses.hex",addresses);$readmemh("masks.hex",masks);
        force dut.dm_master_req=load_req;force dut.dm_master_we=load_we;
        force dut.dm_master_add=load_addr;force dut.dm_master_wdata=load_data;force dut.dm_master_be=load_be;
        fd=$fopen("readback.csv","w");
        if(!fd) $fatal(1,"Cannot create readback");
        $fdisplay(fd,"boot,frame,compute_cycles,completion_cycles,total_validation_cycles,npu_starts,dma_descriptors,firmware_cycles");
        // One long stream, invalid-sequence test, then independent reset/reboot.
        for(k=0;k<2;k=k+1) begin
            boot();
            n=(k==0)?frames:3;
            if(n>frames) n=frames;
            for(f=0;f<n;f=f+1) begin
                before_starts=starts;before_dma=descriptors;
                frame_tick=tick;
                for(j=0;j<input_words;j=j+1) sba_write(config_words[1]+j*4,inputs[f*input_words+j]);
                sba_write(32'h80001fc8,f+1);
                wait_word(32'h80001fcc,f+1);wait_word(32'h80001fd4,1);
                if(begin_tick<0 || end_tick<=begin_tick || starts-before_starts!=expected_tiles || descriptors-before_dma!=32*expected_tiles)
                    $fatal(1,"Per-frame compute/DMA count mismatch");
                sba_read(32'h80001fd0,observed);csr_cycles=observed;
                done_tick=tick;
                if(csr_cycles<=0) $fatal(1,"Firmware counter did not run");
                for(j=0;j<read_words;j=j+1) begin
                    sba_read(addresses[j],observed);
                    if((observed & masks[j])!==(expected[f*read_words+j] & masks[j]))
                        $fatal(1,"Readback mismatch frame=%0d address=%h got=%h expected=%h",f,addresses[j],observed,expected[f*read_words+j]);
                end
                $fdisplay(fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",k,f,end_tick-begin_tick,done_tick-frame_tick,tick-frame_tick,starts-before_starts,descriptors-before_dma,csr_cycles);
                $fflush(fd);
                // Same sequence, no new input: must not re-run or mutate outputs.
                sba_write(32'h80001fc8,f+1);repeat(100) @(negedge clk);
                if(starts-before_starts!=expected_tiles || active) $fatal(1,"Duplicate request re-executed");
                total_frames=total_frames+1;
                repeat(40) @(negedge clk); // Compressed idle; sensor timestamps are host metadata.
            end
            sba_write(32'h80001fc8,n+2);wait_word(32'h80001fd4,32'hdeadbeef);
            wait_word(32'h80001fcc,n);
            if(starts-before_starts!=expected_tiles) $fatal(1,"Bad sequence executed");
        end
        $fclose(fd);magic=32'hc0dec0de;
        $display("RESIDENT_STREAM_PASS frames=%0d npu_starts=%0d descriptors=%0d boots=2 duplicate_rejected=1 invalid_sequence_rejected=1 reset_recovery=1",total_frames,starts,descriptors);
        $finish;
    end
endmodule
