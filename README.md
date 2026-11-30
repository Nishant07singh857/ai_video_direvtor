# 🎬 AI Video Director

> Professional AI-powered video editor with 40+ phases of features — built with FastAPI, Next.js 14, FFmpeg, and HuggingFace.

[![CI](https://github.com/your-username/ai-video-director/actions/workflows/ci.yml/badge.svg)](https://github.com/your-username/ai-video-director/actions)

## ✨ Features

### 🤖 AI-Powered
- **AI Auto-Edit** — Automatically assembles footage using reference videos
- **AI Critic** — Real-time analysis and suggestions for your timeline
- **NL Command Bar** — Natural language editing commands ("make it faster", "add title")
- **B-Roll Suggester** — AI suggests relevant cutaway footage
- **AI Memory** — Learns your editing preferences over time
- **Script-to-Video** — Automatically generate timelines from scripts
- **Style Cloner** — Clone editing style from reference videos
- **Social AI** — Generate captions, hashtags, and platform-optimized content

### ✂️ Editing
- **Multi-track Timeline** — Full drag-and-drop editing with clips and tracks
- **Smart Cut** — AI-detected silence/scene cuts for instant rough cut
- **Speed Ramp** — Slow motion, freeze frame, variable speed
- **Multicam** — Angle viewer for multi-camera editing
- **Auto Chapters** — Automatically detect and label chapter markers
- **Transcript Editor** — Edit by text, cuts follow automatically

### 🎨 Color & Audio
- **Lumetri Color** — Professional color grading with wheels and curves
- **LUT Support** — Apply and stack color lookup tables
- **Audio Mixer** — Multi-track EQ, fades, normalization, ducking
- **Voice Dubbing** — Replace, extract, or mute audio tracks

### 📤 Export & Delivery
- **Batch Export** — Export to multiple formats simultaneously
- **Export Presets** — YouTube, Instagram, TikTok, 4K presets
- **Thumbnail Generator** — Extract best frames + text overlays
- **Content Calendar** — Schedule and track social media posts

### 🔧 Advanced
- **Plugin System** — Load/unload/enable custom plugins with hooks
- **Motion Tracking** — Detect, stabilize, and crop-track motion
- **3D Title Cards** — 6 styles: minimal, cinematic, bold, lower-third, etc.
- **Compositing** — Transform, opacity, blending modes
- **Essential Graphics** — Text, shapes, overlays
- **Project Templates** — Reusable edit templates
- **Version History** — Timeline versioning and rollback

## 🏗️ Architecture

```
ai-video-director/
├── backend/                 # FastAPI + FFmpeg
│   ├── app/
│   │   ├── api/            # 48 route modules (237 routes)
│   │   ├── services/       # Business logic
│   │   ├── models/         # SQLAlchemy models
│   │   └── main.py         # App entry point
│   └── requirements.txt
├── frontend/               # Next.js 14 + TypeScript
│   ├── src/
│   │   ├── app/            # Next.js App Router pages
│   │   ├── components/     # 53 React components
│   │   ├── lib/            # API client, stores
│   │   └── types/          # TypeScript types
│   └── package.json
├── video_engine/           # FFmpeg pipeline
│   └── rendering/
│       ├── timeline_to_ffmpeg.py
│       └── ffmpeg_renderer.py
└── .github/workflows/ci.yml
```

## 🛠️ Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | FastAPI, Python 3.11, SQLAlchemy, SQLite |
| Frontend | Next.js 14, TypeScript, Tailwind CSS, Zustand |
| Video | FFmpeg (subprocess), timeline compiler |
| AI | HuggingFace (`Julmi45/AIVideoDirector-Model`) |
| Auth | JWT Bearer tokens |
| Storage | Local filesystem (dev), S3-compatible (prod) |

## 🚀 Setup

### Backend

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:3000

### Environment Variables

```env
# frontend/.env.local
NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1

# backend/.env
SECRET_KEY=your-secret-key
DATABASE_URL=sqlite:///./app.db
UPLOAD_DIR=./uploads
```

## 🧪 Testing

```bash
# Backend tests
cd backend
python -m pytest tests/ -q --tb=short

# TypeScript check
cd frontend
npx tsc --noEmit

# Frontend build
cd frontend
npm run build
```

**Test Status:** 47/48 passing (1 flaky E2E test skipped — requires real media files)

## 📊 API Overview

237 routes across 48 modules. Base URL: `/api/v1/`

Key endpoints:
- `POST /projects/` — Create project
- `POST /media/upload` — Upload media file
- `POST /ai-director/auto-edit` — AI auto-edit
- `POST /rendering/queue` — Queue render job
- `GET /rendering/jobs/{id}/status` — Check render status
- `POST /smart-cut/analyze` — Detect smart cuts
- `POST /social-ai/generate-caption` — Generate caption

Full API docs: `http://localhost:8000/docs` (Swagger UI)

## 🤝 Contributing

1. Fork the repo
2. Create feature branch: `git checkout -b feat/my-feature`
3. Commit: `git commit -m "feat: my feature"`
4. Open a PR — CI will run automatically

## 📄 License

MIT
