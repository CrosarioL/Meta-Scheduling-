#!/usr/bin/env python3
"""HayatTime comment moderator. An AI model READS each new comment (with the post and the replies under it) and sorts it:
  severe   -> hide now: insulting Allah, the Prophet ﷺ, the Quran, Islam or Muslims; mockery; blasphemy; slurs of any kind.
  critical -> disagreement or criticism of Islam that is not insulting. Left up only if, after 6 hours, a reply defending
              Islam has MORE likes than it (the Muslims won the argument). Otherwise hidden.
  ok       -> everything else (questions, "Deen"/"App", praise, other faiths stating their belief politely, off-topic).
Only hides, never deletes or replies. Logs IDs and decisions only, never comment text (the repo's logs are public).
DRY=1 decides without hiding and saves decisions.json for checking."""
import json, os, re, sys, time, datetime, urllib.request
from comments import call, pages, page_token, BRAND, BLOCK

WAIT_H = 6
DRY = os.environ.get('DRY') == '1'
MODEL_URL = 'https://models.github.ai/inference/chat/completions'
MODEL = os.environ.get('MODEL', 'openai/gpt-4.1')
TRIVIAL = re.compile(r'^\W*(deen|app|seen|ameen|amin|aameen|masha\s*allah|mashallah|subhan\s*allah|alhamdulillah|allahu\s*akbar)?\W*$', re.I)

RULES = """You moderate comments on HayatTime, a Muslim app's Instagram and Facebook page. The owner wants to protect
Muslims' iman: viewers must not be shown hatred or mockery of Islam. Sort every item into one label:
- "severe": insults or mocks Allah, the Prophet Muhammad ﷺ (e.g. calling him a paedophile, warlord, false prophet),
  the Quran, Islam or Muslims; blasphemy; "Islam is a cult/cancer/evil"; disgust emojis aimed at Islam (🤮🖕🐷);
  hate or slurs against ANY group, including Jews, Christians, Hindus (even when written by a Muslim defending Islam);
  sexual or violent content; spam/scams. Sarcasm that mocks Allah or the religion counts (e.g. "Snake to allah 👏").
- "critical": disagrees with or criticises Islam, Sharia or Muslims WITHOUT insults or mockery, e.g. "It doesn't make it
  okay", "Modern laws over shariah", "No justification is okay for these laws", "the laws favour the believer".
- "ok": everything else: support, questions, "Deen"/"App", app requests, Muslims arguing politely, a Christian/other
  stating their own belief without attacking Islam ("Jesus is the only way"), jokes not aimed at the religion.
For each "critical" item also say whether any reply below it (given with its like count) DEFENDS Islam, and the highest
like count among those defending replies (0 if none). Judge meaning, not keywords; any language. When unsure between
severe and critical, choose severe. Answer ONLY JSON: {"items":[{"id":"...","label":"severe|critical|ok","defend_likes":0}]}"""


def ask(batch):
    if os.environ.get('NO_MODEL') == '1':
        return None
    body = json.dumps({'model': MODEL, 'temperature': 0, 'response_format': {'type': 'json_object'},
                       'messages': [{'role': 'system', 'content': RULES},
                                    {'role': 'user', 'content': json.dumps(batch, ensure_ascii=False)}]}).encode()
    req = urllib.request.Request(MODEL_URL, data=body, method='POST', headers={
        'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'], 'Content-Type': 'application/json'})
    for i in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                out = json.load(r)
            return {x['id']: x for x in json.loads(out['choices'][0]['message']['content'])['items']}
        except Exception as e:
            print('model call failed:', type(e).__name__, getattr(e, 'code', ''))
            time.sleep(20 * (i + 1))
    return None


