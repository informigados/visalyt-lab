from dataclasses import dataclass, field
from math import atan2, degrees, dist, fsum, isfinite
from pathlib import Path

Point = tuple[float, float]
LENGTH_UNITS = ("mm", "cm", "m", "in", "ft")


@dataclass(frozen=True)
class Asset:
    id: str
    project_id: str
    path: Path
    sha256: str
    kind: str
    width: int
    height: int
    duration_us: int | None
    codec: str
    average_fps: float | None = None


@dataclass(frozen=True)
class Measurement:
    kind: str
    points: tuple[Point, ...]
    value: float
    unit: str
    details: dict = field(default_factory=dict)


def measure(kind: str, points: tuple[Point, ...]) -> Measurement:
    if any(not isfinite(value) for point in points for value in point):
        raise ValueError("Measurement coordinates must be finite.")
    match kind, points:
        case "point", (_,):
            return Measurement(kind, points, 1, "point")
        case "distance", (a, b):
            result, unit = dist(a, b), "px"
        case "angle", (a, b, c):
            u = a[0] - b[0], a[1] - b[1]
            v = c[0] - b[0], c[1] - b[1]
            if (0, 0) in (u, v):
                raise ValueError("The angle requires two nonzero arms.")
            result = degrees(atan2(abs(u[0] * v[1] - u[1] * v[0]), u[0] * v[0] + u[1] * v[1]))
            return Measurement(kind, points, result, "°")
        case "area", polygon if 3 <= len(polygon) <= 32:
            result, unit = polygon_area(polygon), "px²"
        case "region", ((ax, ay), (bx, by)):
            result, unit = abs((ax - bx) * (ay - by)), "px²"
        case "ratio", (a, b, c, d):
            numerator, denominator = dist(a, b), dist(c, d)
            if not numerator or not denominator:
                raise ValueError("Both segments must have nonzero length.")
            result, unit = numerator / denominator, "ratio"
        case _:
            raise ValueError("Invalid measurement.")
    if not isfinite(result) or result <= 0:
        raise ValueError("Choose distinct points that form a measurable shape.")
    return Measurement(kind, points, result, unit)


def cross(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def intersects(a: Point, b: Point, c: Point, d: Point) -> bool:
    overlaps = all(max(min(a[i], b[i]), min(c[i], d[i])) <= min(max(a[i], b[i]), max(c[i], d[i]))
                   for i in range(2))
    return overlaps and cross(a, b, c) * cross(a, b, d) <= 0 and cross(c, d, a) * cross(c, d, b) <= 0


def polygon_area(points: tuple[Point, ...]) -> float:
    if len(set(points)) != len(points):
        raise ValueError("Choose distinct polygon vertices.")
    edges = list(zip(points, points[1:] + points[:1]))
    for i, (a, b) in enumerate(edges):
        for j in range(i + 2, len(edges)):
            if i == 0 and j == len(edges) - 1:
                continue
            if intersects(a, b, *edges[j]):
                raise ValueError("The polygon edges must not cross.")
    return abs(fsum(a[0] * b[1] - a[1] * b[0] for a, b in edges)) / 2


def calibrate(points: tuple[Point, ...], length: float, unit: str) -> Measurement:
    pixels = measure("distance", points).value
    if pixels < 1 or not isfinite(length) or not 0 < length <= 1e9 or unit not in LENGTH_UNITS:
        raise ValueError("Use a positive reference length and mark a segment at least one pixel long.")
    return Measurement("calibration", points, length, unit, {"reference_px": pixels})


def physical_measurement(row: dict, calibration: dict | None) -> dict | None:
    if calibration is None or row["timestamp_us"] != calibration["timestamp_us"]:
        return None
    exponent = {"distance": 1, "region": 2, "area": 2}.get(row["kind"])
    if exponent is None:
        return None
    factor = calibration["value"] / calibration["details"]["reference_px"]
    return {"value": row["value"] * factor ** exponent,
            "unit": calibration["unit"] + ("²" if exponent == 2 else ""),
            "calibration_id": calibration["id"]}


def frame_calibrations(rows: list[dict]) -> dict[int | None, dict]:
    return {row["timestamp_us"]: row for row in rows if row["kind"] == "calibration"}
