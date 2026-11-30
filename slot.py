"""Decides whether this workflow run should post (used by post.yml).

GitHub often runs scheduled workflows late or skips them, so post.yml wakes up every 20 minutes
and this script lets only the FIRST run after each posting time (SLOTS, in UTC) go ahead.
last_slot.txt remembers the last posting time that was handled, so each time posts once at most.
A manual run (FORCE=true) always goes ahead."""
import datetime, os, sys

now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
slots = []
for day in (0, 1):
    base = now - datetime.timedelta(days=day)
    for s in os.environ['SLOTS'].split(','):
        h, m = map(int, s.strip().split(':'))
        t = base.replace(hour=h, minute=m, second=0, microsecond=0)
        if t <= now:
            slots.append(t)
cur = max(slots).strftime('%Y-%m-%dT%H:%M')
path = sys.argv[1] if len(sys.argv) > 1 else 'last_slot.txt'
last = open(path).read().strip() if os.path.exists(path) else ''
due = os.environ.get('FORCE') == 'true' or cur != last
print(f'posting time {cur} UTC, last handled {last or "none"}:', 'POSTING' if due else 'already handled, nothing to do')
with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a') as f:
    f.write(f'due={str(due).lower()}\nslot={cur}\n')
