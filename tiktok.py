"""TikTok posting through the official Content Posting API (used by post.py).

Settings: brand.json "tiktok": {"mode": "direct" | "draft", "privacy": "SELF_ONLY" | "PUBLIC_TO_EVERYONE" | ...}
  direct = posts to the profile with the caption. Until TikTok approves (audits) the app,
           TikTok only allows SELF_ONLY (private); after approval set privacy to PUBLIC_TO_EVERYONE.
  draft  = sends the video to the TikTok inbox; you finish it in the app (caption not included).
Secrets (GitHub repository secrets, never in files): TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET,
TIKTOK_REFRESH_TOKEN (made once with tiktok_auth.py, valid for a year)."""
import json, os, re, time, urllib.error, urllib.parse, urllib.request

API = 'https://open.tiktokapis.com/v2'
CHUNK = 10_000_000      # chunk size for files over SINGLE bytes (TikTok: 5-64 MB per chunk)
SINGLE = 64_000_000


def _req(url, data=None, headers=None, method=None, form=False):
    h = dict(headers or {})
    if data is not None and not isinstance(data, bytes):
        if form:
            data = urllib.parse.urlencode(data).encode()
            h['Content-Type'] = 'application/x-www-form-urlencoded'
        else:
            data = json.dumps(data).encode()
            h['Content-Type'] = 'application/json; charset=UTF-8'
    r = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=600) as resp:
            body = resp.read().decode() or '{}'
    except urllib.error.HTTPError as e:
        body = e.read().decode() or '{}'
    try:
        return json.loads(body)
    except Exception:
        return {'raw': body[:300]}


def configured():
    return all(os.environ.get(k, '').strip() for k in ('TIKTOK_CLIENT_KEY', 'TIKTOK_CLIENT_SECRET', 'TIKTOK_REFRESH_TOKEN'))


def access_token(log):
    r = _req(f'{API}/oauth/token/', {
        'client_key': os.environ['TIKTOK_CLIENT_KEY'].strip(),
        'client_secret': os.environ['TIKTOK_CLIENT_SECRET'].strip(),
        'grant_type': 'refresh_token',
        'refresh_token': os.environ['TIKTOK_REFRESH_TOKEN'].strip()}, form=True)
    if 'access_token' not in r:
        return None, {'error': f"token refresh failed: {r.get('error', '')} {r.get('error_description', '')}".strip()}
    days = r.get('refresh_expires_in', 10**9) / 86400
    if days < 30:
        print(f'::warning::TIKTOK SIGN-IN EXPIRES IN {days:.0f} DAYS: run tiktok_auth.py again')
    if r.get('refresh_token') and r['refresh_token'] != os.environ['TIKTOK_REFRESH_TOKEN'].strip():
        log('note: TikTok issued a new refresh token; if TikTok posts start failing, run tiktok_auth.py again')
    return r['access_token'], None


def caption_for_tiktok(caption, cta):
    """No comment-to-DM on TikTok: swap the 'Comment YES/APP ...' part of that line for the link-in-bio CTA."""
    lines = caption.split('\n')
    for n, line in enumerate(lines):
        m = re.search(r'Comment\s+["“]?[A-Z]{2,}\b', line)
        if m:
            lines[n] = (line[:m.start()] + cta).strip()
            break
    return '\n'.join(lines)[:2200]


def post_video(path, caption, settings, log):
    token, err = access_token(log)
    if err:
        return err
    auth = {'Authorization': f'Bearer {token}'}
    mode = settings.get('mode', 'direct')
    size = os.path.getsize(path)
    chunk = size if size <= SINGLE else CHUNK
    count = max(1, size // chunk)
    source = {'source': 'FILE_UPLOAD', 'video_size': size, 'chunk_size': chunk, 'total_chunk_count': count}
    if mode == 'draft':
        init = _req(f'{API}/post/publish/inbox/video/init/', {'source_info': source}, auth)
    else:
        info = _req(f'{API}/post/publish/creator_info/query/', {}, auth).get('data', {})
        privacy = settings.get('privacy', 'SELF_ONLY')
        options = info.get('privacy_level_options') or [privacy]
        if privacy not in options:
            log('tiktok: privacy', privacy, 'not allowed, options are', options)
            privacy = 'SELF_ONLY' if 'SELF_ONLY' in options else options[0]
        post_info = {'title': caption, 'privacy_level': privacy,
                     'disable_comment': bool(info.get('comment_disabled')),
                     'disable_duet': bool(info.get('duet_disabled')),
                     'disable_stitch': bool(info.get('stitch_disabled'))}
        init = _req(f'{API}/post/publish/video/init/', {'post_info': post_info, 'source_info': source}, auth)
    d = init.get('data', {})
    if 'upload_url' not in d:
        return {'error': f"init failed: {json.dumps(init.get('error', init))[:300]}"}
    with open(path, 'rb') as f:
        for k in range(count):
            start = k * chunk
            end = size - 1 if k == count - 1 else start + chunk - 1
            f.seek(start)
            body = f.read(end - start + 1)
            up = urllib.request.Request(d['upload_url'], data=body, method='PUT', headers={
                'Content-Type': 'video/mp4', 'Content-Length': str(len(body)),
                'Content-Range': f'bytes {start}-{end}/{size}'})
            try:
                urllib.request.urlopen(up, timeout=900).read()
            except urllib.error.HTTPError as e:
                return {'error': f'upload chunk {k + 1}/{count} failed: HTTP {e.code} {e.read()[:200]!r}'}
            except Exception as e:
                return {'error': f'upload chunk {k + 1}/{count} failed: {e}'}
    pid = d['publish_id']
    st = {}
    for _ in range(40):
        time.sleep(15)
        st = _req(f'{API}/post/publish/status/fetch/', {'publish_id': pid}, auth).get('data', {})
        if st.get('status') in ('PUBLISH_COMPLETE', 'SEND_TO_USER_INBOX', 'FAILED'):
            break
    log('tiktok', mode, st.get('status'), st.get('fail_reason', ''))
    if st.get('status') == 'FAILED':
        return {'error': f"tiktok failed: {st.get('fail_reason')}", 'publish_id': pid}
    out = {'id': pid, 'status': st.get('status'), 'mode': mode}
    ids = st.get('publicaly_available_post_id') or []
    if ids and settings.get('username'):
        out['permalink'] = f"https://www.tiktok.com/@{settings['username']}/video/{ids[0]}"
    return out
