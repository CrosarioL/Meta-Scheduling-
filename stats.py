"""Read-only stats snapshot for Posting HQ. Never posts anything.

Reads queue.json + brand.json, asks Meta for each posted reel's numbers (Instagram main reel,
Instagram trial reel, Facebook reel) and writes stats.json. The token comes from the META_TOKEN
secret; nothing secret is written to the file.
"""
import base64, datetime, json, os, re, subprocess, tempfile, urllib.parse, urllib.request

G = 'https://graph.facebook.com/v24.0'
TOKEN = os.environ.get('META_TOKEN', '').strip()
BRAND = json.load(open('brand.json'))
Q = json.load(open('queue.json'))
SLOTS = os.environ.get('SLOTS', '')
RECENT = 15   # how many recent posts get fresh numbers
CONTENT = json.load(open('content_map.json')) if os.path.exists('content_map.json') else {}


def small_jpeg(url, width):
    """Download an image and shrink it to a small JPEG data URI (Pillow, installed by stats.yml)."""
    if not url:
        return None
    try:
        import io
        from PIL import Image
        with urllib.request.urlopen(url, timeout=30) as r:
            im = Image.open(io.BytesIO(r.read())).convert('RGB')
        im.thumbnail((width, width * 2))
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=72, optimize=True)
        return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
    except Exception as e:
        print('thumbnail failed:', e)
        return None


def frame_jpeg(path, width=120):
    """First-second frame of a queued video as a small JPEG data URI (ffmpeg from imageio-ffmpeg)."""
    try:
        import imageio_ffmpeg
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'f.jpg')
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-loglevel', 'error', '-ss', '1', '-i', path,
                            '-frames:v', '1', '-vf', f'scale={width}:-2', '-q:v', '7', out], check=True, timeout=90)
            return 'data:image/jpeg;base64,' + base64.b64encode(open(out, 'rb').read()).decode()
    except Exception as e:
        print('frame failed:', path, e)
        return None


def next_order():
    """Same order post.py uses: a half-posted video first, then highest priority, then queue order."""
    part = [k for k, q in enumerate(Q) if q.get('status') == 'partial']
    pend = [k for k, q in enumerate(Q) if q.get('status') == 'pending']
    pend.sort(key=lambda k: (-int(Q[k].get('priority') or 0), k))
    return [Q[k] for k in part + pend]


def hook_of(caption, n=140):
    """First real line of the caption, skipping a leading CTA line like "🔗 Comment YES for the link"."""
    for line in caption.split('\n'):
        t = line.strip()
        if t and not t.startswith('🔗') and not t.lower().startswith('comment '):
            return t[:n]
    return caption.split('\n')[0][:n]


def idea_of(fname):
    stem = re.sub(r'\.mp4$', '', fname)
    return re.sub(r'(_v\d+.*|_newmix)$', '', stem)


