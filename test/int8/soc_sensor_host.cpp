// Runtime driver for the actual Verilated SoC. No FC/feature implementation.
#include "Vsoc_sensor_bridge.h"
#include "verilated.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

static uint64_t cycles=0;
double sc_time_stamp() {return double(cycles);}
class Soc {
public:
    Vsoc_sensor_bridge dut;
    std::array<uint32_t,2048> image;
    uint32_t sample_addr,feature_addr,hidden_addr,score_addr,sequence=0,inferences=0;
    uint32_t min_sp=0x80001fc0;
    void tick() {
        dut.clk_i=1;dut.eval();++cycles;
        dut.clk_i=0;dut.eval();
        if(dut.cpu_sp>=0x80000000 && dut.cpu_sp<=0x80001fc0) {
            min_sp=std::min(min_sp,uint32_t(dut.cpu_sp));
            if(min_sp<0x80001ec0)throw std::runtime_error("CPU stack overflow");
        }
        if(Verilated::gotFinish())throw std::runtime_error("RTL stopped unexpectedly");
    }
    uint32_t access(uint32_t address,bool write,uint32_t value=0) {
        dut.host_req=1;dut.host_we=write;dut.host_addr=address;dut.host_data=value;dut.eval();
        bool granted=false;
        for(int i=0;i<1000;i++){bool grant=dut.host_gnt;tick();if(grant){granted=true;break;}}
        if(!granted)throw std::runtime_error("Debug SBA grant timeout");
        dut.host_req=0;dut.eval();
        for(int i=0;i<1000;i++) {
            if(dut.host_valid){uint32_t result=dut.host_rdata;tick();return result;}
            tick();
        }
        throw std::runtime_error("Debug SBA response timeout");
    }
    uint32_t read(uint32_t address){return access(address,false);}
    void write(uint32_t address,uint32_t value){access(address,true,value);}
    void wait(uint32_t address,uint32_t value) {
        uint64_t begin=cycles;
        while(read(address)!=value)if(cycles-begin>400000)throw std::runtime_error("CPU mailbox timeout");
    }
    void boot() {
        dut.host_req=0;dut.clk_i=0;dut.rst_ni=0;dut.eval();
        for(int i=0;i<8;i++)tick();
        dut.rst_ni=1;for(int i=0;i<30;i++)tick();
        min_sp=0x80001fc0;sequence=0;inferences=0;
        for(int i=0;i<2048;i++)write(0x80000000+4*i,image[i]);
        write(0x0001003c,0xb007c0de);
        wait(0x80001fd4,1);wait(0x80001fcc,0);wait(0x80001fec,0);
        std::cout<<"{\"kind\":\"booted\",\"backend\":\"soc-rtl\"}"<<std::endl;
    }
    void sample(const std::array<int32_t,6>& raw) {
        const uint32_t before_npu=dut.npu_starts,before_dma=dut.dma_descriptors,before_bytes=dut.dma_bytes;
        for(int i=0;i<3;i++)write(sample_addr+4*i,(uint32_t(raw[2*i])&65535)|(uint32_t(raw[2*i+1])<<16));
        write(0x80001fc8,++sequence);wait(0x80001fcc,sequence);wait(0x80001fd4,1);
        if(read(0x80001fe8)!=sequence)throw std::runtime_error("CPU sample count mismatch");
        uint32_t count=read(0x80001fe0);
        bool computed=sequence>=128 && sequence%16==0;
        if(count!=inferences+unsigned(computed))throw std::runtime_error("CPU warmup/hop mismatch");
        if(dut.npu_starts-before_npu!=unsigned(computed) || dut.dma_descriptors-before_dma!=36*unsigned(computed)
           || dut.dma_bytes-before_bytes!=2240*unsigned(computed))throw std::runtime_error("NPU/DMA work mismatch");
        inferences=count;
        uint32_t service=read(0x80001fd0);
        std::cout<<"{\"kind\":\"result\",\"sample\":"<<sequence<<",\"inferences\":"<<count
                 <<",\"new_prediction\":"<<(computed?"true":"false")<<",\"service_cycles\":"<<service
                 <<",\"npu_starts\":"<<dut.npu_starts<<",\"dma_descriptors\":"<<dut.dma_descriptors
                 <<",\"dma_bytes\":"<<dut.dma_bytes;
        if(computed) {
            if(read(0x80001fec)!=1 || read(0x80001ff0)!=sequence)throw std::runtime_error("CPU output invalid");
            uint32_t label=read(0x80001fe4),feature_cycles=read(0x80001fd8),network_cycles=read(0x80001fdc);
            std::array<int32_t,6> scores;
            for(int i=0;i<6;i++)scores[i]=int32_t(read(score_addr+4*i));
            if(label!=1+std::distance(scores.begin(),std::max_element(scores.begin(),scores.end())))
                throw std::runtime_error("Hardware Argmax mismatch");
            std::cout<<",\"label\":"<<label<<",\"feature_cycles\":"<<feature_cycles
                     <<",\"network_cycles\":"<<network_cycles<<",\"scores\":[";
            for(int i=0;i<6;i++){if(i)std::cout<<',';std::cout<<scores[i];}
            std::cout<<"],\"features\":[";
            for(int i=0;i<16;i++){uint32_t v=read(feature_addr+4*i);for(int j=0;j<4;j++){
                if(i||j)std::cout<<',';std::cout<<int(int8_t(v>>(8*j)));}}
            std::cout<<"],\"hidden\":[";
            for(int i=0;i<8;i++){uint32_t v=read(hidden_addr+4*i);for(int j=0;j<4;j++){
                if(i||j)std::cout<<',';std::cout<<unsigned(uint8_t(v>>(8*j)));}}
            std::cout<<']';
        }
        std::cout<<",\"stack_used\":"<<0x80001fc0-min_sp<<'}'<<std::endl;
    }
};
int main(int argc,char**argv) {
    try {
        if(argc!=6)throw std::runtime_error("Expected firmware and four SRAM symbol addresses");
        Verilated::commandArgs(argc,argv);Soc soc;
        std::ifstream image(argv[1],std::ios::binary);
        image.read(reinterpret_cast<char*>(soc.image.data()),8192);
        if(image.gcount()!=8192)throw std::runtime_error("Firmware must be 8192 bytes");
        soc.sample_addr=std::stoul(argv[2]);soc.feature_addr=std::stoul(argv[3]);
        soc.hidden_addr=std::stoul(argv[4]);soc.score_addr=std::stoul(argv[5]);soc.boot();
        std::string line;
        while(std::getline(std::cin,line)) {
            std::istringstream input(line);char command;input>>command;
            if(command=='Q')break;
            if(command=='B'){soc.boot();continue;}
            if(command!='S')throw std::runtime_error("Invalid host command");
            std::array<int32_t,6> values;
            for(auto&v:values)if(!(input>>v)||v< -4095||v>4095)throw std::runtime_error("Invalid raw Q8 input");
            soc.sample(values);
        }
        soc.dut.final();return 0;
    } catch(const std::exception&e) {
        std::cerr<<"RTL_ERROR "<<e.what()<<std::endl;return 1;
    }
}
