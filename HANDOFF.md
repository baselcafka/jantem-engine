# Handoff — Montage (the EditFast-style app)

Written for whoever picks this up next. Read this before changing anything: one
of the addresses below is in a real user's hands.

## What this is

A phone-first web app that takes one uploaded video and returns a finished
vertical short: hook title, word-by-word Arabic captions, silence cutting,
audio cleanup, optional background replacement, face-tracking reframe, speed
change, stabilisation, and a thumbnail. All processing happens on GitHub
Actions runners, not on the phone. Nothing is paid: ffmpeg, faster-whisper,
MediaPipe, Pillow.

The user is Basel Roby (phone-only, Egyptian Arabic). He uses it now.

## Where everything lives

| Thing | Address |
| --- | --- |
| Live app (in use) | https://baselcafka.github.io/montage/ |
| Live app repo | `baselcafka/montage` (GitHub Pages from `main`) |
| Staging copy of the app | https://baselcafka.github.io/montage-preview/ (`baselcafka/montage-preview`) |
| Engine (pipeline) | `baselcafka/jantem-engine`, `main` = live, `dev` = testing |
| Drive inbox | folder "جانتم - داخل" in his Drive, id in the repo secret `INBOX_FOLDER_ID` |
| Drive outbox | folder "جانتم - خارج" in his Drive, id in the repo secret `OUT_FOLDER_ID` |
| Status file | `jantem-status.json`, written into the outbox folder (look it up by name) |

Folder and file ids are deliberately not written in this public file. Get them
from the repo secrets (Settings -> Secrets -> Actions) or by listing his Drive by
name with the OAuth token. The page itself carries the two folder ids in
`app.js`, because a static page has to name the folders it talks to; that is only
safe while both folders stay private to him (checked 2026-12-15: both folders
and the status file are owner-only, not link-shared). Never make them
link-shareable, and never paste ids into public docs again.

The engine repo keeps its old name (`jantem`) for history. The product name is
مونتاج / MONTAGE. Nothing user-facing says jantem, and the old `/jantem/` site
is deliberately unpublished (404).

## The rule that matters most

The live page and engine `main` are in use. Do not test there.

- Page changes: edit, push to `montage-preview`, read it at 390x844 in the
  cloud browser, then copy the same files to `montage`.
- Engine changes: push to `dev`, dispatch `process.yml` with `ref: dev` and a
  real file id, read the output frames, then push the same tree to `main`.

## How a job flows

1. The page asks Google for a Drive token (Identity Services popup, no redirect
   URI), uploads the file into the inbox, and writes the job options into the
   file's **description** as `jantem:{"mode":"short",...}`.
2. `watch.yml` (workflow id `455337375`) is one long-lived run that polls the
   inbox and, for each new file, **dispatches a fresh `process.yml` run** with
   that file id. Fresh worker per job = the job always runs the latest code.
3. `process.yml` runs `python -m jantem.job`: download → optional stages
   (stabilise, speed, reframe, background) → `short.py` (audio, ASR, cuts,
   captions, motion, render, thumbnail) → upload to the outbox → update the
   status file.
4. The page polls the status file and shows the result (or the list of shorts).

Options the engine honours today (all optional):
`mode` (short), `max_seconds`, `parts`, `asr` (tiny/base/small/medium/large-v3),
`fillers`, `clean`, `audio_strength`, `palette`, `motion`, `thumb_text`,
`bg` (blur/dark/ink/sand), `reframe`, `speed` (0.5–2.0), `stabilise`,
`music`, `translate`, `flash`, `popout`, `ramp`, `format` (vertical/square/
original), `broll` + `broll_q` (the subject the user types), `sfx`.

## What is proven, and how

Each of these was verified by reading real output frames (or measuring), not by
trusting the log:

- Hook title = the headline the user typed (not words picked from ASR).
- Word-by-word Arabic captions, joined letters, active word in gold.
- Silence cutting, audio cleanup, thumbnail with caption.
- Background replacement (`bg=blur`): person sharp, room softened; when nobody
  is in shot the whole frame softens.
- Face-tracking reframe (`reframe=true`): crop window follows the face.
- Shorts split (`parts=N`): several outputs per upload, transcript computed
  once and cached; the page lists each short with its own download link.
- Speed (`speed=1.5`): 20.1 s source → 13.4 s output, pitch preserved, captions
  still aligned.
- Stabilise: measured on a deliberately shaky clip, mean inter-frame movement
  10.8 px → 1.0 px (90% of the shake removed), render clean.
