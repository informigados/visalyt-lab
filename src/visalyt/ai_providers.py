import asyncio
import base64
import json
import os
import re
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from typing import Protocol

import httpx

from .ai_contract import (AIConfig, AIError, AIRequest, CLOUD_MODEL, INSTRUCTIONS, LOCAL_CONTEXT_TOKENS,
                          OPENAI_IMAGE_DETAIL, interpretation_schema, reported_usage, validate_interpretation)
from .media import Cancelled, local_source
from .process_job import process_job

CLOUD_URL = "https://api.openai.com"
CLAUDE_URL = "https://api.anthropic.com"
CLAUDE_API_VERSION = "2026-10-21"
CLOUD_TIMEOUT = 90
LOCAL_TIMEOUT = 150
MAX_RESPONSE_BYTES = 1_048_576


class Provider(Protocol):
    provider_id: str
    timeout: int

    def capabilities(self) -> tuple[str, ...]: ...

    async def test_connection(self) -> dict: ...

    async def analyze(self, request: AIRequest) -> dict: ...


class SystemCredentialVault:
    service = "INformigados.VisalytLab.OpenAI"
    account = "api-key"
    services = {"openai": service, "claude": "INformigados.VisalytLab.Claude",
                "lmstudio": "INformigados.VisalytLab.LMStudio"}

    @staticmethod
    def backend():
        try:
            if sys.platform == "win32":
                from keyring.backends.Windows import WinVaultKeyring
                return WinVaultKeyring()
            if sys.platform == "darwin":
                from keyring.backends.macOS import Keyring
                return Keyring()
            if sys.platform.startswith("linux"):
                from keyring.backends.SecretService import Keyring
                return Keyring()
        except Exception:
            raise AIError("vault_unavailable", "The system credential store could not be opened.") from None
        raise AIError("vault_unavailable", "A system credential store is unavailable on this platform.")

    def read(self, provider="openai") -> str | None:
        service = self.services[provider]
        backend = self.backend()
        try:
            return backend.get_password(service, self.account)
        except Exception:
            raise AIError("vault_read", "The API key could not be read from the system credential store.") from None

    def save(self, key: str, provider="openai"):
        service = self.services[provider]
        key = key.strip()
        if not re.fullmatch(r"[!-~]{12,500}", key):
            raise AIError("credential_format", "Enter a valid key or token without spaces.")
        backend = self.backend()
        try:
            backend.set_password(service, self.account, key)
        except Exception:
            raise AIError("vault_write", "The API key could not be saved in the system credential store.") from None

    def remove(self, provider="openai"):
        if not self.read(provider):
            return
        try:
            self.backend().delete_password(self.services[provider], self.account)
        except Exception:
            raise AIError("vault_remove", "The API key could not be removed from the system credential store.") from None


def client(transport=None) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                             timeout=httpx.Timeout(LOCAL_TIMEOUT, connect=5),
                             headers={"Accept": "application/json", "Accept-Encoding": "identity"})


def response_error(status: int):
    errors = {
        401: ("authentication", "The provider rejected the API credential."),
        403: ("access", "The provider denied access. Check the key permissions and the model."),
        404: ("model_missing", "The requested model is unavailable to this provider configuration."),
        413: ("request_size", "The provider rejected the request size."),
        429: ("rate_limit", "The provider reached a quota or rate limit. Check the account before trying again."),
    }
    code, message = errors.get(status, ("provider_error", "The provider could not complete the request."))
    return AIError(code, message)


async def json_request(session, method, url, **kwargs):
    try:
        async with session.stream(method, url, **kwargs) as response:
            if not response.is_success:
                raise response_error(response.status_code)
            if response.headers.get("content-encoding", "identity").casefold() != "identity":
                raise AIError("response_encoding", "The provider returned an unsupported response encoding.")
            data = bytearray()
            async for chunk in response.aiter_raw(chunk_size=32_768):
                if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise AIError("response_size", "The provider response exceeded the size limit.")
                data.extend(chunk)
    except httpx.TimeoutException:
        raise AIError("timeout", "The provider did not respond within the time limit.") from None
    except httpx.TransportError:
        raise AIError("connection", "The provider connection could not be established or was interrupted.") from None
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        raise AIError("invalid_response", "The provider returned data in an unexpected format.") from None
    if not isinstance(document, dict):
        raise AIError("invalid_response", "The provider returned data in an unexpected format.")
    return document


