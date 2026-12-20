import hashlib
import json
from dataclasses import dataclass
from math import isfinite
from typing import Iterable

from .localization import translate
from . import __version__
from .domain import Asset, distance_uncertainty, frame_calibrations, physical_measurement
from .motion_formula import FORMULA_REASONS, condition_outcome, condition_threshold

MAX_EVIDENCE = 8
MAX_EVIDENCE_EDGE = 1600
MAX_EVIDENCE_BYTES = 448 * 1024
SECTIONS = ("measurements", "evidence", "motion", "ai")
MEASURE_NAMES = {"point": "Point", "distance": "Distance", "angle": "Angle", "region": "Rectangular region",
                 "area": "Polygon area", "ratio": "Length ratio", "calibration": "Calibration", "note": "Note",
                 "sharpness": "Frame sharpness"}
MOTION_NAMES = {"lucas_kanade": "Lucas–Kanade tracking", "farneback": "Farnebäck optical flow"}


def clean(value: str) -> str:
    return "".join(char for char in value if char in "\n\r\t" or
                   0x20 <= ord(char) <= 0xd7ff or 0xe000 <= ord(char) <= 0xfffd or ord(char) >= 0x10000)


def timestamp(value: int | None) -> str:
    if value is None:
        return "Still image"
    millis = abs(value) // 1000
    seconds, ms = divmod(millis, 1000)
    minutes, seconds = divmod(seconds, 60)
    prefix = "-" if value < 0 else ""
    return f"{prefix}{minutes:02}:{seconds:02}.{ms:03}"


def number(value, suffix="") -> str:
    return f"{value:.5g}{suffix}" if value is not None and isfinite(value) else "Unavailable"


@dataclass(frozen=True)
class Draft:
    title: str
    objective: str = ""
    conclusions: str = ""
    reviewer: str = ""
    sections: tuple[str, ...] = ("measurements", "evidence", "motion")
    evidence_ids: tuple[str, ...] = ()
    motion_id: str | None = None
    ai_id: str | None = None

    @classmethod
    def from_content(cls, content: dict | None, default_title: str):
        if not content:
            return cls(default_title[:120])
        return cls(
            content["title"], content["objective"], content["conclusions"], content["reviewer"],
            tuple(content["sections"]), tuple(content["evidence_ids"]), content["motion_id"], content["ai_id"],
        )

    def finalized(self):
        title, objective, conclusions, reviewer = [
            clean(value).strip() for value in (self.title, self.objective, self.conclusions, self.reviewer)
        ]
        if not 1 <= len(title) <= 120 or len(reviewer) > 100:
            raise ValueError(translate("report_model", "Enter a report title up to 120 characters and a reviewer name up to 100."))
        if len(objective) > 2000 or len(conclusions) > 4000:
            raise ValueError(translate("report_model", "The objective must be at most 2,000 characters and conclusions at most 4,000."))
        return Draft(title, objective, conclusions, reviewer, tuple(s for s in SECTIONS if s in self.sections),
                     self.evidence_ids, self.motion_id, self.ai_id)

    def content(self) -> dict:
        return {"title": self.title, "objective": self.objective, "conclusions": self.conclusions,
                "reviewer": self.reviewer, "sections": list(self.sections), "evidence_ids": list(self.evidence_ids),
                "motion_id": self.motion_id, "ai_id": self.ai_id}


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    weights: tuple[float, ...]


@dataclass(frozen=True)
class Figure:
    caption: str
    width: int
    height: int
    image: bytes | None = None
    chart_samples: tuple[tuple[int, float | None], ...] = ()
    chart_title: str = "Apparent movement / px per frame"


@dataclass(frozen=True)
class Section:
    heading: str
    blocks: tuple[str | Table | Figure, ...]


@dataclass(frozen=True)
class Report:
    title: str
    project: str
    source: str
    revision: int
    generated_at: str
    sections: tuple[Section, ...]
    manifest: dict

    def preview(self) -> str:
        lines = [self.title, f"{self.project} / {self.source}"]
        for section in self.sections:
            lines.extend(("", section.heading))
            for block in section.blocks:
                if isinstance(block, str):
                    lines.append(block)
                elif isinstance(block, Figure):
                    lines.append(block.caption)
                else:
                    lines.append(" / ".join(block.columns))
                    lines.extend(" / ".join(row) for row in block.rows[:12])
                    if len(block.rows) > 12:
                        lines.append(f"{len(block.rows) - 12} additional rows in the exported report.")
        return "\n".join(lines)


