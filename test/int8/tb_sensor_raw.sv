`timescale 1ns/1ps
// Raw six-axis mailbox, full CPU preprocessing, two native 64->32->6 starts.
module tb_sensor_raw;
    reg clk=0,rst_n=0;always #5 clk=~clk;
    wire tdo;
    my_soc_top dut(.clk_i(clk),.rst_ni(rst_n),.tck_i(1'b0),.tms_i(1'b0),.td_i(1'b0),.td_o(tdo));
    reg load_req=0,load_we=0;reg [3:0] load_be=15;
    reg [31:0] load_addr=0,load_data=0;
    reg [31:0] image[0:2047],protect[0:2047],cfg[0:15];
    reg [31:0] samples[0:65535],golden[0:65535];
    reg [31:0] observed,magic=0;
    wire [31:0] cpu_sp=dut.i_cpu.core_i.id_stage_i.register_file_i.mem[2];
    reg [31:0] min_sp=32'hffffffff;
    integer tick=0,starts=0,descriptors=0,dma_bytes=0,completed=0;
    integer begin_tick=0,end_tick=0,before_starts,before_dma,before_bytes,frame_tick;
    integer sample_id,j,k,n,frame,expected_frames,fd,total_samples=0,checked_frames=0;
    integer service_cycles,feature_cycles,network_cycles,timeout;
    bit active=0,done_before;

    task sba_write(input reg [31:0] address,value);
        integer t;
        begin
            @(negedge clk);load_req=1;load_we=1;load_addr=address;load_data=value;
            @(posedge clk);t=0;
            while(!dut.dm_master_gnt && t<1000)begin @(posedge clk);t=t+1;end
            if(t>=1000)$fatal(1,"SBA grant timeout");
            @(negedge clk);load_req=0;t=0;
            while(!dut.dm_master_r_valid && t<1000)begin @(posedge clk);t=t+1;end
            if(t>=1000)$fatal(1,"SBA response timeout");
            @(negedge clk);
        end
    endtask
    task sba_read(input reg [31:0] address,output reg [31:0] value);
        integer t;
        begin
            @(negedge clk);load_req=1;load_we=0;load_addr=address;
            @(posedge clk);t=0;
            while(!dut.dm_master_gnt && t<1000)begin @(posedge clk);t=t+1;end
            if(t>=1000)$fatal(1,"SBA read grant timeout");
            @(negedge clk);load_req=0;t=0;
            while(!dut.dm_master_r_valid && t<1000)begin @(posedge clk);t=t+1;end
            if(t>=1000)$fatal(1,"SBA read response timeout");
            value=dut.dm_master_r_rdata;@(negedge clk);
        end
    endtask
    task wait_word(input reg [31:0] address,value);
        integer t;reg [31:0] actual;
        begin
            t=0;actual=~value;
            while(actual!==value && t<200000)begin
                sba_read(address,actual);t=t+1;
                if(address==32'h80001fcc)begin
                    if(dut.instr_addr==0)$fatal(1,"Invalid program counter");
                end
            end
            if(actual!==value)$fatal(1,"Mailbox timeout address=%h actual=%h wanted=%h pc=%h",address,actual,value,dut.instr_addr);
        end
    endtask
    task boot;
        integer i;
        begin
            @(negedge clk);rst_n=0;repeat(8)@(negedge clk);rst_n=1;repeat(30)@(negedge clk);
            for(i=0;i<2048;i=i+1)sba_write(32'h80000000+4*i,image[i]);
            sba_write(32'h0001003c,32'hb007c0de);
            wait_word(32'h80001fd4,1);wait_word(32'h80001fcc,0);
            wait_word(32'h80001fec,0);wait_word(32'h80001fe8,0);
        end
    endtask
    task publish(input integer index,seq);
        integer i;
        begin
            for(i=0;i<3;i=i+1)sba_write(cfg[1]+4*i,samples[index*3+i]);
            sba_write(32'h80001fc8,seq);
        end
    endtask
    task process_sample(input integer index);
        integer i,expected_now;reg [31:0] wanted;
        begin
            before_starts=starts;before_dma=descriptors;before_bytes=dma_bytes;frame_tick=tick;
            publish(index,index+1);wait_word(32'h80001fcc,index+1);wait_word(32'h80001fd4,1);
            wait_word(32'h80001fe8,index+1);
            sba_read(32'h80001fd0,observed);service_cycles=observed;
            if(service_cycles==0 || tick-frame_tick>=cfg[8])$fatal(1,"20ms sample deadline exceeded %0d",tick-frame_tick);
            expected_now=(index+1>=128 && ((index+1-128)%16)==0)?1:0;
            if(starts-before_starts!=cfg[15]*expected_now || descriptors-before_dma!=36*cfg[15]*expected_now || dma_bytes-before_bytes!=2240*cfg[15]*expected_now)
                $fatal(1,"Unexpected NPU work before warmup or at wrong hop sample=%0d starts=%0d",index+1,starts-before_starts);
            expected_frames=index+1<128?0:(index+1-128)/16+1;
            wait_word(32'h80001fe0,expected_frames);wait_word(32'h80001fec,expected_frames==0?0:1);
            if(expected_now)begin
                frame=(index+1-128)/16;
                for(i=0;i<24+cfg[14];i=i+1)begin
                    sba_read(i<16?cfg[2]+4*i:i<24?cfg[3]+4*(i-16):cfg[4]+4*(i-24),observed);
                    wanted=golden[frame*(25+cfg[14])+i];
                    if(observed!==wanted)$fatal(1,"CPU feature/hidden/score mismatch sample=%0d word=%0d actual=%h expected=%h",index+1,i,observed,wanted);
                end
                wait_word(32'h80001fe4,golden[frame*(25+cfg[14])+24+cfg[14]]);wait_word(32'h80001ff0,index+1);
                sba_read(32'h80001fd8,observed);feature_cycles=observed;
                sba_read(32'h80001fdc,observed);network_cycles=observed;
                $fdisplay(fd,"%0d,%0d,%0d,%0d,%0d,%0d,%0d",k,index+1,end_tick-begin_tick,feature_cycles,network_cycles,service_cycles,tick-frame_tick);
                $fflush(fd);checked_frames=checked_frames+1;
            end
            if(index==126 || index==127 || index==143)begin
                sba_write(32'h80001fc8,index+1);repeat(100)@(negedge clk);
                wait_word(32'h80001fe8,index+1);
                if(starts-before_starts!=cfg[15]*expected_now)$fatal(1,"Duplicate sequence re-executed");
            end
            total_samples=total_samples+1;
        end
    endtask
    always @(posedge clk)begin
        tick=tick+1;
        if(dut.boot_ready && cpu_sp>=32'h80000000 && cpu_sp<=cfg[7])begin
            if(cpu_sp<min_sp)min_sp=cpu_sp;
            if(cpu_sp<cfg[6])$fatal(1,"CPU stack exceeded reserved 256 bytes");
        end
        if(!dut.ndmreset_n)active=0;
        if(dut.ndmreset_n && !dut.boot_ready && dut.instr_req)$fatal(1,"Fetch before commit");
        if(dut.boot_ready && dut.sram_req && dut.sram_we)begin
            if((dut.sram_be & protect[(dut.sram_addr>>2)&2047][3:0])!=0)$fatal(1,"Immutable data/code or stack guard overwritten %h",dut.sram_addr);
            if(dut.sram_addr==32'h80001fc0 && dut.sram_be==15)begin
                if(dut.sram_wdata==1)begin if(active)$fatal(1,"Overlap");active=1;begin_tick=tick;end
                if(dut.sram_wdata==2)begin if(!active)$fatal(1,"END without BEGIN");active=0;end_tick=tick;end
            end
            if(dut.sram_addr==32'h80001fcc && active)$fatal(1,"ACK before inference complete");
        end
        if(dut.i_npu_subsystem.i_npu_core.start)begin
            if(!active || dut.i_npu_subsystem.i_npu_core.raw_mode || dut.i_npu_subsystem.i_npu_core.batch_count!=1)
                $fatal(1,"Expected unpadded native mode");
            starts=starts+1;
        end
        if(dut.auto_start)begin
            if(!active || (dut.auto_words!=16 && dut.auto_words!=12))$fatal(1,"Invalid DMA descriptor");
            if(dut.auto_words==16)begin
                if(dut.auto_source<cfg[12] || dut.auto_source+64>cfg[12]+2048)$fatal(1,"W1 source range");
            end else if(dut.auto_source<cfg[13] || dut.auto_source+48>cfg[13]+cfg[14]*32)$fatal(1,"W2 source range");
            descriptors=descriptors+1;dma_bytes=dma_bytes+dut.auto_words*4;
        end
        done_before=dut.i_npu_subsystem.i_npu_core.done;
        #1;
        if(!done_before && dut.i_npu_subsystem.i_npu_core.done)begin
            if(dut.i_npu_subsystem.i_npu_core.core.fc1_cycles!=128 || dut.i_npu_subsystem.i_npu_core.core.fc2_cycles!=16)
                $fatal(1,"Unexpected MAC issue counts");
            completed=completed+1;
        end
    end
    initial begin
        $readmemh("config.hex",cfg);$readmemh("samples.hex",samples);$readmemh("expected.hex",golden);
        $readmemh("firmware.hex",image);$readmemh("protect.hex",protect);
        if(cfg[0]<160 || cfg[0]*3>65536)$fatal(1,"Invalid sample count");
        force dut.dm_master_req=load_req;force dut.dm_master_we=load_we;
        force dut.dm_master_add=load_addr;force dut.dm_master_wdata=load_data;force dut.dm_master_be=load_be;
        fd=$fopen("raw_cycles.csv","w");$fdisplay(fd,"boot,sample,compute_cycles,feature_cycles,network_cycles,service_cycles,transport_cycles");
        for(k=0;k<2;k=k+1)begin
            boot();n=k==0?cfg[0]:160;
            for(sample_id=0;sample_id<n;sample_id=sample_id+1)process_sample(sample_id);
            if(k==0)begin
                sba_write(32'h80001fc8,n+2);wait_word(32'h80001fd4,32'hdeadbeef);wait_word(32'h80001fec,0);
                wait_word(32'h80001fcc,n);
                // Abort an accepted raw sample during CPU feature extraction.
                boot();for(sample_id=0;sample_id<127;sample_id=sample_id+1)process_sample(sample_id);
                before_starts=starts;publish(127,128);timeout=0;
                while(!active && timeout<10000)begin @(negedge clk);timeout=timeout+1;end
                if(!active)$fatal(1,"Feature extraction did not start");
                repeat(200)@(negedge clk);
                if(starts!=before_starts)$fatal(1,"Abort was not in CPU preprocessing");
            end
        end
        // Bad raw Q8 input must revoke validity without running the NPU.
        before_starts=starts;sba_write(cfg[1],32'h00001000);sba_write(32'h80001fc8,161);
        wait_word(32'h80001fd4,32'hdeadbeef);wait_word(32'h80001fec,0);wait_word(32'h80001fcc,160);
        if(starts!=before_starts || starts!=completed)$fatal(1,"Invalid input executed or NPU incomplete");
        $fclose(fd);magic=32'hc0dec0de;
        $display("RAW_SENSOR_PASS samples=%0d inferences=%0d starts=%0d descriptors=%0d dma_bytes=%0d stack_used=%0d native=1 padding=0 warmup_hop=1 duplicate_rejected=1 invalid_sequence_rejected=1 invalid_raw_rejected=1 reset_during_features=1",total_samples,checked_frames,starts,descriptors,dma_bytes,cfg[7]-min_sp);
        $finish;
    end
endmodule
