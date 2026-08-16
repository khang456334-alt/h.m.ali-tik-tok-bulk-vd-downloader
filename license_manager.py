"""License key generation, validation, and trial tracking for TikTok Downloader SaaS."""

from __future__ import annotations

import hashlib
import json
import secrets
import string
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TRIAL_PROFILE_LIMIT = 1
TRIAL_VIDEO_LIMIT = 3
LICENSE_PREFIX = "TTDL"
DATA_DIR = Path(__file__).parent / "data"
LICENSES_FILE = DATA_DIR / "licenses.json"
TRIALS_FILE = DATA_DIR / "trial_usage.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_json(path: Path) -> dict[str, Any]:
    _ensure_data_dir()
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    _ensure_data_dir()
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def hash_license_key(key: str) -> str:
    normalized = key.strip().upper().replace(" ", "")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def normalize_license_key(key: str) -> str:
    return key.strip().upper().replace(" ", "")


def generate_license_key() -> str:
    alphabet = string.ascii_uppercase + string.digits
    segments = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4)]
    return f"{LICENSE_PREFIX}-{'-'.join(segments)}"


def create_license(label: str = "") -> dict[str, Any]:
    key = generate_license_key()
    record = {
        "key_hash": hash_license_key(key),
        "key_preview": f"{LICENSE_PREFIX}-****-****-****-{key[-4:]}",
        "label": label.strip(),
        "created_at": _now_iso(),
        "active": True,
        "activations": [],
    }

    licenses = _load_json(LICENSES_FILE)
    licenses[record["key_hash"]] = record
    _save_json(LICENSES_FILE, licenses)

    return {"key": key, **record}


def validate_license_key(key: str) -> tuple[bool, str, dict[str, Any] | None]:
    normalized = normalize_license_key(key)
    if not normalized.startswith(f"{LICENSE_PREFIX}-"):
        return False, "Invalid license key format.", None

    key_hash = hash_license_key(normalized)
    licenses = _load_json(LICENSES_FILE)
    record = licenses.get(key_hash)

    if not record:
        return False, "License key not found.", None
    if not record.get("active", False):
        return False, "This license key has been deactivated.", None

    return True, "License key is valid.", record


def activate_license(key: str, client_id: str) -> tuple[bool, str]:
    valid, message, record = validate_license_key(key)
    if not valid or record is None:
        return False, message

    key_hash = hash_license_key(normalize_license_key(key))
    licenses = _load_json(LICENSES_FILE)
    activations = licenses[key_hash].setdefault("activations", [])

    if client_id not in activations:
        activations.append(client_id)
        licenses[key_hash]["activations"] = activations
        licenses[key_hash]["last_activated_at"] = _now_iso()
        _save_json(LICENSES_FILE, licenses)

    return True, "License activated. Unlimited downloads unlocked."


def deactivate_license(key: str) -> tuple[bool, str]:
    normalized = normalize_license_key(key)
    key_hash = hash_license_key(normalized)
    licenses = _load_json(LICENSES_FILE)

    if key_hash not in licenses:
        return False, "License key not found."

    licenses[key_hash]["active"] = False
    licenses[key_hash]["deactivated_at"] = _now_iso()
    _save_json(LICENSES_FILE, licenses)
    return True, "License key deactivated."


def reactivate_license(key: str) -> tuple[bool, str]:
    normalized = normalize_license_key(key)
    key_hash = hash_license_key(normalized)
    licenses = _load_json(LICENSES_FILE)

    if key_hash not in licenses:
        return False, "License key not found."

    licenses[key_hash]["active"] = True
    licenses[key_hash]["reactivated_at"] = _now_iso()
    _save_json(LICENSES_FILE, licenses)
    return True, "License key reactivated."


def list_licenses() -> list[dict[str, Any]]:
    licenses = _load_json(LICENSES_FILE)
    rows = []
    for record in licenses.values():
        rows.append(
            {
                "preview": record.get("key_preview", "Unknown"),
                "label": record.get("label", ""),
                "active": record.get("active", False),
                "created_at": record.get("created_at", ""),
                "activations": len(record.get("activations", [])),
            }
        )
    rows.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return rows


def _default_trial_record() -> dict[str, Any]:
    return {
        "profiles_used": 0,
        "profile_runs": [],
    }


def get_trial_status(client_id: str) -> dict[str, Any]:
    trials = _load_json(TRIALS_FILE)
    record = trials.get(client_id, _default_trial_record())
    profiles_remaining = max(0, TRIAL_PROFILE_LIMIT - record.get("profiles_used", 0))
    return {
        "profiles_used": record.get("profiles_used", 0),
        "profiles_remaining": profiles_remaining,
        "profile_runs": record.get("profile_runs", []),
        "video_limit": TRIAL_VIDEO_LIMIT,
    }


def record_trial_profile_run(client_id: str, profile_url: str, videos_downloaded: int) -> None:
    trials = _load_json(TRIALS_FILE)
    record = trials.get(client_id, _default_trial_record())
    record["profiles_used"] = record.get("profiles_used", 0) + 1
    record.setdefault("profile_runs", []).append(
        {
            "profile_url": profile_url,
            "videos_downloaded": videos_downloaded,
            "completed_at": _now_iso(),
        }
    )
    trials[client_id] = record
    _save_json(TRIALS_FILE, trials)


def get_download_limits(client_id: str, is_licensed: bool) -> dict[str, Any]:
    if is_licensed:
        return {
            "allowed": True,
            "message": "Pro license active — unlimited profile and video downloads.",
            "profile_limit": None,
            "video_limit": None,
        }

    trial = get_trial_status(client_id)
    if trial["profiles_remaining"] <= 0:
        return {
            "allowed": False,
            "message": (
                "Free trial used. Enter a license key in the sidebar to unlock "
                "unlimited profile downloads."
            ),
            "profile_limit": 0,
            "video_limit": 0,
        }

    return {
        "allowed": True,
        "message": (
            f"Free trial: {trial['profiles_remaining']} profile run remaining, "
            f"up to {TRIAL_VIDEO_LIMIT} videos per run."
        ),
        "profile_limit": trial["profiles_remaining"],
        "video_limit": TRIAL_VIDEO_LIMIT,
    }
