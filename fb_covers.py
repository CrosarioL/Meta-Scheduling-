#!/usr/bin/env python3
"""Put the designed covers on Facebook reels that are ALREADY posted (new posts get theirs in post.py).
  python3 fb_covers.py <queue file name> [...]      runs on GitHub Actions (fb_covers.yml); posts nothing."""
import json, sys
import post

bad = 0
Q = {q['file']: q for q in json.load(open(post.QF))}
for name in sys.argv[1:]:
    q = Q.get(name) or {}
    vid = ((q.get('results') or {}).get('fb') or {}).get('id')
    r = post.fb_cover(vid, q['cover']) if vid and q.get('cover') else {'error': 'not posted on Facebook, or no cover'}
    print(name, r, flush=True)
    bad += 'error' in r
sys.exit(1 if bad else 0)
