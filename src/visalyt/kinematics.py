from math import hypot

from .media import US

TRAJECTORY_VERSION = 3


def track_kinematics(samples: list[dict], *, truncated: bool) -> dict:
    """Summarize point tracking in source pixels using only observed adjacent pairs."""
    path = 0.0
    covered_us = 0
    peak_speed = None
    measured_pairs = 0
    incoming_velocity = None
    acceleration_samples = 0
    peak_acceleration = None
    peak_events = {}
    for sample in samples:
        sample["tracked_path_px"] = None
        sample["velocity_xy_px_s"] = None
        sample["acceleration_px_s2"] = None
        sample["acceleration_xy_px_s2"] = None
        sample["acceleration_window_us"] = None
    for index, (previous, current) in enumerate(zip(samples, samples[1:])):
        delta_us = current["timestamp_us"] - previous["timestamp_us"]
        if (current["status"] != "ok" or previous["status"] not in {"ok", "reference"}
                or previous.get("point") is None or current.get("point") is None
                or delta_us <= 0 or current["previous_us"] != previous["timestamp_us"]):
            incoming_velocity = None
            continue
        dx = current["point"][0] - previous["point"][0]
        dy = current["point"][1] - previous["point"][1]
        distance = hypot(dx, dy)
        velocity = (dx * US / delta_us, dy * US / delta_us)
        speed = hypot(*velocity)
        current["velocity_xy_px_s"] = list(velocity)
        if incoming_velocity is not None:
            vx, vy, incoming_us = incoming_velocity
            # The interval velocities are centered on their respective frame pairs.
            scale = (2 * US) / (incoming_us + delta_us)
            ax, ay = (velocity[0] - vx) * scale, (velocity[1] - vy) * scale
            magnitude = hypot(ax, ay)
            previous["acceleration_px_s2"] = magnitude
            previous["acceleration_xy_px_s2"] = [ax, ay]
            previous["acceleration_window_us"] = [
                previous["timestamp_us"] - incoming_us, previous["timestamp_us"], current["timestamp_us"],
            ]
            acceleration_samples += 1
            if peak_acceleration is None or magnitude > peak_acceleration:
                peak_acceleration = magnitude
                peak_events["acceleration"] = {
                    "timestamp_us": previous["timestamp_us"], "window_us": previous["acceleration_window_us"],
                }
        incoming_velocity = (*velocity, delta_us)
        if index == 0:
            previous["tracked_path_px"] = 0.0
        path += distance
        current["tracked_path_px"] = path
        covered_us += delta_us
        measured_pairs += 1
        if peak_speed is None or speed > peak_speed:
            peak_speed = speed
            peak_events["speed"] = {
                "timestamp_us": current["timestamp_us"], "window_us": [previous["timestamp_us"], current["timestamp_us"]],
            }
    span = samples[-1]["timestamp_us"] - samples[0]["timestamp_us"]
    continuous = measured_pairs == len(samples) - 1 and not truncated
    net = None
    if continuous:
        start, finish = samples[0]["point"], samples[-1]["point"]
        net = hypot(finish[0] - start[0], finish[1] - start[1])
    return {
        "version": TRAJECTORY_VERSION,
        "status": "continuous" if continuous else "partial" if measured_pairs else "unavailable",
        "tracked_path_px": path if measured_pairs else None,
        "net_displacement_px": net,
        "mean_speed_px_s": path * US / covered_us if covered_us else None,
        "peak_speed_px_s": peak_speed,
        "acceleration_samples": acceleration_samples,
        "peak_acceleration_px_s2": peak_acceleration,
        "peak_events": peak_events,
        "tracked_duration_us": covered_us,
        "sampled_duration_us": span,
        "coverage": covered_us / span,
        "pairs": measured_pairs,
    }