def stable_hash(data) -> str:
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_report(asset: Asset, project: str, draft: Draft, revision: int, generated_at: str,
                 measurements: list[dict], evidence: list[dict], runs: list[dict], ai_runs: list[dict]) -> Report:
    draft = draft.finalized()
    project, source = clean(project), clean(asset.path.name)
    metadata = [
        ("Project", project), ("Source", source), ("Source SHA-256", asset.sha256),
        ("Media", f"{asset.width} × {asset.height} px, {asset.codec.upper()}"),
        ("Generated (UTC)", generated_at), ("Revision", str(revision) if revision else "Draft"),
        ("Visalyt Lab", __version__),
    ]
    if asset.duration_us is not None:
        metadata.append(("Duration", timestamp(asset.duration_us)))
    if asset.average_fps is not None:
        metadata.append(("Source-reported average rate", number(asset.average_fps, " fps")))
    if draft.reviewer:
        metadata.append(("Reviewer", draft.reviewer))
    sections = [
        Section("Source and scope", (Table(("Field", "Recorded value"), tuple(metadata), (0.22, 0.78)),)),
    ]
    if draft.objective:
        sections.append(Section("Objective", (draft.objective,)))
    manifest = {"schema_version": 1, "source_sha256": asset.sha256, "draft": draft.content(),
                "evidence": [], "classical_run_ids": [], "ai_run_ids": []}
    if "measurements" in draft.sections:
        sections.append(Section("Classical observations and measurements", measurement_blocks(measurements)))
        manifest["annotations_sha256"] = stable_hash(measurements)
        manifest["annotation_count"] = len(measurements)
    if "evidence" in draft.sections:
        selected = {item["id"]: item for item in evidence if item["id"] in draft.evidence_ids}
        ordered = [selected[ref] for ref in draft.evidence_ids if ref in selected]
        manifest["evidence"] = [{key: record[key] for key in (
            "id", "timestamp_us", "created_at", "sha256", "motion_run_id", "annotations"
        )} for record in ordered]
        for record in ordered:
            if "image" in record and hashlib.sha256(record["image"]).hexdigest() != record["sha256"]:
                raise ValueError(translate("report_model", "A selected evidence frame failed its integrity check."))
        frames = tuple(Figure(
            f"Frame {index} at {timestamp(record['timestamp_us'])} ({record['width']} × {record['height']} px).",
            record["width"], record["height"], image=record.get("image")
        ) for index, record in enumerate(ordered, 1))
        sections.append(Section("Annotated evidence", frames or ("No evidence frames were selected.",)))
    if "motion" in draft.sections:
        run = select_completed(runs, draft.motion_id)
        sections.append(Section("Classical motion", motion_blocks(run)))
        if run:
            manifest["classical_run_ids"].append(run["id"])
            manifest["motion_method"] = run["method"]
            manifest["motion_parameters"] = run["params"]
            manifest["motion_sha256"] = stable_hash(run)
    if "ai" in draft.sections:
        source_runs = [row for row in ai_runs if row["asset_id"] == asset.id]
        interpretation = select_completed(source_runs, draft.ai_id)
        sections.append(Section("AI interpretation for human review", interpretation_blocks(interpretation)))
        if interpretation:
            manifest["ai_run_ids"].append(interpretation["id"])
            manifest["ai_provider"] = interpretation["provider"]
            manifest["ai_model"] = interpretation["result"].get("resolved_model") or interpretation["requested_model"]
            manifest["interpretation_sha256"] = stable_hash(interpretation["result"])
    if draft.conclusions:
        sections.append(Section("Reviewer conclusions", (draft.conclusions,)))
    sections.append(Section("Limitations", (
        "Geometry describes the image plane. Physical units require a reference in the same plane on the same frame.",
        "Motion measurements describe apparent displacement and can include camera movement. Missing samples remain unavailable.",
        "Source hashes identify the imported file. Evidence images are composed review frames and may be downsampled.",
    )))
    manifest["content_sha256"] = stable_hash({"project": project, "source": source, "revision": revision, **manifest})
    return Report(draft.title, project, source, revision, generated_at, tuple(sections), manifest)


