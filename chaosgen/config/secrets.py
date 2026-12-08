"""
ChaosGen Secret Management.

API keys and auth credentials are stored in the XDG-compliant config directory
(~/.config/chaosgen/.env on Linux, %APPDATA%/chaosgen/.env on Windows).
Keys are never hardcoded, never logged, never read from arbitrary environment
variables without going through this module.

On Linux/macOS, the .env file is enforced to chmod 600 (owner read/write only).
On Windows, NTFS ACL enforcement is skipped but a warning is emitted.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import warnings
from pathlib import Path

from chaosgen.config.paths import CONFIG_DIR, SECRETS_FILE, ensure_config_dir

logger = logging.getLogger(__name__)

_CHAOSGEN_DIR = CONFIG_DIR
_ENV_FILE = SECRETS_FILE
INSPECTION_API_KEY = "CHAOSGEN_INSPECTION_API_KEY"

_PROVIDER_API_KEYS: dict[str, str] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "groq": "GROQ_API_KEY",
}

_KNOWN_KEYS = {
    INSPECTION_API_KEY,
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "GROQ_API_KEY",
    "OLLAMA_URL",
    "PROMETHEUS_TOKEN",
    "LOKI_TOKEN",
    "GRAFANA_PASSWORD",
    "JAEGER_TOKEN",
}


# One Prometheus password per Connect profile (e.g. a school observer gateway). Write-only from the web UI.
# Also one Proxmox API token secret per profile (Bare Metal VM power faults), write-only the same way.
_PROFILE_PASSWORD = re.compile(r"^CHAOSGEN_PROFILE_[A-Z0-9_]{1,40}_(PROM_PASSWORD|PROXMOX_TOKEN)$")


def _profile_key(profile_id: str, what: str) -> str:
    token = re.sub(r"[^A-Za-z0-9]", "_", profile_id or "").upper()[:40]
    if not token:
        raise ValueError("A profile id is required")
    return f"CHAOSGEN_PROFILE_{token}_{what}"


def profile_password_key(profile_id: str) -> str:
    return _profile_key(profile_id, "PROM_PASSWORD")


def profile_proxmox_token_key(profile_id: str) -> str:
    return _profile_key(profile_id, "PROXMOX_TOKEN")


def read_profile_proxmox_token(profile_id: str) -> str | None:
    """The saved Proxmox API token secret, or None. Only ever passed to the Authorization header."""
    return read_secrets_file().get(profile_proxmox_token_key(profile_id)) or None


def read_profile_password(profile_id: str) -> str | None:
    """The saved password, or None. The value is only ever passed to the HTTP Authorization header."""
    return read_secrets_file().get(profile_password_key(profile_id)) or None


class MissingAPIKeyError(ValueError):
    """
    Raised when a cloud LLM provider is selected but the corresponding
    API key has not been configured. Directs the user to the Settings tab.
    """

    def __init__(self, provider: str, key_name: str) -> None:
        super().__init__(
            f"API key '{key_name}' is required for provider '{provider}' but is not configured. "
            "Set it via the ChaosGen Settings tab (GUI) or run: "
            f"chaosgen config set-key {key_name} <your-key>"
        )
        self.provider = provider
        self.key_name = key_name


# ---------------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------------


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read key=value pairs from the secrets file (source of truth)."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def read_secrets_file() -> dict[str, str]:
    """
    Parse the on-disk .env only — no os.environ merge and no code defaults.

    Used by ``GET /v1/secrets`` so ``OLLAMA_URL`` is_set is false when absent
    from the file even though ``load_secrets()`` would inject localhost.
    """
    return _parse_env_file(_ENV_FILE)


def load_secrets() -> dict[str, str | None]:
    """
    Load secrets from the XDG config .env file.
    File values take precedence over stale os.environ entries.
    """
    if _ENV_FILE.exists():
        _validate_permissions(_ENV_FILE)

    file_vals = _parse_env_file(_ENV_FILE)
    for key in _KNOWN_KEYS:
        if key in file_vals:
            os.environ[key] = file_vals[key]

    def _get(name: str, default: str | None = None) -> str | None:
        return file_vals.get(name) or os.environ.get(name) or default

    return {
        INSPECTION_API_KEY: _get(INSPECTION_API_KEY),
        "OPENAI_API_KEY":    _get("OPENAI_API_KEY"),
        "OPENAI_BASE_URL":   _get("OPENAI_BASE_URL"),
        "ANTHROPIC_API_KEY": _get("ANTHROPIC_API_KEY"),
        "GROQ_API_KEY":      _get("GROQ_API_KEY"),
        "OLLAMA_URL":        _get("OLLAMA_URL", "http://localhost:11434"),
        "PROMETHEUS_TOKEN":  _get("PROMETHEUS_TOKEN"),
        "LOKI_TOKEN":        _get("LOKI_TOKEN"),
        "GRAFANA_PASSWORD":  _get("GRAFANA_PASSWORD"),
        "JAEGER_TOKEN":      _get("JAEGER_TOKEN"),
    }


def provider_credential_status(provider: str) -> tuple[bool, str]:
    """
    Return (ready, message) for an LLM provider.
    Cloud providers use official SDK endpoints — only API keys are required.
    Ollama uses OLLAMA_URL (no API key).
    """
    name = provider.lower()
    secrets = load_secrets()
    if name == "ollama":
        url = secrets.get("OLLAMA_URL") or "http://localhost:11434"
        return True, f"Ollama URL: {url} — change in Settings → Local Ollama"
    key_name = _PROVIDER_API_KEYS.get(name)
    if not key_name:
        return False, f"Unknown provider '{provider}'"
    if secrets.get(key_name):
        base = secrets.get("OPENAI_BASE_URL") if name == "openai" else None
        msg = f"{key_name} is set — manage in Settings → Cloud LLM Providers"
        if base:
            msg += f" | Base URL: {base}"
        return True, msg
    return (
        False,
        f"{key_name} not configured. Open Settings → Cloud LLM Providers, "
        f"or run: chaosgen config set-key {key_name} <your-key>",
    )


def get_key(key_name: str, provider: str | None = None) -> str:
    """
    Return the value of a specific key, raising MissingAPIKeyError if absent.
    """
    secrets = load_secrets()
    value = secrets.get(key_name)
    if not value:
        raise MissingAPIKeyError(
            provider=provider or key_name.replace("_API_KEY", "").lower(),
            key_name=key_name,
        )
    return value


# ---------------------------------------------------------------------------
# Save
# ---------------------------------------------------------------------------


def save_secret(key: str, value: str) -> None:
    """
    Persist a single key=value pair to ~/.chaosgen/.env.
    Existing entries for the same key are replaced.
    File is created with chmod 600 on Linux/macOS.
    """
    if key not in _KNOWN_KEYS and not _PROFILE_PASSWORD.match(key):
        raise ValueError(f"Unknown secret key: '{key}'. Valid keys: {sorted(_KNOWN_KEYS)}")

    ensure_config_dir()

    lines: list[str] = []
    if _ENV_FILE.exists():
        lines = _ENV_FILE.read_text(encoding="utf-8").splitlines()

    # Replace existing key or append
    replaced = False
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{key}={value}")

    _ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value

    # Enforce restrictive permissions on POSIX systems
    if os.name != "nt":
        _ENV_FILE.chmod(0o600)
        logger.debug("Set %s permissions to 600", _ENV_FILE)
    else:
        logger.debug("Windows detected — skipping chmod 600 for %s", _ENV_FILE)


def delete_secret(key: str) -> None:
    """Remove a key from the .env file."""
    if not _ENV_FILE.exists():
        return
    lines = [
        line for line in _ENV_FILE.read_text(encoding="utf-8").splitlines()
        if not line.startswith(f"{key}=")
    ]
    _ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ.pop(key, None)
    if os.name != "nt":
        _ENV_FILE.chmod(0o600)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _validate_permissions(path: Path) -> None:
    """
    On POSIX systems, warn or raise if the .env file has world-readable
    permissions (modes other than 0o600 / 0o400).
    """
    if os.name == "nt":
        return

    mode = oct(stat.S_IMODE(path.stat().st_mode))
    safe_modes = {"0o600", "0o400"}
    if mode not in safe_modes:
        warnings.warn(
            f"[ChaosGen] Secrets file {path} has unsafe permissions {mode}. "
            f"Fix with: chmod 600 {path}",
            stacklevel=3,
        )


def _load_env_file(path: Path) -> None:
    """Parse a .env file and inject values into os.environ (without overwriting existing)."""
    try:
        from dotenv import load_dotenv  # type: ignore
        load_dotenv(path, override=False)
    except ImportError:
        # Fallback if python-dotenv not installed — manual parse
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip())
