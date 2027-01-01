import axios from 'axios';

export function getApiBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_API_URL) {
    return process.env.NEXT_PUBLIC_API_URL;
  }
  if (typeof window !== 'undefined' && ['localhost', '127.0.0.1'].includes(window.location.hostname)) {
    return `http://${window.location.hostname}:8000/api/v1`;
  }
  return '/api/v1';
}

/** Turn a backend-relative path (e.g. /collaboration/review/…/video or
 * /utility/download?…) into a URL on the API origin. Relative hrefs on
 * the frontend origin 404 in localhost dev where the API is :8000. */
export function apiAbsoluteUrl(path: string): string {
  if (/^https?:\/\//.test(path) || path.startsWith('blob:')) return path;
  const base = getApiBaseUrl().replace(/\/$/, '');
  const clean = path.startsWith('/api/v1/') ? path.slice('/api/v1'.length) : path;
  return `${base}${clean.startsWith('/') ? '' : '/'}${clean}`;
}

/** Download a signed utility output through the authenticated client
 * (blob), never by showing the server filesystem path. */
export async function downloadUtilityOutput(downloadUrl: string): Promise<void> {
  const clean = downloadUrl.startsWith('/api/v1/')
    ? downloadUrl.slice('/api/v1'.length) : downloadUrl;
  const resp = await api.get<Blob>(clean, { responseType: 'blob' });
  const disposition = String(resp.headers?.['content-disposition'] || '');
  const name = /filename="?([^";]+)"?/.exec(disposition)?.[1] || 'output';
  const url = URL.createObjectURL(resp.data);
  const a = document.createElement('a');
  a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

export function getCookieValue(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie
    .split('; ')
    .find((row) => row.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.split('=').slice(1).join('=')) : null;
}

const API_URL = getApiBaseUrl();

export const api = axios.create({
  baseURL: API_URL,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor: send double-submit X-CSRF-Token cookie header on state-changing requests
api.interceptors.request.use((config) => {
  if (typeof window !== 'undefined') {
    const method = (config.method || 'GET').toUpperCase();
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      const csrf = getCookieValue('csrf_token');
      if (csrf) {
        config.headers['X-CSRF-Token'] = csrf;
      }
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
      // Public/auth routes handle their own 401s: bouncing a shared
      // /review/<token> visitor (or a failed login attempt) to /login
      // destroys the page they were on.
      const path = typeof window !== 'undefined' ? window.location.pathname : '';
      const isPublicPath =
        path === '/login' || path === '/register' || path.startsWith('/review/');
      if (typeof window !== 'undefined' && !isPublicPath) {
        const next = encodeURIComponent(
          window.location.pathname + window.location.search);
        window.location.href = `/login?next=${next}`;
      }
    }
    return Promise.reject(error);
  }
);

/** Single place that turns an API failure into user-facing text. */
export function errorMessage(error: unknown, fallback = 'Something went wrong. Please try again.'): string {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data;
    const detail = data?.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      return detail.map((err: any) => err?.msg || String(err)).join(', ');
    }
    if (typeof data?.message === 'string' && data.message) return data.message;
    if (error.code === 'ERR_CANCELED') return fallback;
    if (error.code === 'ECONNABORTED') return 'The request timed out. Please try again.';
    if (error.code === 'ERR_NETWORK' || !error.response) {
      return 'Cannot reach the editing service. Check your connection and try again.';
    }
    const status = error.response.status;
    if (status === 401) return 'Your session has expired. Please sign in again.';
    if (status === 403) return 'You do not have permission to do that.';
    if (status === 404) return 'The requested item was not found.';
    if (status === 409) return 'This changed since you loaded it. Reload and try again.';
    if (status === 429) return 'Too many requests. Wait a moment and try again.';
    if (status >= 500) return 'The editing service hit an error. Please try again shortly.';
  }
  return error instanceof Error && error.message ? error.message : fallback;
}
export function isConflict(error: unknown) { return axios.isAxiosError(error) && error.response?.status === 409; }
export function isForbidden(error: unknown) { return axios.isAxiosError(error) && error.response?.status === 403; }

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

