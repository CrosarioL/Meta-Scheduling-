# Posting system (read before touching anything)

This repo posts videos automatically: GitHub Actions runs `post.py` at 11:47, 16:47 and 20:47 (UTC). Each run posts ONE video from `queue.json`:
1. Instagram reel (the CTA comment is added about 15 minutes later)
2. Instagram trial reel of the PREVIOUS video, a few hours after its main reel, using its own altered copy `videos/trial_<name>.mp4` (3% zoom, slight colour shift, near-silent noise, fresh encode; made automatically by `make_trial.py` when videos are queued). Posting the identical file minutes after the main reel got flagged as "similar content" with 0 views, so never post the same file as both.
3. ONE Facebook Page post (never two)
4. TikTok (optional, `tiktok.py`): runs only when `brand.json` has `"tiktok"` and the `TIKTOK_*` secrets exist; a TikTok failure never blocks Instagram/Facebook.

Scheduling: GitHub runs this account's scheduled workflows hours late or not at all, so `clock.yml` keeps its own time: it waits until each posting time and wakes `post.yml` (a `tick`), then starts its own next run before GitHub's 6-hour job limit (its cron only restarts it if the chain breaks). `post.yml` also wakes every 20 minutes as a backup. `slot.py` lets only the first wake-up after each posting time post (`last_slot.txt` records the last handled time). Manual runs always post.

Brand settings live in `brand.json`. The Meta token is the `META_TOKEN` repository secret; never put a token in any file or commit.

## Queuing videos from Google Drive (easiest)
Write `batch.txt` (blocks separated by a line `---`): Drive link on the first line, then the Instagram caption, then optionally `COMMENT: ...`, then optionally `FB:` followed by a separate Facebook caption (last in the block).
Run `python3 queue_from_drive.py batch.txt`, then `git add videos queue.json && git commit -m "Queue <idea>" && git push`.
Facebook posts automatically get `fb_link_line` from `brand.json` as the FIRST line of the caption (product link). A queue entry may also have its own `fb_caption` (used on Facebook instead of `caption`).

## Queuing a new batch (one idea, 3 versions)
1. Write `batch.json`: `[{"file": "/abs/path/v1.mp4", "caption": "...", "comment": "Comment APP ..."}, ...]`
2. `python3 add_videos.py batch.json`. It copies the files into `videos/`, puts them ahead of older videos, and refuses exact duplicate files or repeated captions.
3. `git add videos queue.json && git commit -m "Queue <idea name>" && git push`

## Rules
- Every version must be a real variation (different hook, pixels, CTA or body), never the same file re-uploaded.
- Do not add a second Facebook post, and do not post anything by hand with the API; let the schedule do it.
- Do not change the trial logic in `post.py` (trials use the public video link; the repo must stay public for that).
- Videos must be under 95 MB.

## TikTok
- Until TikTok approves the app, `tiktok.mode` is `draft`: each video lands in the TikTok inbox (notification) and you finish the post in the app, where it can go public. Direct posting from an unaudited app only works for private accounts (error `unaudited_client_can_only_post_to_private_accounts`).
- Same TikTok developer app as Stack Science ("Tiktok Scheduler"), its own sign-in: run `python3 tiktok_auth.py CrosarioL/Meta-Scheduling-` in your own Terminal (saves `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN` as repository secrets; lasts 365 days). Never put these in a file or chat.
- `brand.json` `tiktok.privacy` must stay `SELF_ONLY` until TikTok approves the app, then `PUBLIC_TO_EVERYONE`.
- TikTok has no comment-to-DM, so the "Comment APP/YES ..." part of the caption is swapped for `tiktok.cta` (link in bio). A queue entry may set its own `tiktok_caption`.

## Posting HQ (dashboard)
- `stats.yml` runs `stats.py` (read-only) after every post and every 6 hours and commits `stats.json`: Instagram/trial/Facebook numbers, thumbnails, queue, idea + format per video.
- When queuing, add every new file to `content_map.json` as `{"file.mp4": {"idea": "...", "format": "..."}}` so the dashboard can rank ideas (average across versions) and formats. Reuse existing format names.
- The dashboard is the Claude artifact "Posting HQ"; a scheduled task ("Sync Posting HQ", every 3 hours while the Claude app is open) copies stats.json into it via `~/.posting-hq/build_docs.py`. New brands go in that script's ACCOUNTS list.
