"""Read-only stats snapshot for Posting HQ. Never posts anything.

Reads queue.json + brand.json, asks Meta for each posted reel's numbers (Instagram main reel,
Instagram trial reel, Facebook reel) and writes stats.json. The token comes from the META_TOKEN
secret; nothing secret is written to the file.
"""
import base64, datetime, json, os, re, subprocess, tempfile, time, urllib.parse, urllib.request

G = 'https://graph.facebook.com/v24.0'
TOKEN = os.environ.get('META_TOKEN', '').strip()
BRAND = json.load(open('brand.json'))
Q = json.load(open('queue.json'))
SLOTS = os.environ.get('SLOTS', '')
RECENT = 15   # at least this many recent posts get fresh numbers (plus everything from the last 15 days, up to 60)
CONTENT = json.load(open('content_map.json')) if os.path.exists('content_map.json') else {}
try:                                     # last snapshot: older posts keep the numbers they had
    PREV = json.load(open('stats.json'))
except Exception:
    PREV = {}
PREV_POSTS = {p.get('file'): p for p in PREV.get('posts', [])}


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


TRANSIENT = ('unexpected error', 'unknown error', 'retry your request', 'timed out', 'temporarily')


def get(path, **params):
    """GET from the Graph API (read-only). Meta's 'unexpected error, retry later' answers get two more tries."""
    for attempt in range(3):
        r = _get(path, **dict(params))
        if 'error' not in r or not any(t in str(r['error']).lower() for t in TRANSIENT):
            return r
        time.sleep(3 * (attempt + 1))
    return r


def _get(path, **params):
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


# Every per-reel metric Meta might give. Each run checks them one by one on the newest reel and then
# asks for the ones that work (Meta refuses a whole request if one name is unknown or not allowed).
IG_METRICS = ['views', 'reach', 'likes', 'comments', 'shares', 'saved', 'total_interactions',
              'ig_reels_avg_watch_time', 'ig_reels_video_view_total_time', 'follows', 'profile_visits',
              'profile_activity', 'reels_skip_rate', 'crossposted_views', 'facebook_views',
              'clips_replays_count', 'ig_reels_aggregated_all_plays_count']
FB_METRICS = ['blue_reels_play_count', 'fb_reels_total_plays', 'fb_reels_replay_count', 'post_impressions_unique',
              'post_video_avg_time_watched', 'post_video_view_time', 'post_video_followers',
              'post_video_social_actions', 'post_video_retention_graph', 'post_video_likes_by_reaction_type',
              'post_video_view_time_by_age_bucket_and_gender', 'post_video_view_time_by_country_id',
              'post_video_view_time_by_distribution_type', 'post_video_views_by_distribution_type']
CHECKED = {}


def _value(m):
    v = (m.get('values') or [{}])[0].get('value') if m.get('values') else None
    if v is None:
        v = (m.get('total_value') or {}).get('value')
    return v


def check_metrics(kind, path, candidates):
    """Try each metric alone on one reel; remember which ones Meta answers. Read-only."""
    ok, refused = [], {}
    for name in candidates:
        r = get(path, metric=name)
        if 'error' in r:
            refused[name] = r['error'][:120]
        elif r.get('data'):
            ok.append(name)
        else:
            refused[name] = 'no data returned'
    CHECKED[kind] = {'checked_on': path.split('/')[0], 'ok': ok, 'refused': refused}
    print(kind, 'metrics ok:', ok)
    return ok


def ig_numbers(media_id):
    names = CHECKED.get('instagram', {}).get('ok') or ['views', 'reach', 'likes', 'comments', 'shares', 'saved']
    r = get(f'{media_id}/insights', metric=','.join(names))
    if 'error' in r:
        return {'error': r['error']}
    out = {m['name']: _value(m) for m in r.get('data', [])}
    for k in ('ig_reels_avg_watch_time', 'ig_reels_video_view_total_time'):
        if isinstance(out.get(k), (int, float)):        # Meta gives milliseconds
            out[k.replace('ig_reels_', '') + '_s'] = round(out.pop(k) / 1000, 1)
    return out


