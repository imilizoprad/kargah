/* Experiment 8: multi-stream A/V sync feasibility. AC recordings have
 * SEPARATE FLV files per stream (cameraVoip_X_Y.flv = one presenter's
 * audio+video; screenshare_N_M.flv = screen share). The player must keep
 * N streams + the event timeline in sync on one clock.
 * This measures: opening + decoding 2 concurrent FLV streams (audio+video)
 * and whether their timestamps stay aligned (the sync problem in miniature).
 * Uses ffshared FFmpeg (ffmpeg-kit lineage). */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/error.h>
#include <stdio.h>
#include <time.h>

static double now_ms(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec*1e3+ts.tv_nsec/1e6; }

int main(int argc, char**argv){
    const char* audio = argc>1?argv[1]:"golden/cameraVoip_0_1.flv";
    const char* video = argc>2?argv[2]:"golden/screenshare_1_2.flv";
    /* Open both, decode both concurrently, report timestamp alignment */
    AVFormatContext *fa=NULL,*fb=NULL;
    if(avformat_open_input(&fa,audio,NULL,NULL)<0){printf("audio open fail\n");return 1;}
    avformat_find_stream_info(fa,NULL);
    if(avformat_open_input(&fb,video,NULL,NULL)<0){printf("video open fail\n");return 1;}
    avformat_find_stream_info(fb,NULL);
    printf("audio stream: %s dur=%.3fs\n", audio, (double)fa->duration/AV_TIME_BASE);
    printf("video stream: %s dur=%.3fs\n", video, (double)fb->duration/AV_TIME_BASE);
    int ai=av_find_best_stream(fa,AVMEDIA_TYPE_AUDIO,-1,-1,NULL,0);
    int vi=av_find_best_stream(fb,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    const AVCodec *ad=avcodec_find_decoder(fa->streams[ai]->codecpar->codec_id);
    const AVCodec *vd=avcodec_find_decoder(fb->streams[vi]->codecpar->codec_id);
    AVCodecContext *ac=avcodec_alloc_context3(ad), *vc=avcodec_alloc_context3(vd);
    avcodec_parameters_to_context(ac,fa->streams[ai]->codecpar);
    avcodec_parameters_to_context(vc,fb->streams[vi]->codecpar);
    avcodec_open2(ac,ad,NULL); avcodec_open2(vc,vd,NULL);
    /* decode both, collecting (stream, pts_ms) pairs */
    AVPacket *pa=av_packet_alloc(), *pb=av_packet_alloc();
    AVFrame *af=av_frame_alloc(), *vf=av_frame_alloc();
    long na=0,nv=0; double ta0=now_ms();
    int64_t first_a=AV_NOPTS_VALUE, first_v=AV_NOPTS_VALUE, last_a=0, last_v=0;
    while(1){
        int ra=av_read_frame(fa,pa), rv=av_read_frame(fb,pb);
        if(ra<0 && rv<0) break;
        if(ra>=0){ if(pa->stream_index==ai){ if(avcodec_send_packet(ac,pa)==0){ while(avcodec_receive_frame(ac,af)==0){ if(first_a==AV_NOPTS_VALUE)first_a=af->pts; last_a=af->pts; na++; av_frame_unref(af);} } } av_packet_unref(pa); }
        if(rv>=0){ if(pb->stream_index==vi){ if(avcodec_send_packet(vc,pb)==0){ while(avcodec_receive_frame(vc,vf)==0){ if(first_v==AV_NOPTS_VALUE)first_v=vf->pts; last_v=vf->pts; nv++; av_frame_unref(vf);} } } av_packet_unref(pb); }
    }
    double td=now_ms()-ta0;
    printf("decoded %ld audio + %ld video frames in %.0f ms\n", na, nv, td);
    printf("audio pts range: [%lld..%lld] (tb 1/%d), video pts range: [%lld..%lld] (tb 1/%d)\n",
        (long long)first_a,(long long)last_a, fa->streams[ai]->time_base.den,
        (long long)first_v,(long long)last_v, fb->streams[vi]->time_base.den);
    /* The sync insight: each stream has its OWN clock (per-file tag clocks
     * restart across reconnects - FINDINGS #7). The player must map each
     * stream's pts onto the SESSION clock via the stream lifecycle events
     * (streamAdded.startTime + segment start_ms). This experiment confirms
     * the raw pts are per-file and NOT globally aligned - the parser's
     * segment mapping is what provides the session clock. */
    av_packet_free(&pa); av_packet_free(&pb); av_frame_free(&af); av_frame_free(&vf);
    avcodec_free_context(&ac); avcodec_free_context(&vc);
    avformat_close_input(&fa); avformat_close_input(&fb);
    return 0;
}
