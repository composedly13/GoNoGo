#include "link_core.h"
#include "link_crc16.h"
#include <string.h>

static uint16_t get16(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }
static void put16(uint8_t *p, uint16_t v) { p[0]=(uint8_t)v; p[1]=(uint8_t)(v>>8); }
static void put32(uint8_t *p, uint32_t v) { for(unsigned i=0;i<4;i++) p[i]=(uint8_t)(v>>(8*i)); }
static void error_count(struct link_app *a) { if(a->error_count<UINT16_MAX) a->error_count++; }
static void discard(struct link_app *a, size_t n)
{
    a->used-=n;
    memmove(a->buffer,a->buffer+n,a->used);
    memmove(a->arrival_ms,a->arrival_ms+n,a->used*sizeof(a->arrival_ms[0]));
}

static void send(uint8_t type, uint16_t id, const uint8_t *p, size_t n, link_emit emit, void *ctx)
{
    uint8_t out[LINK_MAX_FRAME];
    out[0]=0xA5; out[1]=1; out[2]=type;
    put16(out+3,id); put16(out+5,(uint16_t)n);
    if(n) memcpy(out+7,p,n);
    put16(out+7+n,link_crc16_update(LINK_CRC16_INITIAL,out+1,n+6));
    emit(out,n+9,ctx);
}

static void fail(struct link_app *a,uint16_t id,uint8_t type,uint8_t code,link_emit emit,void *ctx)
{
    uint8_t payload[]={code,type};
    error_count(a);
    send(0xEE,id,payload,sizeof(payload),emit,ctx);
}

static void infer_experimental(struct link_app *a,uint16_t id,const uint8_t *p,
                               link_emit emit,void *ctx)
{
    if(p[1]!=0 || !(a->models&LINK_MODEL_AXON) || a->model_callback==NULL) {
        fail(a,id,1,6,emit,ctx); return;
    }
    for(unsigned i=0;i<68;i++) {
        if(p[3+i]>127) { fail(a,id,1,5,emit,ctx); return; }
    }
    uint8_t engine=0,p_q=0;
    uint32_t infer_us=0;
    if(!a->model_callback(2,p+3,&engine,&p_q,&infer_us,a->model_context) || engine!=2) {
        fail(a,id,1,6,emit,ctx); return;
    }
    uint8_t result[10]={0,1,LINK_EXPERIMENTAL_MODEL_ENGINE,p_q,0,0,0,0,0,0};
    result[4]=link_confidence(p_q);
    put32(result+6,infer_us);
    if(a->infer_count<UINT32_MAX) a->infer_count++;
    send(0x81,id,result,sizeof(result),emit,ctx);
}

static void infer_contract(struct link_app *a,uint16_t id,const uint8_t *p,
                           link_emit emit,void *ctx)
{
    uint8_t requested=p[1];
    uint8_t model_mask=0;
    if(requested==0) {
        /* Contract default: Axon when present, otherwise Neuton. */
        model_mask=(a->models&LINK_MODEL_AXON)?LINK_MODEL_AXON:
                   ((a->models&LINK_MODEL_NEUTON)?LINK_MODEL_NEUTON:0);
    } else if(requested==1) {
        model_mask=LINK_MODEL_NEUTON;
    } else if(requested==2) {
        model_mask=LINK_MODEL_AXON;
    } else if(requested==3) {
        model_mask=LINK_MODEL_NEUTON|LINK_MODEL_AXON;
    } else {
        fail(a,id,1,6,emit,ctx); return;
    }
    if(model_mask==0 || (a->models&model_mask)!=model_mask || a->model_callback==NULL) {
        fail(a,id,1,6,emit,ctx); return;
    }

    uint8_t response[18]={0};
    uint8_t count=0;
    const uint8_t engine_ids[]={1,2};
    for(size_t i=0;i<sizeof(engine_ids);i++) {
        uint8_t engine=engine_ids[i];
        uint8_t bit=engine==1?LINK_MODEL_NEUTON:LINK_MODEL_AXON;
        if(!(model_mask&bit)) continue;
        uint8_t actual_engine=0,p_q=0;
        uint32_t infer_us=0;
        if(!a->model_callback(engine,p+3,&actual_engine,&p_q,&infer_us,a->model_context) ||
           actual_engine!=engine) {
            fail(a,id,1,6,emit,ctx); return;
        }
        size_t offset=2u+8u*count++;
        response[offset]=engine;
        response[offset+1]=p_q;
        response[offset+2]=link_confidence(p_q);
        response[offset+3]=0;
        put32(response+offset+4,infer_us);
    }
    if(count==0) { fail(a,id,1,6,emit,ctx); return; }
    response[0]=0;
    response[1]=count;
    if(a->infer_count<UINT32_MAX) a->infer_count++;
    send(0x81,id,response,2u+8u*count,emit,ctx);
}