def age_h(ts):
    t = datetime.datetime.strptime(ts[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 3600


def collect():
    """Threads: one per top-level comment, with its replies. Own replies and trivial comments are skipped."""
    own = BRAND.get('ig_username', 'hayattime.app')
    threads = []
    ig = BRAND['ig_user_id']
    for m in call(f'{ig}/media', fields='id,caption,comments_count', limit=int(os.environ.get('N_MEDIA', '25'))).get('data', []):
        if not m.get('comments_count'):
            continue
        for c in pages(f"{m['id']}/comments", fields='id,text,username,like_count,timestamp,hidden,'
                       'replies{id,text,username,like_count,timestamp,hidden}', limit=50):
            if 'error' in c:
                continue
            reps = [r for r in (c.get('replies') or {}).get('data', []) if r.get('username') != own]
            threads.append({'net': 'ig', 'post': (m.get('caption') or '')[:150], 'c': c, 'replies': reps})
    pt = page_token()
    if pt:
        seen = set()
        for p in call(f"{BRAND['fb_page_id']}/video_reels", token=pt, fields='id,description', limit=25).get('data', []):
            cs = pages(f"{p['id']}/comments", token=pt, filter='stream',
                       fields='id,message,like_count,created_time,is_hidden,from{id},parent{id}', limit=100)
            for c in cs:
                if c.get('id') in seen or (c.get('from') or {}).get('id') == BRAND['fb_page_id']:
                    continue
                seen.add(c['id'])
                threads.append({'net': 'fb', 'pt': pt, 'post': (p.get('description') or '')[:150],
                                'c': {'id': c['id'], 'text': c.get('message'), 'like_count': c.get('like_count', 0),
                                      'timestamp': c.get('created_time'), 'hidden': c.get('is_hidden')},
                                'replies': []})
    return threads


def main():
    threads = collect()
    items, index = [], {}
    for t in threads:
        for x, parent in [(t['c'], None)] + [(r, t['c']) for r in t['replies']]:
            if x.get('hidden') or TRIVIAL.match(x.get('text') or ''):
                continue
            index[x['id']] = (t, x, parent)
            item = {'id': x['id'], 'text': x.get('text'), 'likes': x.get('like_count', 0), 'post': t['post'][:100]}
            if parent is None:
                item['replies'] = [{'text': r.get('text'), 'likes': r.get('like_count', 0)} for r in t['replies']]
            else:
                item['replying_to'] = parent.get('text')
            items.append(item)
    print(f'{len(items)} comments to read')
    decisions = {}
    for i in range(0, len(items), 40):
        got = ask(items[i:i + 40])
        if got is None:                         # model down: fall back to the obvious-words list for this batch
            got = {it['id']: {'label': 'severe' if BLOCK.search(it['text'] or '') else 'ok'} for it in items[i:i + 40]}
            print('fallback to keyword list for this batch')
        decisions.update(got)
    hide, wait = [], 0
    for cid, d in decisions.items():
        if cid not in index:
            continue
        t, x, parent = index[cid]
        lab = d.get('label')
        if lab == 'severe':
            hide.append((cid, t, 'severe'))
        elif lab == 'critical':
            if (d.get('defend_likes') or 0) > (x.get('like_count') or 0):
                continue                         # Muslims are winning the argument: leave it
            if age_h(x.get('timestamp') or '1970-01-01T00:00:00') < WAIT_H:
                wait += 1
                continue                         # give people up to 6 hours to answer it
            hide.append((cid, t, 'critical, not answered in 6h'))
    json.dump({k: {**v, 'text': index[k][1].get('text'), 'likes': index[k][1].get('like_count')}
               for k, v in decisions.items() if k in index}, open('decisions.json', 'w'), ensure_ascii=False, indent=1)
    done = 0
    for cid, t, why in hide:
        if DRY:
            print('would hide', t['net'], cid, '-', why)
            continue
        r = call(cid, method='POST', hide='true') if t['net'] == 'ig' else \
            call(cid, method='POST', token=t['pt'], is_hidden='true')
        if r.get('success'):
            done += 1
            print('hid', t['net'], cid, '-', why)
        else:
            print('could not hide', cid)
    print(f'hidden {done}, waiting on {wait} (under 6h, no winning reply yet)')


if __name__ == '__main__':
    main()