def openai_text(data: dict) -> str:
    if data.get("status") != "completed":
        raise AIError("incomplete", "The provider did not complete the structured interpretation.")
    chunks = []
    output = data.get("output")
    for item in output if isinstance(output, list) else []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content")
        for value in content if isinstance(content, list) else []:
            if not isinstance(value, dict):
                continue
            if value.get("type") == "refusal":
                raise AIError("refused", "The provider declined to interpret this evidence.")
            if value.get("type") == "output_text" and isinstance(value.get("text"), str):
                chunks.append(value["text"])
    return "".join(chunks)


class OpenAIProvider:
    provider_id = "openai"
    timeout = CLOUD_TIMEOUT

    def __init__(self, key: str, transport=None):
        self.key = key
        self.transport = transport

    def capabilities(self):
        return "image", "structured_output", "external", "token_usage"

    def headers(self):
        if not isinstance(self.key, str) or not re.fullmatch(r"[!-~]{12,500}", self.key):
            raise AIError("credential_missing", "Save an OpenAI API key before connecting.")
        return {"Authorization": f"Bearer {self.key}"}

    async def test_connection(self) -> dict:
        async with client(self.transport) as session:
            info = await json_request(session, "GET", f"{CLOUD_URL}/v1/models/{CLOUD_MODEL}", headers=self.headers())
        if info.get("id") != CLOUD_MODEL:
            raise AIError("model_missing", "The requested OpenAI model could not be verified.")
        return {"model": CLOUD_MODEL}

    async def analyze(self, request: AIRequest) -> dict:
        if request.config.provider_id != self.provider_id:
            raise AIError("provider_mismatch", "The approved provider does not match this execution.")
        contents = [{"type": "input_text", "text": request.input_text()}]
        for frame in request.frames:
            data = base64.b64encode(frame.data).decode("ascii")
            contents.append({"type": "input_image", "image_url": f"data:image/jpeg;base64,{data}",
                             "detail": OPENAI_IMAGE_DETAIL})
        payload = {
            "model": CLOUD_MODEL, "store": False, "instructions": INSTRUCTIONS,
            "input": [{"role": "user", "content": contents}],
            "max_output_tokens": request.config.output_tokens,
            "text": {"format": {"type": "json_schema", "name": "visual_interpretation", "strict": True,
                                "schema": interpretation_schema(request.frames)}},
        }
        async with client(self.transport) as session:
            data = await json_request(session, "POST", f"{CLOUD_URL}/v1/responses",
                                      headers=self.headers(), json=payload)
        result = validate_interpretation(openai_text(data), request.frames)
        return {"interpretation": result, "resolved_model": short_identifier(data.get("model")) or CLOUD_MODEL,
                "provider_request_id": short_identifier(data.get("id")), "usage": reported_usage(data, self.provider_id)}


def short_identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:/-]{1,160}", value) else None


