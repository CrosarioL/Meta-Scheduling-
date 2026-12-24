#!/bin/bash
# For the CLOUD comment guard (no GitHub CLI there). Talks to the "Comments (cloud guard)" workflow
# through the claude/moderation branch.
#   bash cloud_mod.sh fetch          -> prints the comments that need reading (JSON)
#   bash cloud_mod.sh hide ID1,ID2   -> hides them, prints "hidden N, failed M"
# Needs COMMENTS_KEY_B64 (the private key, base64) in the environment. Never prints it.
set -e
B=claude/moderation
export KEEP_FILE="$PWD/comments_keep.txt"   # IDs checked by hand: never offered for hiding again
W=$(mktemp -d); cd "$W"
URL=$(git -C "$OLDPWD" remote get-url origin)
git clone -q --depth 1 --single-branch -b $B "$URL" m || { echo "FAILED: could not clone the $B branch"; exit 1; }
cd m; git config user.name "HayatTime cloud guard"; git config user.email "guard@users.noreply.github.com"
mkdir -p moderation
NONCE=$(python3 -c "import uuid;print(uuid.uuid4())")
if [ "$1" = fetch ]; then REQ="{\"mode\":\"list\",\"nonce\":\"$NONCE\"}"; else REQ="{\"mode\":\"hide\",\"ids\":\"$2\",\"nonce\":\"$NONCE\"}"; fi
echo "$REQ" > moderation/request.json
git add moderation/request.json; git commit -qm "Moderation request ($1)"
git push -q origin HEAD:$B
for i in $(seq 1 60); do
  sleep 15; git fetch -q origin $B && git reset -q --hard FETCH_HEAD
  [ "$(cat moderation/out/nonce.txt 2>/dev/null)" = "$NONCE" ] && break
done
[ "$(cat moderation/out/nonce.txt 2>/dev/null)" = "$NONCE" ] || { echo "FAILED: no answer from GitHub after 15 min"; exit 1; }
if [ "$1" != fetch ]; then cat moderation/out/status.txt; exit 0; fi
[ -n "$COMMENTS_KEY_B64" ] || { echo "FAILED: COMMENTS_KEY_B64 is not set in the cloud environment"; exit 1; }
echo "$COMMENTS_KEY_B64" | base64 -d > key.pem; chmod 600 key.pem
openssl pkeyutl -decrypt -inkey key.pem -pkeyopt rsa_padding_mode:oaep -in moderation/out/k.enc -out k.txt
openssl enc -d -aes-256-cbc -pbkdf2 -in moderation/out/comments.json.enc -out comments.json -pass file:k.txt
rm -f key.pem k.txt
python3 - <<'PY'
import json,re,datetime
now=datetime.datetime.now(datetime.timezone.utc)
def age(ts):
    t=datetime.datetime.strptime(ts[:19],'%Y-%m-%dT%H:%M:%S').replace(tzinfo=datetime.timezone.utc); return round((now-t).total_seconds()/3600,1)
triv=re.compile(r'^\W*(deen|app|seen|dua|learn|guide|ameen|amin|masha\s*allah|mashallah|subhan\s*allah|alhamdulillah|allahu\s*akbar)?\W*$',re.I)
own={'hayattime.app'}
OWN_FB='738913292646016'   # our own Page: its automatic replies are not spam and Meta refuses to hide them
AUTO={'just messaged you','sent! check your dms','on its way, check your inbox'}
def ours(c): return (c.get('from') or {}).get('id')==OWN_FB or (c.get('message') or '').strip().lower().rstrip('.!') in AUTO
d=json.load(open('comments.json')); out=[]
for m in d['instagram']:
    for c in m['comments']:
        if 'error' in c or c.get('username') in own: continue
        reps=[r for r in (c.get('replies') or {}).get('data',[]) if r.get('username') not in own]
        for x,par in [(c,None)]+[(r,c) for r in reps]:
            if x.get('hidden') or triv.match(x.get('text') or ''): continue
            it={'net':'ig','id':x['id'],'likes':x.get('like_count',0),'age_h':age(x['timestamp']),'text':x.get('text'),'post':m['hook'][:70]}
            if par: it['reply_to']=(par.get('text') or '')[:150]
            else: it['replies']=[{'likes':r.get('like_count',0),'text':(r.get('text') or '')[:150]} for r in reps if not r.get('hidden')]
            out.append(it)
seen=set()
for p in d['facebook']:
    for c in p['comments']:
        if c.get('id') in seen or c.get('is_hidden') or ours(c) or triv.match(c.get('message') or ''): continue
        seen.add(c['id']); out.append({'net':'fb','id':c['id'],'likes':c.get('like_count',0),'age_h':age(c['created_time']),'text':c.get('message'),'post':p['hook'][:70]})
import os
keep=set(open(os.environ['KEEP_FILE']).read().split()) if os.path.exists(os.environ['KEEP_FILE']) else set()
out=[x for x in out if x['id'] not in keep]
print(json.dumps(out,ensure_ascii=False,indent=0))
PY
rm -f comments.json
