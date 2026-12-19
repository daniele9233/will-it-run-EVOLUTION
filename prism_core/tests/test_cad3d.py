import json
import sys
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from prism_core import cad3d, freecad_engine as cad, photoreal_stage as photo
from prism_core.cad_scene import validate_details


@pytest.mark.parametrize("source", [
    "import os\nos.getcwd()",
    "p = Part.makeBox(1,1,1)\np.__class__",
    "p = Vector(0,0,0)\np.x = 2",
    "p = Vector(0,0,0)\np.x()",
    "with open('test') as file:\n    pass",
    "for p[0] in range(2):\n    pass",
])
def test_freecad_script_rejects_non_geometry_operations(source):
    with pytest.raises(ValueError):
        cad.checked_script(source)


def test_freecad_preserves_supported_geometry():
    code = "import math\np = Vector(0, 1, 0)\nfor i in range(2):\n    add('STONE', Part.makeBox(1, 1, 1, Vector(p.x + i, p.y, p.z)))"
    assert "import" not in cad.checked_script(code)
    assert "Part.makeBox" in cad.checked_script(code)


def test_model_details_are_declarative():
    source = "detail('inscription', 'AD AQUAM', (0, -1, 2), 0.3, 4)"
    assert "detail(" in cad.checked_script(source)
    entries = [
        ["inscription", "AD AQUAM", [0, -1, 2], .3, 4],
        ["cascade", [0, -1.5, 2], .8, 1.2, .5],
        ["camera", [0, -30, 5], [0, 0, 3], 40],
    ]
    assert validate_details(entries) == entries
    with pytest.raises(ValueError):
        validate_details([*entries, entries[-1]])
    with pytest.raises(ValueError):
        validate_details([["house", [0, 4, 0], 5, 2, "arbitrary.blend"]])
    with pytest.raises(ValueError):
        validate_details([["pine", [0, False, 0], 9]])


def test_visual_review_edits_validated_geometry_in_place():
    source = "width = 2\nadd('STONE', Part.makeBox(width, 1, 1))"
    review = cad3d.GeometryReview(defects=["The wall is too narrow"], edits=[
        {"match": "width = 2", "replacement": "width = 4"},
    ])
    assert review.apply_to(source) == source.replace("width = 2", "width = 4")
    with pytest.raises(ValueError, match="unique location"):
        review.apply_to(source + "\nwidth = 20")
    review.edits[0].replacement = "print(width)"
    with pytest.raises(ValueError, match="funzione non supportata"):
        review.apply_to(source)


def test_cancel_reaps_headless_worker(tmp_path):
    cancel = threading.Event()
    timer = threading.Timer(.7, cancel.set)
    timer.start()
    try:
        with pytest.raises(cad.Cancelled):
            cad.run_headless([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path,
                             "worker.log", timeout=10, cancel=cancel)
    finally:
        timer.cancel()


def test_authenticated_routes_and_geometry_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(photo, "output_root", lambda: tmp_path)
    rendered = []

    def build(code, directory, *, cancel):
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text(json.dumps({"unit": "m", "parts": ["STONE"]}))
        return {"parts": ["STONE"]}

    def render(geometry, directory, *, light, ground, style, frame, direction, camera_match, composition, photo_aspect, cancel):
        assert (geometry / "manifest.json").is_file()
        directory.mkdir(parents=True)
        rendered.append((geometry, light, style, frame, direction, camera_match, composition, photo_aspect))
        return {"device": "OPTIX", "parts": 1, "light": light, "ground": ground, "style": style,
                "frame": frame, "direction": direction.model_dump() if direction else None}

    monkeypatch.setattr(cad, "build_geometry", build)
    monkeypatch.setattr(photo, "render", render)

    def verify(authorization: str = Header(default="")):
        if authorization != "Bearer test-auth":
            raise HTTPException(401)

    router = APIRouter(dependencies=[Depends(verify)])
    app = FastAPI()
    cad3d.mount(router)
    app.include_router(router)
    client = TestClient(app)
    assert client.post("/v1/cad3d/build", json={"operation": str(uuid4()), "code": "geometry"}).status_code == 401
    headers = {"Authorization": "Bearer test-auth"}
    built = client.post("/v1/cad3d/build", headers=headers, json={"operation": str(uuid4()), "code": "geometry"})
    assert built.status_code == 200
    relit = client.post("/v1/cad3d/rerender", headers=headers, json={
        "operation": str(uuid4()), "scene": built.json()["scene"], "light": "blue",
        "style": "anime", "frame": "portrait",
        "direction": {"warmth": .2, "saturation": .8, "contrast": 1, "wetness": .1, "exposure": .0},
    })
    assert relit.status_code == 200
    assert built.json()["revision"] != relit.json()["revision"]
    assert rendered[0][0] == rendered[1][0]
    assert rendered[0][1:] == ("honey", "cycles", "landscape", None, None, None, None)
    assert rendered[1][1:4] == ("blue", "anime", "portrait")
    assert rendered[1][4].warmth == .2

    payload = {
        "operation": str(uuid4()), "scene": built.json()["scene"], "basis_revision": relit.json()["revision"],
        "camera_match": {"width": 960, "height": 1200, "landmarks": [
            {"photo": [x / 3, z / 3], "world": [x, 0, z]} for z in range(2) for x in range(3)
        ]},
    }
    aligned = client.post("/v1/cad3d/rerender", headers=headers, json=payload)
    assert aligned.status_code == 200
    assert aligned.json()["revision"] != relit.json()["revision"]
    assert rendered[2][:5] == rendered[1][:5]
    assert len(rendered[2][5].landmarks) == 6
    payload["basis_revision"] = str(uuid4())
    assert client.post("/v1/cad3d/rerender", headers=headers, json=payload).status_code == 404
    assert len(rendered) == 3

    automatic = client.post("/v1/cad3d/rerender", headers=headers, json={
        "operation": str(uuid4()), "scene": built.json()["scene"], "frame": "reference", "photo_aspect": .8,
        "composition": {"left": .1, "top": .2, "right": 1., "bottom": .81,
                        "yaw": -.15, "pitch": .12, "eye_level": .08, "lens": 27},
    })
    assert automatic.status_code == 200
    assert rendered[3][5] is None
    assert rendered[3][6].yaw == -.15
    assert rendered[3][7] == .8


def test_failed_rerender_keeps_previous_revision(tmp_path, monkeypatch):
    scene, old = uuid4(), uuid4()
    monkeypatch.setattr(photo, "output_root", lambda: tmp_path)
    previous = cad3d.render_dir(scene, old)
    previous.mkdir(parents=True)
    (previous / "result.json").write_text("{}")
    def render(_geometry: Path, directory: Path, **_):
        directory.mkdir()
        (directory / "partial.png").write_bytes(b"partial")
        raise RuntimeError("Blender failed")
    monkeypatch.setattr(photo, "render", render)
    with pytest.raises(RuntimeError, match="Blender failed"):
        cad3d.do_render(scene, cad3d.Options(operation=uuid4()), threading.Event())
    assert list(previous.parent.iterdir()) == [previous]
