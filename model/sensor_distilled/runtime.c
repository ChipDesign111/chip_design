/* Model-specific raw six-axis frontend. No floating point or external MCU.
 * Raw input: signed Q8 physical units (g and rad/s), each in [-4095,4095].
 * FC, hidden requantization and ReLU use native 64->32->6 executions.
 * Six classes use one execution; the historical twelve-class case uses two.
 * The SRAM FC1 weights are stored once; no weight padding.
 */
#include <stdint.h>
#include "model_params.h"

#define NPU ((volatile uint32_t *)0x70000000u)
#define MB ((volatile uint32_t *)0x80001fc0u)
enum { MARK=0, REQUEST=2, ACK=3, CYCLES=4, STATUS=5, FEATURE_CYCLES=6,
       NETWORK_CYCLES=7, INFERENCES=8, CLASS=9, SAMPLES=10, VALID=11, OUTPUT_END=12 };

volatile int16_t sensor_sample[6] __attribute__((aligned(4)));
int8_t feature_input[64] __attribute__((aligned(4)));
int32_t output_scores[CLASS_COUNT];
uint8_t hidden_output[32] __attribute__((aligned(4)));
static int16_t history[128*6];
static uint32_t head, filled, samples, inferences;

#ifndef SENSOR_HOST
static inline uint32_t cycles(void) { uint32_t n; __asm__ volatile("csrr %0,mcycle":"=r"(n)); return n; }
static void fatal(void) { MB[VALID]=0; MB[STATUS]=0xdeadbeefu; for (;;) __asm__ volatile("nop"); }
#endif

static int32_t sample_at(uint32_t t,uint32_t a) { return history[(((head+t)&127)*6)+a]; }

static uint32_t sqrt32(uint32_t x) {
    uint32_t r=0,b=1u<<30;
    while (b>x) b>>=2;
    while (b) { if (x>=r+b) { x-=r+b; r=(r>>1)+b; } else r>>=1; b>>=2; }
    return r;
}
static uint32_t sqrt64(uint64_t x) {
    uint64_t r=0,b=(uint64_t)1<<40;
    while (b>x) b>>=2;
    while (b) { if (x>=r+b) { x-=r+b; r=(r>>1)+b; } else r>>=1; b>>=2; }
    return (uint32_t)r;
}
static void put(uint32_t i,int32_t f) {
    int64_t v=(int64_t)f*norm_mult[i]+norm_bias[i];
    int32_t q=(int32_t)(v>>20);
    uint32_t remainder=(uint32_t)(v-(int64_t)q*1048576);
    if (remainder>524288u || (remainder==524288u && (q&1))) ++q;
    if (q>127) q=127; if (q< -127) q= -127;
    feature_input[i]=(int8_t)q;
}

void extract_features(void) {
    int32_t s[6]; uint64_t ss[6]; uint32_t root[6];
    for (uint32_t a=0;a<6;++a) {
        int32_t sum=0,lo=4095,hi= -4095,first=0,last=0,previous=0,ds=0;
        uint32_t absolute=0; uint64_t square=0,dsquare=0;
        for (uint32_t t=0;t<128;++t) {
            int32_t v=sample_at(t,a); sum+=v; square+=(uint32_t)(v*v);
            if(v<lo)lo=v; if(v>hi)hi=v;
            if(t<32)first+=v; if(t>=96)last+=v;
            if(t) { int32_t d=v-previous; ds+=d; dsquare+=(uint32_t)(d*d); absolute+=d<0?-d:d; }
            previous=v;
        }
        s[a]=sum;ss[a]=square; root[a]=sqrt64(square*128-(int64_t)sum*sum);
        put(a,sum/8); put(6+a,root[a]/8); put(12+a,lo*16); put(18+a,hi*16);
        put(24+a,sqrt64(square*2)); put(30+a,absolute*16/127);
        put(36+a,sqrt64(dsquare*127-(int64_t)ds*ds)*16/127);
        put(42+a,first/2); put(48+a,last/2);
    }
    uint32_t index=54;
    for(uint32_t base=0;base<6;base+=3) {
        for(uint32_t a=base;a<base+2;++a) for(uint32_t b=a+1;b<base+3;++b) {
            int64_t cross=0;
            for(uint32_t t=0;t<128;++t) cross+=sample_at(t,a)*sample_at(t,b);
            int64_t covariance=cross*128-(int64_t)s[a]*s[b];
            uint64_t denominator=(uint64_t)root[a]*root[b];
            while(denominator>262143) { denominator>>=1; covariance>>=1; }
            int32_t c=denominator ? (int32_t)covariance*4096/(int32_t)denominator : 0;
            if(c>4096)c=4096; if(c< -4096)c= -4096;
            put(index++,c);
        }
        uint32_t sum=0; uint64_t square=0;
        for(uint32_t t=0;t<128;++t) {
            int32_t x=sample_at(t,base),y=sample_at(t,base+1),z=sample_at(t,base+2);
            uint32_t v=x*x+y*y+z*z,r=sqrt32(v);
            if(v-r*r>r)++r;
            sum+=r;square+=(uint64_t)r*r;
        }
        put(60+base/3*2,sum/8); put(61+base/3*2,sqrt64(square*128-(uint64_t)sum*sum)/8);
    }
}

