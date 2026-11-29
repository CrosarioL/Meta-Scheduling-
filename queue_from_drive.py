#!/usr/bin/env python3
"""Queue videos straight from Google Drive links.
Usage: python3 queue_from_drive.py batch.txt
batch.txt, one block per video, separated by a line with ---:
    https://drive.google.com/file/d/<ID>/view
    caption text (any number of lines)
    COMMENT: optional comment posted under the Instagram reel
    FB: optional separate Facebook caption (rest of the block after this line)
Each Drive file must be shared as "Anyone with the link"."""
import json, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
blocks = [b.strip() for b in open(sys.argv[1]).read().split('\n---') if b.strip()]
tmp = tempfile.mkdtemp()
batch = []
for n, b in enumerate(blocks, 1):
    lines = b.split('\n')
    m = re.search(r'/d/([\w-]+)|id=([\w-]+)', lines[0])
    if not m:
        sys.exit(f'block {n}: first line must be a Drive link')
    fid = m.group(1) or m.group(2)
    comment = ''
    cap, fb = [], []
    for l in lines[1:]:
        if l.startswith('COMMENT:'):
            comment = l[8:].strip()
        elif l.startswith('FB:'):
            fb.append(l[3:].strip())
        elif fb:
            fb.append(l)
        else:
            cap.append(l)
    out = os.path.join(tmp, f'v{n}_{fid[:8]}.mp4')
    subprocess.run(['curl', '-sSL', '-o', out, f'https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t'], check=True)
    head = open(out, 'rb').read(64)
    if b'ftyp' not in head:
        sys.exit(f'block {n}: that link did not download a video (is it shared as "Anyone with the link"?)')
    if os.path.getsize(out) > 95e6:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', out, '-c:v', 'libx264', '-b:v', '7M', '-maxrate', '8M', '-bufsize', '16M',
                        '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart', out + '.mp4'], check=True)
        os.replace(out + '.mp4', out)
    item = {'file': out, 'caption': '\n'.join(cap).strip(), 'comment': comment}
    if fb:
        item['fb_caption'] = '\n'.join(fb).strip()
    batch.append(item)
bj = os.path.join(tmp, 'batch.json')
json.dump(batch, open(bj, 'w'), ensure_ascii=False)
subprocess.run([sys.executable, os.path.join(HERE, 'add_videos.py'), bj], check=True)
