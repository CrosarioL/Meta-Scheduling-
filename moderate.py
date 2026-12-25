#!/usr/bin/env python3
"""HayatTime comment moderator. An AI model READS each new comment (with the post and the replies under it) and sorts it:
  severe   -> hide now: insulting Allah, the Prophet ﷺ, the Quran, Islam or Muslims; mockery; blasphemy; slurs of any kind.
  critical -> disagreement or criticism of Islam that is not insulting. Left up only if, after 6 hours, a reply defending
              Islam has MORE likes than it (the Muslims won the argument). Otherwise hidden.
  (promoting another religion or shirk, e.g. "Jesus is king", counts as severe: owner's rule, 25 Dec 2026)
  ok       -> everything else (questions, "Deen"/"App", praise, off-topic).
Only hides, never deletes or replies. Logs IDs and decisions only, never comment text (the repo's logs are public).
DRY=1 decides without hiding and saves decisions.json for checking."""
import json, os, re, sys, time, datetime
from comments import call, pages, page_token, BRAND, blocked

WAIT_H = 6
DRY = os.environ.get('DRY') == '1'
MODEL = os.environ.get('MODEL', 'claude-sonnet-5-5')
STATE = 'moderation_state.json'   # remembered decisions, so each comment is read once (kept in the Actions cache)
TRIVIAL = re.compile(r'^\W*(deen|app|seen|ameen|amin|aameen|masha\s*allah|mashallah|subhan\s*allah|alhamdulillah|allahu\s*akbar)?\W*$', re.I)

RULES = """You moderate comments on HayatTime, a Muslim app's Instagram and Facebook page. The owner wants to protect
Muslims' iman: viewers must not be shown hatred or mockery of Islam. Sort every item into one label:
- "severe": insults or mocks Allah, the Prophet Muhammad ﷺ (e.g. calling him a paedophile, warlord, false prophet),
  the Quran, Islam or Muslims; blasphemy; "Islam is a cult/cancer/evil"; disgust emojis aimed at Islam (🤮🖕🐷);
  hate or slurs against ANY group, including Jews, Christians, Hindus (even when written by a Muslim defending Islam);
  sexual or violent content; spam/scams; promoting or preaching any religion but Islam, or shirk, however polite
  ("Jesus is king", "Jesus is God", "Jesus is the only way"), but NOT a Muslim quoting that to refute it. Sarcasm that mocks Allah or the religion counts (e.g. "Snake to allah 👏").
- "critical": disagrees with or criticises Islam, Sharia or Muslims WITHOUT insults or mockery, e.g. "It doesn't make it
  okay", "Modern laws over shariah", "No justification is okay for these laws", "the laws favour the believer".
- "ok": everything else: support, questions, "Deen"/"App", app requests, Muslims arguing politely, respectful
  non-Muslims who are not promoting their faith, jokes not aimed at the religion.
For each "critical" item also say whether any reply below it (given with its like count) DEFENDS Islam, and the highest
like count among those defending replies (0 if none). Judge meaning, not keywords; any language. When unsure between
severe and critical, choose severe. Return one entry per item id."""


SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['items'], 'properties': {'items': {
    'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['id', 'label', 'defend_likes'],
    'properties': {'id': {'type': 'string'}, 'label': {'type': 'string', 'enum': ['severe', 'critical', 'ok']},
                   'defend_likes': {'type': 'integer'}}}}}}


def ask(batch):
    """Claude (Sonnet 5.5) reads the batch. Returns {id: decision}, or None if no key / the call fails."""
    if not os.environ.get('ANTHROPIC_API_KEY'):
        return None
    import anthropic
    client = anthropic.Anthropic()
    try:
        r = client.beta.messages.create(
            model=MODEL, max_tokens=8000, betas=['server-side-fallback-2026-07-01'], fallbacks='default',
            system=RULES, output_config={'effort': 'low', 'format': {'type': 'json_schema', 'schema': SCHEMA}},
            messages=[{'role': 'user', 'content': json.dumps(batch, ensure_ascii=False)}])
    except anthropic.APIStatusError as e:
        print('model call failed:', e.status_code)
        return None
    except anthropic.APIConnectionError:
        print('model call failed: connection')
        return None
    if r.stop_reason in ('refusal', 'max_tokens'):
        print('model stopped:', r.stop_reason)
        return None
    text = next(b.text for b in r.content if b.type == 'text')
    print(f'model read {len(batch)}: in {r.usage.input_tokens} / out {r.usage.output_tokens} tokens')
    return {x['id']: x for x in json.loads(text)['items']}


def age_h(ts):
    t = datetime.datetime.strptime(ts[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 3600


def collect():
    """Threads: one per top-level comment, with its replies. Own replies and trivial comments are skipped."""
    own = BRAND.get('ig_username', 'hayattime.app')
    threads = []
    ig = BRAND['ig_user_id']
    for m in call(f'{ig}/media', fields='id,caption,comments_count', limit=int(os.environ.get('N_MEDIA', '100'))).get('data', []):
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
        for p in call(f"{BRAND['fb_page_id']}/video_reels", token=pt, fields='id,description', limit=100).get('data', []):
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
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    decisions, todo = {}, []
    for it in items:
        key = f"{it['id']}:{len(it.get('replies', []))}:{sum(r['likes'] for r in it.get('replies', []))}"
        old = state.get(it['id'])
        if old and (old['label'] != 'critical' or old.get('key') == key):
            decisions[it['id']] = old
        else:
            it['_key'] = key
            todo.append(it)
    print(f'{len(items)} visible comments, {len(todo)} new or changed to read')
    items = todo
    for i in range(0, len(items), 40):
        batch = [{k: v for k, v in it.items() if k != '_key'} for it in items[i:i + 40]]
        got = ask(batch)
        if got is not None:
            for it in items[i:i + 40]:
                if it['id'] in got:
                    state[it['id']] = {**got[it['id']], 'key': it['_key']}
        if got is None:                         # model down: fall back to the obvious-words list for this batch
            got = {it['id']: {'label': 'severe' if blocked(it['text'] or '') else 'ok'} for it in items[i:i + 40]}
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
    json.dump(state, open(STATE, 'w'))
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
