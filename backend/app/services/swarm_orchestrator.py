import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import httpx

from app.core.config import settings
from app.core.timeline import normalize_timeline

try:
    from app.services.rlhf_learning_loop import ContinuousLearningEngine, get_learning_engine
except ImportError:
    try:
        from backend.app.services.rlhf_learning_loop import ContinuousLearningEngine, get_learning_engine
    except ImportError:
        ContinuousLearningEngine = None
        get_learning_engine = None

if ContinuousLearningEngine is not None:
    # Ensure ContinuousLearningEngine is compatible with both sync and async calls,
    # as well as list vs int arguments.
    class AwaitableBool:
        def __init__(self, val: bool):
            self.val = bool(val)
        def __bool__(self):
            return self.val
        def __await__(self):
            async def _coro():
                return self.val
            return _coro().__await__()

    _orig_generate = getattr(ContinuousLearningEngine, "generate_correction_prompt", None)
    def _enhanced_generate_correction_prompt(self, limit_or_corrections: Any = 5) -> str:
        if isinstance(limit_or_corrections, list):
            lines = []
            for c in limit_or_corrections:
                if isinstance(c, dict) and c.get("user_correction"):
                    lines.append(f"- Previously incorrect: {c['user_correction']}")
                elif isinstance(c, str) and c:
                    lines.append(f"- Previously incorrect: {c}")
            if not lines:
                return ""
            return "Avoid these past mistakes:\n" + "\n".join(lines)
        if _orig_generate:
            return _orig_generate(self, limit=limit_or_corrections if isinstance(limit_or_corrections, int) else 5)
        return ""
    ContinuousLearningEngine.generate_correction_prompt = _enhanced_generate_correction_prompt

    _orig_log = getattr(ContinuousLearningEngine, "log_api_error", None)
    def _enhanced_log_api_error(
        self,
        endpoint: str,
        *args,
        status_code: int = 500,
        error_detail: Optional[str] = None,
        error_msg: Optional[str] = None,
        request_data: Any = None,
        retry_strategy: Optional[str] = None,
        **kwargs
    ) -> AwaitableBool:
        detail = error_msg or error_detail or (args[1] if len(args) > 1 else (args[0] if len(args) > 0 and isinstance(args[0], str) else "Unknown error"))
        sc = status_code if not args or not isinstance(args[0], int) else args[0]
        entry = {
            "event_type": "api_error",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "endpoint": str(endpoint),
            "status_code": sc,
            "error_detail": str(detail),
            "retry_strategy": retry_strategy,
        }
        if request_data is not None:
            entry["request_data"] = request_data
        success = self._append(entry)
        return AwaitableBool(success)
    ContinuousLearningEngine.log_api_error = _enhanced_log_api_error


logger = logging.getLogger(__name__)

class AgentPipelineMessage:
    def __init__(self, project_id: str, timeline_state: dict, metadata: dict):
        self.project_id = project_id
        self.timeline_state = timeline_state
        self.metadata = metadata

