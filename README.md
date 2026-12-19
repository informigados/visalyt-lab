<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/visalyt/assets/visalyt-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="src/visalyt/assets/visalyt-logo-light.svg">
  <img src="src/visalyt/assets/visalyt-logo-light.svg" width="360" alt="Visalyt Lab">
</picture>

Measure and compare images and video in a desktop workspace. Visalyt Lab combines visual analysis, motion tracking, and evidence-based reporting. The core workflow runs offline and requires no AI model, API key, or account.

[Install on Windows](#-install-on-windows) · [Run from source](#-run-from-source) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md)

## 🖥️ Install on Windows

1. Open **Releases** and download `VisalytLab-Setup-1.0.0-x64.exe` and its `.sha256` file.
2. Compare the installer hash with the value in the checksum file.

   ~~~powershell
   Get-FileHash .\VisalytLab-Setup-1.0.0-x64.exe -Algorithm SHA256
   ~~~

3. Run the installer and keep **Create a desktop shortcut** selected if you want a desktop icon. Open **Visalyt Lab** from the desktop or Start menu. The window has standard Windows controls to minimize, maximize, restore, and close. Its icon appears on the taskbar while the app is open.

The x64 installer runs per user and includes Python and the libraries needed for local analysis. The installer was checked on Windows 11 x64. It is unsigned and may display a Windows reputation prompt.

## 🖼️ What you can do

![Visalyt Lab workspace in dark mode with angle and distance measurements on the bundled sample image](.github/images/visalyt-workspace.png)

The workspace in dark mode, using the bundled sample image.

- Work with JPEG, PNG, and supported MP4, MOV, AVI, or MKV files. Review metadata, navigate by video frame, and relink a moved source using its recorded SHA-256.
- Mark points and regions, measure distances and angles, compare proportions, and apply a scale reference on a calibrated image plane.
- Track motion with Lucas–Kanade or inspect apparent displacement with Farnebäck optical flow. Review the chart and the underlying frames, correct tracked points manually, and reuse versioned profiles with a formula and a numeric reference.
- Compare images or video frames side by side and use overlays or pixel differences for aligned frames. Export annotated PNGs, PDF and editable DOCX reports, or CSV and JSON results.
- Organize projects in the Dashboard and Media Library. Filter analysis runs and exports in **History**, back up or restore the library, and use light, dark, or system appearance.

## 🎬 Start a study

1. Open **Analysis Workspace** and select **Open sample image** or **Import media**. For a video, use the timeline or step between frames.
2. Mark a point or region. On a video, select the annotation and choose **Run motion analysis**. Use **Motion** to inspect the chart and return to a sampled frame.
3. Use **Reports** to select the evidence, results, and limitations you want to include. Export the underlying measurements through **Export results**.

Motion values describe movement in the image plane. Physical distance measurements require a usable scale reference in the same plane.

## 🔒 Where your data stays

The desktop app stores project records in your local Windows profile and links to the original media. **Settings → Back up library** saves the project library. Keep your source files separately. Uninstalling the app preserves project data.

**Classic** runs offline. Optional AI adapters are available for a compatible local Ollama setup and for OpenAI. To use OpenAI, supply your own key and approve the selected content before sending it. The app stores the key in Windows Credential Manager. **Hybrid** can include selected classical results in the request. AI interpretations are recorded separately for review. The offline workflow was validated for this release. Live-provider verification remains pending.

## 🔧 Run from source

Use 64-bit Python 3.13 or 3.14 on Windows. From the source directory, run these commands in PowerShell.

~~~powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m visalyt
~~~

Setup downloads dependencies. The core application can run offline after setup.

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
