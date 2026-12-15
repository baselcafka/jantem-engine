# jantem-engine (private)

The processing half of جانتم: one video in, one edited video out, free only.

Triggered by the poller in `baselcafka/jantem` (public app repo) every few minutes,
or by hand with a Drive file id.

Pipeline: audio denoise (rnnoise + speechnorm + loudnorm) -> local whisper ->
silence/repeat cut decisions -> single-pass trim+concat encode -> auto grade ->
burned Arabic subtitles -> thumbnail -> upload to the Drive outbox.

Secrets (repo settings): GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET,
GOOGLE_REFRESH_TOKEN, INBOX_FOLDER_ID, OUT_FOLDER_ID, STATUS_TOKEN.
