#!/usr/bin/env python3
"""Comment moderation (Instagram + Facebook Page). Never posts or deletes; only reads and hides.
  python3 comments.py list            -> comments.json (recent posts' comments + replies, with likes)
  python3 comments.py hide ID1,ID2... -> hides those comments (Instagram: hide=true; Facebook: is_hidden=true)
The workflow encrypts comments.json with comments_pub.pem before uploading it, because this repo is public."""
import json, os, re, sys, urllib.parse, urllib.request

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
                       'is_hidden,from{id},parent{id}', limit=100)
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


def do_look(ids):
    # reads hidden comments by ID (Instagram leaves them out of the normal list) -> comments.json, encrypted by the workflow
    json.dump([call(i, fields='id,text,username,hidden,timestamp') for i in ids], open('comments.json', 'w'), ensure_ascii=False)


def do_unhide(ids):
    ok = sum(bool(call(i, method='POST', hide='false').get('success')) for i in ids)
    print(f'hidden comments shown again: {ok} of {len(ids)}')


# Auto filter: hides new comments that match these (insults to Islam, the Prophet ﷺ, Muslims, and slurs).
# Only hides; anyone can still see their own comment. Logs IDs and counts only, never the text (logs are public).
BLOCK = re.compile(r'''(\bp(a)?[eé]do(s|ph\w*|f[iy]l\w*)?\b|child\s*bride|camel\s*(f|j)|pisslam|muzz(ie|y)|
    towel\s*head|rag\s*head|sand\s*n|goat\s*f|false\s*prophet|fake\s*prophet|allah\s*(is|isn.?t)\s*(fake|real|a\s*demon|satan)|
    moon\s*god|satan(ic)?\s*(cult|religion)|death\s*cult|terrorist\s*religion|burn\s*(the|a)?\s*(quran|koran)|
    islam\s*is\s*(cancer|a\s*cancer|evil|trash|garbage|a\s*cult|cult|disgusting)|
    \bgoy(im|um)?\b|good\s*goy|\bk[i1]kes?\b|\bchud\b|🤮|🖕|🐷|🐖)''', re.I | re.X)


# Slogans for another religion / shirk ("Jesus is king"). Only when the WHOLE comment is the slogan, so a Muslim quoting
# it to answer it is never hidden; longer comments are judged by the cloud comment guard, which reads the meaning.
SLOGAN = re.compile(r"""(amen|no|yes|but|and|only|because|repent|all\s*hail)?\s*
    ((jesus|christ|jesus\s*christ|yeshua)\s*(is|=)\s*(the\s*)?(only\s*)?(true\s*)?(king(\s*of\s*kings)?|lord|god|savio(u)?r|way|son\s*of\s*god)|
     (jesus|christ)\s*(loves|saves)(\s*(you|u|us|everyone|all))?|
     (yesus|kristus)\s*(adalah\s*|itu\s*)?(tuhan|raja|allah|juru\s*selamat)|
     j[eé]sus(\s*christ)?\s*est\s*(le\s*)?(roi|seigneur|dieu|sauveur)|
     (المسيح|يسوع)\s*(هو\s*)?(الله|الرب|رب|ملك|الملك))
    (\s*(amen|forever|and\s*(king|lord|god|savio(u)?r)))*""", re.I | re.X)


def blocked(text):
    if BLOCK.search(text):
        return True
    if '?' in text or '؟' in text:
        return False
    words = re.sub(r'\s+', ' ', re.sub(r'@[\w.]+|[^\w\s=]|_', ' ', text)).strip()
    return bool(SLOGAN.fullmatch(words)) or (not words and '✝' in text)

def do_auto():
    hidden = 0
    ig = BRAND['ig_user_id']
    media = call(f'{ig}/media', fields='id,comments_count', limit=N_MEDIA).get('data', [])
    for m in media:
        if not m.get('comments_count'):
            continue
        for c in pages(f"{m['id']}/comments", fields='id,text,hidden,replies{id,text,hidden}', limit=50):
            for x in [c] + (c.get('replies') or {}).get('data', []):
                if not x.get('hidden') and blocked(x.get('text') or ''):
                    if call(x['id'], method='POST', hide='true').get('success'):
                        hidden += 1
                        print('hid IG', x['id'])
    pt = page_token()
    if pt:
        for p in call(f"{BRAND['fb_page_id']}/video_reels", token=pt, fields='id', limit=N_MEDIA).get('data', []) + \
                 call(f"{BRAND['fb_page_id']}/posts", token=pt, fields='id', limit=N_MEDIA).get('data', []):
            for c in pages(f"{p['id']}/comments", token=pt, filter='stream', fields='id,message,is_hidden', limit=100):
                if not c.get('is_hidden') and blocked(c.get('message') or ''):
                    if call(c['id'], method='POST', token=pt, is_hidden='true').get('success'):
                        hidden += 1
                        print('hid FB', c['id'])
    print('auto filter: hidden', hidden)


if __name__ == '__main__':
    if sys.argv[1] == 'auto':
        do_auto()
        sys.exit()
    if sys.argv[1] == 'list':
        do_list()
    else:
        {'hide': do_hide, 'unhide': do_unhide, 'look': do_look}[sys.argv[1]](
            [i.strip() for i in sys.argv[2].split(',') if i.strip()])
