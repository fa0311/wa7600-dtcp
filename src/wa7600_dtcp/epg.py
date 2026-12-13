import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

import aiohttp
import yaml

from wa7600_dtcp.edcb import reload_epg
from wa7600_dtcp.eit import Event, epg_data
from wa7600_dtcp.guide import fetch_events
from wa7600_dtcp.settings import EpgSettings

logger = logging.getLogger(__name__)
JST = timedelta(hours=9)


async def update(settings: EpgSettings) -> None:
    """番組表を取って EDCB の EpgData に書き、EDCB に読み直させる。"""
    now = datetime.now(UTC).replace(tzinfo=None) + JST
    services = yaml.safe_load(settings.services.read_text())
    streams: dict[tuple[int, int], dict[int, list[Event]]] = {}
    for (network_id, transport_stream_id, service_id), events in (
        await fetch_events(services, settings.guide_area, now)
    ).items():
        streams.setdefault((network_id, transport_stream_id), {})[service_id] = events
    for (network_id, transport_stream_id), found in streams.items():
        path = settings.epg_dir / f"{network_id:04X}{transport_stream_id:04X}_epg.dat"
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_bytes(epg_data(network_id, transport_stream_id, found, now))
        os.replace(temporary, path)
    await reload_epg(settings.edcb_host, settings.edcb_port)
    logger.info("番組表を更新しました: %d サービス", sum(map(len, streams.values())))


async def run(settings: EpgSettings) -> None:
    while True:
        try:
            await update(settings)
        except (aiohttp.ClientError, OSError):
            logger.exception("番組表を更新できませんでした。次の回でやり直します")
        await asyncio.sleep(settings.epg_interval * 3600)
