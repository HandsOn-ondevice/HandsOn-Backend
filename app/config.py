import os
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

DEFAULT_CORS_ORIGINS = (
    "http://localhost:8081",
    "http://localhost:19006",
    "http://localhost:8094",
    "http://127.0.0.1:8094",
    "http://localhost:9325",
    "http://127.0.0.1:9325",
)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path("data")
    mode: str = "simulation"
    operator_token: str = "demo-operator-token"
    expert_token: str = "demo-expert-token"
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    job_delay: float = 0.05
    heartbeat_timeout: float = 60
    max_upload_bytes: int = 25 * 1024 * 1024
    agent_url: str = ""
    agent_token_file: str = ""
    stt_url: str = ""
    stt_token_file: str = ""
    tts_url: str = ""
    tts_token_file: str = ""
    demo_scenario: str = ""
    draft_url: str = ""
    draft_token_file: str = ""

    def __post_init__(self):
        if self.demo_scenario not in {"", "sensor-node-v1"}:
            raise ValueError("Unknown demo scenario")
        if self.mode not in {"simulation", "hardware"}:
            raise ValueError("HANDSON_MODE must be simulation or hardware")

        if not self.operator_token or not self.expert_token:
            raise ValueError("Both local access tokens must be configured")

        if self.operator_token == self.expert_token:
            raise ValueError("Operator and expert tokens must differ")

        if (
            not isfinite(self.job_delay)
            or not isfinite(self.heartbeat_timeout)
            or self.job_delay < 0
            or self.heartbeat_timeout < 0
            or self.max_upload_bytes < 1
        ):
            raise ValueError("Invalid service limits")

    @classmethod
    def from_env(cls):
        return cls(
            data_dir=Path(os.getenv("HANDSON_DATA_DIR", "data")),
            mode=os.getenv(
                "HANDSON_MODE",
                "simulation",
            ),
            operator_token=os.getenv(
                "HANDSON_OPERATOR_TOKEN",
                "demo-operator-token",
            ),
            expert_token=os.getenv(
                "HANDSON_EXPERT_TOKEN",
                "demo-expert-token",
            ),
            cors_origins=tuple(
                x.strip()
                for x in os.getenv(
                    "HANDSON_CORS_ORIGINS",
                    ",".join(DEFAULT_CORS_ORIGINS),
                ).split(",")
                if x.strip()
            ),
            job_delay=float(
                os.getenv(
                    "HANDSON_JOB_DELAY",
                    "0.05",
                )
            ),
            heartbeat_timeout=float(
                os.getenv(
                    "HANDSON_HEARTBEAT_TIMEOUT",
                    "60",
                )
            ),
            agent_url=os.getenv("HANDSON_AGENT_URL", ""),
            agent_token_file=os.getenv("HANDSON_AGENT_TOKEN_FILE", ""),
            stt_url=os.getenv("HANDSON_STT_URL", ""),
            stt_token_file=os.getenv("HANDSON_STT_TOKEN_FILE", ""),
            tts_url=os.getenv("HANDSON_TTS_URL", ""),
            tts_token_file=os.getenv("HANDSON_TTS_TOKEN_FILE", ""),
            demo_scenario=os.getenv("HANDSON_DEMO_SCENARIO", ""),
            draft_url=os.getenv("HANDSON_DRAFT_URL", ""),
            draft_token_file=os.getenv("HANDSON_DRAFT_TOKEN_FILE", ""),
        )
