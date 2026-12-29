'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import dynamic from 'next/dynamic';
import {
  AlertCircle, ArrowLeft, Check, ChevronDown, Clapperboard, Film, FolderOpen,
  Layers3, Loader2, MonitorPlay, Plus, RefreshCw, Scissors, Share2, Sparkles, Subtitles, Upload,
  Wand2, X,
} from 'lucide-react';
import { StoryCandidateSummary, aiDirectorApi, generateSubtitles, getSubtitles, mediaApi, multicamApi, projectsApi, renderingApi, templateApi } from '@/lib/api';
import { Timeline } from '@/components/timeline';
import { useProjectStore } from '@/lib/store';
import { MediaAsset, Project, RenderPreset } from '@/types';
import {
  CanonicalTrack, DirectorDecision, EditorTimeline, SavedTemplate, TimelineJSON,
  errorMessage, isConflict, reconcileTracks, sortTimelinesNewest, timecode, toTracks,
} from '@/lib/editor';

import { NLCommandBar } from '@/components/editor/NLCommandBar';
import { LogoutButton } from '@/components/LogoutButton';
import { useTimelineStore } from '@/store/timelineStore';

// Inspector/bin panels and modals are only rendered behind a tab, bin mode,
// or button, so they are code-split out of the editor's first load instead
// of shipping all ~35 panels to every project open.

function PanelLoading() {
  return (
    <div role="status" className="director-empty">
      <Loader2 size={22} className="animate-spin" />
      <strong>Loading panel…</strong>
    </div>
  );
}

const SemanticSearchPanel = dynamic(() => import('@/components/search/SemanticSearchPanel').then((m) => m.SemanticSearchPanel), { loading: PanelLoading });
const AngleViewer = dynamic(() => import('@/components/multicam/AngleViewer').then((m) => m.AngleViewer), { loading: PanelLoading });
const HistoryPanel = dynamic(() => import('@/components/project/HistoryPanel').then((m) => m.HistoryPanel), { loading: PanelLoading });
const ExportModal = dynamic(() => import('@/components/rendering/ExportModal').then((m) => m.ExportModal), { loading: () => null });
const AICriticPanel = dynamic(() => import('@/components/ai/AICriticPanel').then((m) => m.AICriticPanel), { loading: PanelLoading });
const SmartCutPanel = dynamic(() => import('@/components/editing/SmartCutPanel').then((m) => m.SmartCutPanel), { loading: PanelLoading });
const LumetriPanel = dynamic(() => import('@/components/color/LumetriPanel').then((m) => m.LumetriPanel), { loading: PanelLoading });
const SpeedRampPanel = dynamic(() => import('@/components/editing/SpeedRampPanel').then((m) => m.SpeedRampPanel), { loading: PanelLoading });
const BatchExportPanel = dynamic(() => import('@/components/rendering/BatchExportPanel').then((m) => m.BatchExportPanel), { loading: PanelLoading });
const ChaptersPanel = dynamic(() => import('@/components/editing/ChaptersPanel').then((m) => m.ChaptersPanel), { loading: PanelLoading });
const ThumbnailPanel = dynamic(() => import('@/components/rendering/ThumbnailPanel').then((m) => m.ThumbnailPanel), { loading: PanelLoading });
const TitleCardsPanel = dynamic(() => import('@/components/graphics/TitleCardsPanel').then((m) => m.TitleCardsPanel), { loading: PanelLoading });
const MotionTrackingPanel = dynamic(() => import('@/components/effects/MotionTrackingPanel').then((m) => m.MotionTrackingPanel), { loading: PanelLoading });
const ScriptToVideoPanel = dynamic(() => import('@/components/editing/ScriptToVideoPanel').then((m) => m.ScriptToVideoPanel), { loading: PanelLoading });
const VoiceDubbingPanel = dynamic(() => import('@/components/audio/VoiceDubbingPanel').then((m) => m.VoiceDubbingPanel), { loading: PanelLoading });
const ContentCalendarPanel = dynamic(() => import('@/components/project/ContentCalendarPanel').then((m) => m.ContentCalendarPanel), { loading: PanelLoading });
const PluginManagerPanel = dynamic(() => import('@/components/project/PluginManagerPanel').then((m) => m.PluginManagerPanel), { loading: PanelLoading });
const BRollSuggesterPanel = dynamic(() => import('@/components/ai/BRollSuggesterPanel').then((m) => m.BRollSuggesterPanel), { loading: PanelLoading });
const AIMemoryPanel = dynamic(() => import('@/components/ai/AIMemoryPanel').then((m) => m.AIMemoryPanel), { loading: PanelLoading });
const ErrorLearningPanel = dynamic(() => import('@/components/ai/ErrorLearningPanel').then((m) => m.ErrorLearningPanel), { loading: PanelLoading });
const SocialAIPanel = dynamic(() => import('@/components/ai/SocialAIPanel').then((m) => m.SocialAIPanel), { loading: PanelLoading });
const BillingPanel = dynamic(() => import('@/components/project/BillingPanel').then((m) => m.BillingPanel), { loading: PanelLoading });
const TranscriptPanel = dynamic(() => import('@/components/transcript/TranscriptPanel').then((m) => m.TranscriptPanel), { loading: PanelLoading });
const TransformPanel = dynamic(() => import('@/components/compositing/TransformPanel').then((m) => m.TransformPanel), { loading: PanelLoading });
const EffectsPanel = dynamic(() => import('@/components/effects/EffectsPanel').then((m) => m.EffectsPanel), { loading: PanelLoading });
const EssentialGraphicsPanel = dynamic(() => import('@/components/graphics/EssentialGraphicsPanel').then((m) => m.EssentialGraphicsPanel), { loading: PanelLoading });
const AudioMixer = dynamic(() => import('@/components/audio/AudioMixer').then((m) => m.AudioMixer), { loading: PanelLoading });
const CommentPanel = dynamic(() => import('@/components/review/CommentPanel').then((m) => m.CommentPanel), { loading: PanelLoading });
const ShareModal = dynamic(() => import('@/components/review/ShareModal').then((m) => m.ShareModal), { loading: () => null });
const ProjectBin = dynamic(() => import('@/components/media/ProjectBin').then((m) => m.ProjectBin), { loading: PanelLoading });
const ImageProperties = dynamic(() => import('@/components/media/ImageProperties').then((m) => m.ImageProperties), { loading: PanelLoading });
const ExportInterchangeModal = dynamic(() => import('@/components/project/ExportInterchangeModal').then((m) => m.ExportInterchangeModal), { loading: () => null });
const ScreenplayPanel = dynamic(() => import('@/components/film/ScreenplayPanel').then((m) => m.ScreenplayPanel), { loading: PanelLoading });
const PerceptionPanel = dynamic(() => import('@/components/ai/PerceptionPanel').then((m) => m.PerceptionPanel), { loading: PanelLoading });
const TemplateFlowPanel = dynamic(() => import('@/components/templates/TemplateFlowPanel').then((m) => m.TemplateFlowPanel), { loading: PanelLoading });
const AutoProPanel = dynamic(() => import('@/components/ai/AutoProPanel').then((m) => m.AutoProPanel), { loading: PanelLoading });
const RenderJobList = dynamic(() => import('@/components/rendering/RenderJobList').then((m) => m.RenderJobList), { loading: PanelLoading });
import { CollaborationBar } from '@/components/review/CollaborationBar';