def find_ollama() -> Path | None:
    candidates = []
    if os.name == "nt":
        for variable, suffix in (("LOCALAPPDATA", ("Programs", "Ollama")), ("ProgramFiles", ("Ollama",))):
            parent = os.environ.get(variable)
            if parent:
                candidates.append(Path(parent, *suffix, "ollama.exe"))
    elif os.name == "posix":
        if sys.platform == "darwin":
            candidates.extend((Path("/Applications/Ollama.app/Contents/Resources/ollama"),
                               Path("/opt/homebrew/bin/ollama")))
        candidates.extend((Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")))
    return next((path for path in candidates if path.is_file() and os.access(path, os.X_OK)), None)


def validate_ollama_executable(path: Path) -> Path:
    executable = local_source(path)
    names = {"ollama.exe", "ollama"} if os.name == "nt" else {"ollama"}
    if executable.name.casefold() not in names or not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("Select the executable from your Ollama installation.")
    return executable


def ollama_environment(port: int) -> dict[str, str]:
    allowed = {
        "systemroot", "systemdrive", "path", "pathext", "temp", "tmp", "home", "userprofile",
        "homedrive", "homepath", "localappdata", "appdata", "programdata", "programfiles", "ollama_models", "tmpdir",
    }
    env = {key: value for key, value in os.environ.items() if key.casefold() in allowed}
    if env.get("OLLAMA_MODELS"):
        try:
            env["OLLAMA_MODELS"] = str(local_source(Path(env["OLLAMA_MODELS"])))
        except (OSError, ValueError):
            raise AIError("local_models", "Use an accessible local directory for Ollama models.") from None
    env.update(OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_NO_CLOUD="1", OLLAMA_NOPRUNE="1",
               OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_MAX_QUEUE="1")
    return env


async def watch_local_policy(stream, cloud_disabled):
    # Consume the child output without keeping potentially private path or model strings.
    window = b""
    while block := await stream.read(4096):
        window += block
        if b"Ollama cloud disabled: true" in window:
            cloud_disabled.set()
        window = window[-128:]


@asynccontextmanager
async def managed_ollama(executable: Path | None, session):
    executable = executable or find_ollama()
    if executable is None:
        raise AIError("ollama_missing", "Install Ollama or select its executable in Providers.")
    try:
        executable = validate_ollama_executable(executable)
    except (OSError, ValueError):
        raise AIError("ollama_path", "Select the Ollama executable on a local drive.") from None
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    address = f"http://127.0.0.1:{port}"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        process = await asyncio.create_subprocess_exec(
            str(executable), "serve", cwd=executable.parent, env=ollama_environment(port), creationflags=creationflags,
            start_new_session=os.name == "posix",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
    except OSError:
        raise AIError("ollama_start", "Ollama could not start its local server.") from None
    disabled = asyncio.Event()
    monitor = asyncio.create_task(watch_local_policy(process.stdout, disabled))
    try:
        try:
            with process_job(process.pid):
                version = await require_local_policy(process, disabled, address, session)
                yield address, version
        except OSError:
            raise AIError("ollama_containment", "The app could not contain the Ollama process on this system.") from None
    finally:
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 2)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)


async def require_local_policy(process, disabled, address, session):
    try:
        async with asyncio.timeout(12):
            while process.returncode is None:
                if disabled.is_set():
                    try:
                        version = await json_request(session, "GET", address + "/api/version")
                        state = await json_request(session, "GET", address + "/api/status")
                    except AIError as error:
                        if error.code != "connection":
                            raise AIError("local_policy", "Ollama did not expose a verifiable local-only policy.") from None
                    else:
                        cloud = state.get("cloud")
                        if not isinstance(cloud, dict) or cloud.get("disabled") is not True:
                            raise AIError("local_policy", "Ollama could not confirm that cloud features are disabled.")
                        if short_identifier(version.get("version")):
                            return version["version"]
                        raise AIError("ollama_version", "The local Ollama server version could not be verified.")
                await asyncio.sleep(0.15)
    except TimeoutError:
        raise AIError("local_policy", "Ollama did not confirm local-only mode. Update Ollama and try again.") from None
    raise AIError("ollama_start", "The local Ollama server stopped before it was ready.")


class OllamaProvider:
    provider_id = "ollama"
    timeout = LOCAL_TIMEOUT

    def __init__(self, config: AIConfig, transport=None, server=managed_ollama):
        self.config = config
        self.transport = transport
        self.server = server

    def capabilities(self):
        return "image", "structured_output", "loopback", "token_usage"

    async def check_model(self, session, address, version):
        model = self.config.model()
        details = await json_request(session, "POST", address + "/api/show", json={"model": model})
        capabilities = details.get("capabilities")
        if not isinstance(capabilities, list) or "vision" not in capabilities:
            raise AIError("vision_unavailable", "Choose an installed vision-capable Ollama model.")
        if details.get("remote_model") or details.get("remote_host"):
            raise AIError("remote_model", "The selected Ollama model uses remote inference.")
        listed = await json_request(session, "GET", address + "/api/tags")
        models = listed.get("models")
        accepted = {model, model + ":latest"} if ":" not in model.rsplit("/", 1)[-1] else {model}
        entry = (next((item for item in models if isinstance(item, dict) and item.get("name") in accepted), None)
                 if isinstance(models, list) else None)
        if entry is None:
            raise AIError("model_missing", "The vision model was not found in the local model library.")
        return {"model": model, "server_version": version, "model_digest": short_identifier(entry.get("digest"))}

    async def test_connection(self) -> dict:
        async with client(self.transport) as session, self.server(self.config.local_executable, session) as (address, version):
            return await self.check_model(session, address, version)

    async def analyze(self, request: AIRequest) -> dict:
        if request.config.provider_id != self.provider_id or request.config != self.config:
            raise AIError("provider_mismatch", "The approved Ollama configuration does not match this execution.")
        payload = {
            "model": self.config.model(), "stream": False, "keep_alive": 0,
            "format": interpretation_schema(request.frames),
            "options": {"num_predict": request.config.output_tokens, "temperature": 0, "num_ctx": LOCAL_CONTEXT_TOKENS},
            "messages": [{"role": "system", "content": INSTRUCTIONS},
                         {"role": "user", "content": request.input_text(),
                          "images": [base64.b64encode(frame.data).decode("ascii") for frame in request.frames]}],
        }
        async with client(self.transport) as session, self.server(self.config.local_executable, session) as (address, version):
            metadata = await self.check_model(session, address, version)
            data = await json_request(session, "POST", address + "/api/chat", json=payload)
        if data.get("done") is not True or data.get("done_reason") == "length":
            raise AIError("incomplete", "The local model did not complete the structured interpretation.")
        message = data.get("message")
        raw = message.get("content") if isinstance(message, dict) else None
        return {"interpretation": validate_interpretation(raw, request.frames),
                "resolved_model": short_identifier(data.get("model")) or metadata["model"],
                "server_version": metadata["server_version"], "model_digest": metadata["model_digest"],
                "usage": reported_usage(data, self.provider_id)}


class LMStudioProvider:
    provider_id = "lmstudio"
    timeout = LOCAL_TIMEOUT

    def __init__(self, config: AIConfig, key: str | None = None, transport=None):
        if type(config.lmstudio_port) is not int or not 1 <= config.lmstudio_port <= 65535:
            raise AIError("invalid_port", "Choose a valid LM Studio server port.")
        self.config = config
        self.address = f"http://127.0.0.1:{config.lmstudio_port}"
        self.transport = transport
        if key and not re.fullmatch(r"[!-~]{12,500}", key):
            raise AIError("credential_format", "Enter a valid key or token without spaces.")
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    def capabilities(self):
        return "image", "structured_output", "loopback", "token_usage"

    async def loaded_models(self, session):
        data = await json_request(session, "GET", self.address + "/api/v1/models", headers=self.headers)
        rows = data.get("models")
        if not isinstance(rows, list):
            raise AIError("invalid_response", "LM Studio did not return its local model catalog.")
        names = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("type") != "llm" or row.get("format") not in {"gguf", "mlx"}:
                continue
            capabilities = row.get("capabilities")
            instances = row.get("loaded_instances")
            if not isinstance(capabilities, dict) or capabilities.get("vision") is not True or not isinstance(instances, list):
                continue
            for instance in instances:
                name = instance.get("id") if isinstance(instance, dict) else None
                if isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/@-]{0,191}", name):
                    names.add(name)
        if not names:
            raise AIError("vision_unavailable", "Load a vision model in LM Studio and start its local server.")
        return sorted(names)

    async def test_connection(self) -> dict:
        async with client(self.transport) as session:
            names = await self.loaded_models(session)
        selected = self.config.lmstudio_model.strip()
        return {"model": selected if selected in names else names[0], "models": names}

    async def analyze(self, request: AIRequest) -> dict:
        if request.config != self.config or request.config.provider_id != self.provider_id:
            raise AIError("provider_mismatch", "The approved provider does not match this execution.")
        model = self.config.model()
        contents = [{"type": "text", "text": request.input_text()}]
        for frame in request.frames:
            data = base64.b64encode(frame.data).decode("ascii")
            contents.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
        async with client(self.transport) as session:
            if model not in await self.loaded_models(session):
                raise AIError("model_missing", "The selected LM Studio vision model is no longer loaded.")
            data = await json_request(session, "POST", self.address + "/v1/chat/completions",
                                      headers=self.headers, json={
                                          "model": model, "stream": False, "temperature": 0,
                                          "max_tokens": request.config.output_tokens,
                                          "messages": [{"role": "system", "content": INSTRUCTIONS},
                                                       {"role": "user", "content": contents}],
                                          "response_format": {"type": "json_schema", "json_schema": {
                                              "name": "visual_interpretation", "strict": True,
                                              "schema": interpretation_schema(request.frames)}},
                                      })
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
            raise AIError("incomplete", "The provider did not complete the structured interpretation.")
        message = choice.get("message")
        raw = message.get("content") if isinstance(message, dict) else None
        return {"interpretation": validate_interpretation(raw, request.frames),
                "resolved_model": short_identifier(data.get("model")) or model,
                "usage": reported_usage(data, self.provider_id)}


