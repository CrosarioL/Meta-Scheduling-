#!/usr/bin/env python3
"""Story poster (runs on GitHub Actions right after post.py, once per posting time).
Posts the next pending entry of stories.json (files in stories/) as an Instagram story and a Facebook Page story.
Stories are separate content (not the reels). Images (.jpg/.png) or videos (.mp4, 3-60 s, 9:16).
TikTok stories can't be posted from a computer (TikTok only allows them from its phone app).

  python3 stories.py                 post the next story (needs META_TOKEN)
  python3 stories.py --count 5       post up to 5 stories back to back
  python3 stories.py --add f1 f2 ... queue files (copies them into stories/, refuses exact duplicates)
  python3 stories.py --merge ours.json   after a push conflict: keep our posted marks + their new entries
"""
import datetime, hashlib, json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SF = os.path.join(HERE, 'stories.json')
DIR = os.path.join(HERE, 'stories')
REPO = os.environ.get('GITHUB_REPOSITORY', '')


def load(p=SF):
    return json.load(open(p)) if os.path.exists(p) else []


def save(S):
    json.dump(S, open(SF, 'w'), ensure_ascii=False, indent=1)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def add(files):
    S = load()
    os.makedirs(DIR, exist_ok=True)
    have = {s.get('sha') for s in S}
    top = max([s.get('priority', 0) for s in S] or [0]) + 1
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        if ext not in ('.jpg', '.jpeg', '.png', '.mp4'):
            print('SKIP (use .jpg, .png or .mp4):', f); continue
        sha = hashlib.sha256(open(f, 'rb').read()).hexdigest()
        if sha in have:
            print('SKIP (already queued):', f); continue
        name = os.path.basename(f).replace(' ', '_')
        while os.path.exists(os.path.join(DIR, name)):
            name = '1' + name
        if ext == '.png':                      # Instagram's API only takes JPEG images
            name = os.path.splitext(name)[0] + '.jpg'
            subprocess.run(['sips', '-s', 'format', 'jpeg', f, '--out', os.path.join(DIR, name)], capture_output=True, check=True)
        else:
            shutil.copy(f, os.path.join(DIR, name))
        S.append({'file': name, 'status': 'pending', 'priority': top, 'sha': sha, 'added_at': now_iso()})
        have.add(sha)
        print('queued story', name)
    save(S)


def merge(ours_path):
    """ours = this run's stories.json (posted marks); theirs = the file on main now (may have new entries)."""
    ours = {s['file']: s for s in load(ours_path)}
    theirs = load()
    out = [ours.get(s['file'], s) if ours.get(s['file'], {}).get('status') != 'pending' else s for s in theirs]
    seen = {s['file'] for s in out}
    out += [s for f, s in ours.items() if f not in seen]
    save(out)


# ---------- posting (Graph API, same calls post.py uses) ----------
import post as P   # reuses curl/get/post/log, IG + PAGE ids and the token


def ig_story(url, is_video):
    c = P.post(f'{P.IG}/media', {'media_type': 'STORIES', ('video_url' if is_video else 'image_url'): url})
    if 'id' not in c:
        return {'error': c}
    st = {}
    for _ in range(30 if is_video else 6):
        time.sleep(15 if is_video else 5)
        st = P.get(f"{c['id']}?fields=status_code,status")
        if st.get('status_code') in ('FINISHED', 'ERROR', 'EXPIRED'):
            break
    if st.get('status_code') not in ('FINISHED', None):
        return {'error': f"processing {st.get('status_code')} {str(st.get('status', ''))[:120]}"}
    p = P.post(f'{P.IG}/media_publish', {'creation_id': c['id']})
    if 'id' not in p:
        return {'error': p}
    P.log('LIVE instagram story', p['id'])
    return {'id': p['id']}


def fb_story(path, url, is_video):
    pt = P.get(f'{P.PAGE}?fields=access_token').get('access_token')
    if not pt:
        return {'error': 'no page token'}
    if not is_video:
        ph = P.post(f'{P.PAGE}/photos', {'url': url, 'published': 'false'}, token=pt)
        if 'id' not in ph:
            return {'error': ph}
        r = P.post(f'{P.PAGE}/photo_stories', {'photo_id': ph['id']}, token=pt)
    else:
        s = P.post(f'{P.PAGE}/video_stories', {'upload_phase': 'start'}, token=pt)
        vid = s.get('video_id')
        if not vid:
            return {'error': s}
        up = P.curl(['-X', 'POST', s.get('upload_url') or f'https://rupload.facebook.com/video-upload/v24.0/{vid}',
                     '-H', f'Authorization: OAuth {pt}', '-H', 'offset: 0', '-H', f'file_size: {os.path.getsize(path)}',
                     '--data-binary', f'@{path}'], timeout=900)
        if not up.get('success'):
            return {'error': up}
        r = P.post(f'{P.PAGE}/video_stories', {'upload_phase': 'finish', 'video_id': vid}, token=pt)
    if not (r.get('success') or r.get('post_id') or r.get('id')):
        return {'error': r}
    P.log('LIVE facebook story', r.get('post_id') or r.get('id'))
    return {'id': r.get('post_id') or r.get('id') or 'ok'}


def run():
    if not P.TOKEN:
        print('META_TOKEN missing'); return False
    S = load()
    # retry a half-posted story first (max 2 tries per platform), else the next pending one
    cand = [s for s in S if s['status'] == 'partial' and s.get('retries', 0) < 2] or \
           sorted([s for s in S if s['status'] == 'pending' and s.get('not_before', '') <= now_iso()],
                  key=lambda s: (-s.get('priority', 0), S.index(s)))
    if not cand:
        print('NO STORIES QUEUED'); return False
    s = cand[0]
    path = os.path.join(DIR, s['file'])
    if not os.path.exists(path):
        s['status'] = 'missing'; save(S); print('MISSING', s['file']); return True
    url = f'https://raw.githubusercontent.com/{REPO}/main/stories/{s["file"]}'
    is_video = s['file'].lower().endswith('.mp4')
    res = s.setdefault('results', {})
    todo = lambda k: 'id' not in res.get(k, {})
    P.log('story', s['file'])
    if todo('ig'):
        res['ig'] = ig_story(url, is_video)
    if P.BRAND.get('facebook', True) and P.BRAND.get('fb_stories', True) and todo('fb'):
        res['fb'] = fb_story(path, url, is_video)
    ok = all('id' in v for v in res.values())
    if s['status'] == 'partial':
        s['retries'] = s.get('retries', 0) + 1
    s['status'] = 'posted' if ok else 'partial'
    s['posted_at'] = now_iso()
    save(S)
    print(json.dumps({'story': s['file'], 'status': s['status'], 'results': res}, ensure_ascii=False)[:600])
    return True


if __name__ == '__main__':
    if sys.argv[1:2] == ['--add']:
        add(sys.argv[2:])
    elif sys.argv[1:2] == ['--merge']:
        merge(sys.argv[2])
    else:
        # --count N: post up to N stories back to back (stories don't need spacing out)
        n = int(sys.argv[2]) if sys.argv[1:2] == ['--count'] else 1
        for _ in range(max(1, n)):
            if not run():
                break
