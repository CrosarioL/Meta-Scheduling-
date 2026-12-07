#!/usr/bin/env python3
"""Make the trial-reel copy of a video: same content, but a fresh file Instagram sees as its own upload.
Tiny changes nobody notices: 3% zoom, slight colour shift, audio pitched up 2% (same length) with a small EQ tilt
and near-silent noise, so Instagram doesn't match it to the original audio,
new encode and no metadata. Usage: python3 make_trial.py videos/name.mp4  ->  videos/trial_name.mp4"""
import os, subprocess, sys

def make(src):
    d, n = os.path.split(src)
    out = os.path.join(d, 'trial_' + n)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src,
                    '-f', 'lavfi', '-i', 'anoisesrc=color=pink:amplitude=0.003:sample_rate=48000',
                    '-filter_complex',
                    '[0:v]scale=iw*1.03:ih*1.03,crop=1080:1920,eq=brightness=0.012:saturation=1.04,setsar=1[v];'
                    '[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asetrate=48960,aresample=48000,atempo=0.980392,'
                    'equalizer=f=3000:t=q:w=1:g=1.5,equalizer=f=150:t=q:w=1:g=-1[a0];'
                    '[1:a]aformat=channel_layouts=stereo[n];'
                    '[a0][n]amix=inputs=2:duration=first:normalize=0[a]',
                    '-map', '[v]', '-map', '[a]', '-map_metadata', '-1',
                    '-c:v', 'libx264', '-preset', 'medium', '-crf', '21', '-maxrate', '8M', '-bufsize', '16M',
                    '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', out], check=True)
    return os.path.basename(out)

if __name__ == '__main__':
    print(make(sys.argv[1]))