- Music bed (`music: true`): a generated pad under the speech, ducked by a
  sidechain. Measured as a clean A/B, same clip and same settings, only the
  music flag changed: speech level unchanged (mean −17.4 → −17.3 dB) and the
  quietest half-second windows rose (min 23.6 → 33.4, 5th percentile 32 → 40),
  which is the bed filling the gaps.
- English line under the Arabic (`translate: true`): a second line is drawn in
  the same caption bar, translated offline with Argos Translate. Verified by
  reading frames of a real job: Arabic line on top, English underneath, inside
  the bar and readable. Honest limit: Argos gives the gist of Egyptian dialect,
  not a polished translation, and the first job that uses it downloads the
  model (~1 min), after which it is cached.
- Per-short preview images on the multi-result page: each short row shows a
  frame from that short's own video (Drive's per-file thumbnail, fetched with
  the page's token). Verified by rendering a two-short result in the staging
  page and reading the screenshot at 390 px; if the fetch fails the row falls
  back to the old look.
- Mosaic background (`bg=pixel`): the person stays sharp, everything else
  becomes coarse blocks. Proven by putting a colour-bar pattern in the empty
  part of a real talking clip and reading the output frame: the bars are
  blocky, the face and shirt are not. The first attempt looked like a no-op
  because the test clip's background was a plain wall, which mosaics into
  itself; use a detailed background when you test this again.
- Flash on cuts (`flash: true`): a white flash (about 3 frames) at every cut
  the silence remover makes. Proven by building a clip with a silent black gap,
  rendering with the flag, and scanning frames: the frames at the cut are
  near-white (mean 216) while every other frame tops out at 141.
  Trap: the short-mode path in job.py builds its own argument list (`common`);
  a flag added to the other `argv` list never reaches short.py. Add new options
  to `common` and to short.py's argparse, or they are silently ignored.
- Pop Out (`popout: true`): the video sits in a rounded card with a gold
  border on a drawn dark gradient, and the person's head is drawn above the
  card's top edge. Same MediaPipe mask as the background work, composited at
  full width down to the card's bottom so the face is never clipped by the
  card's sides. Proven by reading frames of a real render at 2 s and 6 s.
- Quick presets on the page: ريلز سريع / ستوري هادي / بوب أوت / بيكسل. One tap
  sets parts, length, speed, flash, music, translation, pop out, pixel and the
  speed ramp together, and clears the ones the preset does not want.
- Speed ramp (`ramp: true`): five slices at 1.0 / 1.18 / 1.42 / 1.18 / 1.0 with
  atempo, applied before transcription so captions stay in sync. Measured on a
  19.8 s clip: the ramped source came out at 17.5 s, exactly the sum of the
  slices. Trap: ffmpeg's concat wants the streams interleaved (v0,a0,v1,a1…);
  all-video-then-all-audio fails with "Media type mismatch".
- Output format (`format: vertical | square | original`): the frame is designed
  at 1080x1920 and then fitted into the requested canvas with a blurred fill,
  so the caption layout is never cropped or squashed. Trap: the first attempt
  scaled the caption track into the shorter frame and the bar was cut off, and
  the option itself was dead for hours because it was added to the unused
  argument list in job.py. Add short-mode options to `common`.
- Length can overshoot: `max_seconds` picks the window, but the cut plan then
  extends to the end of the sentence, so a 10 s request can come out at 11.5 s.
  That is intentional (it keeps the sentence whole), worth knowing before
  calling it a bug.
  Known limit: when the person fills the frame the card is only visible at its
  corners and border, which is expected.