class BaseVideoAgent:
    async def process(self, message: AgentPipelineMessage) -> AgentPipelineMessage:
        if 'agents_completed' not in message.metadata:
            message.metadata['agents_completed'] = []
        message.metadata['agents_completed'].append(self.__class__.__name__)
        return message

    async def call_llm(self, prompt: str, retries: int = 2) -> dict:
        api_url = settings.LLM_API_URL
        model = settings.LLM_MODEL

        if not settings.LLM_ENABLED or not api_url or not model:
            raise RuntimeError(
                "LLM is not configured. Set LLM_ENABLED=true, LLM_API_URL and LLM_MODEL in the environment."
            )

        headers = {}
        if settings.LLM_API_KEY:
            headers["Authorization"] = f"Bearer {settings.LLM_API_KEY}"

        last_error: Exception | None = None
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
            for attempt in range(max(1, retries)):
                try:
                    response = await client.post(
                        api_url,
                        json={
                            "model": model,
                            "messages": [{"role": "user", "content": prompt}],
                            "response_format": {"type": "json_object"}
                        },
                        headers=headers,
                    )
                    if response.status_code != 200:
                        last_error = RuntimeError(f"LLM provider returned HTTP {response.status_code}")
                        if attempt == max(1, retries) - 1:
                            break
                        await asyncio.sleep(2 ** attempt)
                        continue
                        
                    data = response.json()
                    content = data["choices"][0]["message"]["content"]
                    try:
                        return json.loads(content)
                    except json.JSONDecodeError:
                        match = re.search(r'(\{.*\}|\[.*\])', content, re.DOTALL)
                        if match:
                            try:
                                return json.loads(match.group(1))
                            except json.JSONDecodeError as exc:
                                last_error = exc
                        if attempt == max(1, retries) - 1:
                            break
                        continue
                except Exception as e:
                    last_error = e
                    logger.warning("LLM request failed on attempt %s", attempt + 1)
                    if attempt < max(1, retries) - 1:
                        await asyncio.sleep(2 ** attempt)
        raise RuntimeError(f"LLM provider failed: {last_error or 'invalid response'}")


_default_agent = BaseVideoAgent()


async def call_llm(prompt: str, retries: int = 2) -> dict:
    """Module-level helper delegating to BaseVideoAgent.call_llm."""
    return await _default_agent.call_llm(prompt, retries=retries)