// Helper that unwraps AxiosResponse.data directly
export async function apiJson<T = any>(
  path: string,
  options?: { method?: string; body?: string | any; headers?: Record<string, string> }
): Promise<T> {
  const res = await apiCall<T>(path, options);
  return (res?.data ?? res) as T;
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
  logout: () => api.post('/auth/logout'),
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
  /** Time-limited signed URL so the monitor streams with range
   * requests instead of downloading the whole file as a blob. */
  signedUrl: (mediaId: string) =>
    api.get<{ signed_url: string }>(`/media/${mediaId}/signed-url`),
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
  // Timelines
  generateTimeline: (projectId: string, storyCandidateId: string) =>
    api.post(`/projects/${projectId}/timelines`, { story_candidate_id: storyCandidateId }),
  listTimelines: (projectId: string) =>
    api.get(`/projects/${projectId}/timelines`),
  getTimeline: (projectId: string, timelineId: string) =>
    api.get(`/projects/${projectId}/timelines/${timelineId}`),
  // Full AI Director Pipeline
  runAIDirector: (projectId: string, maxStoryCandidates = 5) =>
    api.post(`/projects/${projectId}/ai-director/analyze`, { max_story_candidates: maxStoryCandidates }),
  updateTimeline: (projectId: string, timelineId: string, data: any) =>
    api.patch(`/projects/${projectId}/timelines/${timelineId}`, data),
  addClip: (timelineId: string, data: { media_id: string; track_id?: string; timeline_start?: number; source_start?: number; duration?: number; project_id?: string }) =>
    api.post(`/timelines/${timelineId}/clips`, data),
  getStatus: (projectId: string) =>
    api.get(`/projects/${projectId}/ai-director/status`),
  promptEdit: (projectId: string, prompt: string, timelineId?: string) =>
    api.post(`/projects/${projectId}/ai-director/prompt`, { prompt, timeline_id: timelineId }),
  cinematicReview: (projectId: string, timelineId?: string, autoApply = false) =>
    api.post(`/projects/${projectId}/ai-director/cinematic-review`, {
      timeline_id: timelineId,
      auto_apply: autoApply,
    }),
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
    const base = getApiBaseUrl().replace(/\/api\/v1\/?$/, '');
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

// Template upload flow (Phase 3). Backend contract:
//   POST /templates/from-video        { project_id, media_asset_id, name }
//   GET  /templates/{id}
//   POST /templates/{id}/match        { project_id, media_asset_ids, texts }
//   POST /templates/{id}/generate     { project_id, media_asset_ids, texts }
// `texts` maps slot_index (as a string) to the caption for that slot;
// omitted slots get no text layer. Response spellings are tolerated
// (slots/media_slots,
// score/confidence, timeline_id/id) until the backend contract settles,
// mirroring the Perception types below. Requests go through the shared
// axios client, so the cookie session and X-CSRF-Token header apply.
export interface TemplateSlot {
  id?: string;
  slot_id?: string;
  slot_index?: number;
  index?: number;
  /** What this slot is for, e.g. hook / product / outro. */
  role?: string | null;
  target_theme?: string | null;
  theme?: string | null;
  label?: string | null;
  duration?: number | null;
  duration_seconds?: number | null;
  target_duration?: number | null;
  start_time?: number | null;
  end_time?: number | null;
  /** Caption text found in the reference, offered as the input hint. */
  text_placeholder?: string | null;
  placeholder?: string | null;
  text?: string | null;
  default_text?: string | null;
  media_type?: string | null;
  aspect_ratio?: string | null;
  transition?: string | null;
  start?: number | null;
  end?: number | null;
  target_labels?: string[] | null;
  cinematic_type?: string | null;
  [key: string]: unknown;
}

export interface ExtractedTemplate {
  id?: string;
  template_id?: string;
  name?: string | null;
  description?: string | null;
  project_id?: string | null;
  source_media_asset_id?: string | null;
  media_asset_id?: string | null;
  status?: string | null;
  total_duration?: number | null;
  duration?: number | null;
  slots?: TemplateSlot[];
  media_slots?: TemplateSlot[];
  template_slots?: TemplateSlot[];
  beatmap?: number[] | null;
  global_effects?: Record<string, unknown> | null;
  is_public?: boolean;
  created_at?: string | null;
  /** Extract/get responses wrap the template one level deep. */
  template?: ExtractedTemplate;
  warnings?: TemplateWarning[];
  analysis?: Record<string, unknown> | null;
  message?: string;
  [key: string]: unknown;
}

export interface CreateTemplateFromVideoRequest {
  project_id: string;
  media_asset_id: string;
  name: string;
}

export interface TemplateMatchAssignment {
  slot_id?: string | null;
  slot_index?: number | null;
  index?: number | null;
  role?: string | null;
  media_asset_id?: string | null;
  media_id?: string | null;
  asset_id?: string | null;
  score?: number | null;
  confidence?: number | null;
  match_score?: number | null;
  text?: string | null;
  reason?: string | null;
  warning?: string | null;
  media_type?: string | null;
  matched_labels?: string[] | null;
  score_breakdown?: Record<string, number> | null;
  [key: string]: unknown;
}

export type TemplateWarning = string | { message?: string; detail?: string; [key: string]: unknown };

export interface TemplateMatchResult {
  template_id?: string;
  project_id?: string;
  assignments?: TemplateMatchAssignment[];
  matches?: TemplateMatchAssignment[];
  slots?: TemplateMatchAssignment[] | TemplateSlot[];
  unfilled_slots?: number[];
  texts?: Record<string, string>;
  warnings?: TemplateWarning[];
  score?: number | null;
  overall_score?: number | null;
  average_score?: number | null;
  message?: string;
  [key: string]: unknown;
}

export interface TemplateMediaSelectionRequest {
  project_id: string;
  media_asset_ids: string[];
  /** Caption per slot, keyed by slot_index as a string. */
  texts: Record<string, string>;
}

export interface TemplateGenerateResult {
  status?: string;
  template_id?: string;
  project_id?: string;
  timeline_id?: string;
  id?: string;
  version_number?: number | null;
  total_duration?: number | null;
  duration?: number | null;
  warnings?: TemplateWarning[];
  message?: string;
  timeline?: {
    id?: string;
    version_number?: number | null;
    total_duration?: number | null;
    duration?: number | null;
    [key: string]: unknown;
  } | null;
  [key: string]: unknown;
}

export function createTemplateFromVideo(body: CreateTemplateFromVideoRequest) {
  return api.post<ExtractedTemplate>('/templates/from-video', body);
}

export function getTemplate(templateId: string) {
  return api.get<ExtractedTemplate>(`/templates/${templateId}`);
}

export function matchTemplateMedia(templateId: string, body: TemplateMediaSelectionRequest) {
  return api.post<TemplateMatchResult>(`/templates/${templateId}/match`, body);
}

export function generateTemplateTimeline(templateId: string, body: TemplateMediaSelectionRequest) {
  return api.post<TemplateGenerateResult>(`/templates/${templateId}/generate`, body);
}

// Search API
export const searchApi = {
  semanticSearch: (query: string, projectId?: string) =>
    api.get('/search', { params: { query, project_id: projectId } }),
  searchShots: (query: string, projectId?: string, limit = 10) =>
    api.post('/search/shots', { query, project_id: projectId, limit }),
  searchTranscript: (query: string, projectId?: string, limit = 10) =>
    api.post('/search/transcript', { query, project_id: projectId, limit }),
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
    apply?: boolean;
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
      json_patch: (parameters as any)?.json_patch,
      operations: (parameters as any)?.operations,
    }),

  listEdits: (projectId: string, timelineId: string) =>
    api.get(`/projects/${projectId}/timelines/${timelineId}/edits`),

  undoEdit: (projectId: string, timelineId: string) =>
    api.post(`/projects/${projectId}/timelines/${timelineId}/undo`),
};