def measurement_blocks(records: list[dict]) -> tuple[str | Table, ...]:
    if not records:
        return ("No observations or measurements were recorded for this source.",)
    references = frame_calibrations(records)
    versions = ", ".join(sorted({row["version"] for row in records}))
    rows = []
    has_distance = False
    for row in records:
        kind = row["kind"]
        moment = row["timestamp_us"]
        details = row["details"]
        value = number(row["value"], " " + row["unit"])
        points = ", ".join(f"({number(x)}, {number(y)})" for x, y in row["points"])
        if kind == "note":
            value = clean(details.get("text", ""))
        elif kind == "point":
            value = "Position"
        elif kind == "calibration":
            value += f" over {number(details['reference_px'], ' px')}"
        elif kind == "sharpness":
            width, height = details.get("analysis_width"), details.get("analysis_height")
            points = f"Laplacian variance at {width} × {height} px"
        physical = physical_measurement(row, references.get(moment))
        if physical:
            value += "\nCalibrated: " + number(physical["value"], " " + physical["unit"])
        uncertainty = distance_uncertainty(row, references.get(moment))
        if uncertainty:
            has_distance = True
            if uncertainty["status"] == "bounded":
                suffix = " " + uncertainty["unit"]
                value += f"\nTolerance range: {number(uncertainty['lower'])} to {number(uncertainty['upper'], suffix)}"
                points += (f"\nLength tolerance: {number(uncertainty['reference_length_tolerance'], suffix)}"
                           f"\nPoint radius: {number(uncertainty['point_radius_px'], ' px')}")
            else:
                value += "\n" + {
                    "no_frame_calibration": "Range unavailable: no calibration on this frame",
                    "tolerances_not_recorded": "Range unavailable: tolerances not recorded",
                    "invalid_tolerances": "Range unavailable: invalid calibration tolerances",
                }[uncertainty["status"]]
        rows.append((timestamp(moment), MEASURE_NAMES.get(kind, clean(kind)), value, points))
    introduction = (
        "Manual geometry uses source pixel coordinates. Recorded scale and physical conversions are shown with their frame. "
        f"Recorded engine versions: {versions}."
    )
    if has_distance:
        introduction += (" Distance tolerance ranges propagate the recorded maximum errors in the shared image plane. "
                         "They exclude perspective error and have no statistical confidence level.")
    return (
        introduction,
        Table(("Frame", "Observation", "Recorded value", "Coordinates / method"), tuple(rows), (0.15, 0.19, 0.27, 0.39)),
    )


def select_completed(rows: Iterable[dict], selected: str | None):
    return next((row for row in rows if row["outcome"] == "completed" and row["result"] is not None
                 and (selected is None or row["id"] == selected)), None)


