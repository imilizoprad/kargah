/* Experiment 3: prove the FFmpeg build that fvp/mdk ships (the decoder
 * stack our Flutter app would use on every platform) can decode
 * VP6 + Nellymoser from FLV with random-access seeks.
 * Links against MDK's libffmpeg.so.9 (exports standard av* API, version
 * node LIBFFMPEG - resolved by soname, version script is not enforced
 * for dlsym/normal linking since symbols are versioned but present). */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/error.h>
#include <libswscale/swscale.h>
#include <libswresample/swresample.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

static double now_ms(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec*1e3+ts.tv_nsec/1e6; }
static const char* errstr(int e){ static char b[128]; av_strerror(e,b,sizeof b); return b; }

int main(int argc, char**argv){
    if(argc<2){ printf("usage: %s file.flv [seek_target_sec]\n", argv[0]); return 2; }
    const char* path = argv[1];
    double seek_target = argc>2 ? atof(argv[2]) : -1;

    AVFormatContext* fmt = avformat_alloc_context();
    double t0 = now_ms();
    int r = avformat_open_input(&fmt, path, NULL, NULL);
    double t_open = now_ms()-t0;
    if(r<0){ printf("open FAIL: %s\n", errstr(r)); return 1; }
    r = avformat_find_stream_info(fmt, NULL);
    if(r<0){ printf("find_stream_info FAIL: %s\n", errstr(r)); return 1; }
    printf("open+probe: %.1f ms, duration=%.1fs, streams=%d\n", t_open, (double)fmt->duration*AV_TIME_BASE/1e6, fmt->nb_streams);

    /* pick video + audio streams */
    int vidx = av_find_best_stream(fmt, AVMEDIA_TYPE_VIDEO, -1, -1, NULL, 0);
    int aidx = av_find_best_stream(fmt, AVMEDIA_TYPE_AUDIO, -1, -1, NULL, 0);
    printf("video stream: %d, audio stream: %d\n", vidx, aidx);

    /* decode all frames, count, measure throughput */
    if(vidx>=0){
        AVStream* st = fmt->streams[vidx];
        const AVCodec* dec = avcodec_find_decoder(st->codecpar->codec_id);
        if(!dec){ printf("NO DECODER for codec_id=%d\n", st->codecpar->codec_id); return 1; }
        printf("video codec: %s (%dx%d)\n", dec->name, st->codecpar->width, st->codecpar->height);
        AVCodecContext* ctx = avcodec_alloc_context3(dec);
        avcodec_parameters_to_context(ctx, st->codecpar);
        if(avcodec_open2(ctx, dec, NULL)<0){ printf("codec open FAIL\n"); return 1; }
        AVPacket* pkt = av_packet_alloc();
        AVFrame* frm = av_frame_alloc();
        long nframes=0; double tdec0=now_ms();
        int64_t seek_pts = seek_target>=0 ? (int64_t)(seek_target*AV_TIME_BASE) : AV_NOPTS_VALUE;
        int done_seek = (seek_target<0);
        if(!done_seek){
            /* exact seek like a player does */
            if(av_seek_frame(fmt, vidx, seek_pts, AVSEEK_FLAG_BACKWARD)<0){ printf("seek FAIL\n"); return 1; }
            avcodec_flush_buffers(ctx);
            done_seek = 1;
            printf("seeked to %.1fs\n", seek_target);
        }
        double tfirst = -1;
        while(av_read_frame(fmt, pkt)>=0){
            if(pkt->stream_index==vidx){
                if(avcodec_send_packet(ctx,pkt)==0){
                    while(avcodec_receive_frame(ctx,frm)==0){
                        if(tfirst<0) tfirst = now_ms()-tdec0;
                        nframes++;
                        av_frame_unref(frm);
                    }
                }
            }
            av_packet_unref(pkt);
        }
        double tdec = now_ms()-tdec0;
        printf("decoded %ld frames in %.0f ms -> %.0f fps%s\n", nframes, tdec, nframes*1000.0/(tdec>0?tdec:1), tfirst>=0?(sprintf((char[64]){0}," (first frame %.1f ms)",tfirst),""):"");
        av_packet_free(&pkt); av_frame_free(&frm); avcodec_free_context(&ctx);
    }
    if(aidx>=0){
        AVStream* st = fmt->streams[aidx];
        const AVCodec* dec = avcodec_find_decoder(st->codecpar->codec_id);
        if(!dec){ printf("NO AUDIO DECODER for codec_id=%d\n", st->codecpar->codec_id); return 1; }
        printf("audio codec: %s (%d Hz)\n", dec->name, st->codecpar->sample_rate);
        AVCodecContext* ctx = avcodec_alloc_context3(dec);
        avcodec_parameters_to_context(ctx, st->codecpar);
        if(avcodec_open2(ctx, dec, NULL)<0){ printf("audio codec open FAIL\n"); return 1; }
        AVPacket* pkt = av_packet_alloc();
        AVFrame* frm = av_frame_alloc();
        long nsamples=0; double t0=now_ms();
        while(av_read_frame(fmt,pkt)>=0){
            if(pkt->stream_index==aidx){
                if(avcodec_send_packet(ctx,pkt)==0){
                    while(avcodec_receive_frame(ctx,frm)==0){ nsamples+=frm->nb_samples; av_frame_unref(frm); }
                }
            }
            av_packet_unref(pkt);
        }
        printf("decoded %ld audio samples in %.0f ms\n", nsamples, now_ms()-t0);
        av_packet_free(&pkt); av_frame_free(&frm); avcodec_free_context(&ctx);
    }
    avformat_close_input(&fmt);
    return 0;
}
