# 🛡️ Security policy

## 🔒 Report a vulnerability

Use **Security → Report a vulnerability** when private reporting is available. If the option is unavailable, open an issue asking the maintainers for a private contact channel. Share the technical details through that channel.

Include the Visalyt Lab version or commit, Windows version, affected feature, expected and observed behavior, and likely impact. Provide enough context for the maintainers to investigate. Remove credentials, personal paths, original case media, and project databases.

We use coordinated disclosure. Please give the maintainers time to investigate and prepare a fix before sharing technical details publicly.

## 📦 Supported versions

Report security findings against the latest public release, **1.3.0**. Include the exact installed version or source commit, including when the issue was observed on an earlier version.

## 💾 Data boundaries

- Classic analysis operates offline. The local library stores project data and references the source files. Library backups include project records. Keep source media separately.
- Local AI connects to a compatible Ollama process or a loopback LM Studio server. External AI sends the content shown in the approval step to OpenAI or Claude. The system credential store keeps credentials separate for each provider. Native validation on macOS and Linux is pending.
- Source hashes and run history support integrity checks and review. Follow the data handling and evidence procedures applicable to your work.
