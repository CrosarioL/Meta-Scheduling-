#!/usr/bin/env python3
"""Scheduled Instagram + Facebook poster (brand settings in brand.json) (runs on GitHub Actions).
Posts the next pending video in queue.json:
  Instagram reel (+ CTA comment), an Instagram trial reel (different caption) and one Facebook Page post.
The Meta token comes from the META_TOKEN repository secret. It is never stored in the repo."""
import datetime, json, os, subprocess, sys, time
import tiktok

G = 'https://graph.facebook.com/v24.0'
HERE = os.path.dirname(os.path.abspath(__file__))
BRAND = json.load(open(os.path.join(HERE, 'brand.json')))
IG = BRAND['ig_user_id']
PAGE = BRAND['fb_page_id']
QF = os.path.join(HERE, 'queue.json')
VID = os.path.join(HERE, 'videos')
TOKEN = os.environ.get('META_TOKEN', '').strip()
RAW = f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY', 'CrosarioL/Meta-Scheduling-')}/main/videos/"


def log(*a):
    print(datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M:%S'), *a, flush=True)


def curl(args, timeout=900):
    r = subprocess.run(['curl', '-sS'] + args, capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {'raw': r.stdout[:300], 'err': r.stderr[:300]}


def get(path, token=None):
    return curl(['-G', f'{G}/{path}', '--data-urlencode', f'access_token={token or TOKEN}'])


def post(path, fields, token=None):
    a = ['-X', 'POST', f'{G}/{path}', '--data-urlencode', f'access_token={token or TOKEN}']
    for k, v in fields.items():
        a += ['--data-urlencode', f'{k}={v}']
    return curl(a)


def alt_caption(c):
    """Slightly different caption for the 2nd Facebook post."""
    lines = c.split('\n')
    tags = [l for l in lines if l.strip().startswith('#')]
    body = '\n'.join(l for l in lines if not l.strip().startswith('#')).rstrip()
    new = body
    for a, b in [("Comment APP and I'll DM you", "Comment “APP” \U0001F447 and I'll send you"),
                 ("Comment APP and I’ll DM you", "Comment “APP” \U0001F447 and I’ll send you")]:
        if a in new:
            new = new.replace(a, b, 1)
            break
    first, _, rest = new.partition('\n')
    new = first.rstrip() + ' \U0001F90D' + ('\n' + rest if rest else '')
    tags = [' '.join(reversed(t.split())) for t in tags]
    return new + ('\n\n' + '\n'.join(tags) if tags else '')


def cover(thumb, image=None):
    """The reel's cover. Queue field "cover" = a designed 9:16 JPEG in covers/ (Instagram fetches it from the public
    repo link); "thumb_offset" = the moment (ms) of the video to show instead. "cover" wins when both are set."""
    if image:
        return {'cover_url': RAW.replace('/main/videos/', '/main/covers/') + image}
    return {'thumb_offset': str(int(thumb))} if thumb else {}


def ig_reel_url(fname, caption, thumb=None, image=None):
    """Main reel: Instagram downloads the file itself from the public repo link (works for big files)."""
    c = post(f'{IG}/media', {'media_type': 'REELS', 'video_url': RAW + fname, 'caption': caption, **cover(thumb, image)})
    if 'id' not in c:
        return {'error': c}
    st = {}
    for _ in range(40):
        time.sleep(30)
        st = get(f"{c['id']}?fields=status_code,status")
        if st.get('status_code') in ('FINISHED', 'ERROR', 'EXPIRED'):
            break
    log('instagram processing', st.get('status_code'), str(st.get('status', ''))[:120])
    if st.get('status_code') != 'FINISHED':
        return {'error': f"processing {st.get('status_code')} {str(st.get('status', ''))[:120]}"}
    p = post(f'{IG}/media_publish', {'creation_id': c['id']})
    if 'id' not in p:
        return {'error': p}
    info = get(f"{p['id']}?fields=permalink")
    log('LIVE instagram', info.get('permalink'))
    return {'id': p['id'], 'permalink': info.get('permalink')}


def ig_reel(path, caption, thumb=None, image=None):
    r = ig_reel_url(os.path.basename(path), caption, thumb, image)
    if 'id' in r:
        return r
    log('link upload failed, trying direct upload:', str(r)[:200])
    # the direct upload uses thumb_offset, so a problem with the cover picture never blocks the reel
    size = os.path.getsize(path)
    for attempt in range(3):
        c = post(f'{IG}/media', {'media_type': 'REELS', 'upload_type': 'resumable', 'caption': caption, **cover(thumb)})
        if 'id' not in c:
            return {'error': c}
        cid = c['id']
        uri = c.get('uri') or f'https://rupload.facebook.com/ig-api-upload/v24.0/{cid}'
        up = curl(['-X', 'POST', uri, '-H', f'Authorization: OAuth {TOKEN}', '-H', 'offset: 0',
                   '-H', f'file_size: {size}', '--data-binary', f'@{path}'])
        log('instagram upload try', attempt + 1, 'ok' if up.get('success') else str(up)[:150])
        st = {}
        for _ in range(40 if up.get('success') else 4):
            time.sleep(30)
            st = get(f'{cid}?fields=status_code,status')
            if st.get('status_code') in ('FINISHED', 'ERROR', 'EXPIRED'):
                break
        log('instagram processing', st.get('status_code'), str(st.get('status', ''))[:120])
        if st.get('status_code') == 'FINISHED':
            p = post(f'{IG}/media_publish', {'creation_id': cid})
            if 'id' not in p:
                return {'error': p}
            info = get(f"{p['id']}?fields=permalink")
            log('LIVE instagram', info.get('permalink'))
            return {'id': p['id'], 'permalink': info.get('permalink')}
    return {'error': 'instagram upload did not finish after 3 tries'}


RAW_ = f"https://raw.githubusercontent.com/{os.environ.get('GITHUB_REPOSITORY', 'CrosarioL/Meta-Scheduling-')}/main/videos/"


def ig_trial(fname, caption):
    """Instagram trial reel: shown to non-followers only, never on the profile grid.
    Instagram fetches the file itself from the public repo link (trials only work that way).
    If Instagram still puts it on the grid, it is deleted straight away."""
    url = RAW + fname
    code = subprocess.run(['curl', '-sI', '-o', '/dev/null', '-w', '%{http_code}', url],
                          capture_output=True, text=True).stdout
    if code != '200':
        return {'error': f'trial skipped: video link not public (HTTP {code}); the repo must be public'}
    c = post(f'{IG}/media', {'media_type': 'REELS', 'video_url': url, 'caption': caption,
                            'trial_params': '{"graduation_strategy":"MANUAL"}', 'share_to_feed': 'false'})
    if 'id' not in c:
        return {'error': c}
    st = {}
    for _ in range(40):
        time.sleep(30)
        st = get(f"{c['id']}?fields=status_code,status")
        if st.get('status_code') in ('FINISHED', 'ERROR', 'EXPIRED'):
            break
    if st.get('status_code') != 'FINISHED':
        return {'error': f"trial processing {st.get('status_code')} {str(st.get('status', ''))[:120]}"}
    p = post(f'{IG}/media_publish', {'creation_id': c['id']})
    if 'id' not in p:
        return {'error': p}
    info = get(f"{p['id']}?fields=permalink,is_shared_to_feed")
    if info.get('is_shared_to_feed') is not False:
        curl(['-X', 'DELETE', f"{G}/{p['id']}", '--data-urlencode', f'access_token={TOKEN}'])
        log('trial came out as a normal grid reel, deleted it', info)
        return {'error': 'trial was not a real trial (showed on grid); deleted'}
    log('LIVE instagram trial', info.get('permalink'))
    return {'id': p['id'], 'permalink': info.get('permalink')}


def fb_plain_video(path, caption, pt):
    """Old way: a normal Page video (not a Reel). Only used if the Reel upload never started."""
    r = curl(['-X', 'POST', f'{G}/{PAGE}/videos', '-F', f'access_token={pt}', '-F', f'source=@{path}',
              '--form-string', f'description={caption}'], timeout=1500)
    if 'id' not in r:
        return {'error': r}
    log('LIVE facebook (plain video)', r['id'])
    return {'id': r['id'], 'permalink': f"https://www.facebook.com/{PAGE}/videos/{r['id']}/", 'kind': 'video'}


def fb_video(path, caption):
    """One Facebook Reel per video (Reels Publishing API: start -> upload -> finish).
    Reels get recommended to non-followers; plain /videos posts mostly don't."""
    pt = get(f'{PAGE}?fields=access_token').get('access_token')
    if not pt:
        return {'error': 'no page token'}
    s = post(f'{PAGE}/video_reels', {'upload_phase': 'start'}, token=pt)
    vid = s.get('video_id')
    if not vid:
        log('reel start failed, posting as a plain video instead:', str(s)[:200])
        return fb_plain_video(path, caption, pt)
    size = os.path.getsize(path)
    up = curl(['-X', 'POST', s.get('upload_url') or f'https://rupload.facebook.com/video-upload/v24.0/{vid}',
               '-H', f'Authorization: OAuth {pt}', '-H', 'offset: 0', '-H', f'file_size: {size}',
               '--data-binary', f'@{path}'], timeout=1500)
    if not up.get('success'):
        log('reel upload failed, posting as a plain video instead:', str(up)[:200])
        return fb_plain_video(path, caption, pt)
    f = post(f'{PAGE}/video_reels', {'upload_phase': 'finish', 'video_id': vid,
                                    'video_state': 'PUBLISHED', 'description': caption}, token=pt)
    if not f.get('success'):
        return {'id': vid, 'warning': f'reel finish failed: {f}'}   # 'warning', not 'error': never retried, so never a 2nd FB post
    st = {}
    for _ in range(40):                         # wait up to ~10 min for Facebook to finish processing
        st = get(f'{vid}?fields=status', token=pt).get('status') or {}
        if st.get('video_status') in ('ready', 'error') or (st.get('publishing_phase') or {}).get('status') in ('complete', 'error'):
            break
        time.sleep(15)
    if st.get('video_status') == 'error' or (st.get('publishing_phase') or {}).get('status') == 'error':
        return {'id': vid, 'warning': f'reel processing error: {st}'}   # not retried (one FB post only)
    log('LIVE facebook reel', vid, st.get('video_status'))
    return {'id': vid, 'permalink': f'https://www.facebook.com/reel/{vid}/', 'kind': 'reel'}


def fb_cover(vid, image):
    """Show the designed cover (queue field "cover", a JPEG in covers/) on a published Facebook reel. Only changes the
    picture of a reel that is already up, and never raises: a cover problem must not re-post or block anything."""
    try:
        path = os.path.join(HERE, 'covers', image)
        if not os.path.exists(path):
            return {'error': f'no file covers/{image}'}
        pt = get(f'{PAGE}?fields=access_token').get('access_token')
        if not pt:
            return {'error': 'no page token'}
        r = {}
        for n in range(3):
            r = curl(['-X', 'POST', f'{G}/{vid}/thumbnails', '-F', f'access_token={pt}', '-F', 'is_preferred=true',
                      '-F', f'source=@{path};type=image/jpeg'], timeout=120)
            if r.get('success') or r.get('data') or r.get('id'):
                log('facebook cover set', vid)
                return {'ok': True}
            if n < 2:
                time.sleep(20)
        log('facebook cover FAILED', vid, str(r)[:300])
        return {'error': str(r)[:300]}
    except Exception as e:
        return {'error': f'cover crashed: {e}'[:200]}


def main():
    if not TOKEN:
        print('META_TOKEN secret is missing')
        sys.exit(1)
    exp = curl(['-G', f'{G}/debug_token', '--data-urlencode', f'input_token={TOKEN}', '--data-urlencode', f'access_token={TOKEN}']).get('data', {}).get('expires_at', 0)
    if exp:
        days = (exp - time.time()) / 86400
        if days < 10:
            print(f'::warning::META TOKEN EXPIRES IN {days:.0f} DAYS: make a new one and update the META_TOKEN secret')
    me = get(f'{IG}?fields=username')
    if 'username' not in me:
        print('TOKEN PROBLEM, nothing posted:', json.dumps(me)[:300])
        sys.exit(1)
    Q = json.load(open(QF))
    force = '--now' in sys.argv
    last = max([q.get('posted_at', '') for q in Q if q.get('posted_at')] or [''])
    if last and not force:
        dt = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.datetime.fromisoformat(last.rstrip('Z'))
        if dt.total_seconds() < 50 * 60:
            print('SKIP: posted', int(dt.total_seconds() // 60), 'min ago')
            return
    # finish a half-posted video first, otherwise take the next pending one
    i = next((k for k, q in enumerate(Q) if q['status'] == 'partial' and q.get('retries', 0) < 2), None)
    if i is None:
        # newest curated batch first (higher priority), otherwise queue order
        # an entry may say "not_before": "<ISO UTC>" (date-tied videos wait until then)
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        pend = [k for k, q in enumerate(Q) if q['status'] == 'pending' and q.get('not_before', '') <= now_iso]
        i = max(pend, key=lambda k: (Q[k].get('priority', 0), -k)) if pend else None
    if i is None:
        print('QUEUE EMPTY')
        return
    q = Q[i]
    path = os.path.join(VID, q['file'])
    if not os.path.exists(path):
        print('MISSING FILE', q['file'])
        sys.exit(1)
    log('posting', q['file'])
    res = q.setdefault('results', {})
    todo = lambda k: k not in res or 'error' in res[k]
    if not BRAND.get('facebook', True):
        res['fb'] = {'id': 'off'}
    # TRIAL FIRST (owner's rule, 25 Dec 2026, after a 6-video test): brand.json "trial_first": true = each video's trial
    # goes up just BEFORE its main reel. false = main reel first, its trial with the next post.
    trial_first = bool(BRAND.get('trials', True) and BRAND.get('trial_first') and q.get('trial_file') and not res)
    if trial_first:
        try:
            res['trial'] = ig_trial(q['trial_file'], alt_caption(q['caption']))
        except Exception as e:   # a trial problem never blocks the main reel
            res['trial'] = {'error': f'trial crashed: {e}'}
        res['trial'].update(tries=1, order='first')
        q['status'] = 'partial'   # saved now, so a crash after this point can't post the trial twice
        json.dump(Q, open(QF, 'w'), ensure_ascii=False, indent=1)
        log('trial FIRST for', q['file'], 'ok' if 'id' in res['trial'] else res['trial'])
        q['status'] = 'pending'
    if todo('fb'):
        fb_text = q.get('fb_caption') or q['caption']
        for a, b in BRAND.get('fb_replace', {}).items():   # e.g. 'link in bio' -> 'link above' (the FB link line sits on top)
            fb_text = fb_text.replace(a, b)
        res['fb'] = fb_video(path, ((BRAND['fb_link_line'] + '\n\n') if BRAND.get('fb_link_line') else '') + fb_text)
        if q.get('cover') and 'id' in res['fb']:
            res['fb']['cover'] = fb_cover(res['fb']['id'], q['cover'])
    if todo('ig'):
        res['ig'] = ig_reel(path, q['caption'], q.get('thumb_offset'), q.get('cover'))
        ig_live_at = time.time()
    # TikTok (optional): only when brand.json has "tiktok" and the TIKTOK_* secrets exist. Never blocks IG/FB.
    tt = BRAND.get('tiktok')
    if tt and tt.get('mode') == 'studio':
        tt = None   # TikTok is scheduled by hand in TikTok Studio (see CLAUDE.md), not by this script
    if tt and tiktok.configured() and 'id' not in res.get('tt', {}) and res.get('tt', {}).get('tries', 0) < 2:
        tries = res.get('tt', {}).get('tries', 0) + 1
        try:
            cap = q.get('tiktok_caption') or tiktok.caption_for_tiktok(q['caption'], tt.get('cta', 'Tap the link in our bio 🔗'))
            res['tt'] = tiktok.post_video(path, cap, tt, log)
        except Exception as e:
            res['tt'] = {'error': f'tiktok crashed: {e}'}
        res['tt']['tries'] = tries
        log('tiktok', 'ok' if 'id' in res['tt'] else res['tt'])
    elif tt and not tiktok.configured():
        log('tiktok: skipped, TIKTOK_* secrets not set yet (run tiktok_auth.py)')
    # Trial reel of a PREVIOUS video that never got one (with trial_first on, only a leftover from before the switch)
    if BRAND.get('trials', True):
        prev = [p for p in Q if p is not q and p['status'] == 'posted' and p.get('trial_file')
                and p.get('results', {}).get('trial', {}).get('order') != 'first'
                and 'id' not in p.get('results', {}).get('trial', {}) and p.get('results', {}).get('trial', {}).get('tries', 0) < 2]
        if prev:
            pq = max(prev, key=lambda p: p.get('posted_at', ''))
            pr = pq.setdefault('results', {})
            tries = pr.get('trial', {}).get('tries', 0) + 1
            pr['trial'] = ig_trial(pq['trial_file'], alt_caption(pq['caption']))
            pr['trial']['tries'] = tries
            log('trial for', pq['file'], 'ok' if 'id' in pr['trial'] else pr['trial'])
    # CTA comment goes up straight after the reel (the owner asked for no wait)
    if 'id' in res.get('ig', {}) and q.get('comment') and 'ig_comment' not in res:
        res['ig_comment'] = post(f"{res['ig']['id']}/comments", {'message': q['comment']})
    ok = all('id' in res.get(k, {}) for k in ('ig', 'fb'))
    if q['status'] == 'partial':
        q['retries'] = q.get('retries', 0) + 1
    q['status'] = 'posted' if ok else 'partial'
    q['posted_at'] = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat(timespec='seconds') + 'Z'
    json.dump(Q, open(QF, 'w'), ensure_ascii=False, indent=1)
    print(json.dumps({'file': q['file'], 'status': q['status'],
                      'links': {k: v.get('permalink') for k, v in res.items() if isinstance(v, dict) and v.get('permalink')}}, ensure_ascii=False))


if __name__ == '__main__':
    main()
