/* Experiment 7: the REAL AC scenario - an FLV with NO keyframes index in
 * onMetaData (AC's cameraVoip/screenshare streams don't carry one; they
 * rely on the indexstream + per-tag timestamps). Measures:
 *   (a) cold open + first frame
 *   (b) seek to arbitrary timestamps (backward seek, no index -> the
 *       demuxer must linearly scan from the last known position or from
 *       the start). This is the worst case for 'fast seek on 2h files'.
 * Uses the ffshared FFmpeg (ffmpeg-kit lineage). */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/error.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static double now_ms(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec*1e3+ts.tv_nsec/1e6; }

int main(int argc, char**argv){
    const char* path = argc>1?argv[1]:"out/media/proxy_20min.flv";
    AVFormatContext* fmt=NULL;
    double t0=now_ms();
    if(avformat_open_input(&fmt,path,NULL,NULL)<0){ printf("open fail\n"); return 1; }
    avformat_find_stream_info(fmt,NULL);
    double t_open=now_ms()-t0;
    int vidx=av_find_best_stream(fmt,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    AVStream* st=fmt->streams[vidx];
    const AVCodec* dec=avcodec_find_decoder(st->codecpar->codec_id);
    AVCodecContext* ctx=avcodec_alloc_context3(dec);
    avcodec_parameters_to_context(ctx,st->codecpar);
    ctx->thread_count=1;
    avcodec_open2(ctx,dec,NULL);
    AVPacket* pkt=av_packet_alloc(); AVFrame* frm=av_frame_alloc();

    printf("open+probe: %.1f ms (duration %.0fs)\n", t_open, (double)fmt->duration/AV_TIME_BASE);

    /* Sequential forward playback cost (the 'watch' case) */
    double t1=now_ms(); long nf=0;
    while(av_read_frame(fmt,pkt)>=0){
        if(pkt->stream_index==vidx&&avcodec_send_packet(ctx,pkt)==0){
            while(avcodec_receive_frame(ctx,frm)==0){ nf++; av_frame_unref(frm); }
        }
        av_packet_unref(pkt);
    }
    double td=now_ms()-t1;
    printf("FULL DECODE: %ld frames in %.0f ms = %.0f fps (1 thread)\n", nf, td, nf*1000/td);

    /* Now: seek behavior. Re-open fresh, then seek WITHOUT having played
     * (simulates user opens file and immediately drags the scrubber). */
    avformat_close_input(&fmt);
    fmt=NULL;
    avformat_open_input(&fmt,path,NULL,NULL);
    avformat_find_stream_info(fmt,NULL);
    vidx=av_find_best_stream(fmt,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    st=fmt->streams[vidx];
    dec=avcodec_find_decoder(st->codecpar->codec_id);
    ctx=avcodec_alloc_context3(dec);
    avcodec_parameters_to_context(ctx,st->codecpar);
    ctx->thread_count=1;
    avcodec_open2(ctx,dec,NULL);
    printf("\nCOLD SEEK (no prior playback, no keyframe index):\n");
    double total=0,mx=0,mn=1e9;
    double targets[]={0, 60, 300, 600, 900, 1190, 42.5, 777.3};
    int N=sizeof(targets)/sizeof(targets[0]);
    for(int i=0;i<N;i++){
        double ts=now_ms();
        av_seek_frame(fmt,vidx,(int64_t)(targets[i]*AV_TIME_BASE),AVSEEK_FLAG_BACKWARD);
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
        printf("  seek to %7.1fs: %7.1f ms\n", targets[i], dt);
    }
    printf("COLD SEEK: mean=%.1f ms min=%.1f max=%.1f\n", total/N, mn, mx);

    /* And: seek AFTER playing a bit (warm index/position) */
    avformat_close_input(&fmt); fmt=NULL;
    avformat_open_input(&fmt,path,NULL,NULL);
    avformat_find_stream_info(fmt,NULL);
    vidx=av_find_best_stream(fmt,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    st=fmt->streams[vidx];
    dec=avcodec_find_decoder(st->codecpar->codec_id);
    ctx=avcodec_alloc_context3(dec);
    avcodec_parameters_to_context(ctx,st->codecpar);
    ctx->thread_count=1;
    avcodec_open2(ctx,dec,NULL);
    /* play 5 seconds first */
    double limit=5.0*AV_TIME_BASE; int64_t cnt=0;
    while(av_read_frame(fmt,pkt)>=0 && (double)pkt->dts/1000.0 < limit){
        if(pkt->stream_index==vidx){ av_packet_unref(pkt); continue; }
        av_packet_unref(pkt);
    }
    printf("\nWARM SEEK (after 5s playback):\n");
    total=0;mx=0;mn=1e9;
    for(int i=0;i<N;i++){
        double ts=now_ms();
        av_seek_frame(fmt,vidx,(int64_t)(targets[i]*AV_TIME_BASE),AVSEEK_FLAG_BACKWARD);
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
        printf("  seek to %7.1fs: %7.1f ms\n", targets[i], dt);
    }
    printf("WARM SEEK: mean=%.1f ms min=%.1f max=%.1f\n", total/N, mn, mx);
    av_packet_free(&pkt); av_frame_free(&frm); avcodec_free_context(&ctx); avformat_close_input(&fmt);
    return 0;
}
