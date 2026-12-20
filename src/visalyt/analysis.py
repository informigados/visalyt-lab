from math import atan2, ceil, degrees, floor, hypot
from statistics import mean, median, pstdev
from threading import Event
from typing import Callable

from .localization import translate
from .domain import Asset
from .kinematics import track_kinematics
from .media import MAX_SEEK_FRAMES, US, Cancelled, Video, fingerprint, inspect_header, local_source, source_state
from .motion_formula import MotionCondition, MotionReference, motion_formula

MAX_PAIRS = 240
MAX_INTERVAL_US = 20 * US
MAX_FRAME_PIXELS = 4_194_304
MAX_ROI_PIXELS = 1_048_576
LK = {"winSize": (21, 21), "maxLevel": 3, "minEigThreshold": 0.0001}
LK_MAX_RETURN_ERROR = 1.5
LK_MAX_PATCH_ERROR = 22.0
FARNEBACK = {"pyr_scale": 0.5, "levels": 3, "winsize": 21, "iterations": 3,
             "poly_n": 5, "poly_sigma": 1.2, "flags": 0}
MIN_GRADIENT = 16


def supported_methods(seed: dict) -> tuple[str, ...]:
    if seed["kind"] == "point":
        return ("lucas_kanade",)
    if seed["kind"] in {"area", "region"}:
        return ("farneback", "lucas_kanade")
    return ()


def configuration(seed: dict, method: str, end_us: int) -> dict:
    start_us = seed["timestamp_us"]
    if (start_us is None or not 0 < end_us - start_us <= MAX_INTERVAL_US
            or method not in supported_methods(seed)):
        raise ValueError(translate("analysis", "Select a valid video annotation and an interval of up to 20 seconds."))
    parameters = (FARNEBACK | {"min_gradient": MIN_GRADIENT} if method == "farneback"
                  else LK | {"max_return_error_px": LK_MAX_RETURN_ERROR,
                             "max_patch_error": LK_MAX_PATCH_ERROR,
                             "roi_features": {"maxCorners": 24, "qualityLevel": 0.01, "minDistance": 7.0}})
    return {"start_us": start_us, "end_us": end_us, "seed_id": seed["id"], "seed_kind": seed["kind"],
            "seed_points": seed["points"], "max_pairs": MAX_PAIRS, "parameters": parameters}


def selected_region(points, kind, width, height, np, cv):
    xs, ys = zip(*points)
    x, y = max(0, floor(min(xs))), max(0, floor(min(ys)))
    right, bottom = min(width, ceil(max(xs)) + 1), min(height, ceil(max(ys)) + 1)
    w, h = right - x, bottom - y
    if min(w, h) < 16 or w * h > MAX_ROI_PIXELS:
        raise ValueError(translate("analysis", "Use a region at least 16 × 16 pixels and at most 1 megapixel."))
    mask = np.ones((h, w), dtype=np.uint8)
    if kind == "area":
        mask.fill(0)
        relative = np.rint(np.asarray(points) - (x, y)).astype(np.int32)
        cv.fillPoly(mask, [relative], 1)
    return x, y, w, h, mask


