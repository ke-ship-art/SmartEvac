"""Deterministic velocity projection and swept-disc safety checks."""

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points


def clear_motion(geometry, start, end, radius, *, initial_clearance=None):
    shape = Point(start) if np.linalg.norm(end - start) < 1e-14 else LineString((start, end))
    required = radius - 1e-8
    if initial_clearance is None:
        return geometry.walkable.covers(shape) and geometry.boundary.distance(shape) >= required
    # A resting disc can be a few floating-point units inside the numerical
    # padding. Permit tangent/retreat motion while retaining its actual gap.
    required = min(required, initial_clearance)
    return (geometry.walkable.covers(shape)
            and geometry.boundary.distance(shape) >= required - 1e-12
            and geometry.boundary.distance(Point(end)) >= required)


def _clip_wall_motion(geometry, original, delta, radii, clearance):
    corrections = 0
    for i in range(len(original)):
        if clearance[i] >= radii[i] + np.linalg.norm(delta[i]) + 1e-7:
            continue
        if clear_motion(geometry, original[i], original[i] + delta[i], radii[i], initial_clearance=clearance[i]):
            continue
        boundary_point = nearest_points(geometry.boundary, Point(original[i]))[0]
        normal = original[i] - np.array(boundary_point.coords[0])
        normal /= max(float(np.linalg.norm(normal)), 1e-30)
        delta[i] -= min(0.0, float(np.dot(delta[i], normal))) * normal
        corrections += 1
        if clear_motion(geometry, original[i], original[i] + delta[i], radii[i], initial_clearance=clearance[i]):
            continue
        low, high = 0.0, 1.0
        for _ in range(32):
            middle = (low + high) / 2
            if clear_motion(geometry, original[i], original[i] + delta[i] * middle, radii[i], initial_clearance=clearance[i]):
                low = middle
            else:
                high = middle
        delta[i] *= low
    return corrections


def _swept_pairs(relative, delta, limits):
    difference = delta[:, None, :] - delta[None, :, :]
    denominator = np.sum(difference ** 2, axis=2)
    fractions = np.clip(-np.sum(relative * difference, axis=2) / np.maximum(denominator, 1e-30), 0, 1)
    separation = relative + fractions[:, :, None] * difference
    collides = np.sum(separation ** 2, axis=2) < (limits - 1e-8) ** 2
    return np.argwhere(np.triu(collides, 1))


def constrain_motion(geometry, agents, proposed, maximum_displacements=None):
    original = np.array([agent.position for agent in agents])
    delta = np.array([proposed[a.init.agent_id] for a in agents]) - original
    radii = np.array([a.init.radius_m for a in agents]) + 1e-6
    speeds = np.linalg.norm(delta, axis=1) if maximum_displacements is None else maximum_displacements
    relative = original[:, None, :] - original[None, :, :]
    distances = np.linalg.norm(relative, axis=2)
    limits = radii[:, None] + radii[None, :]
    clearance = shapely.distance(geometry.boundary, shapely.points(original))
    corrections = 0
    # Project approach velocities onto contact half-planes. Tangential movement
    # survives, including common movement of touching pedestrians.
    for _ in range(32):
        norms = np.linalg.norm(delta, axis=1)
        delta *= np.minimum(1.0, speeds / np.maximum(norms, 1e-30))[:, None]
        corrections += _clip_wall_motion(geometry, original, delta, radii, clearance)
        pairs = _swept_pairs(relative, delta, limits)
        if not len(pairs):
            return original + delta, corrections
        for i, j in pairs:
            normal = relative[i, j] / max(float(distances[i, j]), 1e-30)
            approach = float(np.dot(normal, delta[i] - delta[j]))
            adjustment = max(0.0, limits[i, j] + 1e-6 - distances[i, j] - approach)
            first = float(speeds[i] > 0)
            second = float(speeds[j] > 0)
            total = max(first + second, 1.0)
            delta[i] += normal * adjustment * first / total
            delta[j] -= normal * adjustment * second / total
            corrections += 1
    # A constrained cluster may not converge within the iteration budget. Freeze
    # that cluster and propagate the check to its following neighbours.
    for _ in range(len(agents) + 1):
        norms = np.linalg.norm(delta, axis=1)
        delta *= np.minimum(1.0, speeds / np.maximum(norms, 1e-30))[:, None]
        corrections += _clip_wall_motion(geometry, original, delta, radii, clearance)
        pairs = _swept_pairs(relative, delta, limits)
        if not len(pairs):
            return original + delta, corrections
        affected = np.unique(pairs)
        delta[affected] = 0
        corrections += len(affected)
    return original, corrections + 1