def get(path, **params):
    params['access_token'] = params.pop('access_token_override', None) or TOKEN
    try:
        with urllib.request.urlopen(f'{G}/{path}?{urllib.parse.urlencode(params)}', timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return {'error': json.load(e).get('error', {}).get('message', str(e))[:160]}
        except Exception:
            return {'error': str(e)[:160]}
    except Exception as e:
        return {'error': str(e)[:160]}


def ig_numbers(media_id):
    r = get(f'{media_id}/insights', metric='views,reach,likes,comments,shares,saved')
    if 'error' in r:
        return {'error': r['error']}
    return {m['name']: (m.get('values') or [{}])[0].get('value', 0) for m in r.get('data', [])}


def fb_numbers(video_id):
    r = get(f'{video_id}/video_insights', metric='blue_reels_play_count,post_video_likes_by_reaction_type')
    if 'error' in r:
        # token without read_insights: fall back to the public counts on the video itself
        v = get(video_id, fields='views,likes.summary(true).limit(0),comments.summary(true).limit(0)')
        if 'error' in v:
            return {'error': 'Facebook numbers need the read_insights permission on the token'}
        out = {'likes': v.get('likes', {}).get('summary', {}).get('total_count'),
               'comments': v.get('comments', {}).get('summary', {}).get('total_count')}
        if 'views' in v:
            out['views'] = v['views']
        return out
    out = {}
    for m in r.get('data', []):
        v = (m.get('values') or [{}])[0].get('value', 0)
        if m['name'] == 'blue_reels_play_count':
            out['views'] = v
        elif isinstance(v, dict):
            out['likes'] = sum(v.values())
    return out

def account_daily_views(days=14):
    """Account-wide views per day (all content, old posts included), newest last. Read-only."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    out = {}
    ig_days = []
    for k in range(days, 0, -1):             # one total per day (Instagram's 'views' only comes as total_value)
        s = now - datetime.timedelta(days=k)
        r = get(f"{BRAND['ig_user_id']}/insights", metric='views', period='day', metric_type='total_value',
                since=int(s.timestamp()), until=int((s + datetime.timedelta(days=1)).timestamp()))
        if 'error' in r:
            print('instagram account views:', r['error']); ig_days = None; break
        v = ((r.get('data') or [{}])[0].get('total_value') or {}).get('value', 0)
        ig_days.append({'date': s.strftime('%Y-%m-%d'), 'views': v})
    if ig_days:
        out['instagram'] = ig_days
    pt = get(BRAND['fb_page_id'], fields='access_token').get('access_token')
    if pt:
        for metric in ('page_media_view', 'page_video_views', 'page_impressions'):
            r = get(f"{BRAND['fb_page_id']}/insights", metric=metric, period='day', access_token_override=pt,
                    since=int((now - datetime.timedelta(days=days)).timestamp()), until=int(now.timestamp()))
            if 'error' in r:
                print('facebook account views', metric, r['error']); continue
            vals = ((r.get('data') or [{}])[0].get('values') or [])
            if vals:
                out['facebook'] = [{'date': (datetime.datetime.strptime(v['end_time'][:10], '%Y-%m-%d') - datetime.timedelta(days=1)).strftime('%Y-%m-%d'),
                                    'views': v.get('value', 0) if isinstance(v.get('value'), int) else sum((v.get('value') or {}).values())} for v in vals]
                out['facebook_metric'] = metric
                break
    out.update(daily_follows(days, now, pt))
    return out


def _day_values(r):
    """[{date, value}] from a period=day insights answer (end_time is the end of the day it counts)."""
    vals = ((r.get('data') or [{}])[0].get('values') or [])
    return [{'date': (datetime.datetime.strptime(v['end_time'][:10], '%Y-%m-%d') - datetime.timedelta(days=1)).strftime('%Y-%m-%d'),
             'value': v.get('value', 0) if isinstance(v.get('value'), int) else sum((v.get('value') or {}).values())} for v in vals if v.get('end_time')]


def daily_follows(days, now, pt):
    """New followers per day on Instagram and Facebook, newest last. Read-only."""
    out = {}
    since, until = int((now - datetime.timedelta(days=days)).timestamp()), int(now.timestamp())
    r = get(f"{BRAND['ig_user_id']}/insights", metric='follower_count', period='day', since=since, until=until)
    if 'error' in r:
        print('instagram follows:', r['error'])
    elif _day_values(r):
        # Instagram's follower_count end_time already names the day it counts (checked against Business Suite)
        out['instagram_follows'] = [{'date': (datetime.datetime.strptime(d['date'], '%Y-%m-%d') + datetime.timedelta(days=1)).strftime('%Y-%m-%d'),
                                     'follows': d['value']} for d in _day_values(r)]
    if pt:
        for metric in ('page_daily_follows_unique', 'page_daily_follows', 'page_fan_adds_unique', 'page_follows'):
            r = get(f"{BRAND['fb_page_id']}/insights", metric=metric, period='day', access_token_override=pt, since=since, until=until)
            if 'error' in r:
                print('facebook follows', metric, r['error']); continue
            vals = _day_values(r)
            if not vals:
                continue
            if metric == 'page_follows':      # running total: turn into gains per day
                vals = [{'date': b['date'], 'value': max(0, b['value'] - a['value'])} for a, b in zip(vals, vals[1:])]
            out['facebook_follows'] = [{'date': d['date'], 'follows': d['value']} for d in vals]
            out['facebook_follows_metric'] = metric
            break
    return out


posts = []
posted = [q for q in Q if q.get('status') in ('posted', 'partial')]
posted.sort(key=lambda q: q.get('posted_at', ''), reverse=True)
for n, q in enumerate(posted):
    res = q.get('results') or {}
    c = CONTENT.get(q['file'], {})
    p = {'file': q['file'], 'posted_at': q.get('posted_at'), 'status': q['status'],
         'hook': hook_of(q['caption']),
         'idea': c.get('idea') or idea_of(q['file']), 'format': c.get('format') or 'Untagged'}
    ig_id = (res.get('ig') or {}).get('id')
    if TOKEN and ig_id and n < 30:
        m = get(ig_id, fields='thumbnail_url')
        p['thumb'] = small_jpeg(m.get('thumbnail_url'), 120)
    for key, label in (('ig', 'instagram'), ('trial', 'trial'), ('fb', 'facebook'), ('tt', 'tiktok')):
        r = res.get(key) or {}
        entry = {'ok': 'id' in r}
        if r.get('permalink'):
            entry['link'] = r['permalink']
        if r.get('error'):
            entry['error'] = str(r['error'])[:160]
        if TOKEN and n < RECENT and 'id' in r:
            if key in ('ig', 'trial'):
                entry.update(ig_numbers(r['id']))
            elif key == 'fb':
                entry.update(fb_numbers(r['id']))
        if r or key in ('ig', 'fb'):
            p[label] = entry
    ts = q.get('tiktok_studio')
    if ts:
        p['tiktok'] = {'ok': True, 'scheduled_for': ts.get('scheduled_for'),
                       **{k: ts[k] for k in ('views', 'likes', 'comments') if isinstance(ts.get(k), int)},
                       **({'link': ts['link']} if str(ts.get('link', '')).startswith('https://') else {})}
    posts.append(p)

followers = {}
if TOKEN:
    ig = get(BRAND['ig_user_id'], fields='followers_count,media_count,username,profile_picture_url')
    if 'error' not in ig:
        followers['instagram'] = {'username': ig.get('username'), 'followers': ig.get('followers_count')}
        followers['avatar'] = small_jpeg(ig.get('profile_picture_url'), 96)
    fb = get(BRAND['fb_page_id'], fields='followers_count,name')
    if 'error' not in fb:
        followers['facebook'] = {'name': fb.get('name'), 'followers': fb.get('followers_count')}

upcoming = []
for n, q in enumerate(next_order()[:9]):
    c = CONTENT.get(q['file'], {})
    u = {'file': q['file'], 'hook': hook_of(q['caption']),
         'idea': c.get('idea') or idea_of(q['file']), 'format': c.get('format') or 'Untagged'}
    if n < 6 and os.path.exists(os.path.join('videos', q['file'])):
        u['thumb'] = frame_jpeg(os.path.join('videos', q['file']))
    upcoming.append(u)

last_slot = open('last_slot.txt').read().strip() if os.path.exists('last_slot.txt') else ''
out = {
    'brand': BRAND.get('name'),
    'updated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    'slots_utc': [s.strip() for s in SLOTS.split(',') if s.strip()],
    'last_slot': last_slot,
    'queue': {'pending': sum(q.get('status') == 'pending' for q in Q),
              'posted': sum(q.get('status') == 'posted' for q in Q),
              'partial': sum(q.get('status') == 'partial' for q in Q),
              'next_up': [u['hook'][:100] for u in upcoming[:3]],
              'upcoming': upcoming,
              'pending_formats': [CONTENT.get(q['file'], {}).get('format', 'Untagged') for q in Q if q.get('status') == 'pending']},
    'platforms': {'instagram': True, 'trials': BRAND.get('trials', True), 'facebook': BRAND.get('facebook', True),
                  'tiktok': ({'draft': 'DRAFT', 'studio': 'STUDIO'}.get(BRAND['tiktok'].get('mode'), BRAND['tiktok'].get('privacy')) if BRAND.get('tiktok') else None),
                  'tiktok_scheduled': sum(1 for q in Q if q.get('tiktok_studio'))},
    'followers': followers,
    'account_views': account_daily_views() if TOKEN else {},
    'posts': posts[:40],
}
json.dump(out, open('stats.json', 'w'), indent=1, ensure_ascii=False)
print('stats.json:', out['queue']['pending'], 'pending, posts', len(posts), 'thumbs', sum(1 for p in posts if p.get('thumb')))