- One-line command box on the page: an Arabic or English sentence ("موسيقى
  و٣ مقاطع و٤٥ ثانية واسرع") is parsed into the existing options, and the page
  shows what it understood before the upload. It only sets options; it never
  uploads. Verified on staging and live at 390 px. Length snaps up to the
  nearest offered value (30/60/90).

## Notes on the music bed

An earlier comparison against a different render made the music version look
quieter. That was a bad A/B: the two renders had different cuts. The valid test
is two jobs with identical options that differ only in `music`. When you touch
the mix, redo it that way.

## Still missing

See **COVERAGE.md** in this repo for the full map of EditFast's 37 tools:
what is live and proven, what is missing with the free route identified, and what
only makes sense inside a Premiere timeline (do not fake those).

- The plain-English "edit this" agent that EditFast advertises has no honest
  free CPU route; it was ruled out and the user was told.


## The watcher stall (fixed) and the safety net

The watcher stopped dispatching at 21:18 and looked healthy: the run stayed
in_progress while every poll threw `NameError: STALE_QUEUE_SECONDS is not
defined`, was caught by the loop, and slept. Fixed on main (c5cbaeebc3) by
defining the constant again (15-minute stale-queue window).

There is now a second path: `.github/workflows/poll.yml` (`jantem/poll.py`),
cron every 15 minutes plus manual dispatch. It does ONE pass and processes a
waiting file in-process, sharing the `jantem-process` concurrency group with the
worker so the two can never overlap. GitHub throttles crons on this repo, so
treat it as a backstop, not a schedule. Proved by dispatching it by hand: it
picked up a waiting upload and the status went to `processing`.

Still to do: a heartbeat log line on every poll, so a silent stall can never
hide again.


### Watcher: fixed twice, now working

Two bugs of the same kind stopped the loop, both in `jantem/watch.py`, both a
name that no longer existed, both swallowed by a broad `except`:

1. `STALE_QUEUE_SECONDS` was undefined, so every inbox check raised, the loop
   slept, and the watcher looked alive while dispatching nothing (c5cbaeebc3).
2. `PROCESS_WORKFLOW` was undefined, so every dispatch attempt raised, and the
   watcher fell back to running the job inside itself, where those jobs hang
   (626c7bbbb3).

Both are defined again. A one-off diagnostic (`jantem/diag.py`, workflow
`diag.yml`) proved both tokens can reach the API and are allowed to dispatch, so
the tokens were never the problem.

Proof after the fix: an upload was found by the watcher on its own, a worker run
was dispatched, and it finished with a real short, captions and a thumbnail, with
nobody touching anything.

Safety rails added since:

- In-process jobs run as a child process with a hard timeout
  (`JANTEM_JOB_TIMEOUT`, default 1500 s). On a timeout or a non-zero exit the
  status is written as `state: error` with a reason, and the file is marked
  `jantem_state: error`, so the app shows a problem instead of "processing"
  forever.
- `poll.yml` (every 15 min, also dispatchable by hand) is the second path. It
  now dispatches a worker rather than running the job itself, and falls back to
  the in-process path only if dispatch fails.
- A stuck in-process run holds the `jantem-process` concurrency group, which
  makes later dispatches queue and then cancel each other. If jobs look stuck,
  check for an in-progress poll or watch run and cancel it.

Still worth doing: delete the in-process fallback entirely, so a dispatch failure
can never become a silent hang.


### The queue could deadlock itself (fixed 02:50)

Three separate things, all needed:

1. Head-of-line blocking: a file that could not be started stayed at the front of
   the queue and was handed to a worker every poll; each hand-off cancelled the
   previous queued run, so nothing ever started. Files now carry `jantem_n`
   (attempts) and are skipped after `MAX_TRIES` (3), and a `jantem_q` stamp stops
   a queued file being re-handed for 15 minutes. Clean up a stuck inbox by
   marking the file's `jantem_state` as `done` or `error`.
2. The in-process fallback is gone: a job that cannot be dispatched fails loudly
   with `state: error` and a reason.
3. The concurrency group itself can deadlock (a phantom queued run holds it and
   new runs sit pending with no job attached). Renaming the group
   (`jantem-process` -> `jantem-process-2`) cleared it instantly. If runs sit
   pending with no jobs, rename the group again.

Proof: an upload at 00:51:12 was picked up by the watcher with no manual action,
a worker run started 19 s later, finished green, and the status went to done with
a real short, 90 captions and a thumbnail.


### B-roll and sound effects: live on `main` (16 Dec, ~06:40)

**B-roll.** `broll: true` plus `broll_q`, the subject the user typed. The
subject is translated to English when it is not English (the index only matches
English) and searched on Openverse without a key; one commercial-licence photo
fills the frame for 2 s over the first cut, with a blurred fill instead of black
bars, and it is drawn *before* the caption layer so the caption stays readable
on top of it. Without `broll_q` the pipeline falls back to a two-word phrase
from the transcript, which is the coin flip this feature was stuck on: relevance
is the user's job now, not the pipeline's.

Proof (run 49709137089, `c0b3537`): the user typed القاهرة, the log shows the
subject used, the free translator produced "Cairo", and the frame at 19.5 s of
the render is a Cairo courtyard under the caption bar with the active word in
gold. The cutaway ran 18.58-20.58 s, exactly the first cut of the plan.

**Sound effects.** `sfx: true` places a whoosh on each cut: Openverse
`/v1/audio/` (keyless), one effect per cut, never closer than 1.2 s, at most
eight, mixed in *after* the speech is loudnorm'd so the effect keeps its punch.
`jantem/sfx.py` writes one prepared wav, so the ffmpeg input list only grows by
one entry.

Proof: A/B on identical trims of a clip with a silent gap (local render, same
`keeps` both ways). Without sfx, 5.05-5.35 s is pure silence; with sfx the
whoosh sits exactly at the 5.22 s cut (rms 0.0576 at 5.25 s, centroid 539 Hz
rising to 1220 Hz by 5.35 s) and every other 50 ms window is within 0.0003 of
the baseline. The Actions run on the same clip reported `placed: 1` with the
credit recorded.

**Credit.** The photo credit is in the job report (`broll.credit`), in the status
entry the page reads, and on the finished Drive file's description. Never burned
into the frame.

**Traps found here.**

- `pick_window` can land on a stretch with no silence at all, so a sound-effect
test on a random clip can honestly report `placed: 0`. Use a clip with a silent
gap (gappy.mp4) when testing sfx.
- The ffmpeg input index for b-roll/music/sfx used to be computed inline in three
places. It is now one running `next_input` in `render_short`; add a new audio or
image input there and in the `cmd` list, or the mix reads the wrong stream.
- `process.yml` takes optional `options` and `status_name` inputs for testing.
  A run with `status_name` other than `jantem-status.json` writes its status to
  that Drive file and **never** touches the status branch the live page falls
  back to, so a dev test cannot show up in his app. Use it for every dev run.
## Traps hit today (do not rediscover these)

1. **Drive `appProperties` is capped at 124 bytes** (key + value). Options go in
   the file **description** as `jantem:{...}`; `appProperties` only carries
   `jantem_state` / `jantem_out`.
2. **GitHub throttles `schedule` crons on free repos** (a 5-minute cron really
   fires every 1.5–2 h). The watcher pattern (one long run that re-arms itself)
   is the working trigger.
3. **libass has no Arabic bidi/shaping** on the runner. Never burn Arabic with
   `subtitles`/`ass`. Pillow + raqm does it correctly, which is what the caption
   renderer uses.
4. **`apt-get update` can hang for the whole job.** The workflow now tries apt
   with `timeout 240` and per-request timeouts, then falls back to the static
   ffmpeg build from johnvansickle.com. Do not remove the fallback: the runner
   image does **not** ship ffmpeg, and a job without it dies with
   `FileNotFoundError: 'ffprobe'`.
5. **MediaPipe needs** `libgl1 libegl1 libglib2.0-0`; the modern API is
   `mediapipe.tasks` (`mp.solutions` is gone). Pin `mediapipe==0.10.21`.
6. **Whisper VAD collapses on noisy Arabic**: with `vad_filter=True` the medium
   model returned 3 words for 20 s of speech. VAD is off by default now
   (`JANTEM_VAD`), which is what makes captions span the clip.
7. **The Google OAuth client is locked to one redirect URI** (the old
   `/jantem/oauth.html`). That is why the app uses the Identity Services popup
   with `redirect_uri=postmessage` (origin-level) instead of a redirect flow.
8. **Stale caches will fool you**: bump `app.js?v=` in `index.html` and the
   `CACHE` name in `sw.js` when the page changes, or the browser serves the old
   build and your screenshot lies.
9. **A dead worker leaves the file marked `queued` forever.** `watch.py` now
   retries files stuck in `queued` for more than 15 minutes.
   Related: the watcher used to *wait* for each worker, so one slow or stuck job
   wedged the whole queue (it happened: a watcher sat for 85 minutes holding the
   `jantem-watch` concurrency group and uploads queued behind it). It now
   dispatches and immediately carries on watching. If new watcher runs sit in
   `pending`, look for an old `jantem-watch` run still `in_progress` and cancel
   it.
10. **Do not name a workflow step with a colon in it** (`name: x: y`). GitHub
    silently fails to parse the whole workflow file and the dispatch endpoint
    answers "Workflow does not have 'workflow_dispatch' trigger".

## Test recipe used throughout

    # upload a clip with options in the description
    python3 /tmp/up.py /tmp/clip.mp4 '{"mode":"short","asr":"small","reframe":true}'
    # run a worker for that file id (dev while testing)
    curl -X POST -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json" \
      -d '{"ref":"dev","inputs":{"file_id":"<id>"}}' \
      https://api.github.com/repos/baselcafka/jantem-engine/actions/workflows/process.yml/dispatches
    # fetch the newest outbox video and look at it
    python3 /tmp/dl2.py <file_id> /tmp/out.mp4
    ffmpeg -ss 3 -i /tmp/out.mp4 -frames:v 1 -vf scale=400:-1 /tmp/f.png

Then open the frame and actually look at it. A green job is not proof.

## Working style that has been expected here

Nothing is called working until its output frames have been read (or a number
measured). Report each shipped piece as it lands rather than batching, and say
plainly when something was broken or rolled back.
