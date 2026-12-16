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
- B-Roll library: built on `dev`, NOT live (relevance open). Openverse answers
  anonymously (checked 2026-12-15):
  `https://api.openverse.org/v1/images/?q=<words>&license_type=commercial&page_size=5`
  returns CC images with `url`, `creator`, `license` and `foreign_landing_url`.
  Limits are 100/min and 1000/day per anonymous client. What exists: a phrase is
  taken from the transcript, translated to English with the offline translator
  when it is not English, one image is fetched, and it is overlaid full-frame
  (blurred fill behind, no black bars) for 2 s at the first cut, with the credit
  written into the job report. Proven by reading the output frames. What is
  missing: the image does not reliably match what is being said, and the overlay
  is drawn over the captions. Audio has the same API at `/v1/audio/` for the
  sound-effect side.
- Sound effects library / automatic SFX: Openverse `/v1/audio/` is the keyless
  route; freesound and Pixabay both need a key. Place one effect per cut, not on
  beats (see the beat-flash note above).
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

1. Split screen (needs a second source; pure ffmpeg).
2. Beat-driven Flash and automatic SFX (one beat detector unlocks both).
3. Pop Out via segmentation (biggest visual payoff for reels).
4. Templates and the command grammar (makes the page feel like a tool, not a form).
