/* Experiment: prove MDK's bundled FFmpeg (the one fvp ships on every
 * platform, incl. Android/iOS) decodes VP6 + Nellymoser from FLV with
 * real random-access seeks. Links against the extracted libffmpeg.so.9
 * (exports av* symbols with version suffix LIBFFMPEG). */
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct AVCodecContext { int width, height, sample_rate; void *priv; } AVCodecContext;
typedef struct AVFrame { uint8_t *data[8]; int linesize[8]; int format; int64_t pts; int key_frame; } AVFrame;
typedef struct AVPacket { int64_t pts, dts; uint8_t *data; int size; int stream_index; } AVPacket;

typedef struct { const char *name; } Desc;
typedef int (*find_dec_t)(const char*);
/* We use the opaque API via dlsym on the real function pointers we need:
   avcodec_find_decoder, avcodec_alloc_context3, avcodec_open2,
   av_packet_alloc, av_frame_alloc, avcodec_send_packet, avcodec_receive_frame,
   av_strerror, av_get_codec_descriptor */
int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { printf("dlopen FAIL: %s\n", dlerror()); return 2; }
    /* symbol presence check - the versioned symbols export plain names too? */
    const char *syms[] = {"avcodec_find_decoder", "avformat_open_input", "av_read_frame",
                          "avcodec_send_packet", "avcodec_receive_frame", "sws_scale", "swr_convert"};
    int all = 1;
    for (int i = 0; i < 7; i++) {
        void *p = dlsym(h, syms[i]);
        printf("%-24s %s\n", syms[i], p ? "OK" : "MISSING");
        if (!p) all = 0;
    }
    return all ? 0 : 1;
}
