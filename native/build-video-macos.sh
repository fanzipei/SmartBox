#!/bin/bash
# Minimal, unmodified LGPL FFmpeg for macOS. Only stdin and stdout protocols.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
cd build
src=ffmpeg-9.1.tar.xz
if [ ! -f "$src" ]; then
  curl -fLsS --retry 3 "https://ffmpeg.org/releases/$src" -o "$src"
fi
echo "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433  $src" | shasum -a 256 -c -
tar -xf "$src"
cd ffmpeg-9.1
./configure --cc=clang --disable-autodetect --disable-x86asm \
 --disable-network --disable-doc --disable-debug --disable-shared --enable-static \
 --disable-programs --enable-ffmpeg --disable-everything --disable-avdevice \
 --enable-protocol=fd,pipe --enable-demuxer=mov,matroska,avi,asf,flv,mpegps,mpegts,h264,hevc,ivf \
 --enable-parser=h264,hevc,mpeg4video,mpegvideo,vc1,vp8,vp9,mjpeg \
 --enable-decoder=h264,hevc,vp8,vp9,mpeg1video,mpeg2video,mpeg4,msmpeg4v1,msmpeg4v2,msmpeg4v3,wmv1,wmv2,wmv3,vc1,mjpeg,mjpegb,prores,dvvideo,h263,flv,rawvideo,ffv1,tscc,camstudio,cinepak,png,qtrle \
 --enable-filter=scale,format,transpose,hflip,vflip --enable-encoder=bmp --enable-muxer=image2pipe \
 --enable-zlib --disable-iconv --disable-ffprobe > ../video-config.log 2>&1 || { tail -30 ../video-config.log; exit 1; }
make -j"$(sysctl -n hw.logicalcpu)" ffmpeg > ../video-make.log 2>&1 || { tail -35 ../video-make.log; exit 1; }
strip ffmpeg
otool -L ffmpeg
./ffmpeg -version
