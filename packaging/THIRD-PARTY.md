# Third-party components in Visalyt Lab

The build manifest identifies the bundled Python dependencies, their packaged notices and file hashes. The licenses directory contains the notices available in the installed package metadata. This inventory is a starting point for redistribution review.

- Qt for Python is used with separate Qt DLLs. Qt's licensing and corresponding source obligations are described in the [Qt licensing guide](https://www.qt.io/development/open-source-lgpl-obligations) and [Qt for Python notices](https://doc.qt.io/qtforpython-6/licenses.html).
- PyAV wheels include native FFmpeg and codec components. Review the exact binaries and corresponding sources using the manifest together with [PyAV's installation notes](https://github.com/PyAV-Org/PyAV/blob/master/docs/overview/installation.rst) and [vendor build sources](https://github.com/PyAV-Org/pyav-ffmpeg).
- The executable includes the PyInstaller bootloader. Its license and bootloader exception are available from [PyInstaller](https://pyinstaller.org/en/stable/license.html).
- Python runtime and linked system redistributables have their own terms. Verify the notice, source and codec licensing requirements for the intended distribution before publishing an installer.
