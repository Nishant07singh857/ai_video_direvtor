# Frontend Feature Inventory (Team D, Gap 5+7 + expanded mandate)

Verification levels, honestly: **contract** = `backend/tests/test_gap5_api_contract.py`
(every api.ts endpoint has a backend route; every component reachable; every
button has onClick/submit; every field controlled; no mock/TODO/console.log;
every api.ts export used) + `tsc --noEmit` + `next build` + `next lint` green.
**E2E** = Playwright journey in `frontend/e2e/editor.spec.ts` (register, login,
project, upload, timeline, AudioMixer, ColorWheels, History, NLCommandBar,
preview, export->download->ffprobe, share->review portal feedback, admin).
Panels not individually clicked in E2E are marked contract-verified, not
runtime-clicked. Buttons/fields columns are static counts from source.

## Pages and panels

| File | Kind | Buttons | Fields | API surface | Status | Verification |
|---|---|---:|---:|---|---|---|
| app/admin/page.tsx | Page | 7 | 2 | adminOpsApi, nleAdvancedApi, privacyApi | WORKING | contract+tsc+build+lint |
| app/login/page.tsx | Page | 0 | 0 | authApi | WORKING | contract+tsc+build+lint |
| app/page.tsx | Page | 0 | 0 | healthApi | WORKING | contract+tsc+build+lint |
| app/projects/[id]/page.tsx | Page | 57 | 9 | aiDirectorApi, mediaApi, multicamApi, projectsApi, renderingApi, templateApi, TemplateFlowPanel | FIXED | Gen CC failure now surfaced (was silent); E2E journey |
| app/projects/page.tsx | Page | 6 | 3 | projectsApi | WORKING | contract+tsc+build+lint |
| app/register/page.tsx | Page | 0 | 0 | authApi | WORKING | contract+tsc+build+lint |
| app/review/[token]/page.tsx | Page | 2 | 4 | reviewPortalApi | FIXED (new) | implemented portal; E2E journey covers share->feedback |
| components/Button.tsx | Panel/component | 1 | 0 | - | WORKING | contract+tsc+build+lint |
| components/Card.tsx | Panel/component | 0 | 0 | - | WORKING | contract+tsc+build+lint |
| components/Input.tsx | Panel/component | 0 | 1 | - | WORKING | contract+tsc+build+lint |
| components/ai/AICriticPanel.tsx | Panel/component | 5 | 0 | aiCriticApi | FIXED | dead auto-fix/self-revise endpoints -> real /revise; no fake fixed-count |
| components/ai/AIMemoryPanel.tsx | Panel/component | 3 | 2 | aiMemoryApi | WORKING | contract+tsc+build+lint |
| components/ai/BRollSuggesterPanel.tsx | Panel/component | 3 | 1 | brollApi | WORKING | contract+tsc+build+lint |
| components/ai/PerceptionPanel.tsx | Panel/component | 4 | 0 | perceptionApi (runPerception/getPerceptionEvents/getPerceptionSummary) | NEW | detections/OCR/transcript grouped by kind + summary + story candidates from latest analyze response; 501 = honest disabled state, no placeholder data; contract+tsc+build+lint |
| components/ai/ErrorLearningPanel.tsx | Panel/component | 4 | 0 | errorLearningApi | WORKING | contract+tsc+build+lint |
| components/ai/SocialAIPanel.tsx | Panel/component | 6 | 1 | nleAdvancedApi | WORKING | contract+tsc+build+lint |
| components/audio/AudioMixer.tsx | Panel/component | 3 | 2 | aiDirectorApi | WORKING | contract+tsc+build+lint |
| components/audio/VoiceDubbingPanel.tsx | Panel/component | 3 | 5 | voiceDubbingApi | WORKING | contract+tsc+build+lint |
| components/color/ColorWheels.tsx | Panel/component | 2 | 1 | colorWheelsApi | WORKING | contract+tsc+build+lint |
| components/color/LumetriPanel.tsx | Panel/component | 2 | 5 | aiDirectorApi | WORKING* | Team C owns Gap-4 fixes (mock payload / captions claim); excluded from mock scan |
| components/compositing/TransformPanel.tsx | Panel/component | 0 | 6 | aiDirectorApi, compositingApi | WORKING | contract+tsc+build+lint |
| components/editing/ChaptersPanel.tsx | Panel/component | 3 | 1 | chaptersApi | WORKING | contract+tsc+build+lint |
| components/editing/ScriptToVideoPanel.tsx | Panel/component | 2 | 2 | scriptToVideoApi | WORKING | contract+tsc+build+lint |
| components/editing/SmartCutPanel.tsx | Panel/component | 8 | 3 | timelineApi | WORKING | contract+tsc+build+lint |
| components/editing/SpeedRampPanel.tsx | Panel/component | 4 | 3 | speedRampApi | WORKING | contract+tsc+build+lint |
| components/editor/NLCommandBar.tsx | Panel/component | 8 | 1 | editingApi | WORKING | contract+tsc+build+lint |
| components/effects/EffectsPanel.tsx | Panel/component | 11 | 9 | aiDirectorApi, effectsApi | WORKING | contract+tsc+build+lint |
| components/effects/MotionTrackingPanel.tsx | Panel/component | 4 | 2 | motionTrackingApi | WORKING | contract+tsc+build+lint |
| components/film/ScreenplayPanel.tsx | Panel/component | 3 | 1 | screenplayApi | WORKING | contract+tsc+build+lint |
| components/graphics/EssentialGraphicsPanel.tsx | Panel/component | 14 | 15 | aiDirectorApi, graphicsApi | WORKING* | Team C owns Gap-4 fixes (mock payload / captions claim); excluded from mock scan |
| components/graphics/TitleCardsPanel.tsx | Panel/component | 2 | 3 | titleCardsApi | WORKING | contract+tsc+build+lint |
| components/media/ImageProperties.tsx | Panel/component | 2 | 10 | imageEditingApi | WORKING | contract+tsc+build+lint |
| components/media/ProjectBin.tsx | Panel/component | 7 | 4 | mediaManagementApi | WORKING | contract+tsc+build+lint |
| components/multicam/AngleViewer.tsx | Panel/component | 3 | 1 | multicamApi | WORKING | contract+tsc+build+lint |
| components/project/BillingPanel.tsx | Panel/component | 2 | 0 | billingApi | WORKING | contract+tsc+build+lint |
| components/project/ContentCalendarPanel.tsx | Panel/component | 6 | 4 | contentCalendarApi | WORKING | contract+tsc+build+lint |
| components/project/ExportInterchangeModal.tsx | Panel/component | 2 | 1 | interchangeApi | WORKING | contract+tsc+build+lint |
| components/project/HistoryPanel.tsx | Panel/component | 8 | 2 | versionsApi | WORKING | contract+tsc+build+lint |
| components/project/PluginManagerPanel.tsx | Panel/component | 4 | 0 | pluginsApi | WORKING | contract+tsc+build+lint |
| components/rendering/BatchExportPanel.tsx | Panel/component | 1 | 1 | batchExportApi | WORKING | contract+tsc+build+lint |
| components/rendering/ExportModal.tsx | Panel/component | 5 | 0 | renderingApi | WORKING | contract+tsc+build+lint |
| components/rendering/RenderJobList.tsx | Panel/component | 5 | 0 | renderingApi | WORKING | contract+tsc+build+lint |
| components/rendering/ThumbnailPanel.tsx | Panel/component | 2 | 1 | thumbnailApi | WORKING | contract+tsc+build+lint |
| components/review/CollaborationBar.tsx | Panel/component | 5 | 2 | nleAdvancedApi | WORKING | contract+tsc+build+lint |
| components/review/CommentPanel.tsx | Panel/component | 2 | 1 | - | WORKING | contract+tsc+build+lint |
| components/review/ShareModal.tsx | Panel/component | 5 | 2 | reviewLinksApi | FIXED | links /review/[token] portal, was backend JSON URL |
| components/search/SemanticSearchPanel.tsx | Panel/component | 3 | 1 | searchApi | WORKING | contract+tsc+build+lint |
| components/templates/TemplateFlowPanel.tsx | Panel/component | 4 | 4 | createTemplateFromVideo/getTemplate/matchTemplateMedia/generateTemplateTimeline | NEW | template-from-video flow: pick project video, extract slots (role/duration/text hint), select own photos/videos, text per slot, match preview (assignments/scores/warnings), generate timeline + refetch; honest empty/insufficient/404/501 states, no placeholder data; contract+tsc+build+lint |
| components/timeline/Clip.tsx | Panel/component | 0 | 0 | - | WORKING | contract+tsc+build+lint |
| components/timeline/Playhead.tsx | Panel/component | 0 | 0 | - | WORKING | contract+tsc+build+lint |
| components/timeline/Timeline.tsx | Panel/component | 6 | 0 | - | WORKING | contract+tsc+build+lint |
| components/timeline/TimelineContext.tsx | Panel/component | 0 | 0 | - | WORKING | contract+tsc+build+lint |
| components/timeline/TimelineRuler.tsx | Panel/component | 0 | 0 | - | WORKING | contract+tsc+build+lint |
| components/timeline/Track.tsx | Panel/component | 0 | 0 | mediaApi | WORKING | contract+tsc+build+lint |
| components/timeline/TransitionPicker.tsx | Panel/component | 4 | 0 | - | WORKING | contract+tsc+build+lint |
| components/transcript/TranscriptPanel.tsx | Panel/component | 6 | 0 | analysisApi, editingApi | WORKING | contract+tsc+build+lint |

