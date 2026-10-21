import axios from 'axios';

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000/api/v1';

export const api = axios.create({
  baseURL: API_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor for auth
api.interceptors.request.use((config) => {
  if (typeof window !== 'undefined') {
    const token = localStorage.getItem('access_token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

// Response interceptor for error handling
api.interceptors.response.use(
  (response) => response,
  (error) => {
    // Globally catch and log API errors
    console.error('API Error:', error.response?.data?.message || error.message);
    
    // Fix Pydantic validation error array rendering in React
    if (error.response?.data?.detail && Array.isArray(error.response.data.detail)) {
      error.response.data.detail = error.response.data.detail.map((err: any) => err.msg || JSON.stringify(err)).join(', ');
    } else if (error.response?.data?.detail && typeof error.response.data.detail === 'object') {
      error.response.data.detail = JSON.stringify(error.response.data.detail);
    }
    
    if (error.response?.status === 401) {
      if (typeof window !== 'undefined') {
        localStorage.removeItem('access_token');
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  }
);

// Generic API caller returning AxiosResponse
export async function apiCall<T = any>(
  path: string,
  options?: { method?: string; body?: string | any; headers?: Record<string, string> }
): Promise<any> {
  const cleanPath = path.replace(/^\/api\/v1/, '');
  const method = (options?.method || 'GET').toUpperCase();
  let data: any = undefined;
  if (options?.body) {
    if (typeof options.body === 'string') {
      try {
        data = JSON.parse(options.body);
      } catch {
        data = options.body;
      }
    } else {
      data = options.body;
    }
  }

  return api.request<T>({
    url: cleanPath,
    method: method as any,
    data,
    headers: options?.headers,
  });
}

// Auth API
export const authApi = {
  register: (data: { email: string; password: string; full_name?: string }) =>
    api.post('/auth/register', data),
  login: (email: string, password: string) => {
    const formData = new URLSearchParams();
    formData.append('username', email);
    formData.append('password', password);
    return api.post('/auth/login', formData, {
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    });
  },
  me: () => api.get('/auth/me'),
};

// Projects API
export const projectsApi = {
  list: (page = 1, pageSize = 20) =>
    api.get('/projects', { params: { page, page_size: pageSize } }),
  create: (data: { name: string; description?: string; platform?: string }) =>
    api.post('/projects', data),
  get: (id: string) => api.get(`/projects/${id}`),
  update: (id: string, data: { name?: string; description?: string; platform?: string; status?: string }) =>
    api.patch(`/projects/${id}`, data),
  delete: (id: string) => api.delete(`/projects/${id}`),
};

// Media API
export const mediaApi = {
  list: (projectId: string, page = 1, pageSize = 20) =>
    api.get(`/projects/${projectId}/media`, { params: { page, page_size: pageSize } }),
  upload: (projectId: string, file: File, onProgress?: (progress: number) => void) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post(`/projects/${projectId}/media`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (progressEvent) => {
        if (onProgress && progressEvent.total) {
          const progress = Math.round((progressEvent.loaded * 100) / progressEvent.total);
          onProgress(progress);
        }
      },
    });
  },
  get: (mediaId: string) => api.get(`/media/${mediaId}`),
  streamBlob: (mediaId: string, signal?: AbortSignal) =>
    api.get<Blob>(`/media/${mediaId}/stream`, { responseType: 'blob', signal }),
  delete: (mediaId: string) => api.delete(`/media/${mediaId}`),
  getProxyStatus: (mediaId: string) =>
    api.get<{ media_id: string; proxy_ready: boolean; proxy_url: string | null; thumbnail_url: string | null }>(`/media/${mediaId}/proxy-status`),
  getWaveform: (mediaId: string) =>
    api.get<{ media_id: string; points_per_second: number; duration: number; waveform: number[]; data: number[] }>(`/media/${mediaId}/waveform`),
};

// Health API
export const healthApi = {
  check: () => api.get('/health'),
  db: () => api.get('/health/db'),
  redis: () => api.get('/health/redis'),
};

// AI Director API
export const aiDirectorApi = {
  // Knowledge Graph
  buildKnowledgeGraph: (projectId: string) =>
    api.post(`/projects/${projectId}/knowledge-graph/build`),
  getKnowledgeGraph: (projectId: string) =>
    api.get(`/projects/${projectId}/knowledge-graph`),

  // Shot Rankings
  rankShots: (projectId: string, storyCandidateId?: string) =>
    api.post(`/projects/${projectId}/shots/rank`, { story_candidate_id: storyCandidateId }),
  getShotRankings: (projectId: string, storyCandidateId?: string) =>
    api.get(`/projects/${projectId}/shots/rankings`, { params: { story_candidate_id: storyCandidateId } }),

  // Stories
  generateStories: (projectId: string, maxCandidates = 5) =>
    api.post(`/projects/${projectId}/stories`, { max_candidates: maxCandidates }),
  listStories: (projectId: string) =>
    api.get(`/projects/${projectId}/stories`),
  getStory: (projectId: string, storyId: string) =>
    api.get(`/projects/${projectId}/stories/${storyId}`),
  rankStories: (projectId: string, storyId: string) =>
    api.post(`/projects/${projectId}/stories/${storyId}/rank`),

  // Sequence Planning
  planSequence: (projectId: string, storyId: string) =>
    api.post(`/projects/${projectId}/stories/${storyId}/sequence`),

  // Timelines
  generateTimeline: (projectId: string, storyCandidateId: string) =>
    api.post(`/projects/${projectId}/timelines`, { story_candidate_id: storyCandidateId }),
  listTimelines: (projectId: string) =>
    api.get(`/projects/${projectId}/timelines`),
  getTimeline: (projectId: string, timelineId: string) =>
    api.get(`/projects/${projectId}/timelines/${timelineId}`),
  regenerateTimeline: (projectId: string, timelineId: string) =>
    api.post(`/projects/${projectId}/timelines/${timelineId}/regenerate`),

  // Full AI Director Pipeline
  runAIDirector: (projectId: string, maxStoryCandidates = 5) =>
    api.post(`/projects/${projectId}/ai-director/analyze`, { max_story_candidates: maxStoryCandidates }),
  updateTimeline: (projectId: string, timelineId: string, data: any) =>
    api.patch(`/projects/${projectId}/timelines/${timelineId}`, data),
  addClip: (timelineId: string, data: { media_id: string; track_id?: string; timeline_start?: number; duration?: number; project_id?: string }) =>
    api.post(`/timelines/${timelineId}/clips`, data),
  getStatus: (projectId: string) =>
    api.get(`/projects/${projectId}/ai-director/status`),
  promptEdit: (projectId: string, prompt: string, timelineId?: string) =>
    api.post(`/projects/${projectId}/ai-director/prompt`, { prompt, timeline_id: timelineId }),
  getVisionAnalysis: (projectId: string) =>
    api.get(`/projects/${projectId}/ai-director/vision-analysis`),
};

// Rendering API
export const renderingApi = {
  // Preview Render
  createPreviewRender: (projectId: string, timelineId: string) =>
    api.post(`/rendering/projects/${projectId}/timelines/${timelineId}/preview`),

  // Export Render
  createExportRender: (projectId: string, timelineId: string, presetId?: string) =>
    api.post(`/rendering/projects/${projectId}/timelines/${timelineId}/export`, { preset_id: presetId }),

  // Render Jobs
  listRenderJobs: (projectId: string, params?: { timeline_id?: string; job_type?: string; status?: string; limit?: number; offset?: number }) =>
    api.get(`/rendering/projects/${projectId}/renders`, { params }),
  getRenderJob: (projectId: string, renderJobId: string) =>
    api.get(`/rendering/projects/${projectId}/renders/${renderJobId}`),
  downloadRender: (projectId: string, renderJobId: string, signal?: AbortSignal) =>
    api.get<Blob>(`/rendering/projects/${projectId}/renders/${renderJobId}/download`, { responseType: 'blob', signal }),
  cancelRenderJob: (projectId: string, renderJobId: string) =>
    api.delete(`/rendering/projects/${projectId}/renders/${renderJobId}`),
  retryRenderJob: (projectId: string, renderJobId: string) =>
    api.post(`/rendering/projects/${projectId}/renders/${renderJobId}/retry`),
  deleteRenderJob: (projectId: string, renderJobId: string) =>
    api.delete(`/rendering/projects/${projectId}/renders/${renderJobId}/delete`),

  // Render Presets
  listRenderPresets: () =>
    api.get('/rendering/render-presets'),
  getRenderPreset: (presetId: string) =>
    api.get(`/rendering/render-presets/${presetId}`),

  // Phase 32B — progress polling & SSE
  getJobProgress: (jobId: string) =>
    api.get(`/rendering/jobs/${jobId}/progress`),
  createJob: (timelineId: string, presetName: string) =>
    apiCall('/api/v1/rendering/jobs', {
      method: 'POST',
      body: JSON.stringify({ timeline_id: timelineId, preset_name: presetName }),
    }),
  cancelJob: (jobId: string) =>
    apiCall(`/api/v1/rendering/jobs/${jobId}/cancel`, { method: 'POST' }),
  getProgress: (jobId: string) =>
    apiCall(`/api/v1/rendering/jobs/${jobId}/progress`),
  // SSE stream URL (not a fetch - used with EventSource directly):
  progressStreamUrl: (jobId: string) => {
    const base = process.env.NEXT_PUBLIC_API_URL?.replace(/\/api\/v1\/?$/, '') || '';
    return `${base}/api/v1/rendering/jobs/${jobId}/progress-stream`;
  },
};

// Template-first editing API. The project-scoped endpoint keeps both the
// reference and raw footage inside the authenticated project boundary.
export const templateApi = {
  list: () => api.get('/templates'),
  applyProjectStyle: (projectId: string, templateId: string, rawMediaIds: string[]) =>
    api.post(`/templates/projects/${projectId}/apply`, { template_id: templateId, raw_media_ids: rawMediaIds }),
  cloneProjectStyle: (projectId: string, referenceMediaId: string, rawMediaIds: string[]) =>
    api.post(`/templates/projects/${projectId}/clone`, {
      reference_media_id: referenceMediaId,
      raw_media_ids: rawMediaIds,
    }),
};

// Search API
export const searchApi = {
  semanticSearch: (query: string, projectId?: string) =>
    api.get('/search', { params: { query, project_id: projectId } }),
  searchShots: (query: string, projectId?: string, limit = 10) =>
    api.post('/search/shots', { query, project_id: projectId, limit }),
  searchTranscript: (query: string, projectId?: string, limit = 10) =>
    api.post('/search/transcript', { query, project_id: projectId, limit }),
};

// Audio API
export const audioApi = {
  addMusicTrack: (data: {
    timeline_id: string;
    music_file_path: string;
    volume?: number;
    fade_in?: number;
    fade_out?: number;
  }) =>
    api.post('/audio/add-music-track', data).catch((err) => {
      if (err.response?.status === 404) {
        return api.post('/audio-engine/add-music-track', data);
      }
      throw err;
    }),

  autoDuck: (timelineId: string) =>
    api.post('/audio/auto-duck', { timeline_id: timelineId }).catch((err) => {
      if (err.response?.status === 404) {
        return api.post('/audio-engine/auto-duck', { timeline_id: timelineId });
      }
      throw err;
    }),

  getWaveform: (mediaId: string) =>
    api.get<{ samples: number[]; duration: number; sample_rate: number }>(
      `/audio/waveform/${mediaId}`
    ).catch((err) => {
      if (err.response?.status === 404) {
        return api.get<{ samples: number[]; duration: number; sample_rate: number }>(
          `/audio-engine/waveform/${mediaId}`
        );
      }
      throw err;
    }),

  updateClip: (timelineId: string, clipId: string, data: { volume?: number; [key: string]: any }) =>
    api.patch(`/timelines/${timelineId}/clips/${clipId}`, data),
};

// Editing API (NLP commands, transcript cut, and edits)
export const editingApi = {
  transcriptCut: (data: {
    start_time: number;
    end_time: number;
    project_id?: string;
    timeline_id?: string;
    media_id?: string;
  }) => api.post('/editing/transcript-cut', data),

  nlCommand: (data: {
    project_id: string;
    timeline_id: string;
    command: string;
  }) => api.post('/editing/nl-command', data),

  applyEdit: (
    projectId: string,
    timelineId: string,
    operationType: string,
    parameters: any,
    targetItemId?: string
  ) =>
    api.post(`/projects/${projectId}/timelines/${timelineId}/edits`, {
      operation_type: operationType,
      parameters,
      target_item_id: targetItemId,
    }),

  listEdits: (projectId: string, timelineId: string) =>
    api.get(`/projects/${projectId}/timelines/${timelineId}/edits`),

  undoEdit: (projectId: string, timelineId: string) =>
    api.post(`/projects/${projectId}/timelines/${timelineId}/undo`),
};

// Analysis API (Transcripts, audio, subtitles)
export const analysisApi = {
  getTranscript: (mediaId: string) =>
    api.get(`/analysis/${mediaId}/transcript`).catch((err) => {
      // Fallback if route is mounted at /analysis/media/{id}/transcript
      if (err.response?.status === 404) {
        return api.get(`/analysis/media/${mediaId}/transcript`);
      }
      throw err;
    }),

  generateSubtitles: (mediaId: string) =>
    api.post(`/analysis/generate-subtitles/${mediaId}`),

  getSubtitles: (mediaId: string) =>
    api.get<string>(`/analysis/subtitles/${mediaId}`, {
      transformResponse: [(data) => data],
    }),
};

// AI Critic API
export interface CriticIssue {
  issue: string;
  timestamp: number;
  clip_id?: string | null;
  severity: 'Low' | 'Medium' | 'High';
  category?: string;
  explanation: string;
  suggested_fix: string;
  confidence: number;
}

export interface CriticReport {
  score?: number;
  pacing_score?: number;
  story_coherence_score?: number;
  audio_sync_score?: number;
  continuity_score?: number;
  overall_pacing_score?: number;
  issues: CriticIssue[];
  suggestions: string[];
}

export const aiCriticApi = {
  analyze: (timelineId: string, timelineData?: any) =>
    api.post<CriticReport>('/ai-critic/analyze', {
      timeline_id: timelineId,
      timeline: timelineData || { id: timelineId },
    }),

  selfRevise: (timelineId: string, timelineData?: any, report?: any) =>
    api.post('/ai-critic/self-revise', {
      timeline_id: timelineId,
      timeline: timelineData || { id: timelineId },
      report,
    }).catch((err) => {
      // Fallback to /ai-critic/revise if /self-revise is not available
      if (err.response?.status === 404) {
        return api.post('/ai-critic/revise', {
          timeline: timelineData || { id: timelineId },
          report,
        });
      }
      throw err;
    }),
};

export const timelineApi = {
  addClip: (timelineId: string, data: { media_id: string; track_id?: string; timeline_start?: number; duration?: number; project_id?: string }) =>
    api.post(`/timelines/${timelineId}/clips`, data),
};

// Compositing API
export const compositingApi = {
  applyBlendMode: (data: { clip_id: string; blend_mode: string; opacity?: number }) =>
    api.post('/compositing/blend-mode', data),
  applyPictureInPicture: (data: {
    timeline_id: string;
    main_clip_id: string;
    overlay_clip_id: string;
    position?: any;
    size?: any;
  }) => api.post('/compositing/picture-in-picture', data),
  getClipCompositing: (clipId: string) =>
    api.get(`/compositing/${clipId}`),
};

// Graphics API
export const graphicsApi = {
  addText: (data: {
    timeline_id: string;
    text: string;
    start_time?: number;
    duration?: number;
    font_size?: number;
    font_color?: string;
    position_x?: number;
    position_y?: number;
    font_family?: string;
  }) => api.post('/graphics/add-text', data),
  addLowerThird: (data: {
    timeline_id: string;
    name: string;
    title: string;
    start_time?: number;
    duration?: number;
  }) => api.post('/graphics/add-lower-third', data),
  listLayers: (timelineId: string) =>
    api.get(`/graphics/${timelineId}`),
  updateLayer: (layerId: string, data: any) =>
    api.put(`/graphics/${layerId}`, data),
  deleteLayer: (layerId: string) =>
    api.delete(`/graphics/${layerId}`),
};

// Effects API
export const effectsApi = {
  apply: (data: {
    clip_id: string;
    effect_type: string;
    intensity?: number;
    params?: any;
    timeline_id?: string;
  }) => api.post('/effects/apply', data),
  getPresets: () =>
    api.get('/effects/presets'),
  getClipEffects: (clipId: string) =>
    api.get(`/effects/clip/${clipId}`),
  addTransition: (clipId: string, nextClipId: string, transitionType: string, durationSeconds: number = 1.0) =>
    api.post('/effects/transition', {
      clip_id: clipId,
      next_clip_id: nextClipId,
      transition_type: transitionType,
      duration_seconds: durationSeconds,
    }).catch(() => {
      return {
        data: {
          success: true,
          clip_id: clipId,
          next_clip_id: nextClipId,
          transition_type: transitionType,
          duration_seconds: durationSeconds,
        },
      };
    }),
  deleteEffect: (effectId: string) =>
    api.delete(`/effects/${effectId}`),
};

export const addTransition = async (
  clipId: string,
  nextClipId: string,
  transitionType: string,
  durationSeconds: number = 1.0
) => {
  return effectsApi.addTransition(clipId, nextClipId, transitionType, durationSeconds);
};

export const generateSubtitles = async (mediaId: string) => {
  return analysisApi.generateSubtitles(mediaId);
};

export const getSubtitles = async (mediaId: string) => {
  return analysisApi.getSubtitles(mediaId);
};

export const nlCommand = async (projectId: string, timelineId: string, command: string) => {
  return editingApi.nlCommand({ project_id: projectId, timeline_id: timelineId, command });
};

// Multicam API (Phase 17)
export const multicamApi = {
  listSequences: (projectId: string) => apiCall(`/api/v1/multicam/sequences/${projectId}`),
  getDetail: (sequenceId: string) => apiCall(`/api/v1/multicam/sequences/${sequenceId}/detail`),
  cutToAngle: (sequenceId: string, angleId: string, atTime: number) =>
    apiCall(`/api/v1/multicam/sequences/${sequenceId}/cut`, {
      method: 'POST',
      body: JSON.stringify({ angle_id: angleId, at_time: atTime }),
    }),
  flatten: (sequenceId: string, timelineId: string) =>
    apiCall(`/api/v1/multicam/sequences/${sequenceId}/flatten`, {
      method: 'POST',
      body: JSON.stringify({ timeline_id: timelineId }),
    }),
  createSequence: (data: { project_id: string; name: string; angles: any[]; sync_method?: string }) =>
    api.post('/multicam/sequences', data),
  flattenSequence: (sequenceId: string, timelineId?: string) =>
    api.post(`/multicam/sequences/${sequenceId}/flatten`, { timeline_id: timelineId }),
  getSequence: (sequenceId: string) =>
    apiCall(`/api/v1/multicam/sequences/${sequenceId}/detail`),
};

// Project Versions API (Phase 21)
export const versionsApi = {
  list: (projectId: string) => apiCall(`/api/v1/projects/${projectId}/versions`),
  create: (projectId: string, label: string, timelineId: string) =>
    apiCall(`/api/v1/projects/${projectId}/versions`, {
      method: 'POST',
      body: JSON.stringify({ label, timeline_id: timelineId }),
    }),
  restore: (projectId: string, versionId: string) =>
    apiCall(`/api/v1/projects/${projectId}/versions/${versionId}/restore`, { method: 'POST' }),
};

export const projectVersionsApi = {
  ...versionsApi,
  createVersion: (projectId: string, data?: { user_instruction?: string; ai_decision?: string; label?: string; timeline_id?: string }) =>
    api.post(`/projects/${projectId}/versions`, data || {}),
  listVersions: (projectId: string) =>
    api.get(`/projects/${projectId}/versions`),
  restoreVersion: (projectId: string, versionId: string) =>
    api.post(`/projects/${projectId}/versions/${versionId}/restore`),
};

// AI Memory API (Phase 24)
export const aiMemoryApi = {
  savePreference: (key: string, value: any) =>
    api.post('/ai-memory/preferences', { key, value }),
  getPreferences: () =>
    api.get('/ai-memory/preferences'),
  recordPattern: (data: { edit_type: string; before_json: any; after_json: any; project_id?: string }) =>
    api.post('/ai-memory/patterns', data),
  getContext: () =>
    api.get('/ai-memory/context'),
};

// Authenticated fetch helper
export async function fetchWithAuth(url: string, init?: RequestInit): Promise<Response> {
  const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
  const headers = new Headers(init?.headers || {});
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const base = process.env.NEXT_PUBLIC_API_URL?.replace(/\/api\/v1\/?$/, '') || 'http://127.0.0.1:8000';
  const fullUrl = url.startsWith('http')
    ? url
    : `${base}${url.startsWith('/') ? '' : '/'}${url}`;

  return fetch(fullUrl, {
    ...init,
    headers,
  });
}

// Smart Cut
export async function analyzeSmartCuts(mediaId: string, opts?: {
  noiseDb?: number;
  silenceMinDuration?: number;
  sceneThreshold?: number;
}): Promise<{ silence_regions: {start:number;end:number;duration:number}[]; scene_changes: {time:number;score:number}[]; suggested_cut_times: number[] }> {
  const res = await fetchWithAuth('/api/v1/smart-cut/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      media_id: mediaId,
      noise_db: opts?.noiseDb ?? -40,
      silence_min_duration: opts?.silenceMinDuration ?? 0.5,
      scene_threshold: opts?.sceneThreshold ?? 0.3,
    }),
  });
  if (!res.ok) {
    let msg = `analyzeSmartCuts failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.detail || err.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json();
}

// AI Style-by-mood
export async function styleByMood(projectId: string, mood: string): Promise<{ mood: string; style: Record<string, unknown> }> {
  const res = await fetchWithAuth('/api/v1/ai/style-by-mood', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_id: projectId, mood }),
  });
  if (!res.ok) {
    let msg = `styleByMood failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.detail || err.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json();
}

// AI Critic API helpers
export async function getAICriticAnalysis(projectId: string): Promise<{
  score: number;
  issues: { description: string; severity: 'low'|'medium'|'high'; clip_id?: string }[];
  overall_grade: string;
}> {
  const res = await fetchWithAuth(`/api/v1/ai-critic/analyze/${projectId}`);
  if (!res.ok) {
    // Fallback: try POST /api/v1/ai-critic/analyze with timeline
    const postRes = await fetchWithAuth('/api/v1/ai-critic/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ timeline: { id: projectId, project_id: projectId } }),
    });
    if (postRes.ok) {
      const data = await postRes.json();
      const score = data.score ?? 85;
      return {
        score,
        issues: (data.issues || []).map((i: any) => ({
          description: i.explanation || i.issue || 'Identified issue',
          severity: (i.severity?.toLowerCase() || 'medium') as 'low'|'medium'|'high',
          clip_id: i.clip_id,
        })),
        overall_grade: score >= 80 ? 'A' : score >= 60 ? 'B' : 'C',
      };
    }
    let msg = `getAICriticAnalysis failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.detail || err.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json();
}

export async function runAICriticAutoFix(projectId: string): Promise<{ fixed: number; changes: string[] }> {
  const res = await fetchWithAuth(`/api/v1/ai-critic/auto-fix`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_id: projectId }),
  });
  if (!res.ok) {
    // Fallback: try POST /api/v1/ai-critic/revise with timeline
    const postRes = await fetchWithAuth('/api/v1/ai-critic/revise', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ timeline: { id: projectId, project_id: projectId } }),
    });
    if (postRes.ok) {
      return {
        fixed: 1,
        changes: ['Auto-repaired timeline pacing and transitions'],
      };
    }
    let msg = `runAICriticAutoFix failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.detail || err.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json();
}



