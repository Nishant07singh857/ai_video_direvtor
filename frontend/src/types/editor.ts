/**
 * Canonical types for Video Editor Compositing, Animation, Keyframes, Transitions, ChromaKey, and Masks.
 * Mirrors backend Pydantic schemas in app.schemas.compositing.
 */

export interface GraphicsKeyframe {
  time_offset: number;
  property: 'x' | 'y' | 'scale' | 'opacity' | 'rotation';
  value: number;
  easing: 'linear' | 'ease_in' | 'ease_out' | 'ease_in_out';
}

export interface GraphicsAnimation {
  in_type: string;
  out_type: string;
  in_duration: number;
  out_duration: number;
}

export interface ChromaKeySettings {
  color: string;
  similarity: number;
  blend: number;
}

export interface MaskShape {
  shape: 'rectangle' | 'ellipse';
  x: number;
  y: number;
  width: number;
  height: number;
  feather: number;
  invert: boolean;
}

export interface ClipTransition {
  type: string;
  duration: number;
  easing: string;
}

export type ErrorEventType =
  | 'render_failure'
  | 'ffmpeg_error'
  | 'user_correction'
  | 'api_error';

export interface ErrorEvent {
  id: string;
  project_id?: string | null;
  event_type: ErrorEventType;
  error_message: string;
  context_json: Record<string, unknown>;
  suggested_fix?: string | null;
  resolved: boolean;
  created_at: string;
}

export interface CompositingSettings {
  position_x?: number;
  position_y?: number;
  scale_x?: number;
  scale_y?: number;
  rotation?: number;
  opacity?: number;
  blend_mode?: string;
  chroma_key?: ChromaKeySettings;
  masks?: MaskShape[];
  transition?: ClipTransition;
  keyframes?: GraphicsKeyframe[];
  animation?: GraphicsAnimation;
}
