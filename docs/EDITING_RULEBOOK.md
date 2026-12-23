# Pro Editing Rulebook — AI Video Director

Ye rulebook pro editors ke kaam karne ke tareeke ko *decision rules with
parameters* me badalta hai. Har rule timeline/export ko asal me badalta
hai (clip durations, transitions, audio offsets, SFX clips, text
animation, zoom, speed ramp, music gain, cover frame) — sirf label nahi.
Code: `backend/app/services/editing_rulebook.py` (parameters ka single
source of truth), wiring `auto_editor_service.py`,
`template_catalog_service.py`, `template_flow_service.py`, aur FFmpeg
compiler `video_engine/rendering/timeline_to_ffmpeg.py`.

> Honesty: ye parameters pro-practice heuristics hain (2026-12-23 ko user
> ke order par ki gayi research summary se encode kiye gaye). Koi
> platform/algorithm guarantee nahi hai. SFX numpy se **synthesized**
> hain aur har jagah labelled hain (`synthesized: true`,
> `source: numpy_synth`, filename `synth-sfx-<kind>.wav`) — ye library
> ya recorded SFX nahi hain. Music file user ki hoti hai; rulebook sirf
> tempo range/ducking decide karta hai, music invent nahi karta.

## 1. Hook — pehle 3 second

| Waqt | Kya | Wajah |
|---|---|---|
| 0–0.5s | Sabse strong visual (peak emotion/action), punch-in zoom 1.0→1.25 | Scroll yahi rukta hai; title card/loge se shuru karna viewer khota hai |
| 0.5–1.5s | Context — kya/kahan/kaun | Viewer ko samajh aaye wo dekh kya raha hai |
| 1.5–3s | Promise — aage kya milega | Dekhte rehne ki wajah (open loop) |
| Pehle 3s | Sirf hard cuts (1-frame) | Soft dissolve momentum maarta hai |

Auto-editor deterministic plan me ye teen alag clips bante hain
(0.5 + 1.0 + 1.5s), pehla clip sabse strong segment (confidence +
requested-entity match) hota hai, beat order uske baad.

## 2. Pacing curve

`rapid → settle → accelerate → held → snap`
(weights 0.55 / 1.15 / 0.75 / 1.35 / 0.6, total par normalize).

- Rapid open: hook ke baad bhi energy.
- Settle: kahani samajh aane ka waqt — har clip 1s ka ho to kuch samajh
  nahi aata.
- Accelerate: climax ki taraf cuts tez.
- Held: climax beat saans le, warna bada pal mehsoos nahi hota.
- Snap: ending/CTA chhota aur saaf.

Visual-change cap genre se: kids 3–5s, business 2–4s, travel 3.5–7s,
calm 4–8s, energetic 1.8–4s. Cap tabhi bind hota hai jab clips itne hon
ki total cap ke andar bhare — footage honesty cap se upar hai (clip
invent/repeat karke cap nahi toda jata).

## 3. Cut timing

- **Cut before motion completes** (~0.15s pehle): motion ki energy agle
  shot me carry hoti hai; pura rukne ke baad cut sust lagta hai.
- **Downbeat nudge**: cut sirf tab beat par khiskta hai jab downbeat
  0.12s ke andar ho — har beat par cut karna mechanical lagta hai.
- **Match cut**: same subject/shape/motion wale shots ke beech hard cut
  (label overlap ≥ 0.5) — aankh continuity follow karti hai.
- **J-cut**: agli scene ki awaaz ~0.5s pehle shuru (audio leads) —
  viewer aage khinchta hai. Dialogue/scene change par default.
- **L-cut**: pichli awaaz ~0.5s naye visual par carry — emotion jodta
  hai. Calm/travel/resolution par default.

J/L offsets asal audio clip `timeline_start`/duration/source span me
likhe jaate hain (source room na ho to offset clamp hota hai, fake
audio nahi banta).

## 4. Transitions — kab kaunsi

| Situation | Transition | Parameter |
|---|---|---|
| Hook (pehle 3s), match cut | Hard cut | 1 frame (~0.033s @30fps) |
| Reveal / climax | Zoom-in | 100%→130%, 10 frames (8–12 range) |
| Resolution / end | Fade | 0.5s |
| Kids scene change | Zoom / circle-open / hard | 0.33–0.4s |
| Business offer/product | Slide / wipe / hard | 0.35s |
| Travel / calm | Dissolve / fade | 0.5s |
| User ne style manga (3D cube etc.) | Wahi style | Hook ke baad; climax zoom rule jeet-ta hai |

Compiler note: xfade chain ko har pair par transition chahiye, isliye
hard cut 1-frame fade ke roop me render hota hai — ye approximation
yahan aur code me labelled hai.

## 5. SFX — ek idea par ek

| SFX | Timing | Wajah |
|---|---|---|
| Whoosh | Peak cut se 0.1s pehle (start = peak − 0.3s) | Cut mehsoos hota hai, awaaz visual ko lead karti hai |
| Impact | Reveal/climax ke exact pal par | Bada pal shareer me mehsoos hota hai |
| Pop | Text aane ke saath | Aankh text par jaati hai |
| Riser | Reveal se 1.2s pehle shuru, reveal par khatm | Tension → release |