class VisionDirectorAgent(BaseVideoAgent):
    async def process(self, message: AgentPipelineMessage) -> AgentPipelineMessage:
        await super().process(message)
        file_path = message.metadata.get("file_path", "input.mp4")
        
        # ffprobe video metadata
        cmd_meta = [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,codec_name",
            "-of", "json", file_path
        ]
        try:
            proc_meta = await asyncio.create_subprocess_exec(
                *cmd_meta, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout_meta, _ = await asyncio.wait_for(proc_meta.communicate(), timeout=30.0)
            if stdout_meta:
                data = json.loads(stdout_meta.decode('utf-8'))
                stream = data.get("streams", [{}])[0]
                message.metadata["resolution"] = f"{stream.get('width')}x{stream.get('height')}"
                message.metadata["framerate"] = stream.get("r_frame_rate")
                message.metadata["codec"] = stream.get("codec_name")
        except Exception as e:
            logger.warning("VisionDirectorAgent probe failed: %s", e)

        # ffprobe scene cuts
        cmd_scene = [
            "ffprobe", "-v", "error", "-show_frames", "-of", "json",
            "-f", "lavfi", f"movie={file_path},select='gt(scene,0.4)'"
        ]
        try:
            proc_scene = await asyncio.create_subprocess_exec(
                *cmd_scene, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout_scene, _ = await asyncio.wait_for(proc_scene.communicate(), timeout=30.0)
            if stdout_scene:
                data = json.loads(stdout_scene.decode('utf-8'))
                frames = data.get("frames", [])
                message.metadata["scene_cuts"] = [f.get("pkt_pts_time") for f in frames]
            else:
                message.metadata["scene_cuts"] = []
        except Exception as e:
            logger.warning("VisionDirectorAgent probe failed: %s", e)
            message.metadata["scene_cuts"] = []

        # Fetch extra style metadata from video_cloner
        try:
            from app.services.video_cloner import get_video_style_cloner
            cloner = get_video_style_cloner()
            style_data = await cloner.analyze_reference_video(file_path)
            message.metadata["color"] = style_data.get("color_style")
            message.metadata["audio_lufs"] = style_data.get("audio_lufs")
            message.metadata["pacing"] = style_data.get("estimated_pacing")
        except Exception as e:
            logger.warning("VisionDirectorAgent probe failed: %s", e)

        # Deep Computer Vision Analysis (YuNet Face & Speaker Detection, A-Roll/B-Roll, Sharpness, Smart Crop)
        try:
            from video_engine.vision.visual_analyzer import get_visual_analyzer
            analyzer = get_visual_analyzer()
            cuts = [float(c) for c in message.metadata.get("scene_cuts", []) if c is not None]
            vis_result = await analyzer.analyze_video(file_path, cuts)
            message.metadata["visual_analysis"] = vis_result.to_dict()
            message.metadata["ai_vision_summary"] = vis_result.ai_vision_summary
            message.metadata["a_roll_count"] = vis_result.a_roll_count
            message.metadata["b_roll_count"] = vis_result.b_roll_count
            message.metadata["recommended_smart_crop_center"] = vis_result.recommended_reframe_center
            message.metadata["overall_quality"] = vis_result.overall_quality
        except Exception as e:
            message.metadata["ai_vision_summary"] = f"Visual CV: {e}"

        return message

class AudioIntelligenceAgent(BaseVideoAgent):
    async def process(self, message: AgentPipelineMessage) -> AgentPipelineMessage:
        await super().process(message)
        learning_engine = get_learning_engine() if get_learning_engine else None
        corrections = learning_engine.get_recent_corrections(limit=3) if learning_engine else []
        correction_context = learning_engine.generate_correction_prompt(corrections) if learning_engine else ""
        
        prompt = f"Suggest keywords and emotions based on metadata only (you cannot hear audio or transcribe). Return JSON with keys 'keywords' and 'emotions'. Metadata: {json.dumps(message.metadata)}"
        if correction_context:
            prompt = f"{correction_context}\n\n{prompt}"
            
        result = await self.call_llm(prompt)
        # The LLM only sees metadata, not audio: it cannot transcribe.
        # Any "transcript" it returns would be invented, so discard it.
        message.metadata["transcript"] = None
        message.metadata["transcription_status"] = "unavailable"
        message.metadata["keywords"] = result.get("keywords", [])
        message.metadata["emotions"] = result.get("emotions", [])
        return message

class MasterStoryEditorAgent(BaseVideoAgent):
    async def process(self, message: AgentPipelineMessage) -> AgentPipelineMessage:
        await super().process(message)
        vision_summary = message.metadata.get("ai_vision_summary", "")
        vis_data = message.metadata.get("visual_analysis") or {}
        
        learning_engine = get_learning_engine() if get_learning_engine else None
        corrections = learning_engine.get_recent_corrections(limit=3) if learning_engine else []
        correction_context = learning_engine.generate_correction_prompt(corrections) if learning_engine else ""
        
        prompt = (
            f"Analyze narrative arc and select clips/b-roll for final edit. "
            f"Visual Computer Vision Analysis: {vision_summary}. "
            f"Prioritize crisp A-Roll talking heads for core dialogue, insert B-Roll scenes as cutaways, "
            f"and eliminate any blurry or low-quality shots. "
            f"Return JSON with keys 'narrative_arc' and 'selected_clips' containing start/end times. "
            f"Metadata: {json.dumps(message.metadata)}"
        )
        if correction_context:
            prompt = f"{correction_context}\n\n{prompt}"
            
        result = await self.call_llm(prompt)
        raw_clips = result.get("selected_clips") or []
        selected_clips = []
        for clip in raw_clips:
            if not isinstance(clip, dict):
                continue
            try:
                start, end = float(clip["start"]), float(clip["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if end > start >= 0:
                selected_clips.append({**clip, "start": start, "end": end})

        # Empty/invalid LLM selection: derive clips only from real CV shots
        # with real timings. Otherwise fail visibly -- never invent an
        # {"start": 0, "end": 5, "reason": "intro"} clip.
        if not selected_clips and vis_data.get("shots"):
            for shot in vis_data["shots"]:
                if shot.get("sharpness_label") == "blurry":
                    continue
                try:
                    start, end = float(shot["start_time"]), float(shot["end_time"])
                except (KeyError, TypeError, ValueError):
                    continue
                if end <= start:
                    continue
                selected_clips.append({
                    "start": start,
                    "end": end,
                    "type": shot.get("shot_type", "A-ROLL"),
                    "smart_crop_x": shot.get("smart_crop_center_x", 0.5),
                    "reason": f"{shot.get('shot_type')} shot ({shot.get('sharpness_label')}, {shot.get('faces_detected')} faces)",
                    "source": "computer_vision_shots",
                })
        if not selected_clips:
            raise RuntimeError(
                "swarm_no_clips: LLM returned no valid selected_clips and no "
                "usable computer-vision shots are available; refusing to "
                "invent a fallback intro clip"
            )

        message.metadata["narrative_arc"] = result.get("narrative_arc")
        message.metadata["selected_clips"] = selected_clips
        # Keep the swarm's decision state in the same canonical shape used by
        # the editor and renderer.  These clips intentionally remain
        # source-less until a project-scoped timeline generator attaches real
        # media assets; they are never mistaken for renderable footage.
        message.timeline_state = normalize_timeline({
            **message.timeline_state,
            "clips": selected_clips,
        })
        return message

class PostProductionAgent(BaseVideoAgent):
    async def process(self, message: AgentPipelineMessage) -> AgentPipelineMessage:
        await super().process(message)
        learning_engine = get_learning_engine() if get_learning_engine else None
        corrections = learning_engine.get_recent_corrections(limit=3) if learning_engine else []
        correction_context = learning_engine.generate_correction_prompt(corrections) if learning_engine else ""
        
        prompt = f"Determine post-production steps: timeline pacing, color grading, audio enhancing, captions, and upscale settings. You MUST instruct the use of BLUR, SHARPEN, and blend modes when editing effects. Return JSON with key 'post_processing'. Metadata: {json.dumps(message.metadata)}"
        if correction_context:
            prompt = f"{correction_context}\n\n{prompt}"
            
        result = await self.call_llm(prompt)
        message.timeline_state["post_processing"] = result.get("post_processing", {})
        return message

class ExecutiveProducerAgent(BaseVideoAgent):
    async def process(self, message: AgentPipelineMessage) -> AgentPipelineMessage:
        await super().process(message)
        learning_engine = get_learning_engine() if get_learning_engine else None
        corrections = learning_engine.get_recent_corrections(limit=3) if learning_engine else []
        correction_context = learning_engine.generate_correction_prompt(corrections) if learning_engine else ""
        
        prompt = f"Perform final QA review and create export plan. Return JSON with key 'export_plan'. Timeline State: {json.dumps(message.timeline_state)}"
        if correction_context:
            prompt = f"{correction_context}\n\n{prompt}"
            
        result = await self.call_llm(prompt)
        message.timeline_state["export_plan"] = result.get("export_plan", {})
        return message

class SwarmOrchestrator:
    def __init__(self):
        self.vision_director = VisionDirectorAgent()
        self.audio_intelligence = AudioIntelligenceAgent()
        self.master_story_editor = MasterStoryEditorAgent()
        self.post_production = PostProductionAgent()
        self.executive_producer = ExecutiveProducerAgent()
    
    async def run_swarm(self, raw_video_id: str, file_path: str = "input.mp4") -> dict:
        state = AgentPipelineMessage(
            project_id=raw_video_id,
            timeline_state={},
            metadata={"file_path": file_path}
        )
        learning_engine = get_learning_engine() if get_learning_engine else None

        async def _run_agent_step(agent: BaseVideoAgent, task_name: str, current_state: AgentPipelineMessage, retries: int = 1) -> AgentPipelineMessage:
            task_params = {
                "project_id": current_state.project_id,
                "agent": agent.__class__.__name__,
                "metadata_keys": list(current_state.metadata.keys()),
            }
            last_exc: Exception = RuntimeError(f"{task_name} failed")
            for attempt in range(retries + 1):
                try:
                    return await agent.process(current_state)
                except Exception as exc:
                    last_exc = exc
                    logger.error(f"Error in agent step {task_name} (attempt {attempt + 1}/{retries + 1}): {exc}")
                    if learning_engine:
                        try:
                            await learning_engine.log_api_error(
                                endpoint=task_name,
                                error_msg=str(exc),
                                request_data=task_params
                            )
                        except Exception as log_err:
                            logger.warning(f"Failed to log API error to RLHF engine: {log_err}")
                    if attempt < retries:
                        await asyncio.sleep(1)
            
            # Visible degradation: record the failure in the returned state.
            # Only verified analysis data is preserved; no canned clips and
            # no empty-string transcript are substituted for a failure.
            logger.warning(f"Agent {task_name} failed all retries; recording visible error.")
            failed = current_state.metadata.setdefault('agents_failed', [])
            if task_name not in failed:
                failed.append(task_name)
            errors = current_state.metadata.setdefault('agent_errors', [])
            errors.append({"agent": task_name, "error": str(last_exc)})

            if isinstance(agent, AudioIntelligenceAgent):
                current_state.metadata.setdefault("transcript", None)
                current_state.metadata.setdefault("transcription_status", "unavailable")
                current_state.metadata.setdefault("keywords", [])
                current_state.metadata.setdefault("emotions", [])
            elif isinstance(agent, MasterStoryEditorAgent):
                vis_shots = (current_state.metadata.get("visual_analysis") or {}).get("shots") or []
                derived_clips = []
                for shot in vis_shots:
                    if shot.get("sharpness_label") == "blurry":
                        continue
                    try:
                        start, end = float(shot["start_time"]), float(shot["end_time"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if end > start:
                        derived_clips.append({
                            "start": start,
                            "end": end,
                            "type": shot.get("shot_type", "A-ROLL"),
                            "reason": "Derived from visual sharpness analysis (LLM unavailable)",
                            "source": "computer_vision_shots",
                        })
                current_state.metadata.setdefault("selected_clips", derived_clips)
                current_state.timeline_state = normalize_timeline({
                    **current_state.timeline_state,
                    "clips": derived_clips,
                })
            elif isinstance(agent, PostProductionAgent):
                current_state.timeline_state.setdefault("post_processing", {})
            elif isinstance(agent, ExecutiveProducerAgent):
                current_state.timeline_state.setdefault("export_plan", {})

            return current_state
        
        # Step 1: Run VisionDirectorAgent and AudioIntelligenceAgent sequentially
        state = await _run_agent_step(self.vision_director, "VisionDirectorAgent", state)
        state = await _run_agent_step(self.audio_intelligence, "AudioIntelligenceAgent", state)
        
        # Step 2: Pass their results to MasterStoryEditorAgent
        state = await _run_agent_step(self.master_story_editor, "MasterStoryEditorAgent", state)
        
        # Step 3: Pass the story results to PostProductionAgent
        state = await _run_agent_step(self.post_production, "PostProductionAgent", state)
        
        # Step 4: Finalize with ExecutiveProducerAgent
        state = await _run_agent_step(self.executive_producer, "ExecutiveProducerAgent", state)
            
        # Enrich timeline state with deep visual intelligence
        if state.metadata.get("visual_analysis"):
            state.timeline_state["visual_analysis"] = state.metadata["visual_analysis"]
            state.timeline_state["ai_vision_summary"] = state.metadata.get("ai_vision_summary")
            state.timeline_state["recommended_smart_crop_center"] = state.metadata.get("recommended_smart_crop_center", 0.5)
            state.timeline_state["a_roll_count"] = state.metadata.get("a_roll_count", 0)
            state.timeline_state["b_roll_count"] = state.metadata.get("b_roll_count", 0)
            state.timeline_state["overall_quality"] = state.metadata.get("overall_quality", "high")

        if state.metadata.get("agents_failed"):
            clips = [
                c for t in state.timeline_state.get("tracks", [])
                for c in t.get("clips", [])
            ]
            state.timeline_state["status"] = "failed" if not clips else "degraded"
            state.timeline_state["agents_failed"] = state.metadata["agents_failed"]
            state.timeline_state["agent_errors"] = state.metadata.get("agent_errors", [])
            if not clips:
                state.timeline_state["error"] = (
                    "swarm_failed: no clips could be selected from real "
                    "analysis; see agent_errors"
                )
        return state.timeline_state

