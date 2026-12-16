# EditFast feature coverage

EditFast (editfast.shop) is a Premiere Pro panel with 37 tools. This file maps
every tool it names to what this project has, honestly: LIVE means built and
proven by reading output frames or measuring; MISSING lists the free route that
was identified for it; N/A means it only makes sense inside a Premiere timeline
and has no equivalent on a phone upload page.

Source list: https://editfast.shop/en/ (read 2026-12-15).

## Live (built and proven)

| EditFast tool | What we do | How it is proven |
| --- | --- | --- |
| Smart cut | silence removal, cut strength, filler words (امم/مم) | output frames + timing |
| Captions | Arabic word-timed captions, Pillow + raqm, active word highlighted | frames |
| Captions (English line) | `translate: true`, Argos offline, English line under the Arabic | frames |
| Auto zoom | jump-cut punch-in, plus face-tracking reframe (`reframe`) | frames |
| Speed Ramp (basic) | constant `speed` 1 / 1.25 / 1.5, pitch preserved | 20.1 s -> 13.4 s measured |
| Stabilise | ffmpeg vidstab two-pass | 90% jitter reduction measured |
| Sounds (partial) | generated music bed, sidechain-ducked | A/B: speech mean -17.4 -> -17.3 dB, p5 32 -> 40 |
| Remove background (partial) | `bg=blur` background replacement, person sharp | frames |
| Split Screen (partial) | `parts=N` splits one upload into N shorts | frames + multi-result page |
| Thumbnail | caption thumbnail per output | frames |
| B-Roll | `broll: true` + `broll_q` (the subject the user types); one CC photo over the first cut for 2 s, credit on the output file | frame read: a Cairo courtyard under the caption bar |
| Sound effects | `sfx: true`; one whoosh per cut from the same keyless index | A/B on identical options, plus a silent-source run |

## Missing, with the free route identified

- Split screen (real grid of clips): ffmpeg `xstack`/`hstack`.
- Beat-synced flash: deliberately not built. The music bed is a quiet pad with a
  pulse every 0.5 s, so "on the beat" would mean a flash twice a second, which
  looks like a strobe on a talking-head short. A flash on every cut is live
  (`flash: true`) and is the honest version of the same idea for this content.
- Wave / ripple / shock: ffmpeg `displace` with a generated displacement map.
- Pixel: LIVE as a mosaic background (`bg=pixel`), person kept sharp.
- Text stretch / 3D shapes / animated titles: render text per frame with Pillow
  (the caption pipeline already draws Arabic correctly) and overlay.
- Pop Out: LIVE (`popout: true`) with MediaPipe segmentation and a drawn card.
- Output format: LIVE. `format: vertical | square | original` sets the final
  canvas; the designed 1080x1920 frame is fitted inside it with a blurred fill
  behind, so captions are never cropped or squashed. Proven with `square`:
  output is 1080x1080 and the caption bar is fully visible (frame read).

- Face retouch: approximate skin smoothing with a bilateral filter
  (`ffmpeg -vf bilateral` or OpenCV), not a true retouch.
- B-Roll library: LIVE. `broll: true` with `broll_q` set to the subject the
  user typed; the search is Openverse (anonymous, keyless, 100/min, 1000/day),
  and a non-English subject is translated to English first because the index only
  matches English. With no subject the pipeline falls back to a two-word phrase
  from the transcript, which is a coin flip on relevance: name the subject.
  Honest limits: one photo, at the first cut, for 2 s, still (no Ken-Burns); the
  credit is written into the report and onto the output file's description, never
  burned into the frame.
- Sound effects: LIVE. `sfx: true` places a whoosh on each cut from Openverse
  `/v1/audio/` (keyless). One per cut, never closer than 1.2 s, at most eight, so
  a fast-cut clip cannot turn into a machine gun.
- Speed ramp: LIVE (`ramp: true`), five slices, captions stay in sync.
- Trip on a map: static OSM map tiles + ffmpeg overlay of a moving marker.
- AI Studio Voice (TTS): Piper or Coqui TTS, both free and CPU-capable.
- Liquid glass / 3D carousel / motion presets: overlays drawn with Pillow or
  ffmpeg filters; approximations, not the Premiere look.
- Templates: LIVE as four quick presets on the page.
- EditFast AI (plain-English "edit this"): ruled out as a real language model
  on free CPU, but a small command grammar ("cut the silences", "make it 30 s",
  "add music", "make it 9:16") could be parsed for free and mapped to the
  existing options. Not built.

## Not applicable on a phone upload page

Multicam, tracking data, markers and search, project cleanup, "Your Library",
Premiere timeline surgery. These act on a Premiere project; there is no project
here, only an upload and an output. Do not fake them.

## Order I would build the missing ones

1. Voice-over (AI Studio Voice): Piper TTS is free and runs on CPU; the Arabic
   voice ar_JO-kareem-medium synthesises in about a second and the model is
   63 MB, downloaded once per job. Reads MSA, not Egyptian dialect.
2. Split screen (needs a second source; pure ffmpeg).
3. Wave / ripple / shock (ffmpeg `displace` with a generated map).
4. Trip on a map (static OSM tiles + a moving marker overlay).