Do cues ke peak 0.8s se paas hon to kamzor cue gir jata hai (priority:
impact > riser > pop > whoosh) — SFX ki bheed sasti lagti hai. Travel/
calm (low density) me whoosh nahi lagta. SFX synthesized WAV project
media asset banta hai taaki export me asal sunai de; compiler unhe
ducking ke *baad* mix karta hai (na music duck karein, na voice se
dabain).

## 6. Music

- Tempo genre se: calm 70–95 BPM, travel 80–105, general 90–115,
  business 110–125, kids/energetic 110–130.
- **Ducking ~14dB** voice ke neeche (linear gain ≈ 0.20); gaps me
  swell (~0.45); climax se 0.4s pehle **silence/drop** (gain 0.02) taaki
  reveal bada lage.
- Ye volume envelope compiler me piecewise `volume=...:eval=frame`
  banta hai; envelope ho to sidechain double-duck nahi karta.
- Loudness normalize (loudnorm, EBU R128 style) pehle se on hai.

## 7. Text, captions, cover

- Punchline/kids/business text: **pop** animation 0.25s (0.2–0.3 range,
  scale 0.6→1.0 + alpha). Calm/travel: **fade** 0.5s.
- Kids: ek screen par 2–4 bade shabd (font 84 hook / 72 scene) — zyada
  shabd baccha padh hi nahi pata. Business 5 shabd, price/CTA bada.
- Captions chhote chunks me (kids 4 shabd, general 6) transcript timing
  ke andar proportional — poori line ek saath nahi.
- **Cover frame**: peak moment (climax clip, warna hook) ke 0.4s andar
  ka timestamp + 2–3 shabd hook text. Cover click ki wajah hai, video ka
  pehla frame nahi.

## 8. Zoom, speed ramp, B-roll, colour

- **Punch-in zoom** 1.0→1.18, 0.35s: kids/energetic/business me
  alternate clips + climax par; static shot marne nahi deta. Photos par
  Ken Burns zoom-end 1.25 ho jata hai.
- **Speed ramp** climax action par: 0.5× → 3× (2–4 range) → 0.7×,
  source ke 30/40/30% hisse. Dialogue/business price par nahi; audio
  wale clip par sirf kids/energetic me (warna awaaz bigadti hai).
  Compiler piecewise `setpts` integral se render karta hai.
- **B-roll cadence**: genre visual-change range ke andar visual badlo;
  scene clips par `broll.candidate` + `visual_change_deadline` likha
  jata hai taaki editor/UI dekh sake kab visual purana ho raha hai.
- **Colour moods**: kids rang-biranga bright (sat 1.4), business saaf
  contrast (1.2/1.1), travel saturated (1.3), calm warm halka (0.95),
  energetic punch (1.3/1.12). User ka manga colour style genre se upar.

## 9. Genre rules (summary)

| Genre | Clip | Visual change | BPM | Text | Transition mood |
|---|---|---|---|---|---|
| Kids | ~3.5s | 3–5s | 110–130 | 2–4 bade shabd, pop | Hard/zoom/circle |
| Business | ~2.8s | 2–4s | 110–125 | Offer/price bada, CTA snap | Slide/wipe/hard |
| Travel | ~5s | 3.5–7s | 80–105 | Halka, fade | Dissolve/fade/zoom |
| Calm (emotional/romantic/devotional) | ~5.5s | 4–8s | 70–95 | Fade 0.5s | Fade/dissolve, L-cut |
| Energetic (motivational/happy) | ~2.5s | 1.8–4s | 115–130 | Pop | Hard/zoom/slide |

Templates (catalog) bhi yahi profiles use karte hain: slot durations
pacing curve se, har slot par transition/text-plan/punch-in/speed-ramp/
SFX cue, template par genre/BPM/duck/cover-frame. Template-flow
generation unhe timeline clips/graphics/SFX track me propagate karta hai.

## Sources / aadhaar

- 2026-12-23 user order par ki gayi pro-editing research summary
  (hook structure, J/L cuts, SFX timing, ducking, pacing) — parameters
  wahi se encode hue, is doc me wajah ke saath.
- Walter Murch, *In the Blink of an Eye* — cut timing/emotion-first
  editing ka classic aadhaar (cut before motion completes isi parampara
  me hai).
- EBU R128 loudness practice — normalize/ducking ke peeche ka standard
  soch (compiler `loudnorm` use karta hai).
- Short-form retention practice (hook-first, visual change cadence,
  captions) — platform creator guidance ka aam pro consensus; koi ek
  number guarantee nahi, isliye parameters range me rakhe gaye hain.

## Limits (honest)

- Beat detection nahi hai: downbeat nudge sirf tab jab beats diye gaye
  hon; music BPM range salah hai, user ki music file analyze nahi hoti.
- Match cut label/filename overlap se banta hai — asal visual shape
  matching (perception embedding) nahi hai.
- SFX synthesized hain (numpy) — asal library SFX jaisi richness nahi.
- Speed ramp audio par constant-tempo approximation hai; isliye
  dialogue clips par ramp nahi lagta.
- Hard cut 1-frame fade approximation hai (xfade chain ki majboori).
