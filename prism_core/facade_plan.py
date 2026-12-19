"""Architectural plan contract for a bounded, model-authored facade."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .cad_scene import validate_details

SKILL = Path(__file__).parent / "skills" / "architectural-facade" / "SKILL.md"


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Opening(Rule):
    x: float = Field(ge=-75, le=75)
    width: float = Field(ge=.32, le=20)
    sill: float = Field(ge=0, le=40)
    spring: float | None = Field(default=None, gt=.3, le=45)
    crown_ratio: float | None = Field(default=None, gt=0, lt=1, exclude=True)
    type: Literal["passage", "niche"]
    niche_depth: float | None = Field(default=None, gt=0, le=14)
    panel: Literal["auto", "above", "recess", "none"] = "auto"


class Column(Rule):
    x: float = Field(ge=-75, le=75)
    radius: float = Field(ge=.08, le=2.5)
    role: Literal["GRANITE", "GRANITE_PALE", "STONE"]


class Attic(Rule):
    width: float = Field(ge=1, le=100)
    height: float = Field(ge=.5, le=15)
    crown_width: float = Field(ge=1, le=60)
    crown_rise: float = Field(ge=0, le=15)
    scrolls: bool = False
    emblem: bool = False
    cross: bool = False
    finials: bool = False
    lines: list[str] = Field(default_factory=list, max_length=9)


class Jet(Rule):
    x: float = Field(ge=-75, le=75)
    width: float = Field(ge=.12, le=5)
    height: float = Field(ge=.25, le=15)
    spout: Literal["lip", "shell"] = "lip"


class Basin(Rule):
    radius_x: float = Field(ge=1, le=45)
    radius_y: float = Field(ge=.9, le=25)
    height: float = Field(ge=.24, le=3.5)
    water_level: float = Field(gt=.12, le=3.4)
    jets: list[Jet] = Field(default_factory=list, max_length=10)


class Camera(Rule):
    position: tuple[float, float, float]
    target: tuple[float, float, float]
    lens: float = Field(ge=22, le=100)


class FacadePlan(Rule):
    width: float = Field(ge=4, le=100)
    depth: float = Field(ge=.7, le=15)
    height: float = Field(ge=3, le=40)
    openings: list[Opening] = Field(min_length=1, max_length=12)
    columns: list[Column] = Field(default_factory=list, max_length=14)
    attic: Attic | None = None
    frieze: str = Field(default="", max_length=140)
    basin: Basin | None = None
    context: list[list] = Field(default_factory=list, max_length=18)
    camera: Camera | None = None

    @model_validator(mode="after")
    def check_geometry(self):
        edges = sorted((o.x-o.width/2, o.x+o.width/2) for o in self.openings)
        if any(left < -self.width/2 + .08 or right > self.width/2 - .08 for left, right in edges):
            raise ValueError("An opening crosses the end of the wall.")
        if any(a[1] + .10 > b[0] for a, b in zip(edges, edges[1:])):
            raise ValueError("Openings intersect. Leave solid piers between them.")
        for opening in self.openings:
            if opening.crown_ratio is not None:
                # Normalize to the spring used by the FreeCAD generator.
                opening.spring = self.height * opening.crown_ratio - opening.width/2
            if opening.spring is None or opening.spring <= .3:
                raise ValueError("Provide crown_ratio between 0 and 1, or a valid spring height.")
            if opening.sill >= opening.spring or opening.spring + opening.width/2 >= self.height-.14:
                raise ValueError("Keep the top of each arch under the cornice and the sill below its spring.")
            if opening.niche_depth is not None and (
                opening.type != "niche" or opening.niche_depth >= self.depth - .1
            ):
                raise ValueError("Set niche_depth only on a niche and leave at least 0.1 m of rear wall.")
            if opening.panel == "recess" and opening.type != "niche":
                raise ValueError("A recess panel needs the back wall of a niche.")
        for col in self.columns:
            if abs(col.x) + col.radius*.65 > self.width/2+.18:
                raise ValueError("A column is outside the wall.")
            if any(left + .08 < col.x < right - .08 for left, right in edges):
                raise ValueError("A column stands in front of an opening instead of a pier.")
        if self.attic:
            if self.attic.crown_width > self.attic.width or self.attic.width > self.width:
                raise ValueError("Keep the attic within the facade and the crown within the attic.")
            if any(len(line) > 140 or not line.isprintable() for line in self.attic.lines if line):
                raise ValueError("Use individual printable inscription lines of at most 140 characters.")
        if self.frieze and not self.frieze.isprintable():
            raise ValueError("The frieze must contain printable text.")
        if self.basin:
            if self.basin.water_level >= self.basin.height - .04:
                raise ValueError("The water level must be below the rim.")
            for jet in self.basin.jets:
                if abs(jet.x) + jet.width*.67 > self.basin.radius_x*.98 or jet.height <= self.basin.water_level+.07:
                    raise ValueError("A jet must fall into the basin within its width and above the water.")
        if any(not entry or entry[0] not in ("house", "pine", "lamp") for entry in self.context):
            raise ValueError("Context supports house, pine and lamp only.")
        details = self.context.copy()
        if self.camera:
            details.append(["camera", list(self.camera.position), list(self.camera.target), self.camera.lens])
        validate_details(details)
        if any(not -1.5 <= entry[1][2] <= 1.5 for entry in self.context):
            raise ValueError("Site assets have their base at ground Z≈0. Position order is [X, Y depth, Z elevation].")
        if self.camera:
            if self.camera.position[1] >= 0 or self.camera.target[2] <= .1:
                raise ValueError("Use a front camera at negative Y and target above ground. Order is [X,Y,Z].")
        return self


def skill_prompt() -> str:
    return SKILL.read_text(encoding="utf-8-sig").split("---", 2)[-1].strip()


def compile_plan(data: dict) -> tuple[str, dict]:
    plan = FacadePlan.model_validate(data).model_dump(mode="json")
    return f"architectural_facade({plan!r})", plan