static void dispatch(struct link_app *a, uint64_t now, link_emit emit, void *ctx)
{
    const uint8_t *b=a->buffer, *p=b+7;
    uint16_t id=get16(b+3), n=get16(b+5);
    uint8_t type=b[2];
    if(b[1]!=1) { fail(a,id,type,2,emit,ctx); return; }
    if(type==2 || type==3) {
        if(n!=0) { fail(a,id,type,3,emit,ctx); return; }
        if(type==2) {
            uint8_t status[14]={1,1,68,0};
            status[3]=a->models;
            put32(status+4,(uint32_t)(now/1000)); put32(status+8,a->infer_count);
            put16(status+12,a->error_count);
            send(0x82,id,status,sizeof(status),emit,ctx);
        } else {
            uint8_t info[12]={0};
            put32(info,LINK_FW_BUILD);
            put32(info+4,a->neuton_model_id);
            put32(info+8,a->axon_model_id);
            send(0x83,id,info,sizeof(info),emit,ctx);
        }
        return;
    }
    if(type!=1) { fail(a,id,type,4,emit,ctx); return; }
    if(n<3 || n!=(uint16_t)(3u+p[2])) { fail(a,id,type,3,emit,ctx); return; }
    if(p[0]==LINK_EXPERIMENTAL_MODEL_SPEC) {
        if(p[2]!=68) { fail(a,id,type,3,emit,ctx); return; }
        infer_experimental(a,id,p,emit,ctx);
        return;
    }
    if(p[0]==0xFE) {
        /* Published protocol-test fixture ONLY. Not model inference or timing. */
        const uint8_t fixture[]={0xFE,1,4,127,0,64,100};
        if(n!=sizeof(fixture) || memcmp(p,fixture,sizeof(fixture))!=0) {
            fail(a,id,type,5,emit,ctx); return;
        }
        const uint8_t test_result[]={0,1,1,217,179,0,0x9C,1,0,0};
        send(0x81,id,test_result,sizeof(test_result),emit,ctx);
        return;
    }
    if(p[0]!=1) { fail(a,id,type,5,emit,ctx); return; }
    if(p[2]!=68) { fail(a,id,type,3,emit,ctx); return; }
    for(unsigned i=0;i<68;i++) {
        if(p[3+i]>127) { fail(a,id,type,5,emit,ctx); return; }
    }
    infer_contract(a,id,p,emit,ctx);
}

static void parse(struct link_app *a,uint64_t now,link_emit emit,void *ctx)
{
    while(a->used) {
        if(a->buffer[0]!=0xA5) { discard(a,1); continue; }
        if(a->used<7) return;
        uint16_t n=get16(a->buffer+5);
        if(n>LINK_MAX_FRAME-9) { error_count(a); discard(a,1); continue; }
        size_t total=(size_t)n+9;
        if(a->used<total) return;
        if(get16(a->buffer+total-2)!=link_crc16_update(LINK_CRC16_INITIAL,a->buffer+1,total-3)) {
            error_count(a); discard(a,1); continue; /* No reply to untrusted request. */
        }
        dispatch(a,now,emit,ctx);
        discard(a,total);
    }
}

void link_init(struct link_app *a) { memset(a,0,sizeof(*a)); }
void link_set_model_info(struct link_app *a,uint8_t models,
                         uint32_t neuton_model_id,uint32_t axon_model_id)
{
    a->models=(uint8_t)(models&0x03u);
    a->neuton_model_id=(a->models&LINK_MODEL_NEUTON)?neuton_model_id:0;
    a->axon_model_id=(a->models&LINK_MODEL_AXON)?axon_model_id:0;
}
void link_set_model_callback(struct link_app *a,link_model_callback callback,void *context)
{
    a->model_callback=callback;
    a->model_context=context;
}
void link_tick(struct link_app *a,uint64_t now,link_emit emit,void *ctx)
{
    /* Discard stale partial candidates, while rescuing complete valid frames
     * buffered after them. This cannot wait forever on a damaged length. */
    while(a->used && now-a->arrival_ms[0]>=LINK_ASSEMBLY_MS) {
        error_count(a); discard(a,1); parse(a,now,emit,ctx);
    }
}
void link_feed(struct link_app *a,uint8_t byte,uint64_t now,link_emit emit,void *ctx)
{
    link_tick(a,now,emit,ctx);
    if(a->used==sizeof(a->buffer)) link_rx_lost(a);
    a->arrival_ms[a->used]=now;
    a->buffer[a->used++]=byte;
    parse(a,now,emit,ctx);
}
void link_rx_lost(struct link_app *a) { error_count(a); a->used=0; }
uint8_t link_confidence(uint8_t p) { int c=2*(int)p-255; return (uint8_t)(c<0?-c:c); }
