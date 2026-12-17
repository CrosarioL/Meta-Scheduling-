#!/usr/bin/env python3
"""Comment moderation (Instagram + Facebook Page). Never posts or deletes; only reads and hides.
  python3 comments.py list            -> comments.json (recent posts' comments + replies, with likes)
  python3 comments.py hide ID1,ID2... -> hides those comments (Instagram: hide=true; Facebook: is_hidden=true)
The workflow encrypts comments.json with comments_pub.pem before uploading it, because this repo is public."""
import json, os, sys, urllib.parse, urllib.request

G = 'https://graph.facebook.com/v24.0'
TOKEN = os.environ['META_TOKEN']
BRAND = json.load(open('brand.json'))
N_MEDIA = int(os.environ.get('N_MEDIA', '40'))


def call(path, method='GET', token=None, **params):
    params['access_token'] = token or TOKEN
    url = f'{G}/{path}'
    data = None
    if method == 'GET':
        url += '?' + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {'error': json.loads(e.read() or b'{}').get('error', {'message': str(e)})}


def pages(path, token=None, **params):
    out, r = [], call(path, token=token, **params)
    while True:
        if 'error' in r:
            out.append({'error': r['error'].get('message')})
            return out
        out += r.get('data', [])
        nxt = r.get('paging', {}).get('next')
        if not nxt:
            return out
        with urllib.request.urlopen(nxt, timeout=60) as resp:
            r = json.load(resp)


def page_token():
    return call(BRAND['fb_page_id'], fields='access_token').get('access_token')


def do_list():
    perms = call('me/permissions')
    res = {'permissions': [p['permission'] for p in perms.get('data', []) if p.get('status') == 'granted'],
           'perm_error': perms.get('error', {}).get('message'), 'instagram': [], 'facebook': []}
    ig = BRAND['ig_user_id']
    media = call(f'{ig}/media', fields='id,caption,permalink,timestamp,comments_count', limit=N_MEDIA).get('data', [])
    for m in media:
        if not m.get('comments_count'):
            continue
        cs = pages(f"{m['id']}/comments", fields='id,text,username,like_count,timestamp,hidden,'
                   'replies{id,text,username,like_count,timestamp,hidden}', limit=50)
        res['instagram'].append({'media': m['id'], 'link': m.get('permalink'), 'hook': (m.get('caption') or '')[:80],
                                 'comments': cs})
    pt = page_token()
    if pt:
        posts = call(f"{BRAND['fb_page_id']}/posts", token=pt, fields='id,message,permalink_url,created_time',
                     limit=N_MEDIA).get('data', [])
        vids = call(f"{BRAND['fb_page_id']}/video_reels", token=pt, fields='id,description,permalink_url',
                    limit=N_MEDIA).get('data', [])
        for p in posts + vids:
            cs = pages(f"{p['id']}/comments", token=pt, filter='stream', fields='id,message,like_count,created_time,'
                       'is_hidden,parent{id}', limit=100)
            if cs:
                res['facebook'].append({'post': p['id'], 'link': p.get('permalink_url'),
                                        'hook': (p.get('message') or p.get('description') or '')[:80], 'comments': cs})
    else:
        res['fb_error'] = 'no page token'
    json.dump(res, open('comments.json', 'w'), ensure_ascii=False, indent=1)
    n_ig = sum(len(x['comments']) for x in res['instagram'])
    n_fb = sum(len(x['comments']) for x in res['facebook'])
    print('permissions:', ', '.join(res['permissions']) or res['perm_error'])
    print(f'instagram: {len(res["instagram"])} posts with comments, {n_ig} top-level comments; facebook: {n_fb}')


def do_hide(ids):
    pt = None
    ok = bad = 0
    for cid in ids:
        r = call(cid, method='POST', hide='true')
        if 'error' in r:                      # not an Instagram comment: try as a Facebook comment
            pt = pt or page_token()
            r = call(cid, method='POST', token=pt, is_hidden='true')
        if r.get('success') or r.get('id'):
            ok += 1
        else:
            bad += 1
            print('could not hide', cid, r.get('error', {}).get('message', r))
    print(f'hidden {ok}, failed {bad}')


if __name__ == '__main__':
    if sys.argv[1] == 'list':
        do_list()
    elif sys.argv[1] == 'hide':
        do_hide([i.strip() for i in sys.argv[2].split(',') if i.strip()])
