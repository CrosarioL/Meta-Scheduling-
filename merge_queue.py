"""Merge this run's queue changes onto the latest remote queue.json (used when a push is rejected).
Posting fields from our copy win; everything else (e.g. TikTok marks written meanwhile) is kept from the remote."""
import json, sys
ours, theirs = json.load(open(sys.argv[1])), json.load(open('queue.json'))
POST_FIELDS = ('status', 'posted_at', 'results', 'retries', 'trial_status', 'trial_posted_at', 'trial_results')
mine = {e['file']: e for e in ours}
for e in theirs:
    o = mine.get(e['file'])
    if o:
        for k in POST_FIELDS:
            if k in o:
                e[k] = o[k]
json.dump(theirs, open('queue.json', 'w'), indent=1, ensure_ascii=False)
