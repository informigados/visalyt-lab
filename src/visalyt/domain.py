from dataclasses import dataclass, field
from math import atan2, degrees, dist, fsum, isfinite
from pathlib import Path

from .localization import translate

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
    title: str | None = None
    trashed_at: str | None = None
    is_copy: bool = False

    @property
    def display_name(self) -> str:
        return self.title or self.path.name


@dataclass(frozen=True)
class Measurement:
    kind: str
    points: tuple[Point, ...]
    value: float
    unit: str
    details: dict = field(default_factory=dict)


def measure(kind: str, points: tuple[Point, ...]) -> Measurement:
    if any(not isfinite(value) for point in points for value in point):
        raise ValueError(translate("domain", "Measurement coordinates must be finite."))
    match kind, points:
        case "point", (_,):
            return Measurement(kind, points, 1, "point")
        case "distance", (a, b):
            result, unit = dist(a, b), "px"
        case "angle", (a, b, c):
            u = a[0] - b[0], a[1] - b[1]
            v = c[0] - b[0], c[1] - b[1]
            if (0, 0) in (u, v):
                raise ValueError(translate("domain", "The angle requires two nonzero arms."))
            result = degrees(atan2(abs(u[0] * v[1] - u[1] * v[0]), u[0] * v[0] + u[1] * v[1]))
            return Measurement(kind, points, result, "°")
        case "area", polygon if 3 <= len(polygon) <= 32:
            result, unit = polygon_area(polygon), "px²"
        case "region", ((ax, ay), (bx, by)):
            result, unit = abs((ax - bx) * (ay - by)), "px²"
        case "ratio", (a, b, c, d):
            numerator, denominator = dist(a, b), dist(c, d)
            if not numerator or not denominator:
                raise ValueError(translate("domain", "Both segments must have nonzero length."))
            result, unit = numerator / denominator, "ratio"
        case _:
            raise ValueError(translate("domain", "Invalid measurement."))
    if not isfinite(result) or result <= 0:
        raise ValueError(translate("domain", "Choose distinct points that form a measurable shape."))
    return Measurement(kind, points, result, unit)


def cross(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def intersects(a: Point, b: Point, c: Point, d: Point) -> bool:
    overlaps = all(max(min(a[i], b[i]), min(c[i], d[i])) <= min(max(a[i], b[i]), max(c[i], d[i]))
                   for i in range(2))
    return overlaps and cross(a, b, c) * cross(a, b, d) <= 0 and cross(c, d, a) * cross(c, d, b) <= 0


def polygon_area(points: tuple[Point, ...]) -> float:
    if len(set(points)) != len(points):
        raise ValueError(translate("domain", "Choose distinct polygon vertices."))
    edges = list(zip(points, points[1:] + points[:1]))
    for i, (a, b) in enumerate(edges):
        for j in range(i + 2, len(edges)):
            if i == 0 and j == len(edges) - 1:
                continue
            if intersects(a, b, *edges[j]):
                raise ValueError(translate("domain", "The polygon edges must not cross."))
    return abs(fsum(a[0] * b[1] - a[1] * b[0] for a, b in edges)) / 2


def calibrate(points: tuple[Point, ...], length: float, unit: str, *,
              reference_tolerance: float | None = None, point_tolerance_px: float | None = None) -> Measurement:
    pixels = measure("distance", points).value
    if pixels < 1 or not isfinite(length) or not 0 < length <= 1e9 or unit not in LENGTH_UNITS:
        raise ValueError(translate("domain", "Use a positive reference length and mark a segment at least one pixel long."))
    details = {"reference_px": pixels}
    if reference_tolerance is not None or point_tolerance_px is not None:
        if not valid_distance_tolerances(length, pixels, reference_tolerance, point_tolerance_px):
            raise ValueError(translate("domain", "Enter at least one positive tolerance. The length tolerance must be smaller "
                                       "than the known length, and twice the point tolerance must be smaller than the reference segment."))
        details["distance_tolerances"] = {"reference_length": reference_tolerance, "point_radius_px": point_tolerance_px}
    return Measurement("calibration", points, length, unit, details)


def valid_distance_tolerances(length: float, pixels: float, reference_tolerance, point_tolerance_px) -> bool:
    return (
        type(reference_tolerance) in (int, float) and type(point_tolerance_px) in (int, float)
        and 0 <= reference_tolerance < length and 0 <= point_tolerance_px < pixels / 2
        and (reference_tolerance > 0 or point_tolerance_px > 0)
    )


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


def distance_uncertainty(row: dict, calibration: dict | None) -> dict | None:
    if row["kind"] != "distance":
        return None
    if calibration is None or row["timestamp_us"] != calibration["timestamp_us"]:
        return {"status": "no_frame_calibration"}
    tolerances = calibration["details"].get("distance_tolerances")
    if tolerances is None:
        return {"status": "tolerances_not_recorded"}
    if not isinstance(tolerances, dict):
        return {"status": "invalid_tolerances"}
    length = calibration["value"]
    pixels = calibration["details"]["reference_px"]
    length_error = tolerances.get("reference_length")
    radius = tolerances.get("point_radius_px")
    if not valid_distance_tolerances(length, pixels, length_error, radius):
        return {"status": "invalid_tolerances"}
    # Independent endpoint displacements within a radius r change a segment length by at most 2r.
    # The scale is smallest at the shortest physical reference and the longest pixel reference.
    span = 2 * radius
    distance = row["value"]
    lower = max(0, distance - span) * ((length - length_error) / (pixels + span))
    upper = (distance + span) * ((length + length_error) / (pixels - span))
    if not isfinite(lower) or not isfinite(upper):
        return {"status": "invalid_tolerances"}
    return {
        "status": "bounded", "method": "planar_endpoint_tolerance_v1", "calibration_id": calibration["id"],
        "unit": calibration["unit"], "lower": lower, "upper": upper,
        "reference_length_tolerance": length_error, "point_radius_px": radius,
    }


def frame_calibrations(rows: list[dict]) -> dict[int | None, dict]:
    return {row["timestamp_us"]: row for row in rows if row["kind"] == "calibration"}
