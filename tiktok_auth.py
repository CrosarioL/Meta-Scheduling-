#!/usr/bin/env python3
"""One-time TikTok sign-in for the auto-poster. Run it in your own Terminal (not in a chat):

    python3 tiktok_auth.py                              (Stack Science)
    python3 tiktok_auth.py CrosarioL/Meta-Scheduling-   (HayatTime)

It asks for your TikTok app's Client key and Client secret (typing is hidden), opens TikTok's
sign-in page, you approve with the TikTok account to post to, then paste the address your browser
lands on. It saves TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET and TIKTOK_REFRESH_TOKEN straight into
the GitHub repository secrets with `gh`. Nothing is printed, written to a file or committed.
Run it again once a year (the sign-in lasts 365 days) or if TikTok posting starts failing."""
import getpass, json, secrets, subprocess, sys, urllib.error, urllib.parse, urllib.request, webbrowser

REPO = sys.argv[1] if len(sys.argv) > 1 else 'CrosarioL/Peak-Revival-'   # which brand's repo gets the sign-in
REDIRECT = 'https://crosariol.github.io/Peak-Revival-/callback.html'   # must match the Redirect URI in your TikTok app
SCOPES = 'user.info.basic,video.publish,video.upload'

def ask(label):
    while True:
        v = getpass.getpass(f'Paste the TikTok {label} (hidden; press Cmd+V, then Enter): ').strip()
        if v:
            print(f'  got it ({len(v)} characters)')
            return v
        print('  Nothing was received. Click inside this Terminal window, press Cmd+V, then Enter.')

key = ask('Client key')
secret = ask('Client secret')
state = secrets.token_urlsafe(16)
url = 'https://www.tiktok.com/v2/auth/authorize/?' + urllib.parse.urlencode({
    'client_key': key, 'scope': SCOPES, 'response_type': 'code', 'redirect_uri': REDIRECT, 'state': state})
print('\nOpening TikTok. Sign in with the account to post to and tap Authorize.')
print('If no browser opens, copy this link into one:\n' + url + '\n')
webbrowser.open(url)
back = ''
while not back:
    back = getpass.getpass('Then click Copy address on that page and paste it here (hidden; Cmd+V, then Enter): ').strip()
qs = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)
if qs.get('state', [''])[0] != state or 'code' not in qs:
    sys.exit('That address has no sign-in code (or is from an older attempt). Run the script again.')

data = urllib.parse.urlencode({'client_key': key, 'client_secret': secret, 'code': qs['code'][0],
                               'grant_type': 'authorization_code', 'redirect_uri': REDIRECT}).encode()
req = urllib.request.Request('https://open.tiktokapis.com/v2/oauth/token/', data=data,
                             headers={'Content-Type': 'application/x-www-form-urlencoded'})
try:
    tok = json.loads(urllib.request.urlopen(req, timeout=60).read())
except urllib.error.HTTPError as e:
    tok = json.loads(e.read() or b'{}')
if 'refresh_token' not in tok:
    sys.exit(f"TikTok refused the sign-in: {tok.get('error', '')} {tok.get('error_description', '')}")
missing = set(SCOPES.split(',')) - set(tok.get('scope', '').split(','))
if missing:
    print('Warning: TikTok did not grant', ', '.join(sorted(missing)), '- check the app has those scopes.')

me = urllib.request.Request('https://open.tiktokapis.com/v2/user/info/?fields=display_name',
                            headers={'Authorization': 'Bearer ' + tok['access_token']})
try:
    name = json.loads(urllib.request.urlopen(me, timeout=60).read()).get('data', {}).get('user', {}).get('display_name', '?')
except Exception:
    name = '?'

for k, v in [('TIKTOK_CLIENT_KEY', key), ('TIKTOK_CLIENT_SECRET', secret), ('TIKTOK_REFRESH_TOKEN', tok['refresh_token'])]:
    r = subprocess.run(['gh', 'secret', 'set', k, '-R', REPO], input=v, text=True, capture_output=True)
    if r.returncode:
        sys.exit(f'Could not save {k} to GitHub: {r.stderr.strip()}')
print(f'Done. Signed in as "{name}". The secrets are saved in {REPO}; the next scheduled run posts to TikTok.')
