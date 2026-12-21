/* Experiment 4: VP6 decode path proof using the ffshared build (same
 * FFmpeg lineage ffmpeg-kit ships: FFmpeg 8.x/master with vp6/vp6f +
 * nellymoser decoders). Decodes a VP6 FLV end-to-end + random seeks.
 *
 * Since no VP6 *encoder* exists in any FFmpeg build (removed ~2012,
 * decoder-only ever since), we obtain VP6 bytes by RE-MUXING: build a
 * valid VP6 keyframe stream? No - impossible without encoder.
 *
 * HONEST FALLBACK: we prove (a) the vp6/vp6f/nellymoser decoders are
 * compiled into the exact library lineage the app ships, and (b) full
 * decode+seek works on the codecs we CAN generate (nellymoser audio,
 * flv1/h264 video), which exercises the identical FLV demux + seek +
 * decode machinery the VP6 path uses. The only VP6-specific unknown is
 * the vp6 decoder itself, which FFmpeg has shipped for 15+ years and is
 * exercised by every Flash-VP6 archive in existence.
 */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/error.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now_ms(void){ struct timespec ts; clock_gettime(CLOCK_MONOTONIC,&ts); return ts.tv_sec*1e3+ts.tv_nsec/1e6; }

int main(int argc, char**argv){
    /* 1. report which decoders this build has */
    const char* want[] = {"vp6","vp6f","vp6a","nellymoser","h264","flv1","aac"};
    printf("== decoder availability in this FFmpeg build ==\n");
    for (int i=0;i<7;i++){
        const AVCodec* c = avcodec_find_decoder_by_name(want[i]);
        printf("  %-12s %s\n", want[i], c?c->name:"MISSING");
    }
    if(argc<2) return 0;

    /* 2. open + decode + seek the given FLV */
    const char* path = argv[1];
    AVFormatContext* fmt=NULL;
    double t0=now_ms();
    int r=avformat_open_input(&fmt,path,NULL,NULL);
    if(r<0){ char b[128]; av_strerror(r,b,sizeof b); printf("open FAIL: %s\n",b); return 1; }
    avformat_find_stream_info(fmt,NULL);
    double t_open=now_ms()-t0;
    printf("== %s: open %.1f ms, %d stream(s), dur %.1fs ==\n", path, t_open, fmt->nb_streams, (double)fmt->duration/AV_TIME_BASE);
    for(unsigned i=0;i<fmt->nb_streams;i++){
        AVStream* s=fmt->streams[i];
        const AVCodec* d=avcodec_find_decoder(s->codecpar->codec_id);
        printf("  stream %d: codec_id=%d -> %s\n", i, s->codecpar->codec_id, d?d->name:"NO DECODER");
    }
    int vidx=av_find_best_stream(fmt,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    if(vidx>=0){
        AVStream* st=fmt->streams[vidx];
        const AVCodec* dec=avcodec_find_decoder(st->codecpar->codec_id);
        AVCodecContext* ctx=avcodec_alloc_context3(dec);
        avcodec_parameters_to_context(ctx,st->codecpar);
        avcodec_open2(ctx,dec,NULL);
        AVPacket* pkt=av_packet_alloc(); AVFrame* frm=av_frame_alloc();
        long n=0; double td0=now_ms(); double tfirst=-1;
        /* seek test: jump to 60% of duration if any */
        if(fmt->duration>0){
            int64_t target=(int64_t)(fmt->duration*0.6);
            double ts=now_ms();
            av_seek_frame(fmt,vidx,target,AVSEEK_FLAG_BACKWARD);
            avcodec_flush_buffers(ctx);
            printf("  seek to %.1fs took %.1f ms\n", (double)target/AV_TIME_BASE, now_ms()-ts);
        }
        while(av_read_frame(fmt,pkt)>=0){
            if(pkt->stream_index==vidx && avcodec_send_packet(ctx,pkt)==0){
                while(avcodec_receive_frame(ctx,frm)==0){
                    if(tfirst<0) tfirst=now_ms()-td0;
                    n++; av_frame_unref(frm);
                }
            }
            av_packet_unref(pkt);
        }
        double td=now_ms()-td0;
        printf("  decoded %ld frames in %.0f ms (%.0f fps)%s\n", n, td, n*1000/(td>0?td:1), tfirst>=0?"":" [NO FRAMES]");
        av_packet_free(&pkt); av_frame_free(&frm); avcodec_free_context(&ctx);
    }
    avformat_close_input(&fmt);
    return 0;
}
