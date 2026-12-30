"""
Utility functions for component design.
"""

import numpy as np
from shapely.geometry import Polygon


def create_rectangle(
    center: tuple[float, float], width: float, height: float, rotation: float = 0
) -> Polygon:
    """
    Create a rectangular polygon.

    Args:
        center: (x, y) center position
        width: Rectangle width
        height: Rectangle height
        rotation: Rotation angle in degrees (default 0)

    Returns:
        Shapely Polygon
    """
    x, y = center
    w2, h2 = width / 2, height / 2

    # Create corners
    corners = [(-w2, -h2), (w2, -h2), (w2, h2), (-w2, h2)]

    # Apply rotation if needed
    if rotation != 0:
        rad = np.radians(rotation)
        cos_r, sin_r = np.cos(rad), np.sin(rad)
        corners = [(x + cx * cos_r - cy * sin_r, y + cx * sin_r + cy * cos_r) for cx, cy in corners]
    else:
        corners = [(x + cx, y + cy) for cx, cy in corners]

    return Polygon(corners)


def create_circle(center: tuple[float, float], radius: float, resolution: int = 64) -> Polygon:
    """
    Create a circular polygon.

    Args:
        center: (x, y) center position
        radius: Circle radius
        resolution: Number of points on circumference

    Returns:
        Shapely Polygon
    """
    x, y = center
    angles = np.linspace(0, 2 * np.pi, resolution, endpoint=False)
    points = [(x + radius * np.cos(a), y + radius * np.sin(a)) for a in angles]
    return Polygon(points)


def create_meander_path(
    start: tuple[float, float], end: tuple[float, float], amplitude: float, period: float
) -> list[tuple[float, float]]:
    """
    Create a meandered path between two points.

    Args:
        start: Starting point (x, y)
        end: Ending point (x, y)
        amplitude: Meander amplitude (perpendicular to path)
        period: Meander period (along path)

    Returns:
        List of (x, y) points forming the path
    """
    x1, y1 = start
    x2, y2 = end

    # Calculate direction vector
    dx = x2 - x1
    dy = y2 - y1
    length = np.sqrt(dx**2 + dy**2)

    if length == 0:
        return [start, end]

    # Unit direction vector
    ux = dx / length
    uy = dy / length

    # Perpendicular unit vector
    px = -uy
    py = ux

    # Generate points
    points = [start]
    current_length = 0.0
    phase = 0.0

    while current_length < length:
        current_length += period / 4
        if current_length > length:
            break

        phase += np.pi / 2
        offset = amplitude * np.sin(phase)

        # Position along main direction
        x = x1 + ux * current_length + px * offset
        y = y1 + uy * current_length + py * offset
        points.append((x, y))

    points.append(end)
    return points


def distance(p1: tuple[float, float], p2: tuple[float, float]) -> float:
    """
    Calculate Euclidean distance between two points.

    Args:
        p1: First point (x, y)
        p2: Second point (x, y)

    Returns:
        Distance in same units as inputs
    """
    return float(np.sqrt((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2))


def rotate_point(
    point: tuple[float, float], center: tuple[float, float], angle: float
) -> tuple[float, float]:
    """
    Rotate a point around a center by given angle.

    Args:
        point: Point to rotate (x, y)
        center: Center of rotation (x, y)
        angle: Rotation angle in degrees

    Returns:
        Rotated point (x, y)
    """
    px, py = point
    cx, cy = center

    # Translate to origin
    px -= cx
    py -= cy

    # Rotate
    rad = np.radians(angle)
    cos_a, sin_a = np.cos(rad), np.sin(rad)
    rx = px * cos_a - py * sin_a
    ry = px * sin_a + py * cos_a

    # Translate back
    return (rx + cx, ry + cy)


def midpoint(p1: tuple[float, float], p2: tuple[float, float]) -> tuple[float, float]:
    """Calculate midpoint between two points."""
    return ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