#ifndef SENSOR_HOST
static void run(const void *weights,uint32_t group) {
    NPU[9]=(uint32_t)weights;
    for(uint32_t i=0;i<6;++i)NPU[656+i]=fc2_bias[group*6+i];
    NPU[0]=1;
    uint32_t limit=100000;
    while(NPU[1]&2)if(!--limit)fatal();
    if(NPU[1]!=1)fatal();
}
static void network(void) {
    const uint32_t *input=(const uint32_t *)feature_input;
    for(uint32_t i=0;i<16;++i)NPU[16+i]=input[i];
    int32_t best=INT32_MIN;uint32_t label=0;
    for(uint32_t group=0;group<NATIVE_GROUPS;++group) {
        run(fc2_weights+group*192,group);
        for(uint32_t i=0;i<8;++i) {
            uint32_t value=NPU[672+i];
            if(group && ((uint32_t *)hidden_output)[i]!=value)fatal();
            ((uint32_t *)hidden_output)[i]=value;
        }
        for(uint32_t i=0;i<6;++i) {
            int32_t x=(int32_t)NPU[704+i];
            output_scores[group*6+i]=x;
#if CLASS_COUNT != 6
            if(x>best){best=x;label=group*6+i+1;}
#endif
        }
#if CLASS_COUNT == 6
        label=NPU[2]+1;
#endif
        NPU[0]=2;
    }
    MB[CLASS]=label;
}

void main(void) {
    __asm__ volatile("csrw 0x320,zero");
    for(uint32_t i=0;i<16;++i)MB[i]=0;
    NPU[15]=0;NPU[6]=1;NPU[8]=(uint32_t)fc1_weights;
    NPU[4]=NATIVE_MULT;NPU[5]=NATIVE_SHIFT;
    for(uint32_t i=0;i<32;++i)NPU[624+i]=fc1_bias[i];
    MB[STATUS]=1;
    for(;;) {
        uint32_t seq=MB[REQUEST],ack=MB[ACK];
        if(seq==ack)continue;
        if(seq!=ack+1)fatal();
        uint32_t start=cycles();MB[STATUS]=2;
        for(uint32_t a=0;a<6;++a) {
            int32_t v=sensor_sample[a];if(v< -4095 || v>4095)fatal();
            history[head*6+a]=(int16_t)v;
        }
        head=(head+1)&127;if(filled<128)++filled;++samples;
        MB[FEATURE_CYCLES]=0;MB[NETWORK_CYCLES]=0;
        if(filled==128 && !(samples&15)) {
            MB[MARK]=1;uint32_t t=cycles();extract_features();
            MB[FEATURE_CYCLES]=cycles()-t;t=cycles();network();MB[NETWORK_CYCLES]=cycles()-t;
            MB[MARK]=2;MB[OUTPUT_END]=samples;MB[VALID]=1;MB[INFERENCES]=++inferences;
        }
        MB[SAMPLES]=samples;MB[CYCLES]=cycles()-start;MB[STATUS]=1;
        __asm__ volatile("fence rw,rw":::"memory");MB[ACK]=seq;
    }
}
#else
void host_features(const int16_t *input,int8_t *output) {
    head=0;
    for(uint32_t i=0;i<768;++i)history[i]=input[i];
    extract_features();
    for(uint32_t i=0;i<64;++i)output[i]=feature_input[i];
}
#endif