// Analysis API (Transcripts, audio, subtitles)
export const analysisApi = {
  getTranscript: (mediaId: string) =>
    api.get(`/analysis/media/${mediaId}/transcript`),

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
    api.post('/ai-critic/revise', {
      timeline: timelineData || { id: timelineId },
      report,
    }),
};

export const timelineApi = {
  addClip: (timelineId: string, data: { media_id: string; track_id?: string; timeline_start?: number; source_start?: number; duration?: number; project_id?: string }) =>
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
  updateLabel: (projectId: string, versionId: string, label: string) =>
    apiCall(`/api/v1/projects/${projectId}/versions/${versionId}`, {
      method: 'PATCH',
      body: JSON.stringify({ label }),
    }),
  restore: (projectId: string, versionId: string) =>
    apiCall(`/api/v1/projects/${projectId}/versions/${versionId}/restore`, { method: 'POST' }),
};

// Color Wheels API (Phase 12)
export interface WheelRGB {
  r: number;
  g: number;
  b: number;
}

export interface ColorWheelsGradeRequest {
  lift?: WheelRGB;
  gamma?: WheelRGB;
  gain?: WheelRGB;
  exposure?: number;
  contrast?: number;
  saturation?: number;
}

export const colorWheelsApi = {
  fullGrade: (data: ColorWheelsGradeRequest) =>
    api.post<{ ffmpeg_filter: string; grade: ColorWheelsGradeRequest }>('/color-wheels/full-grade', data),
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

// Authenticated fetch helper (cookie session + double-submit CSRF)
export async function fetchWithAuth(url: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers || {});
  const method = (init?.method || 'GET').toUpperCase();
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && !headers.has('X-CSRF-Token')) {
    const csrfToken = getCookieValue('csrf_token');
    if (csrfToken) {
      headers.set('X-CSRF-Token', csrfToken);
    }
  }

  const base = getApiBaseUrl().replace(/\/api\/v1\/?$/, '');
  const fullUrl = url.startsWith('http')
    ? url
    : `${base}${url.startsWith('/') ? '' : '/'}${url}`;

  return fetch(fullUrl, {
    ...init,
    credentials: 'include',
    headers,
  });
}

