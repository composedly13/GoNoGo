#include "link_core.h"
#include "link_crc16.h"
#include "n5_mlp8.h"
#include "n5_quantize.h"
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { printf("FAIL %s:%d: %s\n",__func__,__LINE__,#x); return false; } } while (0)
static struct link_app app;
static uint8_t replies[8][LINK_MAX_FRAME];
static size_t sizes[8], count;
static const uint8_t ping[] = {0xA5,1,2,1,0,0,0,0x87,0x79};
static void emit(const uint8_t *b, size_t n, void *ctx) { (void)ctx; if(count<8) { memcpy(replies[count],b,n); sizes[count++]=n; } }
static void reset(void) { link_init(&app); count=0; memset(sizes,0,sizeof(sizes)); }
static void feed(const uint8_t *b, size_t n, uint64_t now) { for(size_t i=0;i<n;i++) link_feed(&app,b[i],now,emit,NULL); }
static size_t request(uint8_t *out,uint8_t ver,uint8_t type,uint16_t id,const uint8_t *p,size_t n) {
    out[0]=0xA5;out[1]=ver;out[2]=type;out[3]=(uint8_t)id;out[4]=(uint8_t)(id>>8);out[5]=(uint8_t)n;out[6]=(uint8_t)(n>>8);
    if(n) memcpy(out+7,p,n);
    uint16_t crc=link_crc16_update(0xFFFF,out+1,n+6);out[7+n]=(uint8_t)crc;out[8+n]=(uint8_t)(crc>>8);return n+9;
}
static bool valid(size_t i) { size_t n=sizes[i]; return n>=9 && n==(size_t)replies[i][5]+((size_t)replies[i][6]<<8)+9 && link_crc16_update(0xFFFF,replies[i]+1,n-3)==(uint16_t)(replies[i][n-2]|(replies[i][n-1]<<8)); }
static bool ping_status(void) { reset();feed(ping,sizeof(ping),3600000);CHECK(count==1&&valid(0));CHECK(sizes[0]==23&&replies[0][2]==0x82&&replies[0][3]==1);CHECK(replies[0][7]==1&&replies[0][8]==1&&replies[0][9]==68&&replies[0][10]==0);CHECK(replies[0][11]==0x10&&replies[0][12]==0x0E);return true; }
static bool all_splits(void) { for(size_t i=0;i<=sizeof(ping);i++){ reset();feed(ping,i,1);feed(ping+i,sizeof(ping)-i,2);CHECK(count==1&&valid(0)); } return true; }
static bool concatenated_noise(void) { reset();const uint8_t noise[]={0,13,10,255,'P','I','N','G'};feed(noise,sizeof(noise),1);feed(ping,sizeof(ping),1);feed(ping,sizeof(ping),1);CHECK(count==2&&valid(1));return true; }
static bool corrupt_silent_recover(void) { reset();uint8_t b[sizeof(ping)];memcpy(b,ping,sizeof(b));b[8]^=1;feed(b,sizeof(b),1);CHECK(count==0&&app.error_count==1);feed(ping,sizeof(ping),2);CHECK(count==1&&valid(0));return true; }
static bool bad_lengths_recover(void) { reset();const uint8_t b[]={0xA5,1,1,3,0,236,0};feed(b,sizeof(b),1);CHECK(count==0);feed(ping,sizeof(ping),2);CHECK(count==1&&app.error_count>=1);return true; }
static bool truncated_deadline(void) { reset();const uint8_t b[]={0xA5,1,1,3,0,235,0};feed(b,sizeof(b),1);feed(ping,sizeof(ping),2);CHECK(count==0);link_tick(&app,51,emit,NULL);CHECK(count==1&&valid(0));return true; }
static bool partial_header_timeout(void) { reset();feed(ping,3,1);link_tick(&app,51,emit,NULL);CHECK(count==0&&app.used==0);feed(ping,sizeof(ping),52);CHECK(count==1);return true; }
static bool version_type_errors(void) { uint8_t b[244];reset();size_t n=request(b,2,1,42,NULL,0);feed(b,n,1);CHECK(count==1&&valid(0)&&replies[0][2]==0xEE&&replies[0][3]==42&&replies[0][7]==2&&replies[0][8]==1);n=request(b,1,0x90,65535,NULL,0);feed(b,n,2);CHECK(count==2&&replies[1][7]==4&&replies[1][3]==255&&replies[1][4]==255);return true; }
static bool semantic_length_error(void) { reset();uint8_t b[244],p[]={1};size_t n=request(b,1,2,1,p,1);feed(b,n,1);CHECK(count==1&&replies[0][7]==3);return true; }
static bool info_no_models(void) { reset();uint8_t b[244];size_t n=request(b,1,3,2,NULL,0);feed(b,n,1);CHECK(count==1&&valid(0)&&sizes[0]==21&&replies[0][2]==0x83);CHECK(replies[0][8]==4);for(size_t i=11;i<19;i++) CHECK(replies[0][i]==0);return true; }
static bool real_infer_no_model(void) { reset();uint8_t b[244],p[71]={1,0,68};p[3]=127;size_t n=request(b,1,1,7,p,sizeof(p));feed(b,n,1);CHECK(count==1&&valid(0)&&replies[0][2]==0xEE&&replies[0][7]==6);p[0]=2;n=request(b,1,1,8,p,sizeof(p));feed(b,n,2);CHECK(count==2&&replies[1][7]==5);p[0]=1;p[2]=67;n=request(b,1,1,9,p,sizeof(p));feed(b,n,3);CHECK(count==3&&replies[2][7]==3);return true; }
static uint8_t observed_features[68];
static bool contract_model(uint8_t select,const uint8_t features[68],uint8_t *engine,uint8_t *p_q,uint32_t *infer_us,void *context)
{
    (void)context;
    if(select!=0&&select!=2) return false;
    memcpy(observed_features,features,68);
    *engine=2; *p_q=217; *infer_us=412;
    return true;
}
static bool contract_model_metadata_and_default_route(void)
{
    reset();
    const uint32_t axon_id=0x61F42F04u; /* first four source-model SHA bytes, little-endian u32 */
    link_set_model_info(&app,2,0,axon_id);
    link_set_model_callback(&app,contract_model,NULL);
    uint8_t b[244],status_request[1]={0};
    size_t n=request(b,1,2,30,status_request,0);feed(b,n,1);
    CHECK(count==1&&valid(0)&&replies[0][2]==0x82);
    CHECK(replies[0][7]==1&&replies[0][8]==1&&replies[0][9]==68&&replies[0][10]==2);
    n=request(b,1,3,31,NULL,0);feed(b,n,2);
    CHECK(count==2&&valid(1)&&replies[1][2]==0x83);
    CHECK(replies[1][7]==2&&replies[1][8]==4&&replies[1][9]==0&&replies[1][10]==0);
    CHECK(replies[1][11]==0&&replies[1][12]==0&&replies[1][13]==0&&replies[1][14]==0);
    CHECK(replies[1][15]==0x04&&replies[1][16]==0x2F&&replies[1][17]==0xF4&&replies[1][18]==0x61);
    uint8_t p[71]={1,0,68};
    for(unsigned i=0;i<68;i++) p[3+i]=(uint8_t)(i%128);
    n=request(b,1,1,32,p,sizeof(p));feed(b,n,3);
    CHECK(count==3&&valid(2)&&sizes[2]==19&&replies[2][2]==0x81);
    CHECK(replies[2][7]==0&&replies[2][8]==1&&replies[2][9]==2);
    CHECK(replies[2][10]==217&&replies[2][11]==179&&replies[2][12]==0);
    CHECK(replies[2][13]==0x9C&&replies[2][14]==1&&replies[2][15]==0&&replies[2][16]==0);
    CHECK(memcmp(observed_features,p+3,68)==0);
    return true;
}
static bool contract_model_selection_and_feature_validation(void)
{
    reset();
    link_set_model_info(&app,2,0,0x61F42F04u);
    link_set_model_callback(&app,contract_model,NULL);
    uint8_t b[244],p[71]={1,2,68};p[3]=127;
    size_t n=request(b,1,1,40,p,sizeof(p));feed(b,n,1);
    CHECK(count==1&&valid(0)&&replies[0][2]==0x81&&replies[0][9]==2);
    p[1]=1;n=request(b,1,1,41,p,sizeof(p));feed(b,n,2);
    CHECK(count==2&&valid(1)&&replies[1][2]==0xEE&&replies[1][7]==6);
    p[1]=3;n=request(b,1,1,42,p,sizeof(p));feed(b,n,3);
    CHECK(count==3&&valid(2)&&replies[2][2]==0xEE&&replies[2][7]==6);
    p[1]=2;p[0]=2;n=request(b,1,1,43,p,sizeof(p));feed(b,n,4);
    CHECK(count==4&&valid(3)&&replies[3][2]==0xEE&&replies[3][7]==5);
    p[0]=1;p[1]=2;p[3]=128;n=request(b,1,1,44,p,sizeof(p));feed(b,n,5);
    CHECK(count==5&&valid(4)&&replies[4][2]==0xEE&&replies[4][7]==5);
    return true;
}
static bool stub_model(uint8_t select,const uint8_t features[68],uint8_t *engine,uint8_t *p_q,uint32_t *infer_us,void *context)
{
    (void)context;
    if(select!=2) return false;
    memcpy(observed_features,features,68);
    *engine=2; *p_q=217; *infer_us=412;
    return true;
}
static bool experimental_model_route(void)
{
    reset();uint8_t b[244],p[71]={0xFD,0,68};
    for(unsigned i=0;i<68;i++) p[3+i]=(uint8_t)(i%128);
    link_set_model_info(&app,LINK_MODEL_AXON,0,0x61F42F04u);
    link_set_model_callback(&app,stub_model,NULL);
    size_t n=request(b,1,1,17,p,sizeof(p));feed(b,n,1);
    CHECK(count==1&&valid(0)&&sizes[0]==19&&replies[0][2]==0x81);
    CHECK(replies[0][7]==0&&replies[0][8]==1&&replies[0][9]==4);
    CHECK(replies[0][10]==217&&replies[0][11]==179&&replies[0][12]==0);
    CHECK(replies[0][13]==0x9C&&replies[0][14]==1&&replies[0][15]==0&&replies[0][16]==0);
    CHECK(memcmp(observed_features,p+3,68)==0);
    return true;
}
static bool experimental_route_rejects_invalid_selection_and_bytes(void)
{
    reset();uint8_t b[244],p[71]={0xFD,1,68};
    link_set_model_info(&app,LINK_MODEL_AXON,0,0x61F42F04u);
    link_set_model_callback(&app,stub_model,NULL);
    size_t n=request(b,1,1,18,p,sizeof(p));feed(b,n,1);
    CHECK(count==1&&valid(0)&&replies[0][2]==0xEE&&replies[0][7]==6);
    p[1]=0;p[3]=128;n=request(b,1,1,19,p,sizeof(p));feed(b,n,2);
    CHECK(count==2&&valid(1)&&replies[1][2]==0xEE&&replies[1][7]==5);
    return true;
}
static bool experimental_route_requires_callback(void)
{
    reset();uint8_t b[244],p[71]={0xFD,0,68};
    size_t n=request(b,1,1,20,p,sizeof(p));feed(b,n,1);
    CHECK(count==1&&valid(0)&&replies[0][2]==0xEE&&replies[0][7]==6);
    return true;
}
static bool n5_mlp8_golden_vectors(void)
{
    uint8_t q[68]={0},p=0;
    CHECK(n5_mlp8_predict(q,&p)==0&&p==19);
    memset(q,127,sizeof(q));
    CHECK(n5_mlp8_predict(q,&p)==0&&p==0);
    memset(q,0,sizeof(q));q[56]=127;q[61]=127;q[62]=127;q[67]=8;
    CHECK(n5_mlp8_predict(q,&p)==0&&p==52);
    memset(q,0,sizeof(q));q[48]=127;q[53]=127;q[54]=127;q[57]=127;
    q[60]=127;q[62]=127;q[63]=33;q[65]=32;q[66]=25;q[67]=16;
    CHECK(n5_mlp8_predict(q,&p)==0&&p==57);
    q[63]=34;
    CHECK(n5_mlp8_predict(q,&p)==0&&p==58);
    return true;
}
static bool n5_input_quantization_uses_nearest_rounding(void)
{
    const uint32_t quant_mult=1052704;
    const uint8_t quant_round=19;
    const int32_t zero_point=-128;
    CHECK(n5_quantize_feature(0,quant_mult,quant_round,zero_point)==-128);
    CHECK(n5_quantize_feature(1,quant_mult,quant_round,zero_point)==-126);
    CHECK(n5_quantize_feature(63,quant_mult,quant_round,zero_point)==-2);
    CHECK(n5_quantize_feature(64,quant_mult,quant_round,zero_point)==1);
    CHECK(n5_quantize_feature(65,quant_mult,quant_round,zero_point)==3);
    CHECK(n5_quantize_feature(127,quant_mult,quant_round,zero_point)==127);
    return true;
}
static bool explicit_test_fixture(void) { reset();const uint8_t req[]={0xA5,1,1,42,0,7,0,0xFE,1,4,127,0,64,100,0x35,0x11};const uint8_t expected[]={0xA5,1,0x81,42,0,10,0,0,1,1,0xD9,0xB3,0,0x9C,1,0,0,0x67,0xE8};feed(req,sizeof(req),1);CHECK(count==1&&sizes[0]==sizeof(expected)&&memcmp(replies[0],expected,sizeof(expected))==0);return true; }
static bool embedded_magic(void) { reset();uint8_t b[244],p[]={0xA5,1,2,0xA5};size_t n=request(b,1,0x90,0xA5,p,sizeof(p));feed(b,n,1);CHECK(count==1&&valid(0)&&replies[0][7]==4&&replies[0][3]==0xA5);return true; }
static bool overflow_resets_and_saturates(void) { reset();feed(ping,4,1);link_rx_lost(&app);CHECK(app.used==0&&app.error_count==1);app.error_count=65535;link_rx_lost(&app);CHECK(app.error_count==65535);feed(ping,sizeof(ping),2);CHECK(count==1);return true; }
static bool confidence_all_bytes(void) { for(unsigned p=0;p<256;p++){int c=2*(int)p-255;if(c<0)c=-c;CHECK(link_confidence((uint8_t)p)==c);} return true; }
static bool partial_resync_keeps_arrival_age(void)
{
    const uint8_t stalled[]={0xA5,1,1,0,0,235,0};
    reset(); feed(stalled,sizeof(stalled),0); feed(ping,4,49);
    link_tick(&app,50,emit,NULL);
    feed(ping+4,sizeof(ping)-4,51);
    CHECK(count==1 && valid(0));
    reset(); feed(stalled,sizeof(stalled),0); feed(ping,4,49);
    link_tick(&app,50,emit,NULL); link_tick(&app,99,emit,NULL);
    CHECK(app.used==0 && count==0);
    feed(ping+4,sizeof(ping)-4,100); CHECK(count==0);
    feed(ping,sizeof(ping),101); CHECK(count==1 && valid(0));
    return true;
}
int main(void) { bool(*tests[])(void)={ping_status,all_splits,concatenated_noise,corrupt_silent_recover,bad_lengths_recover,truncated_deadline,partial_header_timeout,version_type_errors,semantic_length_error,info_no_models,real_infer_no_model,contract_model_metadata_and_default_route,contract_model_selection_and_feature_validation,explicit_test_fixture,embedded_magic,overflow_resets_and_saturates,confidence_all_bytes,partial_resync_keeps_arrival_age,experimental_model_route,experimental_route_rejects_invalid_selection_and_bytes,experimental_route_requires_callback,n5_mlp8_golden_vectors,n5_input_quantization_uses_nearest_rounding};unsigned passed=0,total=sizeof(tests)/sizeof(tests[0]);for(unsigned i=0;i<total;i++)passed+=tests[i]();printf("Binary/model core: %u/%u passed\n",passed,total);return passed==total?0:1; }