def calculate_motion(asset: Asset, method: str, params: dict, cancel: Event,
                     progress: Callable[[int], None]) -> dict:
    # Load the native analysis libraries only when an analysis starts.
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(2)
    path = local_source(asset.path)
    current_state = source_state(path)
    with path.open("rb") as source:
        _, video_format = inspect_header(source.read(32))
    if not video_format or fingerprint(path, cancel, lambda percent: progress(percent // 5)) != asset.sha256:
        raise ValueError(translate("analysis", "The source contents differ from the imported video."))
    start, end = params["start_us"], params["end_us"]
    width, height = asset.width, asset.height
    if min(width, height) < 24 or width * height > MAX_FRAME_PIXELS:
        raise ValueError(translate("analysis", "Motion analysis requires frames between 24 × 24 pixels and 4.19 megapixels."))
    seed_kind, points = params["seed_kind"], params["seed_points"]
    roi = selected_region(points, seed_kind, width, height, np, cv) if seed_kind != "point" else None
    video = Video(path, video_format)
    try:
        # Establish the origin before seeking streams that omit stream.start_time.
        first = next(video.frames, None)
        if first is None:
            raise ValueError(translate("analysis", "The video contains no frames."))
        video.timestamp_us(first)
        video.seek_decode(start)
        result = analyze_frames(video, method, params, width, height, points, roi, cancel, progress, cv, np)
        if source_state(path) != current_state:
            raise ValueError(translate("analysis", "The source changed during analysis."))
    finally:
        video.close()
    result["opencv_version"] = cv.__version__
    if method == "lucas_kanade" and seed_kind == "point":
        result["trajectory"] = track_kinematics(result["samples"], truncated=result["truncated"])
    condition = params.get("motion_condition")
    if definition := params.get("formula"):
        reference = params.get("motion_reference")
        formula = motion_formula(definition["expression"], definition["version"],
                                 reference=MotionReference(**reference) if reference else None)
        metric = formula.evaluate(result)
        if condition is not None:
            metric["condition"] = MotionCondition(**condition).evaluate(metric, truncated=result["truncated"])
        result["derived_metric"] = metric
    elif condition is not None:
        raise ValueError(translate("analysis", "Enter a formula or remove the threshold condition."))
    progress(100)
    return result


def analyze_frames(video, method, params, width, height, points, roi, cancel, progress, cv, np):
    start, end = params["start_us"], params["end_us"]
    options = params["parameters"]
    previous, previous_time = None, None
    track = None
    samples = []
    truncated = False
    for index, frame in enumerate(video.frames):
        if cancel.is_set():
            raise Cancelled
        timestamp = video.timestamp_us(frame)
        if timestamp < start:
            if index >= MAX_SEEK_FRAMES:
                raise ValueError(translate("analysis", "The starting frame is too far from a seekable position."))
            continue
        if timestamp > end:
            break
        if len(samples) > params["max_pairs"]:
            truncated = True
            break
        if (frame.width, frame.height) != (width, height):
            raise ValueError(translate("analysis", "Motion analysis requires a constant frame size."))
        if previous_time is not None and timestamp <= previous_time:
            continue
        if previous is None and timestamp != start:
            raise ValueError(translate("analysis", "The annotated starting frame could not be decoded at its original timestamp."))
        gray = frame.to_ndarray(format="gray")
        sample = {"timestamp_us": timestamp, "previous_us": previous_time, "value": None,
                  "px_per_second": None, "status": "reference" if previous is None else "unavailable"}
        if method == "farneback":
            x, y, w, h, mask = roi
            gray = np.ascontiguousarray(gray[y:y+h, x:x+w])
            if previous is not None:
                sample.update(flow_sample(previous, gray, x, y, mask, cv, np, options))
        elif previous is None:
            track = initial_track(gray, points, roi, cv, np, options["roi_features"])
            sample.update(track_reference(track, np))
        elif track is not None and len(track):
            track, data = track_sample(previous, gray, track, cv, np, options)
            sample.update(data)
        else:
            sample["status"] = "track_lost"
        if sample["value"] is not None:
            sample["px_per_second"] = sample["value"] * US / (timestamp - previous_time)
        samples.append(sample)
        previous, previous_time = gray, timestamp
        progress(20 + min(79, (timestamp - start) * 80 // (end - start)))
    if len(samples) < 2:
        raise ValueError(translate("analysis", "The selected interval must contain at least two distinct video frames."))
    values = [sample["value"] for sample in samples if sample["value"] is not None]
    stats = {"count": len(values), "missing": len(samples) - 1 - len(values),
             "mean": mean(values) if values else None, "median": median(values) if values else None,
             "stddev": pstdev(values) if values else None}
    intervals = [sample["timestamp_us"] - sample["previous_us"] for sample in samples[1:]]
    timing = {"median_fps": US / median(intervals), "min_frame_interval_us": min(intervals),
              "max_frame_interval_us": max(intervals)}
    return {"samples": samples, "statistics_px_per_frame": stats, "timing": timing, "truncated": truncated}


def initial_track(gray, points, roi, cv, np, features):
    if roi is None:
        return np.array(points, dtype=np.float32).reshape(-1, 1, 2)
    x, y, w, h, mask = roi
    seeds = cv.goodFeaturesToTrack(gray[y:y+h, x:x+w], mask=mask, **features)
    return seeds + np.array((x, y), dtype=np.float32) if seeds is not None else None


def track_reference(track, np):
    if track is None:
        return {"status": "insufficient_texture", "point": None, "feature_count": 0}
    return {"point": np.median(track[:, 0, :], axis=0).tolist(), "feature_count": len(track)}


def track_sample(previous, gray, track, cv, np, options):
    engine = {key: options[key] for key in LK}
    next_points, status, errors = cv.calcOpticalFlowPyrLK(previous, gray, track, None, **engine)
    if next_points is None or status is None or errors is None:
        return None, {"status": "track_lost", "point": None, "feature_count": 0}
    points = next_points[:, 0, :]
    height, width = gray.shape
    valid = ((status.ravel() == 1) & (errors.ravel() <= options["max_patch_error"]) & np.isfinite(points).all(axis=1)
             & (points[:, 0] >= 0) & (points[:, 0] < width) & (points[:, 1] >= 0) & (points[:, 1] < height))
    original, found = track[valid], next_points[valid]
    if len(found):
        returned, backwards, _ = cv.calcOpticalFlowPyrLK(gray, previous, found, None, **engine)
        if returned is not None and backwards is not None:
            accepted = ((backwards.ravel() == 1)
                        & (np.linalg.norm((returned - original)[:, 0, :], axis=1) <= options["max_return_error_px"]))
            original, found = original[accepted], found[accepted]
        else:
            found = found[:0]
    if not len(found):
        return None, {"status": "track_lost", "point": None, "feature_count": 0}
    offsets = (found - original)[:, 0, :]
    dx, dy = map(float, np.median(offsets, axis=0))
    return found, {"status": "ok", "point": np.median(found[:, 0, :], axis=0).tolist(),
                   "value": float(np.median(np.linalg.norm(offsets, axis=1))),
                   "dx": dx, "dy": dy, "direction_deg": direction(dx, dy), "feature_count": len(found)}


def flow_sample(previous, gray, x, y, mask, cv, np, options):
    dx_image = cv.Sobel(previous, cv.CV_32F, 1, 0, ksize=3)
    dy_image = cv.Sobel(previous, cv.CV_32F, 0, 1, ksize=3)
    min_gradient = options["min_gradient"]
    valid = mask.astype(bool) & (np.hypot(dx_image, dy_image) >= min_gradient)
    count = int(np.count_nonzero(valid))
    current_dx = cv.Sobel(gray, cv.CV_32F, 1, 0, ksize=3)
    current_dy = cv.Sobel(gray, cv.CV_32F, 0, 1, ksize=3)
    current_count = np.count_nonzero(mask & (np.hypot(current_dx, current_dy) >= min_gradient))
    if count < 16 or current_count < 16:
        return {"status": "insufficient_texture", "pixel_count": count}
    flow = cv.calcOpticalFlowFarneback(previous, gray, None, **{key: options[key] for key in FARNEBACK})
    valid &= np.isfinite(flow).all(axis=2)
    count = int(np.count_nonzero(valid))
    if count < 16:
        return {"status": "insufficient_texture", "pixel_count": count}
    vectors = flow[valid]
    magnitudes = np.linalg.norm(vectors, axis=1)
    dx, dy = map(float, np.median(vectors, axis=0))
    height, width = valid.shape
    step = max(6, ceil(max(width, height) / 12))
    grid = []
    for top in range(0, height, step):
        for left in range(0, width, step):
            cell = np.s_[top:top+step, left:left+step]
            if valid[cell].any():
                vx, vy = map(float, np.median(flow[cell][valid[cell]], axis=0))
                grid.append([x + left, y + top, min(step, width - left), min(step, height - top), vx, vy])
    return {"status": "ok", "value": float(np.median(magnitudes)), "mean_px_per_frame": float(np.mean(magnitudes)),
            "direction_deg": direction(dx, dy), "dx": dx, "dy": dy, "pixel_count": count, "grid": grid}


def direction(dx: float, dy: float) -> float | None:
    return degrees(atan2(dy, dx)) % 360 if hypot(dx, dy) >= 0.01 else None


def measure_sharpness(image):
    import cv2 as cv
    import numpy as np
    from PySide6.QtGui import QImage

    from .domain import Measurement

    cv.setNumThreads(2)
    gray_image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height = gray_image.width(), gray_image.height()
    pixels = np.frombuffer(gray_image.constBits(), np.uint8).reshape(height, gray_image.bytesPerLine())[:, :width]
    if max(width, height) > 1600:
        factor = 1600 / max(width, height)
        pixels = cv.resize(pixels, (max(1, round(width * factor)), max(1, round(height * factor))),
                           interpolation=cv.INTER_AREA)
    sharpness = float(cv.Laplacian(pixels, cv.CV_32F).var(dtype=np.float64))
    return Measurement("sharpness", (), sharpness, "gray²",
                       {"method": "Variance of the 3×3-neighborhood Laplacian (OpenCV ksize=1)",
                        "analysis_width": pixels.shape[1], "analysis_height": pixels.shape[0],
                        "opencv_version": cv.__version__})