type Monitor = 'program' | 'source';
type BinMode = 'media' | 'bins' | 'reference' | 'search' | 'multicam';
type InspectorTab =
  | 'auto'
  | 'timeline' | 'critic' | 'smartcut' | 'color' | 'history' | 'audio' | 'render'
  | 'transcript' | 'effects' | 'compositing' | 'graphics' | 'image' | 'screenplay' | 'review'
  | 'speed' | 'batch' | 'chapters' | 'thumbnail' | 'titles' | 'motion' | 'script'
  | 'dub' | 'calendar' | 'plugins' | 'broll' | 'memory' | 'errors' | 'social' | 'billing' | 'perception' | 'template';

function ErrorNotice({ children, onRetry }: { children: string; onRetry?: () => void }) {
  return <div className="director-notice error" role="alert"><AlertCircle size={15} /><span className="flex-1">{children}</span>{onRetry && <button className="director-btn" onClick={onRetry}>Retry</button>}</div>;
}

function Badge({ status }: { status: string }) {
  const tone = ['ready', 'uploaded', 'completed'].includes(status.toLowerCase()) ? 'good' : ['failed', 'error'].includes(status.toLowerCase()) ? 'bad' : 'busy';
  return <span className={`director-badge ${tone}`}>{status}</span>;
}

