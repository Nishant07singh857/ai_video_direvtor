'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';
import { aiDirectorApi, errorMessage, graphicsApi } from '@/lib/api';
import type { TimelineJSON } from '@/lib/editor';
import { Type, Subtitles, Wand2, Sparkles, Check, Layers, Trash2, Edit3, Plus, CornerDownRight } from 'lucide-react';

export interface EssentialGraphicsPanelProps {
  onUpdate?: (graphicsData: any) => void;
  projectId?: string;
  activeTimelineId?: string;
  timelineJson?: TimelineJSON;
  onTimelinePatch?: (next: TimelineJSON) => Promise<void>;
  onTimelineRefresh?: () => void | Promise<unknown>;
}

interface GraphicsLayerItem {
  id: string;
  timeline_id: string;
  layer_type: string;
  content?: string;
  start_time: number;
  duration: number;
  font_size: number;
  font_color: string;
  position_x: number;
  position_y: number;
  font_family: string;
  background_color?: string;
  opacity: number;
}

export const EssentialGraphicsPanel: React.FC<EssentialGraphicsPanelProps> = ({
  onUpdate,
  projectId,
  activeTimelineId,
  timelineJson,
  onTimelinePatch,
  onTimelineRefresh,
}) => {
  const [activeTab, setActiveTab] = useState<'titles' | 'lowerthird' | 'layers' | 'subtitles'>('titles');

  // Title state
  const [text, setText] = useState('New Title Overlay');
  const [font, setFont] = useState('Arial');
  const [fontSize, setFontSize] = useState(48);
  const [color, setColor] = useState('#ffffff');
  const [positionX, setPositionX] = useState(50); // 0-100%
  const [positionY, setPositionY] = useState(50); // 0-100%
  const [startTime, setStartTime] = useState(0.0);
  const [duration, setDuration] = useState(5.0);

  // Lower Third state
  const [speakerName, setSpeakerName] = useState('Jane Doe');
  const [speakerTitle, setSpeakerTitle] = useState('Senior Video Director');
  const [lowerThirdStartTime, setLowerThirdStartTime] = useState(0.0);
  const [lowerThirdDuration, setLowerThirdDuration] = useState(5.0);

  // Layers list state
  const [layers, setLayers] = useState<GraphicsLayerItem[]>([]);
  const [selectedLayerId, setSelectedLayerId] = useState<string | null>(null);
  const [isLoadingLayers, setIsLoadingLayers] = useState(false);
  const [actionStatus, setActionStatus] = useState<string | null>(null);

  // Subtitle state
  const [subtitlesEnabled, setSubtitlesEnabled] = useState(false); // only after real segments attach
  const [subtitleStyle, setSubtitleStyle] = useState('viral-yellow');
  const [subtitlePosition, setSubtitlePosition] = useState<'bottom' | 'center' | 'top'>('bottom');
  const [subtitleFontSize, setSubtitleFontSize] = useState(28);
  const [subtitleBox, setSubtitleBox] = useState(true);
  const [generatingSubtitles, setGeneratingSubtitles] = useState(false);
  const [subtitlesStatus, setSubtitlesStatus] = useState<string | null>(null);

  // Sync state
  const [isSynced, setIsSynced] = useState(true);

  // Load existing layers when activeTimelineId changes
  const loadLayers = useCallback(async () => {
    if (!activeTimelineId) return;
    setIsLoadingLayers(true);
    try {
      const res = await graphicsApi.listLayers(activeTimelineId);
      if (res.data?.layers) {
        setLayers(res.data.layers);
      }
    } catch (err: any) {
      setActionStatus(errorMessage(err, 'Graphics layers load nahi hue'));
    } finally {
      setIsLoadingLayers(false);
    }
  }, [activeTimelineId]);

  useEffect(() => {
    void loadLayers();
  }, [loadLayers]);

  // Handle Add Title via API
  const handleAddTitle = async () => {
    if (!activeTimelineId) {
      setActionStatus('Please select a timeline first');
      return;
    }
    setActionStatus('Adding title...');
    try {
      await graphicsApi.addText({
        timeline_id: activeTimelineId,
        text,
        start_time: startTime,
        duration,
        font_size: fontSize,
        font_color: color,
        position_x: positionX / 100,
        position_y: positionY / 100,
        font_family: font,
      });
      setActionStatus('Title added successfully!');
      loadLayers();
      await onTimelineRefresh?.();
      setTimeout(() => setActionStatus(null), 3000);
    } catch (err: any) {
      setActionStatus(`Error adding title: ${err.message}`);
    }
  };

  // Handle Add Lower Third via API
  const handleAddLowerThird = async () => {
    if (!activeTimelineId) {
      setActionStatus('Please select a timeline first');
      return;
    }
    setActionStatus('Adding lower third...');
    try {
      await graphicsApi.addLowerThird({
        timeline_id: activeTimelineId,
        name: speakerName,
        title: speakerTitle,
        start_time: lowerThirdStartTime,
        duration: lowerThirdDuration,
      });
      setActionStatus('Lower third added!');
      loadLayers();
      await onTimelineRefresh?.();
      setTimeout(() => setActionStatus(null), 3000);
    } catch (err: any) {
      setActionStatus(`Error: ${err.message}`);
    }
  };

  // Handle Edit Layer
  const handleEditLayer = (layer: GraphicsLayerItem) => {
    setSelectedLayerId(layer.id);
    setText(layer.content || '');
    setFont(layer.font_family || 'Arial');
    setFontSize(layer.font_size || 48);
    setColor(layer.font_color || '#FFFFFF');
    setPositionX(Math.round((layer.position_x ?? 0.5) * 100));
    setPositionY(Math.round((layer.position_y ?? 0.5) * 100));
    setStartTime(layer.start_time || 0);
    setDuration(layer.duration || 5);
    setActiveTab('titles');
  };

  // Handle Update Layer
  const handleUpdateLayer = async () => {
    if (!selectedLayerId) return;
    setActionStatus('Updating layer...');
    try {
      await graphicsApi.updateLayer(selectedLayerId, {
        text,
        start_time: startTime,
        duration,
        font_size: fontSize,
        font_color: color,
        position_x: positionX / 100,
        position_y: positionY / 100,
        font_family: font,
      });
      setActionStatus('Layer updated!');
      setSelectedLayerId(null);
      loadLayers();
      await onTimelineRefresh?.();
      setTimeout(() => setActionStatus(null), 3000);
    } catch (err: any) {
      setActionStatus(`Update failed: ${err.message}`);
    }
  };

  // Handle Delete Layer
  const handleDeleteLayer = async (layerId: string) => {
    try {
      await graphicsApi.deleteLayer(layerId);
      if (selectedLayerId === layerId) {
        setSelectedLayerId(null);
      }
      loadLayers();
      await onTimelineRefresh?.();
    } catch (err: any) {
      setActionStatus(errorMessage(err, 'Layer delete nahi hua'));
    }
  };

  // Title/lower-third fields are a draft until Add is clicked — no
  // mount-time autosync overwriting saved graphics. Subtitle style
  // persists only when real caption segments exist, preserving them.
  const subtitleDirtyRef = useRef(false);
  const subtitleHydratedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!activeTimelineId || subtitleHydratedRef.current === activeTimelineId) return;
    subtitleHydratedRef.current = activeTimelineId;
    subtitleDirtyRef.current = false;
    const subs = (timelineJson as any)?.subtitles;
    if (subs && typeof subs === 'object') {
      setSubtitlesEnabled(Boolean(subs.enabled && subs.segments?.length));
      if (subs.style) setSubtitleStyle(subs.style);
      if (subs.position) setSubtitlePosition(subs.position);
      if (typeof subs.fontSize === 'number') setSubtitleFontSize(subs.fontSize);
      if (typeof subs.hasBox === 'boolean') setSubtitleBox(subs.hasBox);
    }
  }, [activeTimelineId, timelineJson]);

  useEffect(() => {
    if (!subtitleDirtyRef.current || !timelineJson || !onTimelinePatch) return;
    const subs = (timelineJson as any)?.subtitles;
    if (!subs?.segments?.length) return; // style alone renders nothing
    const timeout = setTimeout(() => {
      subtitleDirtyRef.current = false;
      void onTimelinePatch({
        ...timelineJson,
        subtitles: {
          ...subs, enabled: subtitlesEnabled, style: subtitleStyle,
          position: subtitlePosition, fontSize: subtitleFontSize,
          hasBox: subtitleBox,
        },
      } as TimelineJSON).then(() => setIsSynced(true))
        .catch((err: any) => {
          setIsSynced(false);
          setSubtitlesStatus(errorMessage(err, 'Subtitle style save nahi hua'));
        });
    }, 800);
    return () => clearTimeout(timeout);
  }, [subtitlesEnabled, subtitleStyle, subtitlePosition, subtitleFontSize,
      subtitleBox, timelineJson, onTimelinePatch]);

  const SUBTITLE_STYLES = [
    { id: 'viral-yellow', name: 'Viral Reel', color: '#FACC15', desc: 'Bold yellow standard' },
    { id: 'neon-cyan', name: 'Cyber Neon', color: '#06B6D4', desc: 'Cyan glow outline' },
    { id: 'clean-box', name: 'Sub Box', color: '#FFFFFF', desc: 'White text in pill' },
    { id: 'highlight-active', name: 'Word Pop', color: '#10B981', desc: 'Animated word glow' },
  ];

  const handleGenerateCaptions = async () => {
    if (!projectId) return;
    setGeneratingSubtitles(true);
    // Honest flow: this attaches existing timed transcript segments only.
    // It does not transcribe; the backend returns 501 when none exist.
    setSubtitlesStatus('Checking for existing timed transcript segments...');
    try {
      const res: any = await aiDirectorApi.promptEdit(
        projectId,
        'Attach captions from existing transcript segments with yellow highlight text',
        activeTimelineId,
      );
      const segments = res?.data?.timeline_json?.subtitles?.segments;
      if (!Array.isArray(segments) || segments.length === 0) {
        throw new Error(
          'transcription_unavailable: backend returned no timed caption segments, so no captions were created',
        );
      }
      setSubtitlesStatus(
        `Attached ${segments.length} existing timed transcript segment(s) as captions.`,
      );
      setSubtitlesEnabled(true);
      await onTimelineRefresh?.();
      onUpdate?.({
        subtitles: {
          enabled: true,
          style: subtitleStyle,
          position: subtitlePosition,
          fontSize: subtitleFontSize,
          hasBox: subtitleBox,
          segments,
        },
      });
    } catch (e: any) {
      setSubtitlesEnabled(false);
      const detail = e?.response?.data?.detail;
      const errMsg =
        (typeof detail === 'string' ? detail : detail?.message) ||
        e?.message ||
        'Captions unavailable';
      setSubtitlesStatus(`Error: ${errMsg}`);
    } finally {
      setGeneratingSubtitles(false);
    }
  };

  return (
    <div className="flex flex-col h-full bg-gray-900 text-white w-full max-w-64 border-l border-gray-800 text-xs overflow-hidden">
      {/* Header */}
      <div className="p-3 border-b border-gray-800 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Type className="w-4 h-4 text-primary-400" />
          <h2 className="font-semibold text-white tracking-wider uppercase text-[11px]">Motion Graphics</h2>
        </div>
        <div className="flex items-center gap-1 text-[10px] text-gray-400">
          <span className={`w-1.5 h-1.5 rounded-full ${isSynced ? 'bg-emerald-500' : 'bg-amber-500 animate-pulse'}`} />
          {isSynced ? 'Synced' : 'Saving...'}
        </div>
      </div>

      {/* Tabs */}
      <div className="grid grid-cols-4 border-b border-gray-800 text-[10px] bg-gray-950/50">
        <button
          onClick={() => setActiveTab('titles')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'titles'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Title
        </button>
        <button
          onClick={() => setActiveTab('lowerthird')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'lowerthird'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Lower 3rd
        </button>
        <button
          onClick={() => { setActiveTab('layers'); loadLayers(); }}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors flex items-center justify-center gap-1 ${
            activeTab === 'layers'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Layers ({layers.length})
        </button>
        <button
          onClick={() => setActiveTab('subtitles')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'subtitles'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Captions
        </button>
      </div>

      {actionStatus && (
        <div className="bg-primary-950/80 border-b border-primary-800 px-3 py-1 text-[10px] text-primary-300">
          {actionStatus}
        </div>
      )}

      {/* Tab Body */}
      <div className="flex-1 overflow-y-auto p-3 space-y-4">
        {/* TITLES TAB */}
        {activeTab === 'titles' && (
          <div className="space-y-3">
            {selectedLayerId && (
              <div className="flex items-center justify-between p-1.5 bg-primary-950/60 border border-primary-700/60 rounded text-[10px]">
                <span className="text-primary-300">Editing Layer: {selectedLayerId.slice(0, 8)}...</span>
                <button
                  onClick={() => setSelectedLayerId(null)}
                  className="text-gray-400 hover:text-white underline"
                >
                  Cancel
                </button>
              </div>
            )}

            <div>
              <label className="block text-gray-400 mb-1">Text Content</label>
              <textarea aria-label="Text Content"
                className="w-full bg-gray-800 border border-gray-700 rounded px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-primary-500"
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={2}
                placeholder="Enter title text overlay"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-gray-400 mb-1">Font Family</label>
                <select aria-label="Font Family"
                  className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-primary-500"
                  value={font}
                  onChange={(e) => setFont(e.target.value)}
                >
                  <option value="Arial">Arial</option>
                  <option value="Roboto">Roboto</option>
                  <option value="Helvetica">Helvetica</option>
                  <option value="Times New Roman">Times New Roman</option>
                  <option value="Courier New">Courier New</option>
                </select>
              </div>

              <div>
                <label className="block text-gray-400 mb-1">Font Size ({fontSize}px)</label>
                <input aria-label="Font Size"
                  type="number"
                  min="12"
                  max="120"
                  className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-primary-500"
                  value={fontSize}
                  onChange={(e) => setFontSize(parseInt(e.target.value) || 24)}
                />
              </div>
            </div>

            <div>
              <label className="block text-gray-400 mb-1">Text Color</label>
              <div className="flex items-center gap-2 bg-gray-800 p-1.5 rounded border border-gray-700">
                <input aria-label="Text Color"
                  type="color"
                  className="bg-transparent border-0 w-6 h-6 cursor-pointer rounded"
                  value={color}
                  onChange={(e) => setColor(e.target.value)}
                />
                <span className="text-xs uppercase font-mono">{color}</span>
              </div>
            </div>

            {/* Position X Slider */}
            <div>
              <div className="flex justify-between mb-1">
                <label className="text-gray-400">Position X (Horizontal)</label>
                <span className="text-[10px] font-mono text-gray-400">{positionX}%</span>
              </div>
              <input aria-label="Position X"
                type="range"
                min="0"
                max="100"
                value={positionX}
                onChange={(e) => setPositionX(parseInt(e.target.value))}
                className="w-full accent-primary-500"
              />
              <div className="flex justify-between text-[10px] text-gray-400">
                <span>Left (0%)</span>
                <span>Center (50%)</span>
                <span>Right (100%)</span>
              </div>
            </div>

            {/* Position Y Slider */}
            <div>
              <div className="flex justify-between mb-1">
                <label className="text-gray-400">Position Y (Vertical)</label>
                <span className="text-[10px] font-mono text-gray-400">{positionY}%</span>
              </div>
              <input aria-label="Position Y"
                type="range"
                min="0"
                max="100"
                value={positionY}
                onChange={(e) => setPositionY(parseInt(e.target.value))}
                className="w-full accent-primary-500"
              />
              <div className="flex justify-between text-[10px] text-gray-400">
                <span>Top (0%)</span>
                <span>Middle (50%)</span>
                <span>Bottom (100%)</span>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-gray-400 mb-1">Start Time (s)</label>
                <input aria-label="Start Time"
                  type="number"
                  step="0.5"
                  min="0"
                  className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-white"
                  value={startTime}
                  onChange={(e) => setStartTime(parseFloat(e.target.value) || 0)}
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Duration (s)</label>
                <input aria-label="Duration"
                  type="number"
                  step="0.5"
                  min="0.5"
                  className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-white"
                  value={duration}
                  onChange={(e) => setDuration(parseFloat(e.target.value) || 5)}
                />
              </div>
            </div>

            {selectedLayerId ? (
              <button
                onClick={handleUpdateLayer}
                className="w-full py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded font-medium flex items-center justify-center gap-1.5 transition-colors"
              >
                <Check className="w-3.5 h-3.5" /> Update Layer
              </button>
            ) : (
              <button
                onClick={handleAddTitle}
                className="w-full py-2 bg-primary-600 hover:bg-primary-500 text-white rounded font-medium flex items-center justify-center gap-1.5 transition-colors"
              >
                <Plus className="w-3.5 h-3.5" /> Add Title Overlay
              </button>
            )}
          </div>
        )}

        {/* LOWER THIRD TAB */}
        {activeTab === 'lowerthird' && (
          <div className="space-y-3">
            <div>
              <label className="block text-gray-400 mb-1">Speaker Name</label>
              <input aria-label="Speaker Name"
                type="text"
                className="w-full bg-gray-800 border border-gray-700 rounded px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-primary-500"
                value={speakerName}
                onChange={(e) => setSpeakerName(e.target.value)}
                placeholder="e.g. Jane Doe"
              />
            </div>

            <div>
              <label className="block text-gray-400 mb-1">Title / Subtitle</label>
              <input aria-label="Title / Subtitle"
                type="text"
                className="w-full bg-gray-800 border border-gray-700 rounded px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-primary-500"
                value={speakerTitle}
                onChange={(e) => setSpeakerTitle(e.target.value)}
                placeholder="e.g. Creative Director"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-gray-400 mb-1">Start Time (s)</label>
                <input aria-label="Start Time"
                  type="number"
                  step="0.5"
                  min="0"
                  className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-white"
                  value={lowerThirdStartTime}
                  onChange={(e) => setLowerThirdStartTime(parseFloat(e.target.value) || 0)}
                />
              </div>
              <div>
                <label className="block text-gray-400 mb-1">Duration (s)</label>
                <input aria-label="Duration"
                  type="number"
                  step="0.5"
                  min="0.5"
                  className="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-white"
                  value={lowerThirdDuration}
                  onChange={(e) => setLowerThirdDuration(parseFloat(e.target.value) || 5)}
                />
              </div>
            </div>

            {/* Preview Banner */}
            <div className="p-2 bg-gray-950 rounded border border-gray-800 space-y-0.5">
              <span className="text-[10px] uppercase tracking-wider text-gray-400 block mb-1">Preview</span>
              <div className="font-bold text-white text-xs">{speakerName || 'Speaker Name'}</div>
              <div className="text-[10px] text-yellow-400">{speakerTitle || 'Title or Occupation'}</div>
            </div>

            <button
              onClick={handleAddLowerThird}
              className="w-full py-2 bg-primary-600 hover:bg-primary-500 text-white rounded font-medium flex items-center justify-center gap-1.5 transition-colors"
            >
              <CornerDownRight className="w-3.5 h-3.5" /> Add Lower Third
            </button>
          </div>
        )}

        {/* LAYERS LIST TAB */}
        {activeTab === 'layers' && (
          <div className="space-y-2">
            <div className="flex items-center justify-between pb-1">
              <span className="text-[10px] uppercase tracking-wider text-gray-400">Timeline Graphics Layers</span>
              <button
                onClick={loadLayers}
                className="text-[10px] text-primary-400 hover:underline"
              >
                Refresh
              </button>
            </div>

            {isLoadingLayers ? (
              <div className="text-center py-4 text-gray-400">Loading layers...</div>
            ) : layers.length === 0 ? (
              <div className="text-center py-6 text-gray-400 space-y-1">
                <Layers className="w-6 h-6 mx-auto opacity-40" />
                <p>No graphics layers added yet.</p>
                <p className="text-[10px]">Use the Title or Lower 3rd tab to add one.</p>
              </div>
            ) : (
              layers.map((layer) => (
                <div
                  key={layer.id}
                  className={`p-2 rounded bg-gray-800/80 border transition-colors ${
                    selectedLayerId === layer.id ? 'border-primary-500 bg-primary-950/30' : 'border-gray-700/60'
                  }`}
                >
                  <div className="flex items-start justify-between gap-1">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-1.5 mb-0.5">
                        <span className="px-1 py-0.2 bg-primary-900/60 text-primary-300 rounded text-[10px] uppercase font-mono">
                          {layer.layer_type}
                        </span>
                        <span className="text-[10px] text-gray-400">
                          {layer.start_time}s - {layer.start_time + layer.duration}s
                        </span>
                      </div>
                      <div className="text-xs font-medium text-white truncate">
                        {layer.content || '(empty text)'}
                      </div>
                      <div className="text-[10px] text-gray-400 mt-0.5">
                        {layer.font_family} • {layer.font_size}px • pos ({Math.round(layer.position_x * 100)}%, {Math.round(layer.position_y * 100)}%)
                      </div>
                    </div>

                    <div className="flex items-center gap-1">
                      <button
                        onClick={() => handleEditLayer(layer)}
                        className="p-1 text-gray-400 hover:text-white hover:bg-gray-700 rounded transition-colors"
                        title="Edit Layer"
                      >
                        <Edit3 className="w-3.5 h-3.5" />
                      </button>
                      <button
                        onClick={() => handleDeleteLayer(layer.id)}
                        className="p-1 text-red-400 hover:text-red-300 hover:bg-red-950/40 rounded transition-colors"
                        title="Delete Layer"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        )}

        {/* SUBTITLES TAB */}
        {activeTab === 'subtitles' && (
          <div className="space-y-4">
            <div className="p-2.5 bg-primary-950/40 rounded-lg border border-primary-700/40 space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white text-xs flex items-center gap-1.5">
                  <Wand2 className="w-3.5 h-3.5 text-primary-400" /> Captions from Transcript
                </span>
                <input
                  type="checkbox"
                  aria-label="Captions from transcript" checked={subtitlesEnabled}
                  onChange={(e) => setSubtitlesEnabled(e.target.checked)}
                  className="w-4 h-4 accent-primary-500 cursor-pointer rounded"
                />
              </div>
              <p className="text-[10px] text-gray-400">
                Attach existing timed transcript segments as captions. Transcription is not available in this build; without stored segments this will report an error.
              </p>
              <button
                onClick={handleGenerateCaptions}
                disabled={generatingSubtitles}
                className="w-full py-1.5 px-3 bg-primary-600 hover:bg-primary-500 disabled:bg-gray-700 text-white rounded font-medium text-xs flex items-center justify-center gap-1.5 transition-colors"
              >
                <Sparkles className="w-3.5 h-3.5" />
                {generatingSubtitles ? 'Checking transcript...' : 'Attach Captions from Transcript'}
              </button>
              {subtitlesStatus && (
                <div
                  className={`text-[10px] font-mono pt-1 ${
                    subtitlesStatus.startsWith('Error:') ? 'text-rose-400' : 'text-primary-300'
                  }`}
                >
                  {subtitlesStatus}
                </div>
              )}
            </div>

            {subtitlesEnabled && (
              <div className="space-y-3 pt-1">
                <div>
                  <label className="text-gray-400 block mb-1">Caption Animation Style</label>
                  <div className="space-y-1.5">
                    {SUBTITLE_STYLES.map((st) => (
                      <button
                        key={st.id}
                        onClick={() => { subtitleDirtyRef.current = true; setIsSynced(false); setSubtitleStyle(st.id); }}
                        className={`w-full text-left p-2 rounded flex items-center justify-between transition-colors ${
                          subtitleStyle === st.id
                            ? 'bg-primary-900/40 border border-primary-500 text-white'
                            : 'bg-gray-800/60 hover:bg-gray-800 text-gray-300 border border-transparent'
                        }`}
                      >
                        <div className="flex items-center gap-2">
                          <span className="w-3 h-3 rounded-full flex-shrink-0" style={{ backgroundColor: st.color }} />
                          <div>
                            <div className="font-medium text-xs leading-none">{st.name}</div>
                            <div className="text-[10px] text-gray-400 mt-0.5">{st.desc}</div>
                          </div>
                        </div>
                        {subtitleStyle === st.id && <Check className="w-3.5 h-3.5 text-primary-400" />}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <label className="text-gray-400 block mb-1">Position On Screen</label>
                  <div className="grid grid-cols-3 gap-1">
                    {(['bottom', 'center', 'top'] as const).map((pos) => (
                      <button
                        key={pos}
                        onClick={() => { subtitleDirtyRef.current = true; setIsSynced(false); setSubtitlePosition(pos); }}
                        className={`py-1.5 text-center capitalize rounded text-xs transition-colors ${
                          subtitlePosition === pos
                            ? 'bg-primary-600 text-white font-bold'
                            : 'bg-gray-800 text-gray-300 hover:bg-gray-700'
                        }`}
                      >
                        {pos}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <div className="flex justify-between mb-1">
                    <span className="text-gray-400">Subtitle Size</span>
                    <span className="font-mono text-[10px]">{subtitleFontSize}px</span>
                  </div>
                  <input
                    type="range"
                    min="18"
                    max="52"
                    step="2"
                    aria-label="Subtitle size" value={subtitleFontSize}
                    onChange={(e) => setSubtitleFontSize(parseInt(e.target.value))}
                    className="w-full accent-primary-500"
                  />
                </div>

                <div className="flex items-center justify-between p-2 bg-gray-800 rounded border border-gray-700">
                  <span className="text-gray-300">Dark Background Pill Box</span>
                  <input
                    type="checkbox"
                    aria-label="Dark background pill box" checked={subtitleBox}
                    onChange={(e) => { subtitleDirtyRef.current = true; setIsSynced(false); setSubtitleBox(e.target.checked); }}
                    className="w-4 h-4 accent-primary-500 cursor-pointer rounded"
                  />
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
