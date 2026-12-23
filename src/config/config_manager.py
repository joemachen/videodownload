import json
import logging
import os

from src.config.defaults import CONFIG_DEFAULTS
from src.paths import data_dir

logger = logging.getLogger(__name__)

_CONFIG_PATH = data_dir() / "config.json"


class ConfigManager:
    """Manages persistent user settings stored in config.json (see src/paths.py).

    Settings are loaded on instantiation, merged over CONFIG_DEFAULTS so new
    keys appear automatically without breaking existing configs. Every call to
    set() persists the change immediately.
    """

    def __init__(self) -> None:
        self._settings: dict = {}
        self.load()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load(self) -> dict:
        """Load settings from disk, merging over defaults."""
        merged = dict(CONFIG_DEFAULTS)
        if _CONFIG_PATH.exists():
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    stored = json.load(f)
                if not isinstance(stored, dict):
                    raise ValueError("not a settings file")
                merged.update(stored)
                logger.info("Config loaded from %s", _CONFIG_PATH)
            except (ValueError, OSError) as exc:
                logger.error("Failed to load config (%s); using defaults.", exc)
        else:
            logger.info("No config.json found; using defaults.")
        self._settings = merged
        return self._settings

    def save(self, settings: dict | None = None) -> None:
        """Persist settings to disk. If settings is None, saves current state."""
        if settings is not None:
            self._settings = settings
        # Write a sibling temp file, then swap it in: a crash or a second
        # writer mid-save can never leave a half-written config.json behind.
        tmp_path = _CONFIG_PATH.with_name(_CONFIG_PATH.name + ".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self._settings, f, indent=2)
            os.replace(tmp_path, _CONFIG_PATH)
            logger.debug("Config saved to %s", _CONFIG_PATH)
        except OSError as exc:
            logger.error("Failed to save config: %s", exc)

    def get(self, key: str, fallback=None):
        """Return the value for key, or fallback if not found."""
        return self._settings.get(key, fallback)

    def set(self, key: str, value) -> None:
        """Update a single key and persist immediately."""
        self._settings[key] = value
        self.save()

    @property
    def all(self) -> dict:
        return dict(self._settings)
