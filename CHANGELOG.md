# Changelog

## 1.3.0

- Select English, Brazilian Portuguese, European Portuguese, or Spanish from the toolbar or Settings. The Windows installer also offers the four languages.
- Use the sun or moon icon to switch themes. Settings keeps the light, dark, and system theme options.
- Rename and duplicate project source links, copy source paths, move records to project trash, and restore them. Permanent deletion removes the source record and its associated project data. Original media and exported files stay on disk.
- Add action icons to the project, media, comparison, motion, AI, and report interfaces.
- Add LM Studio local model discovery and Claude API connections. Include provider-specific setup, official installation links, separate credential storage, and connection guidance in Help.
- Add optional calibration tolerances for distances on the same frame. Show the resulting tolerance range or its unavailable status in the inspector, reports, CSV, and JSON.

## 1.2.0

- Add an in-app Help page with workflow guidance, keyboard shortcuts, and links to the relevant controls.
- Add optional task animations and distinct, previewable sounds for start, measured progress, completion and failure. Show task-specific status icons for source verification, comparison, AI and reports.
- Improve compact navigation and use system fonts on macOS and Linux.
- Prepare native build commands for macOS and Linux and use each platform's credential store for optional external AI.

## 1.1.0

- Add optional threshold conditions to motion formulas. Each run records the comparison, its unit and the outcome. Unavailable values and runs stopped at the processing limit produce an inconclusive condition result.
- Show threshold results in the Motion inspector, History and reports, and include them in CSV and JSON exports.
- Add a tracked-path chart for Lucas–Kanade point runs, with sampled-time coverage, observed path length, net displacement and apparent speed in source pixels. Surface the recorded trajectory in History, reports, exports and formulas.
- Estimate apparent acceleration from three consecutively tracked frames using the actual timestamps. Record the magnitude and signed components, and show the acceleration chart and peak in the analysis and report.
- Jump to the peak speed or acceleration frame from the Motion inspector. Reports and exports retain the source frame timestamps that support each peak.

## 1.0.0

- Local projects and media library with metadata, source verification, and relinking.
- Geometry, planar calibration, frame comparison, point tracking, and optical flow.
- Versioned motion profiles, reference values, and formulas with recorded inputs, units, and results.
- Optional local and external AI interpretation with approval before external sharing.
- Annotated images, editable reports, result exports, project history, and library backup and restore.
- Windows x64 per-user installer with Start menu and desktop shortcuts, Windows taskbar integration, and SHA-256 verification.
