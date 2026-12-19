import numpy as np
import pytest

from prism_core.camera_match import fit_camera, fit_composition


def test_automatic_composition_preserves_low_angle_and_visible_edges():
    points = np.array([(x, y, z) for x in (-7., 7.) for y in (-2., 2.) for z in (0., 8.)])
    spec = {"left": .12, "top": .2, "right": 1., "bottom": .82,
            "yaw": -.15, "pitch": .12, "eye_level": .1, "lens": 30}
    location, forward, offset, box = fit_composition(points, spec, .8, 0.)
    assert location[0] < 0 and location[1] < -2
    assert location[2] == pytest.approx(.8)
    assert forward[2] > 0
    assert box[:, 1].mean() == pytest.approx(.51)
    assert box[0, 1] >= .2 - 1e-8 and box[1, 1] <= .82 + 1e-8
    assert box[0, 0] == pytest.approx(.12)
    assert box[1, 0] <= 1.1 + 1e-8
    right = np.cross(forward, [0, 0, 1])
    right /= np.linalg.norm(right)
    projected = (points - location) @ np.stack((right, np.cross(forward, right), forward)).T
    normalized = .5 + offset + projected[:, :2] / projected[:, 2, None] * np.array([30 / 36, 24 / 36])
    np.testing.assert_allclose(box, np.stack((normalized.min(axis=0), normalized.max(axis=0))))


def test_fit_camera_recovers_pose_from_facade_points():
    world = np.array([(x, 0, z) for x in (-3, -1, 1, 3) for z in (0, 4)])
    location = np.array([-1, -8, 1.5])
    forward = np.array([-.05, 1., .12])
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 0, 1])
    right /= np.linalg.norm(right)
    axes = np.array([right, np.cross(forward, right), forward])
    size = np.array([960, 1200])
    focal = 780
    local = (world - location) @ axes.T
    pixels = size / 2 + focal * local[:, :2] / local[:, 2, None]
    spec = {"width": 960, "height": 1200, "landmarks": [
        {"world": point, "photo": pixel / size} for point, pixel in zip(world, pixels)
    ]}
    initial = np.array([1., -12, 3.])
    baseline = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
    rotation, solved, report = fit_camera(spec, initial, baseline, focal, minimum_height=.15)
    assert np.allclose(location, solved, atol=.01)
    assert np.allclose(axes, rotation, atol=.001)
    assert report["before_px"] > 100
    assert report["after_px"] < .1

    spec["landmarks"] = [spec["landmarks"][0]] * 6
    with pytest.raises(ValueError, match="punti distinti"):
        fit_camera(spec, initial, baseline, focal)
