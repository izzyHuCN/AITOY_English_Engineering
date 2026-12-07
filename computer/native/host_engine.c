/* Host-only platform binding. The feature extraction, quantization, MMRT
 * executor/kernels and CTC decoder below are the pinned BabyTalk sources. */
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "mmrt.h"
#include "stt_core.h"
#include "citrinet_tables.h"
#include "kws.h"
#include "tts_engine.h"
#include "nano_lex_g2p.h"

#define API __declspec(dllexport)
static mmrt_model_t model;
static void *image;
static int opened;
static kws_phrase_t wake_phrase;
static double wake_stats[5]; /* score, start frame, end frame, output frames, sequences */
static double now_ms(void) { LARGE_INTEGER f,t; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t); return 1000.0*t.QuadPart/f.QuadPart; }
API void host_close(void) { if(opened) mmrt_close(&model,free); free(image); image=NULL; opened=0; }
API int host_open(const char *path) {
    host_close(); FILE *f=fopen(path,"rb"); if(!f) return -1;
    fseek(f,0,SEEK_END); long n=ftell(f); rewind(f);
    image=malloc(n); if(!image) {fclose(f); return -2;}
    size_t got=fread(image,1,n,f); fclose(f);
    if(got!=(size_t)n || mmrt_open(&model,image,n)) {free(image); image=NULL; return -3;}
    kws_init(VOCAB,VOCAB_N);memset(&wake_phrase,0,sizeof(wake_phrase));
    if(kws_add_spelling(&wake_phrase,"hello buddy",64)<=0) {mmrt_close(&model,free);free(image);image=NULL;return -4;}
    opened=1; return 0;
}
API int host_asr(const int16_t *pcm,int n,char *text,int cap,double *times) {
    wake_stats[0]=-1e30;wake_stats[1]=wake_stats[2]=wake_stats[3]=0;wake_stats[4]=wake_phrase.n_seqs;
    if(!opened || n<160 || n>128000 || cap<2) return -1;
    int T=stt_num_frames(n), rc=-2; double start=now_ms();
    float *feats=malloc(sizeof(float)*T*MEL_N), *scratch=malloc(sizeof(float)*stt_scratch_floats());
    int16_t *q16=malloc((size_t)T*MEL_N*2); int8_t *q8=malloc((size_t)T*MEL_N);
    if(!feats||!scratch||!q16||!q8) goto done;
    stt_features(pcm,n,feats,scratch);
    stt_fill_quant(feats,T,q16,T,model.tensors[model.hdr->input].exp);
    for(int i=0;i<T*MEL_N;i++) q8[i]=q16[i]>127?127:q16[i]<-128?-128:q16[i];
    double a=now_ms(); times[0]=a-start;
    int Tout=0; const int8_t *y=mmrt_run(&model,q8,T,&Tout,malloc,free);
    double b=now_ms(); times[1]=b-a;
    if(y) {
        int C=model.tensors[model.hdr->output].channels,V=model.hdr->out_valid;
        int16_t *wide=malloc((size_t)Tout*V*2);
        if(wide) {
            for(int t=0;t<Tout;t++) for(int v=0;v<V;v++) wide[t*V+v]=y[t*C+v];
            stt_ctc_greedy(wide,Tout,VOCAB_N,VOCAB,text,cap);
            free(wide);rc=0;
            int start=0,end=0;
            wake_stats[0]=kws_score(&wake_phrase,y,Tout,C,model.tensors[model.hdr->output].exp,&start,&end);
            wake_stats[1]=start;wake_stats[2]=end;wake_stats[3]=Tout;
        }
    }
    times[2]=now_ms()-b;
done:
    free(feats);free(scratch);free(q16);free(q8);return rc;
}
API int host_tts(const char *text,int16_t **pcm,int *n,double *times) {
    tts_stats_t stats; int rc=tts_say(text,0.65f,pcm,n,&stats);
    times[0]=stats.g2p_ms;times[1]=stats.synth_ms; return rc;
}
API void host_free(void *p) {free(p);}
API int host_g2p(const char *text,int32_t *ids,int cap) {return nano_lex_g2p_text_to_ids(text,ids,cap);}
API void host_g2p_stats(nano_lex_g2p_stats_t *stats) {nano_lex_g2p_get_stats(stats);}
API void host_last_wake(double *stats) {memcpy(stats,wake_stats,sizeof(wake_stats));}
/* Diagnostic competing-phrase score on the same, most recent CTC logits.
 * Does not change the model, the actual greedy transcript, or the target phrase. */
API int host_score_phrase(const char *text,double *stats) {
    if(!opened || wake_stats[3]<=0) return -1;
    kws_phrase_t phrase;memset(&phrase,0,sizeof(phrase));
    if(kws_add_spelling(&phrase,text,64)<=0) return -2;
    int start=0,end=0,C=model.tensors[model.hdr->output].channels;
    const int8_t *y=model.buf[model.hdr->output];if(!y) return -3;
    stats[0]=kws_score(&phrase,y,(int)wake_stats[3],C,model.tensors[model.hdr->output].exp,&start,&end);
    stats[1]=start;stats[2]=end;return 0;
}
