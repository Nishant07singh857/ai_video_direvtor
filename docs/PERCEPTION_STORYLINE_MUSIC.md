# Perception, content-aware storyline, Hindi Whisper, music beds, HF model

## Perception: ON by default, graceful when unavailable

`PERCEPTION_ENABLED=true` is the default. Perception only runs on an
explicit `POST /projects/{id}/perception/run`, through whichever route is
actually available, and degrades honestly:

| Route | Needs | Notes |
|---|---|---|
| YOLO ONNX (light, preferred) | `onnxruntime` + local `.onnx` model | Proven live 2026-12-23: yolov8n/yolov10n, 0.10–0.27 s/frame CPU, characters detected 0.65–0.87 (as COCO "teddy bear"). No torch. |
| YOLO ultralytics (heavy) | `ultralytics` (+torch, GBs) | Weights download on first explicit run. |
| OCR tesseract (default) | `tesseract` binary (+`tesseract-ocr-hin`) + `pytesseract` | Synthetic eng/hin exact in live test; stylized thumbnail text mostly unreadable. |
| OCR paddleocr/easyocr | heavy stacks | `PERCEPTION_OCR_ENGINE=paddleocr\|easyocr`. |

Install the light route: `pip install -r backend/requirements-perception.txt`,
then place a YOLO ONNX export at `PERCEPTION_YOLO_ONNX_MODEL` (or
`./models/yolov8n.onnx`, `<media root>/models/`, `~/.cache/ai-video-director/models/`).
Export one with `yolo export model=yolov8n.pt format=onnx` on a machine
with ultralytics, or use a trusted community export (check its sha256).
**Models are never downloaded implicitly.**

`GET /api/v1/perception/status` reports exactly what is available and
what to install. A run skips unavailable kinds with a clear note when
other kinds can run; HTTP 501 only when perception is forced off
(`PERCEPTION_ENABLED=false`) or nothing requested can run. Detections
are never fabricated.

### Custom class label mapping (not custom training)

COCO has no "Monto" class — cartoon characters come back as
"teddy bear". Declare your own rename:

```
PERCEPTION_LABEL_MAP=teddy bear=Monto,person=Anchor
```

Every mapped detection stores your label; the original generic label is
preserved in `bbox.original_label`. This is a user-declared rename of
*all* boxes of that class — it does not teach the model who Monto is,
and two different characters both detected as "teddy bear" will both
become "Monto". Real character identity needs custom training/tracking,
which this product does not claim.

## Content-aware storyline (LLM off bhi)

The auto-editor scores every segment by the evidence that overlaps its
source window: perception objects (mapped labels), OCR text, transcript
dialogue, detection confidence and subject size. Beat matching prefers
segments where the requested entity is *verified in the footage* over
filename-only matches; hook = strongest verified opening, long-form
climax = richest-evidence segment in the latter half (chronological
backbone kept, hook moved first only when it clearly wins). Every clip
decision cites its evidence (`perception: Monto; dialogue: '...'`).
With no evidence the order is honestly chronological/positional and the
response says so (`content_awareness.mode`, plus how to enable
perception/transcription). Missing requested shots return concrete
`guidance` (what 3–5 s shot to upload, run perception, or set a label
map) — footage is never invented.

## LLM planner config (graceful)

Full story understanding needs an OpenAI-compatible LLM:
`LLM_ENABLED=true` + `LLM_API_URL` + `LLM_MODEL` (+ `LLM_API_KEY` if the
provider needs one). `GET /auto-editor/capabilities` and every
auto-editor response carry `llm.missing` naming exactly which vars to
set; until then the deterministic Hinglish parser + perception evidence
drives the edit. LLM plans are validated against real asset ids — a
hallucinated asset rejects the whole plan and falls back deterministically.

## Hugging Face model: Julmi45/AIVideoDirector-Model

Checked live 2026-12-23 via the public HF API:

- **Real trained weights, not a placeholder**: one file
  `Meta-Llama-3.1-8B-Instruct.Q8_0.gguf`, **8,540,775,616 bytes (8.54 GB)**,
  Llama architecture (`config.json`: 32 layers, hidden 4096, vocab 128256,
  131072 context), plus an Ollama `Modelfile`. Card says fine-tuned +
  converted with Unsloth; no training data, eval, or license is stated
  in the card (the base Meta Llama 3.1 license terms apply — check them
  before commercial use). 84 downloads, 1 like, not gated, no Space,
  no `pipeline_tag`.
- **No hosted inference**: no Space and no inference-provider route was
  available without a token; the 8.54 GB GGUF also cannot run on a
  small-disk/CPU-only box. Live inference was therefore **not** executed
  here — that is stated plainly, not faked.
- **Integration (opt-in)**: it is a text LLM, so it plugs into the
  storyline planner, not perception. Set `HF_MODEL_ID=Julmi45/AIVideoDirector-Model`
  + `HF_API_TOKEN=<token>` (env/secret store only, never in code) and the
  auto-editor planner calls the HF router chat-completions endpoint,
  validating the plan against real asset ids with deterministic fallback
  on any failure. Local alternative: serve the GGUF with Ollama using
  the repo's `Modelfile`, then point `LLM_API_URL`/`LLM_MODEL` at it.
  Mocked-response tests cover the HF path; quality of the fine-tune for
  edit planning is unproven until run on a machine that can host it.

To train/join your own model later: fine-tune a base LLM on
instruction → edit-plan JSON pairs (the planner prompt/validator in
`auto_editor_service.py` is the contract), publish GGUF + Modelfile, and
set the two env vars — no code change needed.

## Whisper Hindi: model size + script normalization

`TRANSCRIPTION_ENABLED=true` (opt-in; model downloads on first use).
`TRANSCRIPTION_MODEL_SIZE` defaults to **`small`** (~244 MB): live
evidence showed `tiny` Hindi garbled/romanized (unusable) and `base`
returning the right words in **Urdu script**. `medium` is better on a
disk-rich machine; a local model directory path is also accepted.
`TRANSCRIPTION_LANGUAGE=hi` can force Hindi.

Urdu-script output is normalized to Devanagari
(`TRANSCRIPTION_NORMALIZE_HINDI_SCRIPT=true`, default): dictionary of
common Hindi words + character mapping, e.g.
"پیڑوں پر برف چماک رہی تھی" → "पेड़ों पर बर्फ़ चमक रही थी".
It is feasible-where-possible, not perfect (Urdu omits short vowels);
romanized garble is not converted. Genuine Urdu users can opt out.

## Built-in synthesized music beds

When music is requested but no audio file is uploaded, the auto-editor
generates a **royalty-free synthesized bed** (chord pad + bass +
arpeggio tones rendered to WAV; moods: happy, kids, emotional,
cinematic, motivational, romantic, devotional, business, travel),
registers it as a project audio asset labelled `synthesized-music-bed-*`,
and ducks it under the voice (volume 0.18). It is generated tones, not a
song and not copied material — the decision list and clip properties say
`synthesized: true`. Uploaded music always wins (and is looped to fill
the timeline). Disable with `MUSIC_BED_ENABLED=false`.
`GET /auto-editor/capabilities` lists the bed catalog.
