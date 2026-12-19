"""Style contract shared by Prism's model and Blender stages."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Look = Literal["cycles", "animation", "anime", "low-poly"]
Frame = Literal["landscape", "portrait", "square", "reference"]
FRAMES = {"landscape": (1280, 800), "portrait": (960, 1200), "square": (1024, 1024), "reference": (1280, 800)}


class ArtDirection(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    warmth: float = Field(ge=-1, le=1, description="Cool negative to warm positive lighting and palette")
    saturation: float = Field(ge=.55, le=1.45)
    contrast: float = Field(ge=.75, le=1.3, description="Shadow separation")
    wetness: float = Field(ge=0, le=1, description="Amount of wet pavement reflection")
    exposure: float = Field(ge=-.65, le=.65, description="Exposure offset in stops")


PhotoCoordinate = Annotated[float, Field(ge=0, le=1)]
SceneCoordinate = Annotated[float, Field(ge=-5000, le=5000)]


class PhotoComposition(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    left: PhotoCoordinate
    top: PhotoCoordinate
    right: PhotoCoordinate
    bottom: PhotoCoordinate
    yaw: float = Field(ge=-1, le=1, description="Camera azimuth divided by 80 degrees. Negative is left.")
    pitch: float = Field(ge=-1, le=1, description="Camera pitch divided by 65 degrees. Positive looks up.")
    eye_level: float = Field(ge=.02, le=1.6, description="Camera height above ground divided by subject height.")
    lens: float = Field(ge=22, le=65, description="Horizontal 35 mm equivalent focal length in mm.")

    @model_validator(mode="after")
    def check_extent(self):
        if self.right - self.left < .12 or self.bottom - self.top < .12:
            raise ValueError("The subject box must cover at least 12% of the image in both dimensions.")
        return self


class PhotoDirection(ArtDirection):
    composition: PhotoComposition


class CameraLandmark(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    photo: tuple[PhotoCoordinate, PhotoCoordinate]
    world: tuple[SceneCoordinate, SceneCoordinate, SceneCoordinate]


class CameraMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    width: int = Field(ge=64, le=16000)
    height: int = Field(ge=64, le=16000)
    landmarks: list[CameraLandmark] = Field(min_length=6, max_length=24)


def look_prompt(look: Look) -> str:
    file = Path(__file__).parent / "skills" / f"blender-{look}" / "SKILL.md"
    return file.read_text(encoding="utf-8-sig").split("---", 2)[-1].strip()
