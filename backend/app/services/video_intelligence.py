"""Video Intelligence Service (Phase 28): Local OpenCV/Pillow visual embeddings & shot scale analysis."""

from __future__ import annotations

import logging
import math
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
from PIL import Image, ImageFilter, ImageStat

logger = logging.getLogger(__name__)


class CinematicShotType(str, Enum):
    EXTREME_WIDE = "Extreme Wide Shot"
    WIDE = "Wide Shot"
    MEDIUM_WIDE = "Medium Wide Shot"
    MEDIUM = "Medium Shot"
    MEDIUM_CLOSE_UP = "Medium Close-Up"
    CLOSE_UP = "Close-Up"
    EXTREME_CLOSE_UP = "Extreme Close-Up"
    OVER_THE_SHOULDER = "Over-The-Shoulder"
    POINT_OF_VIEW = "Point of View"


class VideoIntelligenceService:
    """Computes deterministic visual embeddings and shot-scale features from real image/frame data."""

    def __init__(self, embedding_dim: int = 512) -> None:
        self.embedding_dim = max(32, int(embedding_dim))

    def compute_frame_embedding(self, image_path: str) -> List[float]:
        """Compute an L2-normalized spatial RGB + edge descriptor vector of length `embedding_dim`."""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Frame image not found: {image_path}")

        with Image.open(path) as raw:
            rgb = raw.convert("RGB").resize((16, 16), Image.Resampling.BILINEAR)
            pixels = np.asarray(rgb, dtype=np.float32) / 255.0  # 16x16x3 = 768 dims

            # 8x8 coarse color grid (192) + center/border edges + 3x32 RGB histograms (96) -> slice/pad to embedding_dim
            coarse = pixels.reshape(8, 2, 8, 2, 3).mean(axis=(1, 3)).flatten()
            hist_features: List[float] = []
            for ch in range(3):
                hist, _ = np.histogram(pixels[:, :, ch], bins=32, range=(0.0, 1.0))
                total = float(hist.sum()) or 1.0
                hist_features.extend((hist / total).astype(np.float32).tolist())

            edges = raw.convert("L").resize((16, 16)).filter(ImageFilter.FIND_EDGES)
            edge_arr = (np.asarray(edges, dtype=np.float32) / 255.0).flatten()

            vec = np.concatenate([coarse, np.array(hist_features, dtype=np.float32), edge_arr])
            if len(vec) >= self.embedding_dim:
                vec = vec[: self.embedding_dim]
            else:
                vec = np.pad(vec, (0, self.embedding_dim - len(vec)))

            norm = float(np.linalg.norm(vec))
            if norm > 1e-8:
                vec = vec / norm
            return [round(float(x), 6) for x in vec]

    @staticmethod
    def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        na = math.sqrt(sum(a * a for a in vec_a))
        nb = math.sqrt(sum(b * b for b in vec_b))
        if na <= 1e-9 or nb <= 1e-9:
            return 0.0
        return round(dot / (na * nb), 6)

    def classify_shot_scale(self, image_path: str) -> Dict[str, Any]:
        """Estimate shot framing scale (Wide / Medium / Close-Up) from center-vs-edge edge energy."""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Frame image not found: {image_path}")

        with Image.open(path) as raw:
            gray = raw.convert("L").resize((96, 96))
            edges = gray.filter(ImageFilter.FIND_EDGES)
            w, h = edges.size
            center = edges.crop((w // 4, h // 4, 3 * w // 4, 3 * h // 4))
            full_stat = ImageStat.Stat(edges)
            center_stat = ImageStat.Stat(center)
            full_energy = float(full_stat.mean[0]) + 1e-5
            center_energy = float(center_stat.mean[0])
            ratio = round(center_energy / full_energy, 3)

        if ratio >= 1.35:
            shot_type = CinematicShotType.CLOSE_UP
        elif ratio >= 1.05:
            shot_type = CinematicShotType.MEDIUM
        else:
            shot_type = CinematicShotType.WIDE

        return {
            "shot_type": shot_type.value,
            "center_focus_ratio": ratio,
            "center_edge_energy": round(center_energy, 2),
        }


video_intelligence_service = VideoIntelligenceService()