class ClaudeProvider:
    provider_id = "claude"
    timeout = CLOUD_TIMEOUT

    def __init__(self, config: AIConfig, key: str | None, transport=None):
        self.config = config
        self.transport = transport
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{12,500}", key):
            raise AIError("credential_missing", "Save a Claude Platform API key before connecting.")
        self.headers = {"Authorization": f"Bearer {key}", "anthropic-version": CLAUDE_API_VERSION}

    def capabilities(self):
        return "image", "structured_output", "external", "token_usage"

    async def check_model(self, session) -> str:
        model = self.config.model()
        info = await json_request(session, "GET", f"{CLAUDE_URL}/v1/models/{model}", headers=self.headers)
        resolved = short_identifier(info.get("id"))
        if not resolved or not resolved.startswith("claude-"):
            raise AIError("model_missing", "The requested Claude model could not be verified.")
        capabilities = info.get("capabilities")
        for feature in ("image_input", "structured_outputs"):
            capability = capabilities.get(feature) if isinstance(capabilities, dict) else None
            if not isinstance(capability, dict) or capability.get("supported") is not True:
                raise AIError("vision_unavailable", "Choose a Claude model that supports images and structured output.")
        return resolved

    async def test_connection(self) -> dict:
        async with client(self.transport) as session:
            return {"model": await self.check_model(session)}

    async def analyze(self, request: AIRequest) -> dict:
        if request.config != self.config or request.config.provider_id != self.provider_id:
            raise AIError("provider_mismatch", "The approved provider does not match this execution.")
        contents = [{"type": "text", "text": request.input_text()}]
        for frame in request.frames:
            contents.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                          "data": base64.b64encode(frame.data).decode("ascii")}})
        async with client(self.transport) as session:
            model = await self.check_model(session)
            data = await json_request(session, "POST", f"{CLAUDE_URL}/v1/messages", headers=self.headers, json={
                "model": model, "max_tokens": request.config.output_tokens, "system": INSTRUCTIONS,
                "messages": [{"role": "user", "content": contents}],
                "output_config": {"format": {"type": "json_schema", "schema": interpretation_schema(request.frames)}},
            })
        if data.get("stop_reason") != "end_turn":
            raise AIError("incomplete", "The provider did not complete the structured interpretation.")
        content = data.get("content")
        raw = "".join(block["text"] for block in content if isinstance(block, dict)
                      and block.get("type") == "text" and isinstance(block.get("text"), str)) if isinstance(content, list) else ""
        return {"interpretation": validate_interpretation(raw, request.frames),
                "resolved_model": short_identifier(data.get("model")) or model,
                "provider_request_id": short_identifier(data.get("id")), "usage": reported_usage(data, self.provider_id)}


