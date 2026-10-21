"""
ColorWheelsService — 3-way color correction: Lift (shadows), Gamma (mids), Gain (highlights).
Builds FFmpeg curves/colorbalance filters from wheel values.
"""
from __future__ import annotations
from typing import Dict, Tuple, Any, Optional, List
import math


class ColorWheelsService:
    def build_colorbalance_filter(
        self,
        lift_r: float = 0, lift_g: float = 0, lift_b: float = 0,
        gamma_r: float = 0, gamma_g: float = 0, gamma_b: float = 0,
        gain_r: float = 0, gain_g: float = 0, gain_b: float = 0,
    ) -> str:
        """
        Build FFmpeg colorbalance filter for 3-way color correction.
        All values: -1.0 to +1.0 (0 = no change)
        lift = shadows, gamma = midtones, gain = highlights
        """
        # Clamp all values
        def c(v: float) -> float:
            return max(-1.0, min(1.0, float(v)))

        parts = [
            f'colorbalance='
            f'rs={c(lift_r):.3f}:gs={c(lift_g):.3f}:bs={c(lift_b):.3f}'
            f':rm={c(gamma_r):.3f}:gm={c(gamma_g):.3f}:bm={c(gamma_b):.3f}'
            f':rh={c(gain_r):.3f}:gh={c(gain_g):.3f}:bh={c(gain_b):.3f}'
        ]
        return parts[0]

    def build_curves_filter(
        self,
        master_curve: list | None = None,
        r_curve: list | None = None,
        g_curve: list | None = None,
        b_curve: list | None = None,
    ) -> str:
        """
        Build FFmpeg curves filter from control points.
        Each curve is a list of [x, y] pairs, values 0-1.
        Default: [[0,0],[1,1]] (identity)
        """
        def fmt_curve(pts: Optional[List[List[float]]]) -> str:
            if not pts:
                return ''
            return ' '.join(f'{p[0]:.3f}/{p[1]:.3f}' for p in pts)

        parts = ['curves']
        if master_curve:
            parts.append(f'master=\'{fmt_curve(master_curve)}\'')
        if r_curve:
            parts.append(f'red=\'{fmt_curve(r_curve)}\'')
        if g_curve:
            parts.append(f'green=\'{fmt_curve(g_curve)}\'')
        if b_curve:
            parts.append(f'blue=\'{fmt_curve(b_curve)}\'')
        return '='.join(parts[:1]) + ('=' if len(parts) > 1 else '') + ':'.join(parts[1:])

    def build_hsl_filter(
        self,
        hue_shift: float = 0,
        saturation_scale: float = 1.0,
        lightness_shift: float = 0,
    ) -> str:
        """
        Build FFmpeg hue/saturation/lightness filter.
        hue_shift: degrees (-180 to 180)
        saturation_scale: 0 to 3.0 (1.0 = no change)
        lightness_shift: -1.0 to 1.0
        """
        return (
            f'hue=h={hue_shift:.1f}:s={max(0, saturation_scale):.3f}'
            f',lutyuv=y=\'val+{int(lightness_shift*30)}\''
            if lightness_shift != 0
            else f'hue=h={hue_shift:.1f}:s={max(0, saturation_scale):.3f}'
        )

    def build_full_grade_filter(
        self,
        lift: Dict[str, float] | None = None,
        gamma: Dict[str, float] | None = None,
        gain: Dict[str, float] | None = None,
        exposure: float = 0,
        contrast: float = 1.0,
        saturation: float = 1.0,
    ) -> str:
        """
        Build a complete grading filter chain.
        lift/gamma/gain: {r, g, b} dicts, values -1 to 1.
        """
        filters = []
        lift = lift or {}
        gamma = gamma or {}
        gain = gain or {}

        cb = self.build_colorbalance_filter(
            lift.get('r', 0), lift.get('g', 0), lift.get('b', 0),
            gamma.get('r', 0), gamma.get('g', 0), gamma.get('b', 0),
            gain.get('r', 0), gain.get('g', 0), gain.get('b', 0),
        )
        filters.append(cb)

        if abs(exposure) > 0.01:
            # exposure as EV stops: multiply luma
            ev = 2 ** exposure
            filters.append(f'lutrgb=r=\'clipval(val*{ev:.3f},0,255)\':g=\'clipval(val*{ev:.3f},0,255)\':b=\'clipval(val*{ev:.3f},0,255)\'')

        if abs(contrast - 1.0) > 0.01:
            filters.append(f'eq=contrast={contrast:.3f}')

        if abs(saturation - 1.0) > 0.01:
            filters.append(f'hue=s={saturation:.3f}')

        return ','.join(filters) if filters else 'null'


_svc = None


def get_color_wheels_service() -> ColorWheelsService:
    global _svc
    if _svc is None:
        _svc = ColorWheelsService()
    return _svc
