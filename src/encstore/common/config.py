from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./encstore.db")
    node_timeout_s: float = float(os.getenv("NODE_TIMEOUT_S", "2.0"))
    health_poll_s: float = float(os.getenv("HEALTH_POLL_S", "2.0"))
    repair_interval_s: float = float(os.getenv("REPAIR_INTERVAL_S", "5.0"))
    auto_repair_enabled: bool = os.getenv("AUTO_REPAIR", "1").lower() not in {"0", "false", "no", "off"}
    max_file_bytes: int = int(os.getenv("MAX_FILE_BYTES", str(64 * 1024 * 1024)))
    default_mode: str = os.getenv("DEFAULT_MODE", "replication")
