<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/visalyt/assets/visalyt-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="src/visalyt/assets/visalyt-logo-light.svg">
  <img src="src/visalyt/assets/visalyt-logo-light.svg" width="360" alt="Visalyt Lab">
</picture>

Measure and compare images and video in a desktop workspace. Visalyt Lab combines visual analysis, motion tracking, and evidence-based reporting. The core workflow runs offline and requires no AI model, API key, or account.

[![Latest GitHub release](https://img.shields.io/github/v/release/informigados/visalyt-lab?logo=github)](https://github.com/informigados/visalyt-lab/releases/latest)
[![Windows x64 installer](https://img.shields.io/badge/Installer-Windows%20x64-0078D4)](#-install-on-windows)
[![Python 3.13 and 3.14](https://img.shields.io/badge/Python-3.13%20%7C%203.14-3776AB?logo=python&logoColor=white)](#-run-from-source)
[![OpenCV](https://img.shields.io/badge/OpenCV-Computer%20Vision-5C3EE8?logo=opencv&logoColor=white)](https://opencv.org/)
[![MIT license](https://img.shields.io/badge/License-MIT-yellow)](LICENSE)

[Install on Windows](#-install-on-windows) · [Run from source](#-run-from-source) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md)

## 🖥️ Install on Windows

1. Open the [1.3.0 release](https://github.com/informigados/visalyt-lab/releases/tag/v1.3.0) and download `VisalytLab-Setup-1.3.0-x64.exe` and its `.sha256` file.
2. Compare the installer hash with the value in the checksum file.

   ~~~powershell
   Get-FileHash .\VisalytLab-Setup-1.3.0-x64.exe -Algorithm SHA256
   ~~~

3. Run the installer and keep **Create a desktop shortcut** selected if you want a desktop icon. Open **Visalyt Lab** from the desktop or Start menu. The window has standard Windows controls to minimize, maximize, restore, and close. Its icon appears on the taskbar while the app is open.

The x64 installer runs per user and includes Python and the libraries needed for local analysis. The installer was checked on Windows 11 x64. It is unsigned and may display a Windows reputation prompt.

## 🖼️ What you can do

![Visalyt Lab workspace in dark mode with angle and distance measurements on the bundled sample image](.github/images/visalyt-workspace.png)

The workspace in dark mode, using the bundled sample image.

- Work with JPEG, PNG, and supported MP4, MOV, AVI, or MKV files. Review metadata, navigate by video frame, and relink a moved source using its recorded SHA-256.
- Mark points and regions, measure distances and angles, compare proportions, and apply a scale reference on a calibrated image plane.
- Track motion with Lucas–Kanade or inspect apparent displacement with Farnebäck optical flow. Review the chart and the underlying frames, correct tracked points manually, and reuse versioned profiles with a formula and a numeric reference.
- Inspect point trajectories, apparent speed and acceleration in source pixels. Jump to peak frames, review the timestamps used for each estimate, and use formula thresholds to check criteria such as tracking coverage.
- Compare images or video frames side by side and use overlays or pixel differences for aligned frames. Export annotated PNGs, PDF and editable DOCX reports, or CSV and JSON results.
- Organize projects in the Dashboard and Media Library. Filter analysis runs and exports in **History**, back up or restore the library, and use light, dark, or system appearance.

## 🎬 Start a study

1. Open **Analysis Workspace** and select **Open sample image** or **Import media**. For a video, use the timeline or step between frames.
2. Mark a point or region. On a video, select the annotation and choose **Run motion analysis**. Use **Motion** to inspect the chart and return to a sampled frame.
3. Use **Reports** to select the evidence, results, and limitations you want to include. Export the underlying measurements through **Export results**.

Motion values describe movement in the image plane. Physical distance measurements require a usable scale reference in the same plane.

Open **Help** from the sidebar or press **F1** for workflow guidance. In **Settings → Task feedback**, preview the cues for start, progress, completion, and failure. Sounds are opt-in. The progress cue plays once at a measured milestone during a longer task. Animation and sounds can be controlled separately.

### Language, appearance, and source management

Select English, Brazilian Portuguese, European Portuguese, or Spanish from the toolbar language menu or save a preference in **Settings**. The Windows installer offers the same languages. Automatic selection uses the system language when supported and falls back to English. The sun and moon switch between light and dark. **Settings** also offers a system theme.

Use **Source actions** in **Media Library** to rename, duplicate, relink, or copy the path of a source. A duplicate links to the same file and starts with independent analysis records. **Project trash** keeps records available for restoration. Permanent deletion removes the record and its associated analysis data from the project while keeping original files and exported documents on disk.

Enable **Include distance tolerances** when calibrating a frame to record the maximum error of the known length and the allowed radius around each marked point. Select a distance in **Results** to see its range. Reports, CSV and JSON carry the range or its unavailable status. The calculation assumes a shared image plane and excludes perspective error.

## 🔒 Where your data stays

The desktop app stores project records in your local user profile and links to the original media. **Settings → Back up library** saves the project library. Keep your source files separately. The Windows uninstaller preserves project data.

**Classic** runs offline. **Local AI** supports Ollama and LM Studio. **Cloud AI** supports OpenAI and Claude with developer API keys. **Hybrid** can include selected classical results in the request. Review and approve the selected content before sending it to a cloud provider. The system credential store keeps credentials separate for each provider. AI interpretations are recorded separately for review.

The macOS and Linux source builds use Keychain or Secret Service respectively when available. Classic analysis does not require a credential store.

Select a provider in **AI & Models**, then use **Providers** to configure and test the connection. Local providers include a link to the official installation page. **Help** documents setup, supported credentials and consent. Provider contracts were tested with simulated requests. Live-model and account verification remains pending.

## 🔧 Run from source

Use 64-bit Python 3.13 or 3.14 on Windows. From the source directory, run these commands in PowerShell.

~~~powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m visalyt
~~~

Setup downloads dependencies. The core application can run offline after setup.

### macOS and Linux development builds

Native verification is pending on macOS and Linux. Use a Python 3.13 or 3.14 environment on the platform you want to check. On Linux, install the Qt desktop runtime libraries provided by your distribution.

~~~bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m visalyt
~~~

To build a native application on macOS or Linux, install the build dependencies with `.venv/bin/python -m pip install -e '.[desktop-build]'` and run `.venv/bin/python packaging/build_desktop.py`. The outputs are a macOS app bundle or a Linux application directory. Windows installers remain available from [Releases](https://github.com/informigados/visalyt-lab/releases).

## 📚 Project resources

| Resource | What it covers |
| --- | --- |
| [Changelog](CHANGELOG.md) | Public release history |
| [Contributing](CONTRIBUTING.md) | Source setup, change guidelines, and issue reports |
| [Security policy](SECURITY.md) | Private reporting and data handling |
| [Third-party notices](packaging/THIRD-PARTY.md) | Components included with the Windows build |

## 👥 Authors

- [Alex Brito](https://github.com/alexbritodev)
- [INformigados](https://github.com/informigados)

## 📄 License

Visalyt Lab source code is licensed under the [MIT License](LICENSE). Bundled components retain their own terms. See [third-party notices](packaging/THIRD-PARTY.md).
