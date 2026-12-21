/* Decode VP6 + Nellymoser from FLV using MDK's bundled libffmpeg.so.9
 * (what fvp ships on Android/iOS/desktop). Measures cold open, decode
 * throughput, and random-access seek cost. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

/* ---- minimal FFmpeg ABI declarations ( structs must match layout ) ---- */
typedef struct AVCodec { const char *name; int id; } AVCodec;
typedef struct AVCodecContext {
    /* we only touch fields we set; use opaque pointer + known offsets is
       fragile - instead use avcodec's own alloc and set via av_opt? 
       Simpler: FFmpeg exposes avcodec_alloc_context3(codec) and fields are
       public struct members. We declare the FULL first part of the struct
       up to the fields we need in correct order. That's brittle across
       versions. ALTERNATIVE: use av_dict + avcodec_open2 with defaults and
       only read frame properties - we never SET anything except via
       avcodec_alloc_context3 defaults (width/height filled by decoder). */
    int dummy;
} AVCodecContext;
typedef struct AVFrame { uint8_t *data[8]; int linesize[8]; int format; int64_t pts; int key_frame; int width, height; } AVFrame;
typedef struct AVPacket { int64_t pts, dts; uint8_t *data; int size; int stream_index; } AVPacket;
typedef struct AVStream { int index; int codec_id; void *codec; int64_t time_base_num, time_base_den; } AVStream;
typedef struct AVFormatContext {
    /* FFmpeg 7 layout: we only read 'streams' pointer + 'duration'.
       Declare exact prefix: av_class, flags, ... too brittle.
       Use accessor-free approach: ff_ functions? No.
       PRAGMATIC: declare struct with the real FFmpeg 7.x prefix fields. */
    const void *av_class;
    int flags;
    void *pb;
    int ctx_flags;
    unsigned integer; /* unused */
    /* Too brittle - fallback below uses av_find_program? */
} AVFormatContext;

static double now_ms(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec*1e3+ts.tv_nsec/1e6; }

int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { printf("dlopen FAIL: %s\n", dlerror()); return 2; }
    /* check versioned symbol names */
    void *p = dlsym(h, "avformat_open_input");
    printf("avformat_open_input: %s\n", p?"OK":"MISSING");
    return p?0:1;
}
