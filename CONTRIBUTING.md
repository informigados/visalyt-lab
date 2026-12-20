# Contributing to Visalyt Lab

## 🔧 Set up the desktop app

Follow [Run from source](README.md#-run-from-source) on Windows x64. Use a separate project library and synthetic or authorized media that you can share. A sample image is available from the workspace.

## 🐛 Report an issue

Include the application version or commit, Windows version, media format or codec if relevant, expected behavior, and the steps you took. For interface issues, include the theme, display scale, and a cropped screenshot when possible. Remove personal paths, API keys, project data, and sensitive footage. Report potential vulnerabilities through the [security policy](SECURITY.md).

## 🤝 Propose a change

- Discuss changes to the file format, calculation methods, or supported platforms before beginning a large change.
- Keep pull requests focused and write public descriptions and interface strings in English. Update linked documentation when a workflow changes.
- For analysis changes, document the method, units, assumptions, missing data behavior, and how you verified the result. Preserve earlier records and their provenance when changing storage or exports.
- Exercise the affected workflow from the workspace and include the checks you ran. For interface changes, check keyboard access, window resizing, and both themes.
- Keep private project materials, internal fixtures, logs, secrets, databases, and local build output out of the pull request.

## 🌐 Update interface translations

Keep English source text in a Qt translation call. Use a static context and a literal source message so Qt Linguist can discover it. Updates to the Portuguese and Spanish catalogs should preserve format fields, formula identifiers, and file extensions.

Update the TS files with `pyside6-lupdate` and compile each localized catalog with `pyside6-lrelease`. For example, with the development environment active:

~~~powershell
pyside6-lupdate -extensions py -locations none src/visalyt -ts translations/visalyt_en_US.ts translations/visalyt_pt_BR.ts translations/visalyt_pt_PT.ts translations/visalyt_es_ES.ts
pyside6-lrelease -nounfinished translations/visalyt_pt_BR.ts -qm src/visalyt/i18n/visalyt_pt_BR.qm
~~~

Compile the European Portuguese and Spanish catalogs to their corresponding files in `src/visalyt/i18n`. Open the application in each affected language and check the translated controls at a compact window size. The setup wizard uses Inno Setup's own language files.
