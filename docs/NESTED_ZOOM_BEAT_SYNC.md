# Nested zoom, exact slot text, beat sync (2026-12-27)

## Photo-inside-photo (`ig-photo-inside-photo-*`)

Real masked composite, not Ken Burns: the frame contains a bordered
copy of the same photo inset at 50% (`inner_scale`), that copy
contains another at 25%, five levels deep
(`video_engine/rendering/nested_zoom.py`). The camera zooms
continuously by exactly 2x (exponential, constant perceived speed)
over the slot; at the end the inset fills the frame and its own inset
sits where the first one sat, so the next slot's first frame matches
the first frame — a seamless loop, no transition. Verified by render
test: loop-frame vs first-frame mean abs diff < 3 (mid-zoom > 15) on
a high-contrast synthetic photo. Limit: the innermost recursion level
is finite (5), so the match is near-identical, not bit-identical.

## Slot text timing

Slot text now ends exactly at the segment boundary (where the next
clip starts), in both producers (template flow, auto-editor) and the
compiler (`enable='gte(t,start)*lt(t,end)'`, explicit `end_time`).
Previously text ran through the whole xfade into the next segment and
`between()` drew old+new text together on the boundary frame.

## Beat sync with your own audio

Upload an audio file to the project (normal media upload), then:

- `POST /templates/catalog/ig-beat-sync-reel-fast/apply` with
  `audio_asset_id` (beat sync defaults on for this template), or
- `POST /templates/{id}/generate` with `audio_asset_id` +
  `beat_sync: true`, or
- auto-editor with `template_slug=ig-beat-sync-*` and the audio asset
  included in `media_asset_ids`.

Detection (`backend/app/services/beat_detection.py`): energy-flux
onset envelope + autocorrelation tempo (55–200 BPM), phase-aligned
beat grid snapped to real onsets. Internal cut boundaries snap to
the nearest beat (total duration preserved, hard cuts — an xfade
would blur the beat). Response/timeline metadata carries
`beat_sync: {bpm, beats, confidence, snap_report}`.

Honest limits: works on percussive/pulsed music; a soft pad with no
pulse returns no beats and cuts stay unsnapped (reported, not faked).
Beat times are accurate to roughly ±40 ms on click-track tests.

## Copyright

The app never fetches, copies, or bundles trending/copyrighted songs.
Beat sync only analyses audio **you uploaded** — use audio you have
the rights to use, use the built-in synthesized music beds, or add
licensed audio inside Instagram when posting (Instagram's own audio
library is licensed there; exporting that audio from elsewhere is
not).
