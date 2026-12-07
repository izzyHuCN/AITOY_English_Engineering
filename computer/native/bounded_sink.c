/* Host adaptation: fixed caller PCM, fixed gain, cooperative cancellation.
 * Model arithmetic, dictionary and synthesis remain the pinned upstream C. */
#include <stdint.h>
#include <string.h>
#include <windows.h>
#include "snt_nano.h"
#include "nano_lex_g2p.h"
#include "sanotts_model_data.h"
#include "sram_pool.h"
#include "esp_timer.h"
#define API __declspec(dllexport)
typedef struct {int16_t *dst;int cap,n,overflow,clipped,peak,callbacks;volatile LONG *cancel;} sink_t;
static int cancelled(volatile LONG *p){return p && InterlockedCompareExchange(p,0,0)!=0;}
static int bounded_pcm(const float *pcm,int n,void *user){
    sink_t *s=user;s->callbacks++;
    if(cancelled(s->cancel))return 1;
    if(n>s->cap-s->n){s->overflow=1;return 1;}
    for(int i=0;i<n;i++){
        float x=pcm[i]*10240.f; /* consistent gain for ALL segments; no per-segment normalization */
        if(x>32767.f){x=32767.f;s->clipped++;}if(x< -32768.f){x=-32768.f;s->clipped++;}
        int v=(int)x;s->dst[s->n++]=(int16_t)v;int a=v<0?-v:v;if(a>s->peak)s->peak=a;
    }
    return 0;
}
API void host_cancel(volatile LONG *flag){InterlockedExchange(flag,1);}
API int host_tts_into(const char *text,int16_t *dst,int capacity,volatile LONG *cancel,double *stats){
    memset(stats,0,8*sizeof(double));
    if(!text||!dst||capacity<=0||capacity>131072)return -100;
    if(cancelled(cancel))return -103;
    int32_t ids[207];int64_t t0=esp_timer_get_time();
    int count=nano_lex_g2p_text_to_ids(text,ids,207);nano_lex_g2p_stats_t gs;nano_lex_g2p_get_stats(&gs);
    stats[1]=(esp_timer_get_time()-t0)/1000.0;
    if(count<=0||gs.oov_words||gs.dropped)return -101;
    void *arena=sram_pool_acquire(2,NULL);if(!arena)return -102;
    snt_nano_config cfg;memset(&cfg,0,sizeof(cfg));cfg.front_blob=SANOTTS_FRONT_BLOB;cfg.dec_blob=SANOTTS_DEC_BLOB;
    cfg.arena=arena;cfg.arena_size=84464;cfg.noise_seed=2236265385529901705ULL;
    sink_t sink={dst,capacity,0,0,0,0,0,cancel};snt_nano_stats ns;memset(&ns,0,sizeof(ns));
    int64_t t1=esp_timer_get_time();int rc=snt_nano_synthesize(&cfg,ids,count,bounded_pcm,&sink,&ns);
    sram_pool_release(2);stats[0]=sink.n;stats[2]=(esp_timer_get_time()-t1)/1000.0;
    stats[3]=sink.peak;stats[4]=sink.clipped;stats[5]=ns.arena_peak;stats[6]=sink.callbacks;stats[7]=count;
    if(cancelled(cancel))return -103;if(sink.overflow)return -104;return rc;
}
