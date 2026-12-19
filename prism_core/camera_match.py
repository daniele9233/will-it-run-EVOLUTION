"""Fit a pinhole camera from photo pixels and scene landmarks using Blender's NumPy."""

import numpy as np


def fit_composition(points, spec, aspect, floor):
    """Frame the modeled subject against a normalized image box."""
    lower, upper = points.min(axis=0), points.max(axis=0)
    center = (lower + upper) / 2
    span = max(float(np.max(upper - lower)), .001)
    yaw, pitch = np.deg2rad([80 * spec["yaw"], 65 * spec["pitch"]])
    front = np.array([np.sin(yaw), -np.cos(yaw), 0.])
    forward = -front * np.cos(pitch) + np.array([0., 0., np.sin(pitch)])
    right = np.cross(forward, [0, 0, 1]) / np.cos(pitch)
    axes = np.stack((right, np.cross(forward, right), forward))
    anchor = np.array([center[0], center[1], floor + max(.001, (upper[2] - floor) * spec["eye_level"])])
    local = (points - anchor) @ axes.T
    step_back = -front @ axes.T
    focal = spec["lens"] / 36 * np.array([1., aspect])
    target = np.array([[spec["left"], spec["top"]], [spec["right"], spec["bottom"]]])
    cropped_before = target[0] <= .015
    cropped_after = target[1] >= .985
    # Allow modest overflow at a cut edge without losing most of the subject.
    extent = target[1] - target[0] + .1 * (cropped_before.astype(float) + cropped_after)

    def project(distance):
        projected = local + distance * step_back
        normalized = .5 + focal * projected[:, :2] / projected[:, 2, None]
        return np.stack((normalized.min(axis=0), normalized.max(axis=0)))

    low = max(.01 * span, (-local[:, 2].min() + .01 * span) / step_back[2])
    high = low + span * 30
    for _ in range(32):
        distance = (low + high) / 2
        box = project(distance)
        if np.any(box[1] - box[0] > extent):
            low = distance
        else:
            high = distance
    box = project(high)
    offset = (target - box).mean(axis=0)
    # A cropped side is an open bound. Keep the opposite, visible edge in place.
    offset = np.where(cropped_before & ~cropped_after, target[1] - box[1], offset)
    offset = np.where(cropped_after & ~cropped_before, target[0] - box[0], offset)
    return anchor + front * high, forward, offset, box + offset


def _rotation(vector):
    angle = np.linalg.norm(vector)
    if angle < 1e-12:
        return np.eye(3)
    x, y, z = vector / angle
    skew = np.array(((0, -z, y), (z, 0, -x), (-y, x, 0)))
    return np.eye(3) + np.sin(angle) * skew + (1 - np.cos(angle)) * (skew @ skew)


def _vertical_direction(world, image, focal, center):
    """Estimate the vertical vanishing point if the marks include vertical edges."""
    lines = []
    for i, origin in enumerate(world):
        for j in range(i + 1, len(world)):
            delta = world[j] - origin
            edge = image[j] - image[i]
            if (np.linalg.norm(delta[:2]) < .06 * abs(delta[2])
                    and np.linalg.norm(edge) > .035 * focal):
                line = np.cross([*image[i], 1], [*image[j], 1])
                lines.append(line / np.linalg.norm(line[:2]))
    if len(lines) < 3:
        return None
    # Work in camera coordinates so the SVD is well conditioned near infinity.
    lines = np.asarray(lines) @ np.array(((focal, 0, center[0]), (0, focal, center[1]), (0, 0, 1)))
    _, singular, axes = np.linalg.svd(lines, full_matrices=False)
    up = axes[-1]
    if singular[1] < .05 * singular[0] or abs(up[1]) < .35:
        return None
    return -up if up[1] > 0 else up


def fit_camera(spec, position, rotation, focal, minimum_height=None):
    """Use camera axes right/down/forward. The focal length is in photo pixels."""
    size = np.array((spec["width"], spec["height"]))
    center = size / 2
    world = np.array([pair["world"] for pair in spec["landmarks"]], dtype=float)
    image = np.array([pair["photo"] for pair in spec["landmarks"]], dtype=float) * size
    scale = np.linalg.norm(np.ptp(world, axis=0))
    if (len(np.unique(world, axis=0)) < 6 or len(np.unique(image, axis=0)) < 6
            or scale < .001 or np.linalg.matrix_rank(world - world.mean(axis=0), tol=.01 * scale) < 2
            or np.linalg.matrix_rank(image - image.mean(axis=0), tol=.015 * min(size)) < 2):
        raise ValueError("Scegli almeno sei punti distinti, distribuiti sulla foto e sul modello.")
    position = np.asarray(position)
    rotation = np.asarray(rotation)
    up = _vertical_direction(world, image, focal, center)
    robust_scale = .0125 * size[0]
    eye = np.eye(6)
    step = 1e-5
    depth_minimum = .001 * scale

    def pose(values):
        return _rotation(values[:3]) @ rotation, position + scale * values[3:]

    def project(axes, location):
        local = (world - location) @ axes.T
        depth = local[:, 2]
        return center + focal * local[:, :2] / np.maximum(depth_minimum, depth[:, None]), depth

    def residual(values):
        axes, location = pose(values)
        pixels, depth = project(axes, location)
        errors = (pixels - image).ravel()
        # Equivalent to soft L1 for each marked coordinate.
        robust = errors * np.sqrt(2 / (1 + np.hypot(1, errors / robust_scale)))
        behind = np.minimum(0, depth / scale - .001) * size[0]
        vertical = [] if up is None else (axes[:, 2] - up) * .057 * size[0]
        return np.r_[robust, behind, vertical]

    values = np.zeros(6)
    damping = .001
    current = residual(values)
    for _ in range(90):
        jacobian = np.column_stack([(residual(values + direction * step) - current) / step for direction in eye])
        normal = jacobian.T @ jacobian
        diagonal = np.diag(np.maximum(np.diag(normal), 1))
        delta = np.linalg.solve(normal + damping * diagonal, -jacobian.T @ current)
        candidate = values + delta
        if minimum_height is not None:
            candidate[5] = max(candidate[5], (minimum_height - position[2]) / scale)
        proposed = residual(candidate)
        if proposed @ proposed < current @ current:
            change = np.linalg.norm(candidate - values)
            values, current = candidate, proposed
            damping = max(1e-8, damping / 3)
            if change < step:
                break
        else:
            damping *= 5
            if damping > 1e8:
                break

    axes, location = pose(values)
    after, depth = project(axes, location)
    before, _ = project(rotation, position)
    errors = np.linalg.norm(after - image, axis=1)
    mean = float(errors.mean())
    initial = float(np.linalg.norm(before - image, axis=1).mean())
    if (not np.isfinite(mean) or min(depth) <= depth_minimum or mean > initial + 1
            or np.median(errors) > .055 * np.linalg.norm(size)):
        raise ValueError("Allineamento non riuscito. Controlla che ogni coppia indichi lo stesso punto.")
    return axes, location, {"before_px": round(initial, 1), "after_px": round(mean, 1), "points": len(world)}
