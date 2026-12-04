"""Built-in material profiles for the Silhouette Cameo 5 Alpha, plus YAML overrides."""

from __future__ import annotations

from pathlib import Path

import yaml

from .models import CutSettings, EndPosition, MaterialProfile, MatType

BUILTIN_PROFILES: dict[str, MaterialProfile] = {
    "vinyl-kiss-cut": MaterialProfile(
        name="vinyl-kiss-cut",
        description="Adhesive vinyl decals (calibrated on Cameo 5A) — kiss cut through vinyl, leave backing intact",
        settings=CutSettings(
            toolholder=1,
            pen=False,
            autoblade=True,
            depth=2,
            pressure=12,
            speed=5,
            passes=1,
            blade_diameter_mm=0.9,
            sharpen_corners=True,
            sharpen_corners_start_mm=0.1,
            sharpen_corners_end_mm=0.1,
            cutting_mat=MatType.CAMEO_12X12,
            end_position=EndPosition.START,
        ),
    ),
    "vinyl-die-cut": MaterialProfile(
        name="vinyl-die-cut",
        description="Adhesive vinyl or sticker sheet — full cut through vinyl and liner on a cutting mat",
        settings=CutSettings(
            toolholder=1,
            pen=False,
            autoblade=True,
            depth=4,
            pressure=26,
            speed=4,
            passes=2,
            blade_diameter_mm=0.9,
            sharpen_corners=True,
            sharpen_corners_start_mm=0.1,
            sharpen_corners_end_mm=0.1,
            cutting_mat=MatType.CAMEO_12X12,
            end_position=EndPosition.START,
        ),
    ),
    "htv-mirror": MaterialProfile(
        name="htv-mirror",
        description="Heat Transfer Vinyl (HTV) — automatically mirrors horizontally, cuts matte side facing up",
        settings=CutSettings(
            toolholder=1,
            pen=False,
            autoblade=True,
            depth=2,
            pressure=8,
            speed=6,
            passes=1,
            blade_diameter_mm=0.9,
            sharpen_corners=True,
            sharpen_corners_start_mm=0.1,
            sharpen_corners_end_mm=0.1,
            cutting_mat=MatType.CAMEO_12X12,
            mirror_x=True,
            end_position=EndPosition.START,
        ),
    ),
    "cardstock-65lb": MaterialProfile(
        name="cardstock-65lb",
        description="Medium cardstock (65 lb / ~175 gsm) on a cutting mat",
        settings=CutSettings(
            toolholder=1,
            pen=False,
            autoblade=True,
            depth=4,
            pressure=24,
            speed=4,
            passes=1,
            blade_diameter_mm=0.9,
            sharpen_corners=True,
            sharpen_corners_start_mm=0.1,
            sharpen_corners_end_mm=0.1,
            cutting_mat=MatType.CAMEO_12X12,
            end_position=EndPosition.START,
        ),
    ),
    "pen-sketch": MaterialProfile(
        name="pen-sketch",
        description="Sketch pen plotting in Tool 1 (no blade offset, no corner overcut)",
        settings=CutSettings(
            toolholder=1,
            pen=True,
            autoblade=False,
            depth=None,
            pressure=18,
            speed=10,
            passes=1,
            blade_diameter_mm=0.0,
            sharpen_corners=False,
            sharpen_corners_start_mm=0.0,
            sharpen_corners_end_mm=0.0,
            cutting_mat=MatType.CAMEO_12X12,
            end_position=EndPosition.START,
        ),
    ),
    "pen-sketch-fast": MaterialProfile(
        name="pen-sketch-fast",
        description="Fast pen plotting on Cameo 5 Alpha in Tool 1",
        settings=CutSettings(
            toolholder=1,
            pen=True,
            autoblade=False,
            depth=None,
            pressure=18,
            speed=20,
            passes=1,
            blade_diameter_mm=0.0,
            sharpen_corners=False,
            sharpen_corners_start_mm=0.0,
            sharpen_corners_end_mm=0.0,
            cutting_mat=MatType.CAMEO_12X12,
            end_position=EndPosition.START,
        ),
    ),
}


def load_profiles(custom_file: Path | None = None) -> dict[str, MaterialProfile]:
    """Return built-in profiles merged with optional YAML custom profiles."""
    profiles = {k: v.model_copy(deep=True) for k, v in BUILTIN_PROFILES.items()}
    if custom_file and custom_file.exists():
        raw = yaml.safe_load(custom_file.read_text(encoding="utf-8")) or {}
        for name, data in raw.items():
            if not isinstance(data, dict):
                continue
            settings_data = data.get("settings", {})
            profiles[name] = MaterialProfile(
                name=name,
                description=data.get("description", f"Custom profile {name}"),
                settings=CutSettings(**settings_data),
            )
    return profiles


def resolve_settings(
    profile_name: str | None,
    override: CutSettings | None,
    custom_file: Path | None = None,
) -> CutSettings:
    """Resolve effective CutSettings from profile name and/or explicit overrides."""
    profiles = load_profiles(custom_file)
    if profile_name is not None:
        if profile_name not in profiles:
            raise KeyError(
                f"Unknown profile '{profile_name}'. Available: {', '.join(sorted(profiles))}"
            )
        base = profiles[profile_name].settings.model_copy(deep=True)
    else:
        base = profiles["vinyl-kiss-cut"].settings.model_copy(deep=True)

    if override is None:
        return base

    # Apply fields explicitly set on override
    explicit = override.model_dump(exclude_unset=True)
    merged = base.model_dump()
    merged.update(explicit)
    return CutSettings(**merged)
