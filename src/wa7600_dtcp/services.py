import os
from pathlib import Path

import yaml

from wa7600_dtcp.channels import Channel
from wa7600_dtcp.psi import NETWORK_IDS, Program


class ServiceStore:
    """配信して分かったサービスの ID を YAML に残す。"""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._services: dict[str, dict[str, str | int]] = {}
        if path.is_file():
            self._services = {service["channel"]: service for service in yaml.safe_load(path.read_text()) or []}

    def record(self, channel: Channel, program: Program) -> None:
        service = {
            "channel": channel.id,
            "name": channel.name,
            "type": channel.type,
            "network_id": NETWORK_IDS[channel.type],
            "transport_stream_id": program.transport_stream_id,
            "service_id": program.service_id,
        }
        if self._services.get(channel.id) == service:
            return
        self._services[channel.id] = service
        temporary = self._path.with_name(f".{self._path.name}.tmp")
        temporary.write_text(yaml.safe_dump(list(self._services.values()), allow_unicode=True, sort_keys=False))
        os.replace(temporary, self._path)
