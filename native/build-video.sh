#!/usr/bin/env bash
# Run from the repository root in an MSYS2 UCRT64 shell. No network or path
# protocol in the resulting decoder: Rust supplies one open file on stdin.
set -euo pipefail
cd build/ff
export PATH="$PWD/usr/bin:$PWD/ucrt64/bin:/ucrt64/bin:/usr/bin"
export PKG_CONFIG_PATH="$PWD/ucrt64/lib/pkgconfig"
cd ffmpeg-9.1
./configure --arch=x86_64 --target-os=mingw32 --cc=gcc --disable-autodetect \
 --disable-network --disable-doc --disable-debug --disable-shared --enable-static \
 --disable-programs --enable-ffmpeg --disable-everything --disable-avdevice \
 --enable-protocol=fd,pipe --enable-demuxer=mov,matroska,avi,asf,flv,mpegps,mpegts,h264,hevc,ivf \
 --enable-parser=h264,hevc,mpeg4video,mpegvideo,vc1,vp8,vp9,av1,mjpeg \
 --enable-libdav1d --enable-decoder=libdav1d,h264,hevc,vp8,vp9,mpeg1video,mpeg2video,mpeg4,msmpeg4v1,msmpeg4v2,msmpeg4v3,wmv1,wmv2,wmv3,vc1,mjpeg,mjpegb,prores,dvvideo,h263,flv,rawvideo,ffv1,tscc,camstudio,cinepak,png,qtrle \
 --enable-filter=scale,format,transpose,hflip,vflip --enable-encoder=bmp --enable-muxer=image2pipe \
 --enable-zlib --extra-ldflags=-static --disable-iconv --disable-ffprobe > ../configure.log 2>&1 || { tail -24 ../configure.log; exit 1; }
make -j10 ffmpeg.exe > ../make.log 2>&1 || { tail -32 ../make.log; exit 1; }
strip ffmpeg.exe
./ffmpeg.exe -version | head -2
objdump -p ffmpeg.exe | grep 'DLL Name'