def motion_blocks(run: dict | None) -> tuple[str | Table | Figure, ...]:
    if run is None:
        return ("No completed motion result was selected.",)
    params, result = run["params"], run["result"]
    stats = result["statistics_px_per_frame"]
    settings = (
        ("Method", MOTION_NAMES.get(run["method"], run["method"])),
        ("Run ID", run["id"]),
        ("Engine", f"Visalyt {run['version']}, OpenCV {result.get('opencv_version', 'unavailable')}"),
        ("Configured source range", f"{timestamp(params['start_us'])} to {timestamp(params['end_us'])}"),
        ("Seed geometry", f"{params['seed_kind']} at {params['seed_points']}"),
        ("Parameters", json.dumps(params["parameters"], ensure_ascii=False, sort_keys=True)),
        ("Measured / unavailable pairs", f"{stats['count']} / {stats['missing']}"),
        ("Mean / median / SD (px/frame)", " / ".join(number(stats[name]) for name in ("mean", "median", "stddev"))),
    )
    if profile := params.get("profile"):
        binding = params["profile_binding"]
        settings = (("Profile", f"{profile['name']} · revision {profile['revision']}"),
                    ("Profile target", binding["target"]),
                    ("Requested duration", f"{binding['requested_interval_us'] / 1_000_000:.6g} s")) + settings
    if reference := params.get("motion_reference"):
        unit = "" if reference["unit"] == "1" else f" {reference['unit']}"
        settings += (("Motion reference", f"{reference['label']} · {reference['value']:.12g}{unit}"),)
    if metric := result.get("derived_metric"):
        outcome = (f"Unavailable · {FORMULA_REASONS[metric['reason']]}" if metric["value"] is None else
                   number(metric["value"], "" if metric["unit"] == "1" else f" {metric['unit']}"))
        settings += ((f"Formula (v{metric['version']})", metric["expression"]),
                     ("Formula inputs", json.dumps(metric["inputs"], ensure_ascii=False, sort_keys=True)),
                     ("Derived result", outcome))
        if condition := metric.get("condition"):
            settings += (("Threshold condition", condition_threshold(condition)),
                         ("Condition result", condition_outcome(condition)))
    blocks: list[str | Table | Figure] = [Table(("Run parameter", "Recorded value"), settings, (0.30, 0.70))]
    samples = result["samples"]
    blocks.append(Figure("Apparent motion by frame. Gaps indicate unavailable calculations.",
                         1100, 430, chart_samples=tuple((sample["timestamp_us"], sample["value"]) for sample in samples)))
    blocks.append(Table(("Frame", "Status", "px/frame", "px/s"),
                        tuple((timestamp(s["timestamp_us"]), s["status"].replace("_", " ").capitalize(),
                               number(s["value"]), number(s["px_per_second"])) for s in samples),
                        (0.24, 0.32, 0.22, 0.22)))
    if trajectory := result.get("trajectory"):
        blocks.append(Table(("Point trajectory", "Recorded value"), (
            ("Scope", trajectory["status"].capitalize()),
            ("Sampled time covered", f"{trajectory['coverage']:.1%}"),
            ("Tracked path length", number(trajectory["tracked_path_px"], " px")),
            ("Net displacement", number(trajectory["net_displacement_px"], " px")),
            ("Mean speed over tracked time", number(trajectory["mean_speed_px_s"], " px/s")),
            ("Peak sampled speed", number(trajectory["peak_speed_px_s"], " px/s")),
        ), (0.42, 0.58)))
        blocks.append(Figure("Accumulated observed segments in source pixels. Gaps add no distance.",
                             1100, 430, chart_samples=tuple((sample["timestamp_us"], sample["tracked_path_px"])
                                                            for sample in samples),
                             chart_title="Tracked path / px"))
        if "acceleration_samples" in trajectory:
            blocks.append(Table(("Apparent acceleration", "Recorded value"), (
                ("Peak magnitude", number(trajectory["peak_acceleration_px_s2"], " px/s²")),
                ("Estimates", str(trajectory["acceleration_samples"])),
            ), (0.42, 0.58)))
            if trajectory["acceleration_samples"]:
                blocks.append(Figure("Changes in velocity between consecutive tracked frame pairs. "
                                     "Each estimate is shown at the shared frame.",
                                     1100, 430, chart_samples=tuple((sample["timestamp_us"],
                                                                     sample["acceleration_px_s2"])
                                                                    for sample in samples),
                                     chart_title="Apparent acceleration / px per second squared"))
        if events := trajectory.get("peak_events"):
            labels = {"speed": "Peak speed", "acceleration": "Peak acceleration"}
            blocks.append(Table(("Peak event", "Frame", "Source frames used"),
                                tuple((labels[kind], timestamp(event["timestamp_us"]),
                                       " · ".join(timestamp(mark) for mark in event["window_us"]))
                                      for kind, event in events.items()), (0.30, 0.22, 0.48)))
    if result.get("truncated"):
        blocks.append("The run reached the configured frame-pair limit.")
    if run.get("corrections"):
        blocks.append("Manual corrections are shown independently from the calculated trajectory.")
        blocks.append(Table(("Frame", "Corrected position (px)", "Review date (UTC)"),
                            tuple((timestamp(c["timestamp_us"]), ", ".join(number(v) for v in c["point"]),
                                   c["created_at"]) for c in run["corrections"]), (0.24, 0.35, 0.41)))
    return tuple(blocks)


def interpretation_blocks(run: dict | None) -> tuple[str | Table, ...]:
    if run is None:
        return ("No completed AI interpretation was selected.",)
    result, manifest = run["result"], run["manifest"]
    output = result["interpretation"]
    blocks: list[str | Table] = [
        f"{run['provider'].capitalize()} / {result.get('resolved_model') or run['requested_model']}",
        f"Run {run['id']}, authorized {run['approved_at']} UTC.",
        "This interpretation uses selected still frames and requires human review.",
        Table(("Sample", "Source frame"), tuple((frame["id"], timestamp(frame["timestamp_us"]))
                                                for frame in manifest["frames"]), (0.28, 0.72)),
        clean(output["summary"]),
    ]
    blocks.extend(f"[{', '.join(item['frame_ids'])}] {clean(item['description'])}" for item in output["observations"])
    blocks.extend(clean(item) for item in output["limitations"])
    return tuple(blocks)