def run_provider(config: AIConfig, vault: SystemCredentialVault, cancel: Event,
                 request: AIRequest | None = None, provider_factory=None):
    # A Classic or disabled configuration returns before accessing the vault, launching a process or opening a socket.
    if config.provider_id != "lmstudio" or request is not None:
        config.model()
    if cancel.is_set():
        raise Cancelled
    if provider_factory:
        provider = provider_factory(config)
    elif config.provider_id == "openai":
        provider = OpenAIProvider(vault.read())
    elif config.provider_id == "claude":
        provider = ClaudeProvider(config, vault.read("claude"))
    elif config.provider_id == "lmstudio":
        try:
            key = vault.read("lmstudio")
        except AIError as error:
            if error.code not in {"vault_unavailable", "vault_read"}:
                raise
            key = None
        provider = LMStudioProvider(config, key)
    else:
        provider = OllamaProvider(config)
    if provider.provider_id != config.provider_id or (request is not None and request.config != config):
        raise AIError("provider_mismatch", "The approved configuration does not match this execution.")

    async def execute():
        timeout = provider.timeout if request is not None else 20
        work = asyncio.create_task(provider.analyze(request) if request is not None else provider.test_connection())
        try:
            async with asyncio.timeout(timeout):
                while True:
                    if cancel.is_set():
                        raise Cancelled
                    await asyncio.wait({work}, timeout=0.1)
                    if cancel.is_set():
                        raise Cancelled
                    if work.done():
                        return await work
        except TimeoutError:
            raise AIError("timeout", "The provider exceeded the execution time limit.") from None
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    return asyncio.run(execute())
