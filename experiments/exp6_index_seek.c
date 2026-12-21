/* Experiment 6: does FLV seeking work WITHOUT the onMetaData keyframes
 * index (the realistic AC case)? Builds an indexless H.264 FLV by stripping
 * the keyframes object from onMetaData, then measures open + seek. */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/error.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now_ms(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec*1e3+ts.tv_nsec/1e6; }

int main(int argc, char**argv){
    const char* path = argc>1?argv[1]:"out/media/proxy_nokeyidx.flv";
    AVFormatContext* fmt=NULL;
    double t0=now_ms();
    if(avformat_open_input(&fmt,path,NULL,NULL)<0){ printf("open fail\n"); return 1; }
    avformat_find_stream_info(fmt,NULL);
    double t_open=now_ms()-t0;
    int vidx=av_find_best_stream(fmt,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    AVStream* st=fmt->streams[vidx];
    printf("indexless file: open+probe=%.1f ms, video index_entries=%d\n", t_open);
    /* nb_index_entries is internal; just measure seeks */
    const AVCodec* dec=avcodec_find_decoder(st->codecpar->codec_id);
    AVCodecContext* ctx=avcodec_alloc_context3(dec);
    avcodec_parameters_to_context(ctx,st->codecpar);
    ctx->thread_count=1;
    avcodec_open2(ctx,dec,NULL);
    AVPacket* pkt=av_packet_alloc(); AVFrame* frm=av_frame_alloc();
    double total=0,mx=0,mn=1e9; int N=12;
    for(int i=0;i<N;i++){
        double target=(double)(i*101%1200);
        double ts=now_ms();
        av_seek_frame(fmt,vidx,(int64_t)(target*AV_TIME_BASE),AVSEEK_FLAG_BACKWARD);
        avcodec_flush_buffers(ctx);
        int g=0;
        while(av_read_frame(fmt,pkt)>=0){
            if(pkt->stream_index==vidx&&avcodec_send_packet(ctx,pkt)==0){
                while(avcodec_receive_frame(ctx,frm)==0){ g++; av_frame_unref(frm); }
            }
            av_packet_unref(pkt);
            if(g>=1) break;
        }
        double dt=now_ms()-ts;
        total+=dt; if(dt>mx)mx=dt; if(dt<mn)mn=dt;
        printf("  seek #%02d to %6.1fs: %7.1f ms (frames=%d)\n", i, target, dt, g);
    }
    printf("INDEXLESS SCRUB: n=%d mean=%.1f ms min=%.1f max=%.1f\n", N, total/N, mn, mx);
    av_packet_free(&pkt); av_frame_free(&frm); avcodec_free_context(&ctx); avformat_close_input(&fmt);
    return 0;
}