def fb_numbers(video_id):
    names = CHECKED.get('facebook', {}).get('ok') or ['blue_reels_play_count', 'post_video_likes_by_reaction_type']
    r = get(f'{video_id}/video_insights', metric=','.join(names))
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
        v = _value(m)
        name = m['name']
        if name == 'blue_reels_play_count':
            out['views'] = v
        elif name == 'post_video_likes_by_reaction_type':
            out['likes'] = sum(v.values()) if isinstance(v, dict) else v
        elif name == 'post_video_retention_graph' and isinstance(v, dict):
            # share of viewers still watching at each point of the video (0 = start), as percentages
            out['retention_pct'] = [round(v[k] * 100, 1) for k in sorted(v, key=int)]
        elif name in ('post_video_avg_time_watched', 'post_video_view_time') and isinstance(v, (int, float)):
            out[name.replace('post_video_', '') + '_s'] = round(v / 1000, 1)
        else:
            out[name] = v
    return out


def video_seconds(fname):
    """Length of a queued video file, so watch time can be read as a share of the video."""
    try:
        import imageio_ffmpeg
        p = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-i', os.path.join('videos', fname)],
                           capture_output=True, text=True, timeout=60)
        m = re.search(r'Duration: (\d+):(\d+):([\d.]+)', p.stderr)
        return round(int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]), 1) if m else None
    except Exception:
        return None


def audience():
    """Who watches: Instagram audience by age, gender, country and city, plus followers vs non-followers
    for the last 7 days. Each piece is asked separately so one refusal does not lose the rest."""
    out, errors = {}, {}
    ig = BRAND['ig_user_id']
    for metric in ('follower_demographics', 'engaged_audience_demographics', 'reached_audience_demographics'):
        for bd in ('age', 'gender', 'country', 'city'):
            kw = {'timeframe': 'this_month'} if metric != 'follower_demographics' else {}
            r = get(f'{ig}/insights', metric=metric, period='lifetime', metric_type='total_value', breakdown=bd, **kw)
            if 'error' in r:
                errors[f'{metric}/{bd}'] = r['error'][:120]; continue
            try:
                res = r['data'][0]['total_value']['breakdowns'][0]['results']
                rows = sorted(((x['dimension_values'][0], x['value']) for x in res), key=lambda t: -t[1])
                out.setdefault(metric, {})[bd] = dict(rows if bd == 'country' else rows[:12])   # every country, so shares add up
            except (KeyError, IndexError, TypeError):
                errors[f'{metric}/{bd}'] = 'no data'
    now = datetime.datetime.now(datetime.timezone.utc)
    since, until = int((now - datetime.timedelta(days=7)).timestamp()), int(now.timestamp())
    for metric in ('views', 'reach', 'accounts_engaged', 'total_interactions', 'profile_links_taps', 'follows_and_unfollows'):
        for bd in ((None, 'follow_type', 'media_product_type') if metric in ('views', 'reach') else (None,)):
            kw = {'breakdown': bd} if bd else {}
            r = get(f'{ig}/insights', metric=metric, period='day', metric_type='total_value', since=since, until=until, **kw)
            key = f'{metric}' + (f'/{bd}' if bd else '')
            if 'error' in r:
                errors[key] = r['error'][:120]; continue
            try:
                tv = r['data'][0]['total_value']
                if bd:
                    out.setdefault('last_7_days', {})[key] = {x['dimension_values'][0]: x['value'] for x in tv['breakdowns'][0]['results']}
                else:
                    out.setdefault('last_7_days', {})[metric] = tv.get('value')
            except (KeyError, IndexError, TypeError):
                errors[key] = 'no data'
    out['refused'] = errors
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
    for k, v in (PREV.get('account_views') or {}).items():
        if k not in out and v:
            out[k] = v                  # Meta refused this run: keep the last good numbers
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
if TOKEN:
    for key, kind, path, cands in (('ig', 'instagram', '{}/insights', IG_METRICS), ('fb', 'facebook', '{}/video_insights', FB_METRICS)):
        sample = next((((q.get('results') or {}).get(key) or {}).get('id') for q in posted if ((q.get('results') or {}).get(key) or {}).get('id')), None)
        if sample:
            check_metrics(kind, path.format(sample), cands)
