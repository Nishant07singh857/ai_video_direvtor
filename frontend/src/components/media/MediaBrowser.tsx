'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { useParams } from 'next/navigation';
import {
  Search,
  GripVertical,
  Play,
  Film,
  Music,
  Image as ImageIcon,
  Plus,
  Loader2,
  Clock,
  Check,
} from 'lucide-react';
import { Input } from '@/components/Input';
import { Button } from '@/components/Button';
import { mediaApi, timelineApi, aiDirectorApi } from '@/lib/api';
import { MediaAsset } from '@/types';

interface ProxyStatus {
  media_id: string;
  proxy_ready: boolean;
  proxy_url: string | null;
  thumbnail_url: string | null;
}

interface MediaBrowserProps {
  projectId?: string;
  timelineId?: string;
  onClipAdded?: (clip: any) => void;
}

export function MediaBrowser({
  projectId: propProjectId,
  timelineId: propTimelineId,
  onClipAdded,
}: MediaBrowserProps) {
  const params = useParams();
  const effectiveProjectId = propProjectId || (params?.id as string);

  const [mediaList, setMediaList] = useState<MediaAsset[]>([]);
  const [proxyStatuses, setProxyStatuses] = useState<Record<string, ProxyStatus>>({});
  const [loading, setLoading] = useState<boolean>(true);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [hoveredMediaId, setHoveredMediaId] = useState<string | null>(null);
  const [addingClipId, setAddingClipId] = useState<string | null>(null);
  const [addedSuccessId, setAddedSuccessId] = useState<string | null>(null);
  const [activeTimelineId, setActiveTimelineId] = useState<string | null>(propTimelineId || null);

  // Fetch active timeline if not provided
  useEffect(() => {
    if (propTimelineId) {
      setActiveTimelineId(propTimelineId);
      return;
    }
    if (!effectiveProjectId) return;

    aiDirectorApi
      .listTimelines(effectiveProjectId)
      .then((res) => {
        const timelines = res.data?.items || res.data || [];
        if (timelines.length > 0) {
          setActiveTimelineId(timelines[0].id);
        }
      })
      .catch((err) => {
        console.warn('Could not load timelines for project:', err);
      });
  }, [effectiveProjectId, propTimelineId]);

  // Fetch project media
  const loadMedia = useCallback(async () => {
    if (!effectiveProjectId) {
      setLoading(false);
      return;
    }
    try {
      setLoading(true);
      const res = await mediaApi.list(effectiveProjectId, 1, 100);
      const items: MediaAsset[] =
        res.data?.media_assets || res.data?.items || (Array.isArray(res.data) ? res.data : []);
      setMediaList(items);

      // Fetch proxy & thumbnail status for each media asset
      const statusPromises = items.map(async (asset) => {
        try {
          const statusRes = await mediaApi.getProxyStatus(asset.id);
          return { id: asset.id, status: statusRes.data };
        } catch {
          return {
            id: asset.id,
            status: {
              media_id: asset.id,
              proxy_ready: false,
              proxy_url: null,
              thumbnail_url: null,
            },
          };
        }
      });

      const results = await Promise.all(statusPromises);
      const statusMap: Record<string, ProxyStatus> = {};
      results.forEach((r) => {
        statusMap[r.id] = r.status;
      });
      setProxyStatuses(statusMap);
    } catch (err) {
      console.error('Failed to load media:', err);
    } finally {
      setLoading(false);
    }
  }, [effectiveProjectId]);

  useEffect(() => {
    void loadMedia();
  }, [loadMedia]);

  // Handle adding clip to timeline
  const handleAddClip = async (asset: MediaAsset) => {
    let targetTimelineId = activeTimelineId;
    setAddingClipId(asset.id);

    try {
      // If we don't have a timeline yet, try to fetch or create one
      if (!targetTimelineId && effectiveProjectId) {
        const tlRes = await aiDirectorApi.listTimelines(effectiveProjectId);
        const timelines = tlRes.data?.items || tlRes.data || [];
        if (timelines.length > 0) {
          targetTimelineId = timelines[0].id;
          setActiveTimelineId(targetTimelineId);
        }
      }

      if (!targetTimelineId) {
        console.warn('No target timeline found to add clip');
        return;
      }

      const res = await timelineApi.addClip(targetTimelineId, {
        media_id: asset.id,
        duration: asset.duration || 5.0,
      });

      setAddedSuccessId(asset.id);
      setTimeout(() => setAddedSuccessId(null), 2000);
      onClipAdded?.(res.data?.clip || res.data);
    } catch (err) {
      console.error('Failed to add clip to timeline:', err);
    } finally {
      setAddingClipId(null);
    }
  };

  const handleDragStart = (e: React.DragEvent, asset: MediaAsset) => {
    e.dataTransfer.setData(
      'application/json',
      JSON.stringify({
        type: 'clip',
        id: `clip-${asset.id}`,
        mediaId: asset.id,
        name: asset.original_filename,
        duration: asset.duration || 5.0,
      })
    );
    e.dataTransfer.effectAllowed = 'copy';
  };

  const formatDuration = (seconds: number | null): string => {
    if (seconds == null || isNaN(seconds)) return '--:--';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  };

  const filteredMedia = mediaList.filter((asset) =>
    asset.original_filename.toLowerCase().includes(searchQuery.toLowerCase())
  );

  return (
    <div className="flex flex-col h-full space-y-3 p-2">
      {/* Search Bar */}
      <div className="flex-shrink-0">
        <div className="relative flex items-center">
          <Search className="absolute left-3 text-gray-400 h-4 w-4 z-10" />
          <Input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search media..."
            className="pl-9 pr-3 h-8 text-xs w-full bg-nle-panel border-nle-border text-nle-text"
          />
        </div>
      </div>

      {/* Media Grid */}
      <div className="flex-1 overflow-y-auto min-h-0 pr-1">
        {loading ? (
          <div className="h-full flex flex-col items-center justify-center text-gray-400 space-y-2 py-10">
            <Loader2 className="h-6 w-6 animate-spin text-primary-500" />
            <span className="text-xs">Loading media assets...</span>
          </div>
        ) : filteredMedia.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-gray-500 space-y-2 py-10">
            <Film className="h-8 w-8 text-gray-400" />
            <p className="text-xs text-center">
              {searchQuery ? `No media matching "${searchQuery}"` : 'No media in this project yet.'}
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {filteredMedia.map((asset) => {
              const status = proxyStatuses[asset.id];
              const isHovered = hoveredMediaId === asset.id;
              const isAdding = addingClipId === asset.id;
              const isAdded = addedSuccessId === asset.id;

              return (
                <div
                  key={asset.id}
                  draggable
                  onDragStart={(e) => handleDragStart(e, asset)}
                  onMouseEnter={() => setHoveredMediaId(asset.id)}
                  onMouseLeave={() => setHoveredMediaId(null)}
                  onClick={() => void handleAddClip(asset)}
                  className="bg-nle-panel border border-nle-border hover:border-primary-500/60 rounded-md overflow-hidden shadow-sm transition-all cursor-pointer group flex flex-col"
                  title="Click to add clip to timeline"
                >
                  {/* Media Preview Box */}
                  <div className="aspect-video relative bg-black/60 overflow-hidden flex items-center justify-center">
                    {/* Proxy Video on Hover */}
                    {isHovered && status?.proxy_url && asset.media_type === 'video' ? (
                      <video
                        src={status.proxy_url}
                        autoPlay
                        muted
                        loop
                        playsInline
                        className="w-full h-full object-cover"
                      />
                    ) : status?.thumbnail_url ? (
                      /* eslint-disable-next-line @next/next/no-img-element */
                      <img
                        src={status.thumbnail_url}
                        alt={asset.original_filename}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      /* Fallback icon */
                      <div className="flex flex-col items-center justify-center text-gray-400">
                        {asset.media_type === 'video' ? (
                          <Film className="h-7 w-7 mb-1 text-gray-500" />
                        ) : asset.media_type === 'audio' ? (
                          <Music className="h-7 w-7 mb-1 text-purple-400" />
                        ) : (
                          <ImageIcon className="h-7 w-7 mb-1 text-blue-400" />
                        )}
                      </div>
                    )}

                    {/* Drag Handle Overlay */}
                    <div className="absolute top-1.5 left-1.5 p-1 bg-black/60 rounded text-white opacity-0 group-hover:opacity-100 transition-opacity">
                      <GripVertical className="h-3 w-3" />
                    </div>

                    {/* Duration badge */}
                    {asset.duration != null && (
                      <div className="absolute bottom-1 right-1 bg-black/80 text-white text-[10px] px-1.5 py-0.5 rounded font-mono">
                        {formatDuration(asset.duration)}
                      </div>
                    )}

                    {/* Action hover icon / Status */}
                    <div className="absolute inset-0 bg-black/30 group-hover:bg-transparent transition-colors flex items-center justify-center opacity-0 group-hover:opacity-100 pointer-events-none">
                      {isAdding ? (
                        <Loader2 className="h-6 w-6 text-white animate-spin drop-shadow" />
                      ) : isAdded ? (
                        <div className="bg-emerald-600/90 text-white rounded-full p-1 drop-shadow">
                          <Check className="h-5 w-5" />
                        </div>
                      ) : (
                        <div className="bg-primary-600/90 hover:bg-primary-500 text-white rounded-full p-1.5 shadow-md">
                          <Plus className="h-4 w-4" />
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Metadata Info */}
                  <div className="p-2 flex flex-col justify-between flex-1 bg-nle-panelLight">
                    <h4
                      className="text-xs font-medium text-nle-text truncate"
                      title={asset.original_filename}
                    >
                      {asset.original_filename}
                    </h4>

                    <div className="flex items-center justify-between text-[10px] text-nle-textMuted mt-1">
                      <span className="uppercase font-semibold tracking-wider">
                        {asset.media_type}
                      </span>

                      <div className="flex items-center space-x-1.5 font-mono">
                        {asset.width && asset.height && (
                          <span>
                            {asset.width}x{asset.height}
                          </span>
                        )}
                        {asset.fps && <span>· {Math.round(asset.fps)}fps</span>}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