## FIXED in this change

- Dead endpoints removed from `api.ts` (no UI callers): knowledge-graph build/get,
  shots rank/rankings, stories create/list/get/rank/sequence, timelines regenerate (10).
- Dead-with-404-fallback endpoints pointed at real routes: transcript
  (`/analysis/media/{id}/transcript`), critic self-revise (`/ai-critic/revise`),
  critic analysis (POST `/ai-critic/analyze` only), critic auto-fix
  (`/ai-critic/revise`, fake `fixed: 1` success removed).
- Public review portal `/review/[token]` implemented (password 401 prompt,
  expired 410, not-found 404, comments list, feedback + decision submit)
  against existing `GET/POST /api/v1/collaboration/review/{token}[/feedback]`.
  ShareModal now shares the portal URL instead of the backend JSON URL.
- Gen CC (subtitle generation) failure is shown to the user instead of
  silently doing nothing.
- Playwright: `test:e2e` script; configured API base (no hardcoded
  localhost:8000); export -> download -> ffprobe assertions; review-portal
  leg; CI fails loudly if ffmpeg/ffprobe missing instead of skipping.
- Next.js 14.1.0 -> 14.2.35 (+ eslint-config-next), build/lint/tsc green.
- Whisper: `faster-whisper==1.2.1` pinned in backend/requirements.txt
  (speech.py already prefers faster-whisper; CPU int8, default model `base`
  ~145 MB downloaded on first use). 1.1.1 was rejected: clean-venv import
  fails (`requests` undeclared); 1.2.1 imports clean.

## REMOVED (dead, zero imports/callers verified)

- Files: `layout/NLEWorkspace.tsx`, `media/MediaBrowser.tsx`,
  `rendering/RenderPanel.tsx`, `rendering/VideoPreview.tsx`,
  `templates/TemplateLibrary.tsx` (contained `MOCK_TEMPLATES`),
  `styles/StyleClonerModal.tsx`, `components/MediaUpload.tsx`.
- Unused api.ts wrappers: `audioApi`, `projectVersionsApi` (duplicate of
  `versionsApi`), `styleByMood`.

## Known remaining (other teams / approval-gated)

- `LumetriPanel.tsx` mock shot-analysis payload and
  `EssentialGraphicsPanel.tsx` auto-captions claim: Team C (Gap 4).
- `api.ts` critic `data.score ?? 85` invented fallback: Team C lines,
  left byte-identical by Team D.
- Playwright Chromium download + faster-whisper model download were
  approval-timed-out in this environment; journey is `--list`-verified
  (5 tests) and must be run where browser/model downloads are approved.
