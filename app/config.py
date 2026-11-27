import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent.parent


def loopback_url(value):
    parsed = urlsplit(value)
    if parsed.scheme not in {'http', 'https'} or parsed.hostname not in {'localhost', '127.0.0.1', '::1'}:
        raise ValueError('Sensor and integration endpoints must use a loopback HTTP(S) address.')
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {'', '/'}:
        raise ValueError('Use a base URL without credentials, paths or query parameters.')
    return value.rstrip('/')


class Preferences(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sample_interval: float = Field(2, ge=1, le=60)
    full_retention_days: int = Field(7, ge=1, le=30)
    summary_retention_days: int = Field(30, ge=1, le=365)
    gpu_warning: float = Field(80, ge=40, le=95)
    gpu_critical: float = Field(88, ge=45, le=100)
    cpu_warning: float = Field(85, ge=40, le=110)
    cpu_critical: float = Field(95, ge=45, le=115)
    confirmation_samples: int = Field(3, ge=1, le=30)
    hysteresis: float = Field(4, ge=1, le=15)
    cooldown_seconds: int = Field(300, ge=10, le=3600)
    lhm_enabled: bool = False
    lhm_url: str = 'http://127.0.0.1:8085'
    sensor_mappings: dict[str, str] = Field(default_factory=dict)
    ollama_enabled: bool = True
    ollama_url: str = 'http://127.0.0.1:11434'

    @model_validator(mode='after')
    def validate_values(self):
        if self.gpu_warning >= self.gpu_critical or self.cpu_warning >= self.cpu_critical:
            raise ValueError('Warning thresholds must be below critical thresholds.')
        if self.summary_retention_days < self.full_retention_days:
            raise ValueError('Summary retention must cover full-resolution retention.')
        for name in ('lhm_url', 'ollama_url'):
            setattr(self, name, loopback_url(getattr(self, name)))
        if len(self.sensor_mappings) > 100 or any(len(k) > 120 or len(v) > 500 for k, v in self.sensor_mappings.items()):
            raise ValueError('Too many sensor mappings or sensor identifier too long.')
        return self


class Settings:
    def __init__(self, data_dir=None):
        load_dotenv(ROOT / '.env')
        self.data_dir = Path(data_dir or os.getenv('SENTINEL_DATA_DIR', ROOT / 'data'))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.host = os.getenv('MONITOR_HOST', '0.0.0.0')
        self.port = int(os.getenv('MONITOR_PORT', '8765'))
        self.cookie_secure = os.getenv('COOKIE_SECURE', 'false').lower() == 'true'
        self.auth_file = self.data_dir / 'admin.json'
        self.preferences_file = self.data_dir / 'settings.json'
        if self.preferences_file.exists():
            self.preferences = Preferences.model_validate_json(self.preferences_file.read_text('utf-8'))
        else:
            values = {}
            for name in Preferences.model_fields:
                if name.upper() in os.environ:
                    values[name] = os.environ[name.upper()]
            self.preferences = Preferences(**values)

    def save(self, values):
        temporary = self.preferences_file.with_suffix('.tmp')
        temporary.write_text(json.dumps(values.model_dump(), indent=2), 'utf-8')
        temporary.replace(self.preferences_file)
        self.preferences = values