export default function ProjectDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const projectId = params.id;
  const projects = useProjectStore((state) => state.projects);
  const setCurrentProject = useProjectStore((state) => state.setCurrentProject);
  const removeProject = useProjectStore((state) => state.removeProject);
  const [project, setProject] = useState<Project | null>(null);
  const [media, setMedia] = useState<MediaAsset[]>([]);
  const [timelines, setTimelines] = useState<EditorTimeline[]>([]);
  const [selectedTimelineId, setSelectedTimelineId] = useState('');
  const [templates, setTemplates] = useState<SavedTemplate[]>([]);
  const [presets, setPresets] = useState<RenderPreset[]>([]);
  const [selectedMediaId, setSelectedMediaId] = useState('');
  const [referenceId, setReferenceId] = useState('');
  const [rawIds, setRawIds] = useState<string[]>([]);
  const [binMode, setBinMode] = useState<BinMode>('media');
  const [monitor, setMonitor] = useState<Monitor>('program');
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('auto');
  const [isExportModalOpen, setIsExportModalOpen] = useState(false);
  const [isShareModalOpen, setIsShareModalOpen] = useState(false);
  const [isInterchangeModalOpen, setIsInterchangeModalOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [mediaLoading, setMediaLoading] = useState(false);
  const [mediaTotal, setMediaTotal] = useState(0);
  const [mediaPage, setMediaPage] = useState(1);
  const [mediaError, setMediaError] = useState('');
  const [templatesError, setTemplatesError] = useState('');
  const [presetsError, setPresetsError] = useState('');
  const [pageError, setPageError] = useState('');
  const [timelineError, setTimelineError] = useState('');
  const [templateMessage, setTemplateMessage] = useState('');
  const [aiMessage, setAiMessage] = useState('');
  const [aiRunning, setAiRunning] = useState(false);
  const [storyCandidates, setStoryCandidates] = useState<StoryCandidateSummary[]>([]);
  const [selectedStoryId, setSelectedStoryId] = useState<string | undefined>(undefined);
  const [templateBusy, setTemplateBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [renderingPreview, setRenderingPreview] = useState(false);
  const [renderingExport, setRenderingExport] = useState(false);
  const [refreshJobs, setRefreshJobs] = useState(0);
  const [selectedPresetId, setSelectedPresetId] = useState('');
  const [programUrl, setProgramUrl] = useState<string | null>(null);
  const [sourceUrl, setSourceUrl] = useState<string | null>(null);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [sourceError, setSourceError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [subtitleVttUrl, setSubtitleVttUrl] = useState<string | null>(null);
  const [subtitlesEnabled, setSubtitlesEnabled] = useState(true);
  const [genSubsBusy, setGenSubsBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const programVideoRef = useRef<HTMLVideoElement>(null);
  const sourceVideoRef = useRef<HTMLVideoElement>(null);

  const selectedClipId = useTimelineStore((state) => state.selectedClipId);
  const currentTime = useTimelineStore((state) => state.currentTime);
  const setStoreCurrentTime = useTimelineStore((state) => state.setCurrentTime);
  const handleSeek = useCallback((timestamp: number) => {
    if (Math.abs(useTimelineStore.getState().currentTime - timestamp) > 0.01) {
      setStoreCurrentTime(timestamp);
    }
    const vid = monitor === 'program' ? programVideoRef.current : sourceVideoRef.current;
    // Guard against timeupdate feedback seeking the video backwards.
    if (vid && Math.abs(vid.currentTime - timestamp) > 0.35) {
      vid.currentTime = timestamp;
    }
  }, [monitor, setStoreCurrentTime]);
  const handleVideoTimeUpdate = (e: React.SyntheticEvent<HTMLVideoElement>) => {
    const t = e.currentTarget.currentTime;
    if (Math.abs(useTimelineStore.getState().currentTime - t) > 0.25) {
      setStoreCurrentTime(t);
    }
  };
  const handlePlaybackRate = (rate: number) => {
    const vid = monitor === 'program' ? programVideoRef.current : sourceVideoRef.current;
    if (!vid) return;
    if (rate === 0) {
      vid.pause();
    } else {
      vid.playbackRate = Math.max(0.25, Math.min(4, Math.abs(rate)));
      void vid.play().catch(() => {});
    }
  };
  const selectedTimeline = useMemo(() => timelines.find(item => item.id === selectedTimelineId), [timelines, selectedTimelineId]);
  const selectedMedia = useMemo(() => media.find(item => item.id === selectedMediaId), [media, selectedMediaId]);
  const tracks = useMemo(() => toTracks(selectedTimeline, media), [selectedTimeline, media]);
  const decisions = useMemo(() => selectedTimeline?.timeline_json.metadata?.director?.decisions || [], [selectedTimeline]);
  const stages = useMemo(() => selectedTimeline?.timeline_json.metadata?.director?.stages || [], [selectedTimeline]);
  const clipCount = useMemo(() => tracks.reduce((total, track) => total + track.clips.length, 0), [tracks]);

  const fetchTimelines = useCallback(async (selectId?: string) => {
    const response = await aiDirectorApi.listTimelines(projectId);
    const data = Array.isArray(response.data) ? response.data : response.data?.timelines;
    if (!Array.isArray(data)) throw new Error('Timeline response was not an array.');
    // Newest generated timeline first (created_at), not highest edit
    // counter — a fresh AI/template timeline is v1 and must auto-select.
    const sorted = sortTimelinesNewest(data as EditorTimeline[]);
    setTimelines(sorted);
    setSelectedTimelineId(current =>
      selectId && sorted.some(item => item.id === selectId) ? selectId
        : sorted.some(item => item.id === current) ? current : sorted[0]?.id || '');
    return sorted;
  }, [projectId]);

  const fetchMedia = useCallback(async () => {
    setMediaLoading(true); setMediaError('');
    try {
      const response = await mediaApi.list(projectId, 1, 20);
      const assets: MediaAsset[] = response.data.media_assets || [];
      setMedia(assets);
      setMediaTotal(response.data.total ?? assets.length);
      setMediaPage(1);
      setSelectedMediaId(current => assets.some(item => item.id === current) ? current : assets[0]?.id || '');
    } catch (error) { setMediaError(errorMessage(error, 'Could not load media bin.')); }
    finally { setMediaLoading(false); }
  }, [projectId]);
  const loadMoreMedia = async () => {
    setMediaLoading(true); setMediaError('');
    try {
      const response = await mediaApi.list(projectId, mediaPage + 1, 20);
      const more: MediaAsset[] = response.data.media_assets || [];
      setMedia(current => [...current, ...more.filter(a => !current.some(x => x.id === a.id))]);
      setMediaTotal(response.data.total ?? mediaTotal);
      setMediaPage(mediaPage + 1);
    } catch (error) { setMediaError(errorMessage(error, 'Could not load more media.')); }
    finally { setMediaLoading(false); }
  };

  const loadProject = useCallback(async () => {
    setIsLoading(true); setPageError('');
    try {
      const [projectResponse] = await Promise.all([projectsApi.get(projectId), fetchMedia(), fetchTimelines()]);
      setProject(projectResponse.data); setCurrentProject(projectResponse.data);
      try {
        const templateResponse = await templateApi.list();
        setTemplates(Array.isArray(templateResponse.data) ? templateResponse.data : templateResponse.data?.templates || []);
        setTemplatesError('');
      } catch (error) { setTemplatesError(errorMessage(error, 'Could not load saved templates.')); }
      try {
        const presetResponse = await renderingApi.listRenderPresets();
        const available: RenderPreset[] = presetResponse.data.presets || [];
        setPresets(available); setSelectedPresetId(current => current || available.find(item => item.is_default)?.id || available[0]?.id || '');
        setPresetsError('');
      } catch (error) { setPresetsError(errorMessage(error, 'Could not load render presets.')); }
    } catch (error) { setPageError(errorMessage(error, 'Could not load this project.')); }
    finally { setIsLoading(false); }
  }, [fetchMedia, fetchTimelines, projectId, setCurrentProject]);

  useEffect(() => { void loadProject(); }, [loadProject]);

  // Source media is fetched through the authenticated axios client. No token
  // is ever put in a media URL. Blob URLs are revoked when the selection changes.
  useEffect(() => {
    if (!selectedMedia || selectedMedia.media_type !== 'video') { setSourceUrl(null); return; }
    const controller = new AbortController(); let objectUrl: string | null = null;
    setSourceLoading(true); setSourceError('');
    // Signed URL streams with range requests; blob (whole file in RAM)
    // is only the fallback when signing is unavailable.
    mediaApi.signedUrl(selectedMedia.id).then(async response => {
      if (controller.signal.aborted) return;
      const { apiAbsoluteUrl } = await import('@/lib/api');
      setSourceUrl(apiAbsoluteUrl(response.data.signed_url));
    }).catch(() => mediaApi.streamBlob(selectedMedia.id, controller.signal).then(response => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(response.data); setSourceUrl(objectUrl);
    })).catch(error => { if (!controller.signal.aborted) setSourceError(errorMessage(error, 'Source preview unavailable.')); })
      .finally(() => { if (!controller.signal.aborted) setSourceLoading(false); });
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [selectedMedia]);

  useEffect(() => () => { if (programUrl) URL.revokeObjectURL(programUrl); }, [programUrl]);
  const programTimelineRef = useRef('');
  useEffect(() => {
    if (programTimelineRef.current && programTimelineRef.current !== selectedTimelineId) {
      setProgramUrl(null);
    }
    programTimelineRef.current = selectedTimelineId;
  }, [selectedTimelineId]);

  useEffect(() => {
    if (!selectedMediaId) {
      setSubtitleVttUrl(null);
      return;
    }
    let activeUrl: string | null = null;
    let cancelled = false;
    getSubtitles(selectedMediaId)
      .then((res: any) => {
        if (cancelled) return;
        const srt = typeof res?.data === 'string' ? res.data : (typeof res === 'string' ? res : '');
        if (srt && srt.trim()) {
          const vtt = `WEBVTT\n\n${srt.replace(/\r\n/g, '\n').replace(/\r/g, '\n').replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, '$1.$2')}`;
          activeUrl = URL.createObjectURL(new Blob([vtt], { type: 'text/vtt' }));
          setSubtitleVttUrl(activeUrl);
        } else {
          setSubtitleVttUrl(null);
        }
      })
      .catch(() => {
        if (!cancelled) setSubtitleVttUrl(null);
      });
    return () => {
      cancelled = true;
      if (activeUrl) URL.revokeObjectURL(activeUrl);
    };
  }, [selectedMediaId]);

  const handleGenerateSubtitles = async () => {
    if (!selectedMediaId) return;
    setGenSubsBusy(true);
    try {
      await generateSubtitles(selectedMediaId);
      const res: any = await getSubtitles(selectedMediaId);
      const srt = typeof res?.data === 'string' ? res.data : (typeof res === 'string' ? res : '');
      if (srt && srt.trim()) {
        const vtt = `WEBVTT\n\n${srt.replace(/\r\n/g, '\n').replace(/\r/g, '\n').replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, '$1.$2')}`;
        setSubtitleVttUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return URL.createObjectURL(new Blob([vtt], { type: 'text/vtt' }));
        });
      } else {
        setPageError('Subtitle generation returned no captions for this media.');
      }
    } catch (error) {
      setPageError(errorMessage(error, 'Subtitle generation failed. Transcription may be unavailable in this build.'));
    } finally {
      setGenSubsBusy(false);
    }
  };

  const upload = async (files: File[]) => {
    setUploading(true); setUploadProgress(0); setPageError('');
    const failures: string[] = [];
    for (const file of files) {
      try {
        const response = await mediaApi.upload(projectId, file, setUploadProgress);
        setMedia(current => [response.data, ...current]);
        setMediaTotal(t => t + 1);
        setSelectedMediaId(response.data.id);
      } catch (error) { failures.push(`${file.name}: ${errorMessage(error, 'Upload failed.')}`); }
    }
    if (failures.length) setPageError(failures.join(' · '));
    setUploading(false);
  };

  const updateTimelineJson = useCallback(async (nextJson: TimelineJSON) => {
    if (!selectedTimeline) throw new Error('No timeline selected.');
    setTimelineError('');
    try {
      const response = await aiDirectorApi.updateTimeline(projectId, selectedTimeline.id, { ...nextJson, expected_version: selectedTimeline.version_number });
      const updated = response.data?.timeline || response.data;
      if (updated?.id && updated?.timeline_json) setTimelines(current => current.map(item => item.id === updated.id ? updated : item));
      else await fetchTimelines(selectedTimeline.id);
      setProgramUrl(null); // rendered output no longer matches the timeline
    } catch (error) {
      if (isConflict(error)) { setTimelineError('This timeline changed elsewhere. Reloaded the latest version; review your edit before saving again.'); await fetchTimelines(selectedTimeline.id); }
      else setTimelineError(errorMessage(error, 'Could not save timeline edit.'));
      throw error; // callers (Timeline rollback, panels) must see failure
    }
  }, [fetchTimelines, projectId, selectedTimeline]);

  /** Canonical patch entry point for inspector panels: they hand back a
   * full next timeline_json (clip.properties / color_settings /
   * graphics_layers) and this saves with expected_version + refresh,
   * so panel writes can no longer stale the editor version. */
  const patchTimelineJson = useCallback(async (nextJson: TimelineJSON) => {
    await updateTimelineJson(nextJson);
  }, [updateTimelineJson]);

  const persistTracks = useCallback(async (nextTracks: Parameters<typeof reconcileTracks>[1]) => {
    if (!selectedTimeline) return;
    try { await updateTimelineJson(reconcileTracks(selectedTimeline.timeline_json, nextTracks)); }
    catch (error) {
      setTimelineError(errorMessage(error, 'Timeline edit was not valid.'));
      throw error;
    }
  }, [selectedTimeline, updateTimelineJson]);

  const settingsTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingSettings = useRef<Partial<TimelineJSON>>({});
  const saveSettings = (patch: Partial<TimelineJSON>) => {
    if (!selectedTimeline) return;
    // Slider ticks coalesce into one PATCH (was a request storm + 409s).
    pendingSettings.current = { ...pendingSettings.current, ...patch };
    if (settingsTimer.current) clearTimeout(settingsTimer.current);
    const timelineSnapshot = selectedTimeline;
    settingsTimer.current = setTimeout(() => {
      const merged = pendingSettings.current;
      pendingSettings.current = {};
      setSettingsSaving(true);
      void updateTimelineJson({ ...timelineSnapshot.timeline_json, ...merged })
        .catch(() => {})
        .finally(() => setSettingsSaving(false));
    }, 600);
  };

  const runDirector = async () => {
    setAiRunning(true); setAiMessage('');
    try {
      const response = await aiDirectorApi.runAIDirector(projectId);
      const result = response.data;
      if (Array.isArray(result?.story_candidates)) setStoryCandidates(result.story_candidates);
      if (result?.selected_story?.id) setSelectedStoryId(String(result.selected_story.id));
      if (!result?.success) setAiMessage(result?.error || 'AI Director could not create a timeline.');
      else { setAiMessage('Analysis complete. The new canonical timeline is ready.'); await fetchTimelines(); }
    } catch (error) { setAiMessage(errorMessage(error, 'AI Director failed.')); }
    finally { setAiRunning(false); }
  };

  const cloneReference = async () => {
    if (!referenceId || rawIds.length === 0) return;
    setTemplateBusy(true); setTemplateMessage('Analysing reference pacing…');
    try { await templateApi.cloneProjectStyle(projectId, referenceId, rawIds); setTemplateMessage('Reference edit persisted as a new timeline.'); await fetchTimelines(); }
    catch (error) { setTemplateMessage(errorMessage(error, 'Reference analysis failed.')); }
    finally { setTemplateBusy(false); }
  };
  const applyTemplate = async (templateId: string) => {
    if (!templateId || rawIds.length === 0) return;
    setTemplateBusy(true); setTemplateMessage('Applying saved template…');
    try { await templateApi.applyProjectStyle(projectId, templateId, rawIds); setTemplateMessage('Saved template applied.'); await fetchTimelines(); }
    catch (error) { setTemplateMessage(errorMessage(error, 'Template application failed.')); }
    finally { setTemplateBusy(false); }
  };

  const queuePreview = async () => {
    if (!selectedTimeline) return;
    setRenderingPreview(true); setTimelineError('');
    try { await renderingApi.createPreviewRender(projectId, selectedTimeline.id); setRefreshJobs(value => value + 1); setInspectorTab('render'); }
    catch (error) { setTimelineError(errorMessage(error, 'Could not queue preview render.')); }
    finally { setRenderingPreview(false); }
  };
  const queueExport = async () => {
    if (!selectedTimeline || !selectedPresetId) return;
    setRenderingExport(true); setTimelineError('');
    try { await renderingApi.createExportRender(projectId, selectedTimeline.id, selectedPresetId); setRefreshJobs(value => value + 1); setInspectorTab('render'); }
    catch (error) { setTimelineError(errorMessage(error, 'Could not queue export.')); }
    finally { setRenderingExport(false); }
  };
  const deleteProject = async () => {
    if (!window.confirm('Delete this project? This cannot be undone.')) return;
    setDeleting(true); try { await projectsApi.delete(projectId); removeProject(projectId); router.push('/projects'); }
    catch (error) { setPageError(errorMessage(error, 'Could not delete project.')); } finally { setDeleting(false); }
  };

  if (isLoading) return <div className="director director-loading" role="status"><div className="flex items-center gap-3"><Loader2 className="animate-spin" size={18} /> Loading project workspace…</div></div>;
  if (!project) return <div className="director director-loading"><div className="max-w-md"><ErrorNotice onRetry={() => void loadProject()}>{pageError || 'Project not found.'}</ErrorNotice><Link className="director-btn mt-4" href="/projects"><ArrowLeft size={14} /> Back to projects</Link></div></div>;

  const json = selectedTimeline?.timeline_json;
  const color = json?.color_settings || {};
  const audio = json?.audio_settings || {};
  const videoMedia = media.filter(item => item.media_type === 'video');
  const ready = (asset: MediaAsset) => asset.status === 'ready' || asset.status === 'uploaded';

  return <div className="director">
    <header className="director-bar">
      <Link href="/projects" className="director-btn ghost icon" aria-label="Back to projects"><ArrowLeft size={16} /></Link>
      <div className="director-mark"><Clapperboard size={19} /></div>
      <div className="min-w-0 flex-1"><div className="director-kicker">AI Video Director / Project</div><h1 className="mt-1 truncate text-base font-semibold">{project.name}</h1></div>
      <div className="hidden items-center gap-3 lg:flex"><span className="director-muted text-[11px]">{media.length} media · {timelines.length} versions</span><Badge status={project.status} /></div>
      <button className="director-btn" onClick={() => void fetchTimelines()} disabled={isLoading}><RefreshCw size={14} /> Refresh</button>
      <button className="director-btn" onClick={() => void runDirector()} disabled={aiRunning || !media.some(item => item.status === 'ready' || item.status === 'uploaded')}>{aiRunning ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} {aiRunning ? 'Analysing…' : 'AI auto edit'}</button>
      <button className="director-btn" onClick={() => setIsShareModalOpen(true)}><Share2 size={14} /> Share</button>
      <button className="director-btn" onClick={() => setIsInterchangeModalOpen(true)} disabled={!selectedTimeline}>EDL / XML</button>
      <button className="director-btn primary" onClick={() => setIsExportModalOpen(true)} disabled={!selectedTimeline}><MonitorPlay size={14} /> Export</button><LogoutButton />
    </header>
    {pageError && <ErrorNotice onRetry={() => void loadProject()}>{pageError}</ErrorNotice>}
    {aiMessage && <div role={aiMessage.includes('failed') || aiMessage.includes('could not') ? 'alert' : 'status'} className={`director-notice ${aiMessage.includes('failed') || aiMessage.includes('could not') ? 'error' : ''}`}><Sparkles size={15} />{aiMessage}</div>}
    {timelineError && <ErrorNotice onRetry={() => void fetchTimelines()}>{timelineError}</ErrorNotice>}

    <main id="main-content" className="director-workspace">
      <aside className="director-panel">
        <div className="director-panel-title"><h2>Media bin</h2><button className="director-btn icon" onClick={() => fileInput.current?.click()} disabled={uploading} title="Upload media" aria-label="Upload media"><Plus size={15} /></button></div>
        <div className="director-panel-body pb-3">
          <button className="director-btn w-full border-dashed" onClick={() => fileInput.current?.click()} disabled={uploading}><Upload size={14} /> {uploading ? `Uploading ${uploadProgress}%` : 'Import media'}</button>
          <input ref={fileInput} type="file" multiple className="hidden" aria-label="Upload media file" accept="video/*,audio/*,image/*" onChange={event => { const files = Array.from(event.target.files || []); if (files.length) void upload(files); event.target.value = ''; }} />
          {uploading && <div className="mt-3 director-progress" role="progressbar" aria-label="Upload progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={uploadProgress}><div style={{ width: `${uploadProgress}%` }} /></div>}
        </div>
        <div className="director-tabs mx-3" role="group" aria-label="Media bin view">
          <button aria-pressed={binMode === 'media'} onClick={() => setBinMode('media')}>All media</button>
          <button aria-pressed={binMode === 'bins'} onClick={() => setBinMode('bins')}>Bins</button>
          <button aria-pressed={binMode === 'reference'} onClick={() => setBinMode('reference')}>Reference edit</button>
          <button aria-pressed={binMode === 'search'} onClick={() => setBinMode('search')}>Search</button>
          <button aria-pressed={binMode === 'multicam'} onClick={() => setBinMode('multicam')}>Multicam</button>
        </div>
        {binMode === 'media' ? (
          <div className="director-media">
            {mediaError && <div className="director-empty" role="alert"><strong>Media failed to load</strong>{mediaError}<button className="director-btn mt-2" onClick={() => void fetchMedia()}>Retry</button></div>}
            {mediaLoading && media.length === 0 && <div className="director-empty">Loading media…</div>}
            {!mediaLoading && !mediaError && media.length === 0 && <div className="director-empty"><FolderOpen size={28} /><strong>Your bin is empty</strong>Import a video, audio file, or image to get started.</div>}
            {media.map(asset => <button key={asset.id} className="director-media-item" aria-pressed={asset.id === selectedMediaId} onClick={() => { setSelectedMediaId(asset.id); setMonitor('source'); }}>
              <span className="director-thumbnail">{asset.media_type === 'video' ? <Film size={18} /> : <Layers3 size={18} />}</span><span className="min-w-0 flex-1 text-left"><span className="block truncate text-xs">{asset.original_filename}</span><span className="mt-1 flex gap-1"><span className="director-muted text-[10px]">{asset.media_type}</span><Badge status={asset.status} /></span></span>
            </button>)}
            {media.length < mediaTotal && <button className="director-btn w-full" onClick={() => void loadMoreMedia()} disabled={mediaLoading}>{mediaLoading ? 'Loading…' : `Load more media (${media.length} of ${mediaTotal})`}</button>}
          </div>
        ) : binMode === 'bins' ? (
          <div className="h-[calc(100%-80px)] overflow-hidden">
            <ProjectBin
              projectId={projectId}
              media={media}
              selectedMediaId={selectedMediaId}
              onSelectMedia={(id) => { setSelectedMediaId(id); setMonitor('source'); }}
            />
          </div>
        ) : binMode === 'reference' ? (
          <ReferencePanel media={videoMedia} referenceId={referenceId} setReferenceId={setReferenceId} rawIds={rawIds} setRawIds={setRawIds} templates={templates} templatesError={templatesError} onClone={() => void cloneReference()} onApply={applyTemplate} busy={templateBusy} message={templateMessage} />
        ) : binMode === 'search' ? (
          <div className="p-2 h-[calc(100%-80px)]">
            <SemanticSearchPanel projectId={projectId} onSeek={handleSeek} className="h-full border-0 shadow-none bg-transparent" />
          </div>
        ) : (
          <div className="p-2 h-[calc(100%-80px)] overflow-y-auto">
            <AngleViewer
              projectId={projectId}
              timelineId={selectedTimeline?.id}
              currentTime={currentTime}
              media={media}
              onFlattenToTimeline={() => void fetchTimelines(selectedTimeline?.id)}
            />
          </div>
        )}
      </aside>

      <section className="director-panel director-monitor">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3"><div className="director-tabs w-auto" role="group" aria-label="Monitor"><button aria-pressed={monitor === 'program'} onClick={() => setMonitor('program')}><MonitorPlay className="mr-1 inline" size={13} /> Program</button><button aria-pressed={monitor === 'source'} onClick={() => setMonitor('source')}><Scissors className="mr-1 inline" size={13} /> Source</button></div><div className="flex items-center gap-2 text-[11px] director-muted">{subtitleVttUrl ? <button className="director-btn" onClick={() => setSubtitlesEnabled(v => !v)} title="Toggle captions"><Subtitles size={13} /> {subtitlesEnabled ? 'CC On' : 'CC Off'}</button> : selectedMediaId ? <button className="director-btn" onClick={() => void handleGenerateSubtitles()} disabled={genSubsBusy} title="Generate SRT captions">{genSubsBusy ? <Loader2 size={13} className="animate-spin" /> : <Subtitles size={13} />} Gen CC</button> : null}{selectedTimeline ? <><span>v{selectedTimeline.version_number}</span><span>·</span><span>{timecode(selectedTimeline.total_duration)}</span></> : <span>No canonical timeline</span>}</div></div>
        <div className="director-screen">
          {monitor === 'program' && programUrl ? <video ref={programVideoRef} src={programUrl} controls autoPlay playsInline onTimeUpdate={handleVideoTimeUpdate} aria-label="Program monitor video" className="h-full w-full object-contain" /> : monitor === 'source' && sourceUrl ? <video ref={sourceVideoRef} src={sourceUrl} controls playsInline preload="metadata" onTimeUpdate={handleVideoTimeUpdate} aria-label="Source monitor video" className="h-full w-full object-contain">{subtitleVttUrl && subtitlesEnabled && <track kind="subtitles" src={subtitleVttUrl} label="Captions" default />}</video> : <div className="director-empty">{monitor === 'program' ? <><MonitorPlay size={35} /><strong>Program monitor</strong>{selectedTimeline ? 'Queue a preview render to see the persisted output here.' : 'Run AI auto edit or apply a reference to create a canonical timeline.'}</> : sourceLoading ? <><Loader2 size={30} className="animate-spin" /><strong>Loading source preview…</strong></> : <><Film size={35} /><strong>{selectedMedia ? selectedMedia.original_filename : 'Select source media'}</strong>{sourceError || 'Choose a video from the bin to preview it.'}</>}</div>}
        </div>
        {monitor === 'source' && selectedMedia && selectedMedia.file_size > 500 * 1024 * 1024 && <div className="mt-3 text-[10px] director-muted">Source preview uses an authenticated blob stream for now; large files may take longer to buffer.</div>}
        <div className="mt-4 flex items-center justify-between gap-3"><div className="min-w-0"><div className="director-kicker">{monitor === 'program' ? 'Rendered output' : 'Source monitor'}</div><div className="mt-1 truncate text-xs">{monitor === 'program' ? (programUrl ? 'Latest preview render' : 'No preview loaded') : (selectedMedia?.original_filename || 'No source selected')}</div></div><button className="director-btn" onClick={() => void queuePreview()} disabled={!selectedTimeline || renderingPreview}>{renderingPreview ? <Loader2 size={14} className="animate-spin" /> : <MonitorPlay size={14} />} Queue preview</button></div>
      </section>

      <aside className="director-panel director-inspector">
        <div className="director-panel-title"><h2>Inspector</h2><span className="director-muted text-[10px]">canonical fields only</span></div>
        <div className="director-panel-body">
          <div className="director-tabs mb-4 flex flex-wrap gap-1" role="group" aria-label="Inspector panel">
            <button aria-pressed={inspectorTab === 'auto'} onClick={() => setInspectorTab('auto')}>Video Banao</button>
            <button aria-pressed={inspectorTab === 'timeline'} onClick={() => setInspectorTab('timeline')}>Timeline</button>
            <button aria-pressed={inspectorTab === 'critic'} onClick={() => setInspectorTab('critic')}>AI Critic</button>
            <button aria-pressed={inspectorTab === 'smartcut'} onClick={() => setInspectorTab('smartcut')}>Smart Cut</button>
            <button aria-pressed={inspectorTab === 'color'} onClick={() => setInspectorTab('color')}>Color</button>
            <button aria-pressed={inspectorTab === 'history'} onClick={() => setInspectorTab('history')}>History</button>
            <button aria-pressed={inspectorTab === 'audio'} onClick={() => setInspectorTab('audio')}>Audio</button>
            <button aria-pressed={inspectorTab === 'render'} onClick={() => setInspectorTab('render')}>Jobs</button>
            <button aria-pressed={inspectorTab === 'speed'} onClick={() => setInspectorTab('speed')}>Speed</button>
            <button aria-pressed={inspectorTab === 'batch'} onClick={() => setInspectorTab('batch')}>Batch</button>
            <button aria-pressed={inspectorTab === 'chapters'} onClick={() => setInspectorTab('chapters')}>Chapters</button>
            <button aria-pressed={inspectorTab === 'thumbnail'} onClick={() => setInspectorTab('thumbnail')}>Thumbnail</button>
            <button aria-pressed={inspectorTab === 'titles'} onClick={() => setInspectorTab('titles')}>Titles</button>
            <button aria-pressed={inspectorTab === 'motion'} onClick={() => setInspectorTab('motion')}>Motion</button>
            <button aria-pressed={inspectorTab === 'script'} onClick={() => setInspectorTab('script')}>Script</button>
            <button aria-pressed={inspectorTab === 'dub'} onClick={() => setInspectorTab('dub')}>Dub</button>
            <button aria-pressed={inspectorTab === 'calendar'} onClick={() => setInspectorTab('calendar')}>Calendar</button>
            <button aria-pressed={inspectorTab === 'plugins'} onClick={() => setInspectorTab('plugins')}>Plugins</button>
            <button aria-pressed={inspectorTab === 'broll'} onClick={() => setInspectorTab('broll')}>B-Roll</button>
            <button aria-pressed={inspectorTab === 'memory'} onClick={() => setInspectorTab('memory')}>Memory</button>
            <button aria-pressed={inspectorTab === 'errors'} onClick={() => setInspectorTab('errors')}>Errors</button>
            <button aria-pressed={inspectorTab === 'social'} onClick={() => setInspectorTab('social')}>Social</button>
            <button aria-pressed={inspectorTab === 'transcript'} onClick={() => setInspectorTab('transcript')}>Transcript</button>
            <button aria-pressed={inspectorTab === 'effects'} onClick={() => setInspectorTab('effects')}>Effects</button>
            <button aria-pressed={inspectorTab === 'compositing'} onClick={() => setInspectorTab('compositing')}>Transform</button>
            <button aria-pressed={inspectorTab === 'graphics'} onClick={() => setInspectorTab('graphics')}>Graphics</button>
            <button aria-pressed={inspectorTab === 'image'} onClick={() => setInspectorTab('image')}>Image</button>
            <button aria-pressed={inspectorTab === 'screenplay'} onClick={() => setInspectorTab('screenplay')}>Screenplay</button>
            <button aria-pressed={inspectorTab === 'review'} onClick={() => setInspectorTab('review')}>Review</button>
            <button aria-pressed={inspectorTab === 'billing'} onClick={() => setInspectorTab('billing')}>Billing</button>
            <button aria-pressed={inspectorTab === 'perception'} onClick={() => setInspectorTab('perception')}>Perception</button>
            <button aria-pressed={inspectorTab === 'template'} onClick={() => setInspectorTab('template')}>Template</button>
          </div>
          {inspectorTab === 'auto' && <AutoProPanel projectId={projectId} media={media} mediaLoading={mediaLoading} onMediaRefresh={() => fetchMedia()} onTimelineGenerated={(timelineId) => fetchTimelines(timelineId)} />}
          {inspectorTab === 'timeline' && <TimelineInspector projectId={projectId} timelines={timelines} selectedId={selectedTimeline?.id || ''} onSelect={setSelectedTimelineId} onRefresh={() => void fetchTimelines()} stages={stages} decisions={decisions} clipCount={clipCount} />}
          {inspectorTab === 'critic' && (
            <AICriticPanel
              projectId={projectId}
              timelineId={selectedTimeline?.id}
              timelineData={selectedTimeline?.timeline_json}
              selectedClipId={selectedClipId}
              onTimelineRefresh={() => fetchTimelines(selectedTimeline?.id)}
              onTimelinePatch={patchTimelineJson}
              onSeek={handleSeek}
            />
          )}
          {inspectorTab === 'smartcut' && (
            <SmartCutPanel
              projectId={projectId}
              timelineId={selectedTimeline?.id}
              selectedMediaId={selectedMediaId}
              selectedClipId={selectedClipId}
              mediaDuration={selectedMedia?.duration ?? undefined}
              timelineDuration={selectedTimeline?.total_duration}
              onSeek={handleSeek}
              onTimelineRefresh={() => fetchTimelines(selectedTimeline?.id)}
            />
          )}
          {inspectorTab === 'color' && (
            <div className="space-y-4">
              <LumetriPanel
                projectId={projectId}
                activeTimelineId={selectedTimeline?.id}
                timelineJson={selectedTimeline?.timeline_json}
                onTimelinePatch={patchTimelineJson}
                onTimelineRefresh={() => fetchTimelines(selectedTimeline?.id)}
              />
              <SettingsInspector title="Color settings" hint="Saved to timeline_json.color_settings" saving={settingsSaving} fields={[['brightness', color.brightness ?? 0, -100, 100], ['contrast', color.contrast ?? 0, -100, 100], ['saturation', color.saturation ?? 0, -100, 100]].map(([key, value, min, max]) => ({ key: key as string, value: Number(value), min: Number(min), max: Number(max) }))} onChange={(key, value) => void saveSettings({ color_settings: { ...color, [key]: value } })} />
            </div>
          )}
          {inspectorTab === 'history' && (
            <HistoryPanel
              projectId={projectId}
              timelineId={selectedTimeline?.id}
              onTimelineRefresh={() => void fetchTimelines()}
            />
          )}
          {inspectorTab === 'audio' && (
            <div className="space-y-4">
              <AudioMixer projectId={projectId} activeTimelineId={selectedTimeline?.id}
                timelineJson={selectedTimeline?.timeline_json ?? null}
                onTimelinePatch={patchTimelineJson} />
              <AudioInspector settings={audio} saving={settingsSaving} onChange={(key, value) => void saveSettings({ audio_settings: { ...audio, [key]: value } })} />
            </div>
          )}
          {inspectorTab === 'render' && (
            <div className="space-y-5">
              <button className="director-btn primary w-full" onClick={() => setIsExportModalOpen(true)} disabled={!selectedTimeline}>
                <MonitorPlay size={14} /> Open Export Modal
              </button>
              <div>
                <label className="director-label" htmlFor="preset">Export preset</label>
                <select id="preset" className="director-input" value={selectedPresetId} onChange={event => setSelectedPresetId(event.target.value)}>
                  <option value="">Select a preset…</option>
                  {presets.map(preset => <option key={preset.id} value={preset.id}>{preset.name} · {preset.width}×{preset.height} · {preset.fps}fps</option>)}
                </select>
                {presetsError ? <p className="mt-2 text-[11px] text-rose-300" role="alert">{presetsError} <button className="underline" onClick={() => void loadProject()}>Retry</button></p> : presets.length === 0 && <p className="mt-2 text-[11px] director-muted">No render presets are available.</p>}
              </div>
              <button className="director-btn w-full" onClick={() => void queueExport()} disabled={!selectedTimeline || !selectedPresetId || renderingExport}>
                {renderingExport ? <Loader2 size={14} className="animate-spin" /> : <MonitorPlay size={14} />} Quick Queue preset
              </button>
              <RenderJobList projectId={projectId} timelineId={selectedTimeline?.id} refreshKey={refreshJobs} onPreviewReady={url => { if (programUrl) URL.revokeObjectURL(programUrl); setProgramUrl(url); setMonitor('program'); }} />
            </div>
          )}
          {inspectorTab === 'transcript' && (
            <TranscriptPanel
              mediaId={selectedMediaId || undefined}
              projectId={projectId}
              timelineId={selectedTimeline?.id}
              currentTime={currentTime}
              onSeek={handleSeek}
              onCutSuccess={() => void fetchTimelines()}
            />
          )}
          {inspectorTab === 'effects' && (
            <EffectsPanel
              projectId={projectId}
              activeTimelineId={selectedTimeline?.id}
              selectedClipId={selectedClipId || undefined}
              timelineJson={selectedTimeline?.timeline_json}
              onTimelinePatch={patchTimelineJson}
              onTimelineRefresh={() => fetchTimelines(selectedTimeline?.id)}
            />
          )}
          {inspectorTab === 'compositing' && (
            <TransformPanel
              projectId={projectId}
              activeTimelineId={selectedTimeline?.id}
              selectedClipId={selectedClipId || undefined}
              timelineJson={selectedTimeline?.timeline_json}
              onTimelinePatch={patchTimelineJson}
              onTimelineRefresh={() => fetchTimelines(selectedTimeline?.id)}
            />
          )}
          {inspectorTab === 'graphics' && (
            <EssentialGraphicsPanel
              projectId={projectId}
              activeTimelineId={selectedTimeline?.id}
              timelineJson={selectedTimeline?.timeline_json}
              onTimelinePatch={patchTimelineJson}
              onTimelineRefresh={() => fetchTimelines(selectedTimeline?.id)}
            />
          )}
          {inspectorTab === 'image' && (
            <ImageProperties
              timelineId={selectedTimeline?.id}
              mediaId={selectedMediaId || undefined}
              selectedClipId={selectedClipId || undefined}
              isImage={selectedMedia?.media_type === 'image'}
              onMediaRefresh={() => void fetchMedia()}
            />
          )}
          {inspectorTab === 'screenplay' && (
            <ScreenplayPanel
              projectId={projectId}
              selectedMediaId={selectedMediaId || undefined}
            />
          )}
          {inspectorTab === 'review' && (
            <CommentPanel projectId={projectId} onSeek={handleSeek} currentTime={currentTime} />
          )}
          {inspectorTab === 'speed' && <SpeedRampPanel mediaId={selectedMediaId || undefined} mediaPath="" />}
          {inspectorTab === 'batch' && <BatchExportPanel projectId={projectId} selectedMediaId={selectedMediaId || undefined} />}
          {inspectorTab === 'chapters' && <ChaptersPanel mediaId={selectedMediaId || undefined} segments={selectedTimeline?.timeline_json?.tracks?.flatMap((t: any) => t.clips ?? []) ?? []} filePath="" />}
          {inspectorTab === 'thumbnail' && <ThumbnailPanel mediaId={selectedMediaId || undefined} filePath="" />}
          {inspectorTab === 'titles' && <TitleCardsPanel projectId={projectId} timelineId={selectedTimeline?.id} />}
          {inspectorTab === 'motion' && <MotionTrackingPanel mediaId={selectedMediaId || undefined} filePath="" />}
          {inspectorTab === 'script' && <ScriptToVideoPanel projectId={projectId} />}
          {inspectorTab === 'dub' && (
            <VoiceDubbingPanel
              key={selectedMediaId || 'none'}
              mediaId={selectedMediaId || undefined}
              videoPath=""
              audioOptions={media.filter(m => m.media_type === 'audio').map(m => ({ id: m.id, label: m.original_filename }))}
            />
          )}
          {inspectorTab === 'calendar' && <ContentCalendarPanel projectId={projectId} />}
          {inspectorTab === 'plugins' && <PluginManagerPanel />}
          {inspectorTab === 'broll' && <BRollSuggesterPanel projectId={projectId} timelineId={selectedTimeline?.id} />}
          {inspectorTab === 'memory' && <AIMemoryPanel projectId={projectId} />}
          {inspectorTab === 'errors' && <ErrorLearningPanel projectId={projectId} />}
          {inspectorTab === 'social' && <SocialAIPanel projectId={projectId} timelineId={selectedTimeline?.id} />}
          {inspectorTab === 'billing' && <BillingPanel projectId={projectId} />}
          {inspectorTab === 'perception' && (
            <PerceptionPanel
              projectId={projectId}
              storyCandidates={storyCandidates}
              selectedStoryId={selectedStoryId}
              onSeek={handleSeek}
            />
          )}
          {inspectorTab === 'template' && (
            <TemplateFlowPanel
              projectId={projectId}
              media={media}
              mediaLoading={mediaLoading}
              onTimelineGenerated={() => fetchTimelines()}
            />
          )}
          <div className="mt-6 border-t border-[#29313b] pt-4"><button className="director-btn w-full text-rose-300" onClick={() => void deleteProject()} disabled={deleting}>{deleting ? <Loader2 size={14} className="animate-spin" /> : <X size={14} />} Delete project</button></div>
        </div>
      </aside>
    </main>

    <section className="director-sequence border-t border-[#29313b]">
      <div className="director-panel-title"><div className="flex items-center gap-3"><h2>Sequence</h2><span className="director-muted text-[10px]">{selectedTimeline ? `Version ${selectedTimeline.version_number} · ${clipCount} clips` : 'No timeline loaded'}</span></div><div className="flex items-center gap-4"><CollaborationBar projectId={projectId} timelineId={selectedTimeline?.id} /><span className="director-muted text-[10px]">{selectedTimeline ? `${timecode(selectedTimeline.total_duration)} duration` : 'Create a timeline to edit'}</span></div></div>
      <div className="director-sequence-body">{selectedTimeline ? <Timeline key={selectedTimeline.id} initialTracks={tracks} duration={Math.max(1, selectedTimeline.total_duration)} onChange={persistTracks} onPlaybackRateChange={handlePlaybackRate} onPlayheadSeek={handleSeek} /> : <div className="director-empty"><Scissors size={28} /><strong>Timeline is ready when you are</strong>Import footage, then run AI auto edit or use Reference edit in the media bin.</div>}</div>
    </section>
    <NLCommandBar
      projectId={projectId}
      timelineId={selectedTimelineId || ''}
      onTimelineRefresh={fetchTimelines}
    />
    {isExportModalOpen && <ExportModal
      isOpen={isExportModalOpen}
      onClose={() => {
        setIsExportModalOpen(false);
        setRefreshJobs(v => v + 1);
      }}
      projectId={projectId}
      timelineId={selectedTimeline?.id}
    />}
    {isShareModalOpen && <ShareModal
      isOpen={isShareModalOpen}
      onClose={() => setIsShareModalOpen(false)}
      projectId={projectId}
    />}
    {isInterchangeModalOpen && <ExportInterchangeModal
      isOpen={isInterchangeModalOpen}
      onClose={() => setIsInterchangeModalOpen(false)}
      timelineId={selectedTimeline?.id}
    />}
  </div>;
}

function ReferencePanel({ media, referenceId, setReferenceId, rawIds, setRawIds, templates, templatesError, onClone, onApply, busy, message }: { media: MediaAsset[]; referenceId: string; setReferenceId: (value: string) => void; rawIds: string[]; setRawIds: (value: string[]) => void; templates: SavedTemplate[]; templatesError?: string; onClone: () => void; onApply: (id: string) => void; busy: boolean; message: string }) {
  const reference = media.find(item => item.id === referenceId);
  const ready = (asset?: MediaAsset) => Boolean(asset && (asset.status === 'ready' || asset.status === 'uploaded'));
  const readyRawCount = rawIds.filter(id => ready(media.find(item => item.id === id))).length;
  const allRawReady = rawIds.length > 0 && readyRawCount === rawIds.length;
  return <div className="p-3">
    <div className="director-kicker">Reference edit</div><p className="mt-2 text-[11px] leading-5 director-muted">Use an uploaded edit as the reference, or reuse a saved template. Raw footage is persisted by media ID.</p>
    <label className="director-label mt-4" htmlFor="reference">Reference video</label><select id="reference" className="director-input" value={referenceId} onChange={event => setReferenceId(event.target.value)}><option value="">Select reference…</option>{media.map(item => <option key={item.id} value={item.id}>{item.original_filename}</option>)}</select>
    <label className="director-label mt-4">Raw footage</label><div className="max-h-40 overflow-auto">{media.filter(item => item.id !== referenceId).map(item => <label className="director-check" key={item.id}><input type="checkbox" checked={rawIds.includes(item.id)} onChange={event => setRawIds(event.target.checked ? [...rawIds, item.id] : rawIds.filter(id => id !== item.id))} /><span className="min-w-0 flex-1 truncate">{item.original_filename}</span><Badge status={item.status} /></label>)}{media.length < 2 && <p className="text-[11px] director-muted">Add at least one reference and one raw video.</p>}</div>
    <div className="mt-3 flex items-center justify-between text-[10px]"><span className="director-muted">Readiness</span><span className={ready(reference) && allRawReady ? 'text-[#a9e9cc]' : 'text-[#e8c98c]'}>{ready(reference) ? 'Reference ready' : 'Reference processing'} · {readyRawCount}/{rawIds.length || 0} raw ready</span></div>
    <button className="director-btn primary mt-3 w-full" onClick={onClone} disabled={!ready(reference) || !allRawReady || busy}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />} Clone reference</button>
    <div className="my-5 border-t border-[#29313b]" /><label className="director-label" htmlFor="saved-template">Saved template</label><select id="saved-template" className="director-input" defaultValue="" onChange={event => { if (event.target.value) onApply(event.target.value); }} disabled={busy || !allRawReady}><option value="">Select saved template…</option>{templates.map(template => <option key={template.id} value={template.id}>{template.name}</option>)}</select>{templatesError ? <p className="mt-2 text-[11px] text-rose-300" role="alert">{templatesError}</p> : templates.length === 0 && <p className="mt-2 text-[11px] director-muted">No saved templates available.</p>}{rawIds.length > 0 && !allRawReady && <p className="mt-2 text-[10px] text-[#e8c98c]">Wait for selected raw media to finish processing before applying a template.</p>}
    {message && <p role={/fail|error|could not/i.test(message) ? 'alert' : 'status'} className={`mt-3 text-[11px] ${/fail|error|could not/i.test(message) ? 'text-rose-300' : 'text-[#a9e9cc]'}`}>{message}</p>}
  </div>;
}

function TimelineInspector({ projectId, timelines, selectedId, onSelect, onRefresh, stages, decisions, clipCount }: { projectId: string; timelines: EditorTimeline[]; selectedId: string; onSelect: (id: string) => void; onRefresh: () => void; stages: { stage: string; status: string; message?: string }[]; decisions: DirectorDecision[]; clipCount: number }) {
  const [cinematicReport, setCinematicReport] = useState<any>(null);
  const [cinematicBusy, setCinematicBusy] = useState(false);
  const [cinematicError, setCinematicError] = useState('');

  const runCinematic = async (autoApply: boolean) => {
    if (!selectedId) return;
    setCinematicBusy(true);
    setCinematicError('');
    try {
      const res = await aiDirectorApi.cinematicReview(projectId, selectedId, autoApply);
      setCinematicReport(res.data);
      if (autoApply) onRefresh();
    } catch (error) {
      setCinematicError(errorMessage(error, 'Cinematic review failed.'));
    } finally {
      setCinematicBusy(false);
    }
  };

  return <div className="space-y-5"><div><div className="flex items-center justify-between"><label className="director-label mb-0" htmlFor="timeline-version">Canonical version</label><button className="director-btn icon" onClick={onRefresh} title="Refetch timelines" aria-label="Refetch timelines"><RefreshCw size={13} /></button></div><select id="timeline-version" className="director-input mt-2" value={selectedId} onChange={event => onSelect(event.target.value)}><option value="">No version</option>{timelines.map(item => <option key={item.id} value={item.id}>Version {item.version_number} · {timecode(item.total_duration)}</option>)}</select></div><div className="grid grid-cols-2 gap-2"><Metric label="Cuts" value={clipCount} /><Metric label="Decisions" value={decisions.length} /></div><div className="space-y-2 border-t border-[#29313b] pt-3"><div className="director-kicker">Cinematic Grammar</div><div className="flex gap-2"><button className="director-btn flex-1" onClick={() => void runCinematic(false)} disabled={!selectedId || cinematicBusy}>{cinematicBusy ? <Loader2 size={12} className="animate-spin" /> : 'Review Arc'}</button><button className="director-btn primary flex-1" onClick={() => void runCinematic(true)} disabled={!selectedId || cinematicBusy}>Auto-Fix Cuts</button></div>{cinematicError && <p role="alert" className="text-[11px] text-rose-300">{cinematicError}</p>}{cinematicReport && <div className="rounded bg-[#10151c] p-2.5 text-[11px] space-y-1"><div className="font-semibold text-[#dbe8e2]">Cinematic Score: {cinematicReport.score}/100 · Jump Cuts: {cinematicReport.jump_cut_warnings?.length || 0}</div>{(cinematicReport.suggestions || []).slice(0, 3).map((s: string, i: number) => <div key={i} className="director-muted">• {s}</div>)}</div>}</div><div><div className="director-kicker mb-3">Decision trace</div>{stages.length === 0 && decisions.length === 0 && <p className="text-[11px] director-muted">No director metadata is present on this canonical timeline.</p>}{stages.map(stage => <div className="director-trace" key={`${stage.stage}-${stage.status}`}><div className="text-xs">{stage.stage}</div><div className="mt-1 text-[10px] director-muted">{stage.status}{stage.message ? ` · ${stage.message}` : ''}</div></div>)}{decisions.slice(0, 8).map(decision => <div className="border-t border-[#29313b] py-2" key={`${decision.clip_id}-${decision.start}`}><div className="text-[11px] text-[#dbe8e2]">{timecode(decision.start)} → {timecode(decision.end)}</div><div className="mt-1 text-[10px] director-muted">{decision.reason}</div></div>)}{decisions.length > 8 && <p className="text-[10px] director-muted">Showing 8 of {decisions.length} decisions.</p>}</div></div>;
}
function Metric({ label, value }: { label: string; value: string | number }) { return <div className="rounded-md bg-[#10151c] p-2"><div className="text-[10px] director-muted">{label}</div><strong className="mt-1 block text-sm">{value}</strong></div>; }
function SettingsInspector({ title, hint, fields, onChange, saving }: { title: string; hint: string; fields: { key: string; value: number; min: number; max: number }[]; onChange: (key: string, value: number) => void; saving: boolean }) { return <div><div className="director-kicker">{title}</div><p className="mt-2 text-[11px] director-muted">{hint}</p>{fields.map(field => <label key={field.key} className="mt-5 block"><div className="flex justify-between text-xs"><span className="capitalize">{field.key}</span><span className="director-muted">{field.value}</span></div><input className="mt-2 w-full" type="range" min={field.min} max={field.max} value={field.value} disabled={saving} onChange={event => onChange(field.key, Number(event.target.value))} /></label>)}{saving && <p className="mt-3 text-[10px] director-muted">Saving canonical settings…</p>}</div>; }
function AudioInspector({ settings, onChange, saving }: { settings: { normalize?: boolean; ducking?: boolean }; onChange: (key: string, value: boolean) => void; saving: boolean }) { return <div><div className="director-kicker">Audio settings</div><p className="mt-2 text-[11px] director-muted">Only persisted timeline audio fields are exposed.</p><label className="director-check mt-4"><input type="checkbox" checked={Boolean(settings.normalize)} disabled={saving} onChange={event => onChange('normalize', event.target.checked)} /> Normalize dialogue</label><label className="director-check"><input type="checkbox" checked={Boolean(settings.ducking)} disabled={saving} onChange={event => onChange('ducking', event.target.checked)} /> Duck music under dialogue</label>{saving && <p className="mt-3 text-[10px] director-muted">Saving canonical settings…</p>}</div>; }