// Smart Cut
export async function analyzeSmartCuts(mediaId: string, opts?: {
  noiseDb?: number;
  silenceMinDuration?: number;
  sceneThreshold?: number;
}): Promise<{ silence_regions: {start:number;end:number;duration:number}[]; scene_changes: {time:number;score:number}[]; suggested_cut_times: number[]; media_duration?: number | null }> {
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

// AI Critic API helpers
export async function getAICriticAnalysis(projectId: string, timelineData?: unknown): Promise<{
  score: number | null;
  issues: { description: string; severity: 'low'|'medium'|'high'; clip_id?: string }[];
  overall_grade: string | null;
}> {
  const postRes = await fetchWithAuth('/api/v1/ai-critic/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ timeline: timelineData || { id: projectId, project_id: projectId } }),
  });
  if (postRes.ok) {
    const data = await postRes.json();
    // No invented score: a missing backend score stays null ("no score").
    const score = typeof data.score === 'number' ? data.score : null;
    return {
      score,
      issues: (data.issues || []).map((i: any) => ({
        description: i.explanation || i.issue || 'Identified issue',
        severity: (i.severity?.toLowerCase() || 'medium') as 'low'|'medium'|'high',
        clip_id: i.clip_id,
      })),
      overall_grade: score === null ? null : score >= 80 ? 'A' : score >= 60 ? 'B' : 'C',
    };
  }
  {
    let msg = `getAICriticAnalysis failed (${postRes.status})`;
    try {
      const err = await postRes.json();
      msg = err.detail || err.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
}

// Speed Ramp API (Phase 19)
export const speedRampApi = {
  getFilter: (speed: number) =>
    apiJson<{ speed: number; video_filter: string; audio_filter: string }>('/api/v1/speed-ramp/filter', {
      method: 'POST',
      body: JSON.stringify({ speed }),
    }),
  apply: (opts: { input_path?: string; media_id?: string; output_path?: string; speed: number }) =>
    apiJson<{ output_path: string; download_url?: string; speed: number; status: string }>('/api/v1/speed-ramp/apply', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
  getFreezeFilter: (freeze_start: number, freeze_duration: number) =>
    apiJson<{ freeze_filter: string }>('/api/v1/speed-ramp/freeze-filter', {
      method: 'POST',
      body: JSON.stringify({ freeze_start, freeze_duration }),
    }),
};

// Batch Export API (Phase 23) — async job: POST returns 202 + job_id,
// poll GET /jobs/{id} until completed/failed.
export interface BatchExportJob {
  job_id: string;
  status: 'queued' | 'running' | 'completed' | 'failed';
  total: number;
  succeeded: number;
  failed: number;
  output_dir: string;
  results: any[];
  error?: string | null;
  dispatch?: string;
}
export const batchExportApi = {
  getPresets: () => apiJson<{ presets: string[] }>('/api/v1/batch-export/presets'),
  start: (project_id: string, presets: string[], media_id?: string) =>
    apiJson<BatchExportJob>('/api/v1/batch-export/start', {
      method: 'POST',
      body: JSON.stringify({ project_id, presets, media_id }),
    }),
  getJob: (job_id: string) =>
    apiJson<BatchExportJob>(`/api/v1/batch-export/jobs/${job_id}`),
  startAndWait: async (
    project_id: string,
    presets: string[],
    media_id?: string,
    pollMs = 2000,
    timeoutMs = 30 * 60 * 1000,
  ): Promise<BatchExportJob> => {
    let job = await batchExportApi.start(project_id, presets, media_id);
    const deadline = Date.now() + timeoutMs;
    while (job.status === 'queued' || job.status === 'running') {
      if (Date.now() > deadline) throw new Error('Batch export timed out');
      await new Promise((r) => setTimeout(r, pollMs));
      job = await batchExportApi.getJob(job.job_id);
    }
    return job;
  },
};

// Chapters API (Phase 35)
export const chaptersApi = {
  fromTranscript: (segments: any[], min_chapter_duration?: number) =>
    apiJson<{ chapters: any[]; count: number }>('/api/v1/chapters/from-transcript', {
      method: 'POST',
      body: JSON.stringify({ segments, min_chapter_duration }),
    }),
  fromScenes: (opts: { media_id?: string; file_path?: string; scene_changes?: any[]; min_chapter_duration?: number }) =>
    apiJson<{ chapters: any[]; count: number }>('/api/v1/chapters/from-scenes', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
  formatDescription: (chapters: any[]) =>
    apiJson<{ description: string }>('/api/v1/chapters/format-description', {
      method: 'POST',
      body: JSON.stringify({ chapters }),
    }),
};

// Thumbnail API (Phase 36)
export const thumbnailApi = {
  extractFrame: (opts: { media_id?: string; video_path?: string; timestamp: number }) =>
    apiJson<{ path: string; output_path: string; timestamp: number }>('/api/v1/thumbnail/extract-frame', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
  bestFrames: (opts: { media_id?: string; video_path?: string; count?: number }) =>
    apiJson<{ frames: any[]; count: number }>('/api/v1/thumbnail/best-frames', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
  addTextOverlay: (image_path: string, title: string, subtitle?: string) =>
    apiJson<{ output_path: string; download_url?: string; exists: boolean }>('/api/v1/thumbnail/add-text-overlay', {
      method: 'POST',
      body: JSON.stringify({ image_path, title, subtitle }),
    }),
};

// Title Cards API (Phase 29)
export const titleCardsApi = {
  listStyles: () => apiJson<{ styles: string[] }>('/api/v1/title-cards/styles'),
  generate: (text: string, style: string, width?: number, height?: number, duration?: number) =>
    apiJson<{ output_path: string; download_url?: string }>('/api/v1/title-cards/generate', {
      method: 'POST',
      body: JSON.stringify({ text, style, width, height, duration }),
    }),
  getDrawtextFilter: (text: string, style: string, x?: string, y?: string, start_time?: number, duration?: number) =>
    apiJson<{ filter: string }>('/api/v1/title-cards/drawtext-filter', {
      method: 'POST',
      body: JSON.stringify({ text, style, x, y, start_time, duration }),
    }),
};

export async function runAICriticAutoFix(
  projectId: string,
  timelineData?: any
): Promise<{ revised_timeline: unknown }> {
  // Real backend route is POST /ai-critic/revise; there is no auto-fix route.
  // The revised timeline is returned to the caller, not silently applied.
  const res = await fetchWithAuth('/api/v1/ai-critic/revise', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      timeline: timelineData || { id: projectId, project_id: projectId },
    }),
  });
  if (!res.ok) {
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

// Phase 25: Error Learning / RLHF
export const errorLearningApi = {
  list: () => apiJson<any[]>('/api/v1/errors'),
  log: (data: { error_type: string; message: string; context_json?: Record<string, unknown> }) =>
    apiJson('/api/v1/errors', { method: 'POST', body: JSON.stringify(data) }),
  resolve: (id: string) => apiJson(`/api/v1/errors/${id}/resolved`, { method: 'POST' }),
  suggestFix: (error_type: string, error_msg: string) =>
    apiJson<{ suggestion: string }>('/api/v1/errors/suggest-fix', {
      method: 'POST',
      body: JSON.stringify({ error_type, error_msg }),
    }),
};

// Phase 26: Plugin Manager
export const pluginsApi = {
  list: () => apiJson<{ plugins: any[]; available: string[] }>('/api/v1/plugins/list'),
  load: (name: string) => apiJson('/api/v1/plugins/load/' + name, { method: 'POST' }),
  unload: (name: string) => apiJson('/api/v1/plugins/unload/' + name, { method: 'POST' }),
  enable: (name: string) => apiJson('/api/v1/plugins/enable/' + name, { method: 'POST' }),
  disable: (name: string) => apiJson('/api/v1/plugins/disable/' + name, { method: 'POST' }),
  executeHook: (hookName: string) => apiJson('/api/v1/plugins/hook/' + hookName, { method: 'POST' }),
};

// Phase 28: Motion Tracking
export const motionTrackingApi = {
  detect: (opts: { media_id?: string; file_path?: string; sensitivity?: number }) =>
    apiJson<{ motion_regions: any[]; count: number }>(
      '/api/v1/motion-tracking/detect',
      { method: 'POST', body: JSON.stringify(opts) }
    ),
  cropTrack: (opts: { media_id?: string; file_path?: string; start_time?: number; duration?: number }) =>
    apiJson<{ crop: { w: number; h: number; x: number; y: number } }>(
      '/api/v1/motion-tracking/crop-track',
      { method: 'POST', body: JSON.stringify(opts) }
    ),
  stabilizeFilter: (shakiness?: number, accuracy?: number, smoothing?: number) =>
    apiJson<{ analysis_filter: string; transform_filter: string }>(
      '/api/v1/motion-tracking/stabilize-filter',
      { method: 'POST', body: JSON.stringify({ shakiness, accuracy, smoothing }) }
    ),
  intensity: (opts: { media_id?: string; file_path?: string }) =>
    apiJson<{ motion_ratio: number; classification: string; total_frames: number }>(
      '/api/v1/motion-tracking/intensity',
      { method: 'POST', body: JSON.stringify(opts) }
    ),
};

// Phase 34: Social AI
export const socialAiApiExt = {
  generateCaption: (description: string, platform: string) =>
    apiJson<{ caption: string }>('/api/v1/social-ai/generate-caption', {
      method: 'POST',
      body: JSON.stringify({ description, platform }),
    }),
  hashtags: (description: string, platform: string) =>
    apiJson<{ hashtags: string[] }>('/api/v1/social-ai/hashtags', {
      method: 'POST',
      body: JSON.stringify({ description, platform }),
    }),
  platformOptimize: (description: string, platform: string) =>
    apiJson<{ tips: string[] }>('/api/v1/social-ai/platform-optimize', {
      method: 'POST',
      body: JSON.stringify({ description, platform }),
    }),
};

// Phase 37: Script-to-Video
export const scriptToVideoApi = {
  parse: (script_text: string, fps?: number) =>
    apiJson<{ segments: any[]; timeline: any }>('/api/v1/script-to-video/parse', {
      method: 'POST',
      body: JSON.stringify({ script_text, fps }),
    }),
  suggestBroll: (script_text: string) =>
    apiJson<{ suggestions: any[] }>('/api/v1/script-to-video/suggest-broll', {
      method: 'POST',
      body: JSON.stringify({ script_text }),
    }),
};

// Phase 38: Voice Dubbing
export const voiceDubbingApi = {
  replace: (opts: {
    media_id?: string;
    video_path?: string;
    audio_path?: string;
    audio_media_id?: string;
    keep_original_volume?: number;
    new_audio_volume?: number;
  }) =>
    apiJson<{ output_path: string; status: string }>('/api/v1/voice-dubbing/replace', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
  extract: (opts: { media_id?: string; video_path?: string }) =>
    apiJson<{ output_path: string; status: string }>('/api/v1/voice-dubbing/extract', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
  mute: (opts: { media_id?: string; video_path?: string }) =>
    apiJson<{ output_path: string; status: string }>('/api/v1/voice-dubbing/mute', {
      method: 'POST',
      body: JSON.stringify(opts),
    }),
};

// Phase 39: Content Calendar
export const contentCalendarApi = {
  listEntries: (project_id?: string, platform?: string, status?: string) => {
    const q = new URLSearchParams(
      Object.fromEntries(Object.entries({ project_id, platform, status }).filter(([, v]) => v != null) as [string, string][])
    ).toString();
    return apiJson<{ entries: any[] }>('/api/v1/content-calendar/entries' + (q ? '?' + q : ''));
  },
  createEntry: (data: { project_id: string; title: string; platform: string; scheduled_date: string; description?: string; tags?: string[] }) =>
    apiJson('/api/v1/content-calendar/entries', { method: 'POST', body: JSON.stringify(data) }),
  updateEntry: (id: string, data: Record<string, unknown>) =>
    apiJson('/api/v1/content-calendar/entries/' + id, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteEntry: (id: string) =>
    apiJson('/api/v1/content-calendar/entries/' + id, { method: 'DELETE' }),
  upcoming: (days?: number) =>
    apiJson<{ entries: any[] }>('/api/v1/content-calendar/upcoming' + (days != null ? '?days=' + days : '')),
  platforms: () => apiJson<{ platforms: string[] }>('/api/v1/content-calendar/platforms'),
};

// B-Roll Suggester
export const brollApi = {
  suggest: (script_text: string) =>
    apiJson<{ suggestions: any[]; labels: string[] }>('/api/v1/broll/suggest', {
      method: 'POST',
      body: JSON.stringify({ script_text }),
    }),
  searchQueries: (script_text: string) =>
    apiJson<{ queries: string[] }>('/api/v1/broll/search-queries', {
      method: 'POST',
      body: JSON.stringify({ script_text }),
    }),
};

// Phase 40/46: Billing
export const billingApi = {
  usage: () => apiJson<any>('/api/v1/billing/usage'),
  plans: () => apiJson<{ plans: any[]; current_plan?: string }>('/api/v1/billing/plans'),
  subscribe: (plan: string) =>
    apiJson('/api/v1/billing/subscribe', { method: 'POST', body: JSON.stringify({ plan }) }),
};

// Phase 20: Media Management (Bins, Tags, Markers)
export const mediaManagementApi = {
  getOverview: (projectId: string) =>
    apiJson<{ bins: any[]; tags_by_asset: Record<string, string[]>; markers_by_asset: Record<string, any[]> }>(
      `/api/v1/media-management/projects/${projectId}/overview`
    ),
  createBin: (projectId: string, name: string, parent_id?: string) =>
    apiJson(`/api/v1/media-management/projects/${projectId}/bins`, {
      method: 'POST',
      body: JSON.stringify({ name, parent_id }),
    }),
  deleteBin: (projectId: string, binId: string) =>
    apiJson(`/api/v1/media-management/projects/${projectId}/bins/${binId}`, { method: 'DELETE' }),
  assignAsset: (projectId: string, binId: string, media_id: string) =>
    apiJson(`/api/v1/media-management/projects/${projectId}/bins/${binId}/assets`, {
      method: 'POST',
      body: JSON.stringify({ media_id }),
    }),
  removeAsset: (projectId: string, binId: string, mediaId: string) =>
    apiJson(`/api/v1/media-management/projects/${projectId}/bins/${binId}/assets/${mediaId}`, {
      method: 'DELETE',
    }),
  addTag: (mediaId: string, name: string) =>
    apiJson<{ media_id: string; tags: string[] }>(`/api/v1/media-management/assets/${mediaId}/tags`, {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  removeTag: (mediaId: string, tagName: string) =>
    apiJson<{ media_id: string; tags: string[] }>(
      `/api/v1/media-management/assets/${mediaId}/tags/${encodeURIComponent(tagName)}`,
      { method: 'DELETE' }
    ),
  addMarker: (mediaId: string, timestamp: number, name: string, color?: string) =>
    apiJson(`/api/v1/media-management/assets/${mediaId}/markers`, {
      method: 'POST',
      body: JSON.stringify({ timestamp, name, color }),
    }),
  deleteMarker: (mediaId: string, markerId: string) =>
    apiJson(`/api/v1/media-management/assets/${mediaId}/markers/${markerId}`, {
      method: 'DELETE',
    }),
};

// Phase 15: Image Editing & Ken Burns
export const imageEditingApi = {
  adjust: (payload: {
    media_id?: string;
    brightness?: number;
    contrast?: number;
    saturation?: number;
    sharpness?: number;
    blur?: number;
    rotate?: number;
    flip_horizontal?: boolean;
    flip_vertical?: boolean;
    preset?: string;
    output_format?: string;
  }) =>
    apiJson<any>('/api/v1/image-editing/adjust', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  upsertKenBurns: (payload: {
    timeline_id: string;
    media_asset_id: string;
    track_item_id?: string;
    start_time?: number;
    duration?: number;
    start_zoom?: number;
    end_zoom?: number;
    pan_direction?: string;
  }) =>
    apiJson<any>('/api/v1/image-editing/ken-burns', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listKenBurns: (timelineId: string) =>
    apiJson<{ entries: any[] }>(`/api/v1/image-editing/timelines/${timelineId}/ken-burns`),
};

// Phase 22: Interchange (EDL / FCPXML / XMEML / OTIO)
export const interchangeApi = {
  exportTimeline: (timelineId: string, format: string) =>
    apiJson<{ format: string; filename: string; mime_type: string; content: string }>(
      `/api/v1/interchange/timelines/${timelineId}/export?format=${encodeURIComponent(format)}`
    ),
  importTimeline: (projectId: string, format: string, content: string, fps = 30) =>
    apiJson<{ timeline_id: string; version_number: number }>(
      `/api/v1/interchange/projects/${projectId}/import`,
      { method: 'POST', body: JSON.stringify({ format, content, fps }) }
    ),
};

// Phase 18: Screenplay
export const screenplayApi = {
  listByProject: (projectId: string) =>
    apiJson<any[]>(`/api/v1/screenplay/project/${projectId}`),
  get: (screenplayId: string) =>
    apiJson<any>(`/api/v1/screenplay/${screenplayId}`),
  parseImport: (project_id: string, script_text: string, title?: string) =>
    apiJson<any>('/api/v1/screenplay/parse', {
      method: 'POST',
      body: JSON.stringify({ project_id, script_text, title }),
    }),
  linkTake: (sceneId: string, media_asset_id: string, take_number = 1, is_circle_take = true) =>
    apiJson<any>(`/api/v1/screenplay/scenes/${sceneId}/takes`, {
      method: 'POST',
      body: JSON.stringify({ media_asset_id, take_number, is_circle_take }),
    }),
  generateShotlist: (screenplayId: string) =>
    apiJson<{ screenplay_id: string; shotlist: any[] }>(
      `/api/v1/screenplay/${screenplayId}/generate-shotlist`,
      { method: 'POST' }
    ),
};

// Phase 30 & 31: Review Links
export const reviewLinksApi = {
  list: (projectId: string) =>
    apiJson<{ links: any[] }>(`/api/v1/collaboration/projects/${projectId}/review-links`),
  create: (projectId: string, opts?: { password?: string; expires_in_hours?: number }) =>
    apiJson<any>(`/api/v1/collaboration/projects/${projectId}/review-links`, {
      method: 'POST',
      body: JSON.stringify(opts || {}),
    }),
  revoke: (projectId: string, linkId: string) =>
    apiJson(`/api/v1/collaboration/projects/${projectId}/review-links/${linkId}`, {
      method: 'DELETE',
    }),
};

// Public review portal (/review/[token]). Uses fetchWithAuth (raw Response)
// instead of the axios client so a 401 "password required" response is handled
// by the portal page instead of triggering the axios 401 -> /login redirect.
export interface ReviewPortalComment {
  id: string;
  text: string;
  timestamp_seconds: number;
  status: string;
  created_at: string;
}

export interface ReviewPortalData {
  video?: {
    render_job_id: string;
    timeline_id?: string | null;
    duration_seconds?: number | null;
    stream_path: string;
  } | null;
  token: string;
  project: { id: string; name: string; platform?: string | null };
  timeline: { id: string; version_number: number; total_duration: number } | null;
  comments: ReviewPortalComment[];
}

export type ReviewDecision = 'pending' | 'approved' | 'rejected' | 'needs_revision';

export const reviewPortalApi = {
  get: (token: string, password?: string) =>
    fetchWithAuth(`/api/v1/collaboration/review/${token}`, {
      headers: password ? { 'X-Review-Password': password } : undefined,
    }),
  submitFeedback: (
    token: string,
    body: { text?: string; timestamp_seconds?: number; decision?: ReviewDecision; password?: string }
  ) =>
    fetchWithAuth(`/api/v1/collaboration/review/${token}/feedback`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(body.password ? { 'X-Review-Password': body.password } : {}),
      },
      body: JSON.stringify(body),
    }),
};

// Phase 40: Privacy
export const privacyApi = {
  getSettings: () => apiJson<any>('/api/v1/privacy/settings'),
  updateSettings: (payload: { ai_training_opt_in?: boolean; analytics_opt_in?: boolean; retention_days?: number }) =>
    apiJson<any>('/api/v1/privacy/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  exportData: () => apiJson<any>('/api/v1/privacy/export'),
};

// Phase 6/23/30/34/42/45: Advanced Trims, Capabilities, Locks, Auto-Shorts, Operations
export const nleAdvancedApi = {
  trimAdvanced: (
    projectId: string,
    timelineId: string,
    payload: { mode: 'ripple_trim' | 'roll_edit' | 'slip_clip' | 'slide_clip'; clip_id: string; delta_seconds: number; edge?: 'start' | 'end' }
  ) =>
    apiJson(`/api/v1/projects/${projectId}/timelines/${timelineId}/trim-advanced`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  renderCapabilities: () =>
    apiJson<{
      ffmpeg_available: boolean;
      hardware_encoders: Record<string, boolean>;
      compiled_encoders?: Record<string, boolean>;
      recommended_hwaccel: string | null;
      fallback_encoder?: string;
    }>('/api/v1/rendering/capabilities'),
  autoShorts: (timeline_id: string, platform = 'youtube_shorts', max_clips = 3, max_seconds = 45) =>
    apiJson<{ shorts: any[]; count: number }>('/api/v1/social-ai/auto-shorts', {
      method: 'POST',
      body: JSON.stringify({ timeline_id, platform, max_clips, max_seconds }),
    }),
  acquireLock: (timelineId: string) =>
    apiJson(`/api/v1/collaboration/timelines/${timelineId}/lock`, { method: 'POST' }),
  releaseLock: (timelineId: string) =>
    apiJson(`/api/v1/collaboration/timelines/${timelineId}/lock`, { method: 'DELETE' }),
  getLock: (timelineId: string) =>
    apiJson<{ locked: boolean; locked_by?: string }>(`/api/v1/collaboration/timelines/${timelineId}/lock`),
  getProjectPermissions: (projectId: string) =>
    apiJson<{ project_id: string; user_id: string; role: string; can_view: boolean; can_comment: boolean; can_edit: boolean; can_manage_members: boolean; is_owner: boolean }>(
      `/api/v1/collaboration/projects/${projectId}/permissions`
    ),
  listProjectMembers: (projectId: string) =>
    apiJson<{ project_id: string; members: Array<{ user_id: string; email: string; full_name?: string; role: string }> }>(
      `/api/v1/collaboration/projects/${projectId}/members`
    ),
  inviteProjectMember: (projectId: string, email: string, role: string) =>
    apiJson<any>(`/api/v1/collaboration/projects/${projectId}/members`, {
      method: 'POST',
      body: JSON.stringify({ email, role }),
    }),
  removeProjectMember: (projectId: string, memberUserId: string) =>
    apiJson(`/api/v1/collaboration/projects/${projectId}/members/${memberUserId}`, {
      method: 'DELETE',
    }),
};

export const adminOpsApi = {
  stats: () => apiJson<any>('/api/v1/admin/system/stats'),
  metrics: () => apiJson<any>('/api/v1/admin/system/metrics'),
  queues: () => apiJson<any>('/api/v1/admin/system/queues'),
  benchmark: () => apiJson<any>('/api/v1/admin/system/benchmark'),
  recover: (staleMinutes = 30) =>
    apiJson<any>(`/api/v1/admin/system/recover?stale_minutes=${staleMinutes}`, { method: 'POST' }),
  projects: () => apiJson<{ projects: any[] }>('/api/v1/admin/system/projects'),
  backupProject: (projectId: string) =>
    apiJson<any>(`/api/v1/admin/system/projects/${projectId}/backup`, { method: 'POST' }),
  listBackups: (projectId: string) =>
    apiJson<{ backups: any[] }>(`/api/v1/admin/system/projects/${projectId}/backups`),
  restoreBackup: (projectId: string, filename: string) =>
    apiJson<any>(`/api/v1/admin/system/projects/${projectId}/restore`, {
      method: 'POST',
      body: JSON.stringify({ filename }),
    }),
  runEvalSuite: () => apiJson<any>('/api/v1/admin/system/eval'),
};

// Perception + storyline (Phase 2). Backend contract:
//   POST /projects/{id}/perception/run
//   GET  /projects/{id}/perception/events
//   GET  /projects/{id}/perception/summary
// A 501 from any of these means perception is disabled in this deployment;
// callers must surface that honestly instead of showing placeholder data.
// Requests go through the shared axios client, so the cookie session and the
// double-submit X-CSRF-Token header (request interceptor above) apply.
export type PerceptionEventKind =
  | 'object_detection'
  | 'ocr_text'
  | 'transcript'
  | 'dialogue'
  | (string & {});

export interface PerceptionEvent {
  id?: string;
  kind?: PerceptionEventKind;
  /** Alternate kind spellings tolerated until the backend contract settles. */
  type?: string;
  event_type?: string;
  category?: string;
  label?: string | null;
  text?: string | null;
  transcript?: string | null;
  confidence?: number | null;
  score?: number | null;
  start_time?: number | null;
  end_time?: number | null;
  timestamp?: number | null;
  time?: number | null;
  start?: number | null;
  media_id?: string | null;
  media_asset_id?: string | null;
  bbox?: number[] | Record<string, number> | null;
  metadata?: Record<string, unknown> | null;
  details?: Record<string, unknown> | null;
  source?: string | null;
  model_name?: string | null;
  created_at?: string | null;
  [key: string]: unknown;
}

export interface PerceptionEventsResponse {
  events?: PerceptionEvent[];
  items?: PerceptionEvent[];
  total?: number;
  count?: number;
  [key: string]: unknown;
}

export interface PerceptionSummary {
  perception_enabled?: boolean;
  transcription_enabled?: boolean;
  event_count?: number;
  counts_by_source?: Record<string, number>;
  objects?: Record<string, number>;
  notes?: string[];
  enabled?: boolean;
  status?: string;
  message?: string;
  total_events?: number;
  total?: number;
  count?: number;
  counts_by_kind?: Record<string, number>;
  by_kind?: Record<string, number>;
  kind_counts?: Record<string, number>;
  media_count?: number;
  last_run_at?: string | null;
  updated_at?: string | null;
  summary?: PerceptionSummary;
  [key: string]: unknown;
}

export interface PerceptionRunRequest {
  media_asset_id?: string;
  kinds?: string[];
}

export interface PerceptionRunResponse {
  project_id?: string;
  runs?: Array<Record<string, unknown>>;
  total_events_created?: number;
  status?: string;
  message?: string;
  job_id?: string;
  events_created?: number;
  events_count?: number;
  total_events?: number;
  [key: string]: unknown;
}

export interface PerceptionEventsParams {
  kind?: string;
  mediaId?: string;
  limit?: number;
  offset?: number;
}

/** Story candidate as returned by POST /projects/{id}/ai-director/analyze. */
export interface StoryCandidateSummary {
  id?: string;
  title?: string | null;
  description?: string | null;
  confidence?: number | null;
  /** Present when the storyline backend reports a generation mode. */
  mode?: string | null;
  structure_type?: string | null;
  status?: string | null;
  estimated_duration?: number | null;
  themes?: string[];
  perception_event_count?: number;
  [key: string]: unknown;
}

export function runPerception(projectId: string, body?: PerceptionRunRequest) {
  return api.post<PerceptionRunResponse>(`/projects/${projectId}/perception/run`, body ?? {});
}

export function getPerceptionEvents(projectId: string, params?: PerceptionEventsParams) {
  return api.get<PerceptionEventsResponse | PerceptionEvent[]>(
    `/projects/${projectId}/perception/events`,
    {
      params: {
        ...(params?.kind ? { kind: params.kind } : {}),
        ...(params?.mediaId ? { media_asset_id: params.mediaId } : {}),
        ...(params?.limit != null ? { limit: params.limit } : {}),
        ...(params?.offset != null ? { skip: params.offset } : {}),
      },
    }
  );
}

export function getPerceptionSummary(projectId: string) {
  return api.get<PerceptionSummary>(`/projects/${projectId}/perception/summary`);
}


// Auto pro-editor ("bolkar edit") + built-in template catalog.
// Backend contract:
//   POST /projects/{id}/auto-editor {instruction, media_asset_ids,
//     duration_seconds, aspect_ratio, template_slug, render}
//   GET  /templates/catalog?q=&group=&category=&aspect_ratio=
//   POST /templates/catalog/{slug}/apply {project_id, media_asset_ids,
//     instruction?}
// Background har template par: rang/gradient/apni photo-video/blur/
// transparent + adjust (zoom/position/blur/brightness/opacity).
export interface BackgroundOption {
  type: 'none' | 'solid' | 'gradient' | 'media' | 'blur' | 'transparent';
  color?: string;
  color2?: string;
  preset?: string;
  direction?: 'vertical' | 'horizontal' | 'diagonal' | 'diagonal_up';
  fit?: 'fill' | 'fit' | 'stretch';
  media_asset_id?: string;
  scale?: number;
  position_x?: number;
  position_y?: number;
  blur?: number;
  brightness?: number;
  opacity?: number;
  overlay?: number;
  fg_scale?: number;
  fg_position_x?: number;
  fg_position_y?: number;
}
// Animation har video par, default ON (video jeevant lage, static
// nahi). 'auto' = style preset ke hisaab se backend chune.
export interface AnimationConfig {
  enabled: boolean;
  style: 'mazedaar' | 'professional' | 'shaant';
  speed: number; // 0.25-3, default 1
  intensity: number; // 0-2, default 1
  entrance: 'auto' | 'pop' | 'bounce' | 'slide_up' | 'slide_left'
    | 'slide_right' | 'flip' | 'fade_zoom' | 'none';
  photo_motion: 'auto' | 'zoom_in' | 'zoom_out' | 'pan_left'
    | 'pan_right' | 'pan_up' | 'pan_down' | 'none';
  text_animation: 'auto' | 'pop' | 'bounce' | 'slide_up'
    | 'typewriter' | 'word_by_word' | 'glow' | 'fade' | 'none';
  background_fx: 'auto' | 'confetti' | 'stars' | 'shapes' | 'pulse'
    | 'gradient_shift' | 'none';
  transition_style: 'auto' | 'zoom_punch' | 'whip_pan' | 'cube_flip'
    | 'page_turn' | 'fade' | 'none';
}
export interface AutoEditorRequest {
  instruction: string;
  media_asset_ids?: string[];
  duration_seconds?: number;
  aspect_ratio?: string;
  template_slug?: string;
  render?: 'preview' | 'export' | 'none';
  animation?: AnimationConfig;
  background?: BackgroundOption;
  background_scope?: 'all' | 'slot';
  background_slot?: number;
  background_asset_id?: string;
}
export interface AutoEditorResult {
  timeline_id?: string;
  version_number?: number;
  mode?: string;
  aspect_ratio?: string;
  duration_seconds?: number;
  explanations?: string[];
  decisions?: Array<{ time: number; decision: string }>;
  missing_requests?: Array<{ requested: string; note: string }>;
  warnings?: string[];
  render_job_id?: string | null;
  render_status?: string | null;
  [key: string]: unknown;
}
export function runAutoEditor(projectId: string, body: AutoEditorRequest) {
  return api.post<AutoEditorResult>(`/projects/${projectId}/auto-editor`, body);
}

// External-integration availability (honest status, no fake success).
// GET /integrations/status -> per-integration status/detail/setup.
export type IntegrationState =
  | 'available' | 'disabled' | 'not_configured' | 'unavailable' | 'not_supported';
export interface IntegrationEntry {
  status: IntegrationState;
  detail: string;
  setup: string;
  [key: string]: unknown;
}
export interface IntegrationsStatus {
  integrations: Record<string, IntegrationEntry>;
  note: string;
}
export function getIntegrationsStatus() {
  return api.get<IntegrationsStatus>('/integrations/status');
}
export interface CatalogTemplate {
  slug: string;
  name: string;
  category: string;
  category_name: string;
  group: string;
  description: string;
  aspect_ratio: string;
  duration_seconds: number;
  slot_count: number;
  pace: string;
  music_mood: string;
  three_d: boolean;
  preview_kind: string;
  preview_note: string;
  preview_gradient: string[];
}
export interface CatalogResponse {
  templates: CatalogTemplate[];
  total: number;
  catalog_total: number;
  categories: string[];
  groups: string[];
}
export function listTemplateCatalog(params?: {
  q?: string; group?: string; category?: string; aspect_ratio?: string; section?: string;
  limit?: number; offset?: number;
}) {
  return api.get<CatalogResponse>('/templates/catalog', { params });
}
export function applyCatalogTemplate(
  slug: string,
  body: { project_id: string; media_asset_ids: string[]; instruction?: string; render?: 'preview' | 'export' | 'none'; duration_seconds?: number; aspect_ratio?: string; animation?: AnimationConfig; background?: BackgroundOption; background_scope?: 'all' | 'slot'; background_slot?: number; background_asset_id?: string }
) {
  return api.post<AutoEditorResult & { template_slug: string }>(
    `/templates/catalog/${slug}/apply`, body);
}