_cut = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=15)).strftime('%Y-%m-%dT%H:%M:%SZ')
FRESH = min(60, max(RECENT, sum(1 for q in posted if q.get('posted_at', '') >= _cut)))
for n, q in enumerate(posted):
    res = q.get('results') or {}
    old_p = PREV_POSTS.get(q['file'], {})
    c = CONTENT.get(q['file'], {})
    p = {'file': q['file'], 'posted_at': q.get('posted_at'), 'status': q['status'],
         'hook': hook_of(q['caption']),
         'idea': c.get('idea') or idea_of(q['file']), 'format': c.get('format') or 'Untagged'}
    if n < FRESH:
        p['length_s'] = video_seconds(q['file'])
    elif old_p.get('length_s'):
        p['length_s'] = old_p['length_s']
    ig_id = (res.get('ig') or {}).get('id')
    if TOKEN and ig_id and n < 30:
        m = get(ig_id, fields='thumbnail_url')
        p['thumb'] = small_jpeg(m.get('thumbnail_url'), 120)
    if not p.get('thumb') and old_p.get('thumb'):
        p['thumb'] = old_p['thumb']
    for key, label in (('ig', 'instagram'), ('trial', 'trial'), ('fb', 'facebook'), ('tt', 'tiktok')):
        r = res.get(key) or {}
        entry = {'ok': 'id' in r}
        if r.get('permalink'):
            entry['link'] = r['permalink']
        if r.get('error'):
            entry['error'] = str(r['error'])[:160]
        if TOKEN and n < FRESH and 'id' in r:
            if key in ('ig', 'trial'):
                entry.update(ig_numbers(r['id']))
            elif key == 'fb':
                entry.update(fb_numbers(r['id']))
        prev_lane = old_p.get(label) or {}
        if 'id' in r and entry.get('views') is None and prev_lane.get('views') is not None:
            # not refreshed this run (older post, or Meta refused just now): keep the last numbers
            entry.update({k: v for k, v in prev_lane.items() if k not in entry or k == 'error'})
            entry.pop('error', None)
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

def planned():
    """(video, posting time) in the order post.py will really take them: at each slot, the highest-priority
    video whose not_before has passed; a slot with nothing ready stays empty."""
    left, plan, now = next_order(), [], datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    slots = [tuple(map(int, s.split(':'))) for s in SLOTS.split(',') if s.strip()]
    for day in range(30):
        for h, m in sorted(slots):
            t = (now + datetime.timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            iso = t.strftime('%Y-%m-%dT%H:%M:%SZ')
            q = next((q for q in left if q.get('not_before', '') <= iso), None) if t > now else None
            if q:
                left.remove(q)
                plan.append((q, iso))
    return plan + [(q, None) for q in left]


upcoming = []
for n, (q, at) in enumerate(planned()[:9]):
    c = CONTENT.get(q['file'], {})
    u = {'file': q['file'], 'hook': hook_of(q['caption']),
         'idea': c.get('idea') or idea_of(q['file']), 'format': c.get('format') or 'Untagged'}
    if at:
        u['at'] = at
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
    'audience': audience() if TOKEN else {},
    'metrics_checked': CHECKED,
    'posts': posts[:40],
}
json.dump(out, open('stats.json', 'w'), indent=1, ensure_ascii=False)
print('stats.json:', out['queue']['pending'], 'pending, posts', len(posts), 'thumbs', sum(1 for p in posts if p.get('thumb')))
