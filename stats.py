"""Read-only stats snapshot for Posting HQ. Never posts anything.

Reads queue.json + brand.json, asks Meta for each posted reel's numbers (Instagram main reel,
Instagram trial reel, Facebook reel) and writes stats.json. The token comes from the META_TOKEN
secret; nothing secret is written to the file.
"""
import datetime, json, os, urllib.parse, urllib.request

G = 'https://graph.facebook.com/v24.0'
TOKEN = os.environ.get('META_TOKEN', '').strip()
BRAND = json.load(open('brand.json'))
Q = json.load(open('queue.json'))
SLOTS = os.environ.get('SLOTS', '')
RECENT = 15   # how many recent posts get fresh numbers


def get(path, **params):
    params['access_token'] = TOKEN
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


posts = []
posted = [q for q in Q if q.get('status') in ('posted', 'partial')]
posted.sort(key=lambda q: q.get('posted_at', ''), reverse=True)
for n, q in enumerate(posted):
    res = q.get('results') or {}
    p = {'file': q['file'], 'posted_at': q.get('posted_at'), 'status': q['status'],
         'hook': q['caption'].split('\n')[0][:140]}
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
    posts.append(p)

followers = {}
if TOKEN:
    ig = get(BRAND['ig_user_id'], fields='followers_count,media_count,username')
    if 'error' not in ig:
        followers['instagram'] = {'username': ig.get('username'), 'followers': ig.get('followers_count')}
    fb = get(BRAND['fb_page_id'], fields='followers_count,name')
    if 'error' not in fb:
        followers['facebook'] = {'name': fb.get('name'), 'followers': fb.get('followers_count')}

last_slot = open('last_slot.txt').read().strip() if os.path.exists('last_slot.txt') else ''
out = {
    'brand': BRAND.get('name'),
    'updated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    'slots_utc': [s.strip() for s in SLOTS.split(',') if s.strip()],
    'last_slot': last_slot,
    'queue': {'pending': sum(q.get('status') == 'pending' for q in Q),
              'posted': sum(q.get('status') == 'posted' for q in Q),
              'partial': sum(q.get('status') == 'partial' for q in Q),
              'next_up': [q['caption'].split('\n')[0][:100] for q in Q if q.get('status') == 'pending'][:3]},
    'platforms': {'instagram': True, 'trials': BRAND.get('trials', True), 'facebook': BRAND.get('facebook', True),
                  'tiktok': (BRAND.get('tiktok') or {}).get('privacy') if BRAND.get('tiktok') else None},
    'followers': followers,
    'posts': posts[:40],
}
json.dump(out, open('stats.json', 'w'), indent=1, ensure_ascii=False)
print('stats.json:', out['queue'], 'posts', len(posts), 'followers', followers)
