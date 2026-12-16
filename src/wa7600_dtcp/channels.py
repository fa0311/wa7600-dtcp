import re
from dataclasses import dataclass
from typing import Literal

from pydtcpip import DLNAClient, DLNAError, Recording, Resource

type ChannelType = Literal["GR", "BS", "CS"]

MODEL_NAME = "WA-7600"
TUNER_ROOT = "0\\tuner"
# 圧縮モードは使わない
MODE = "ＤＲモード"
GROUPS: dict[str, ChannelType] = {"地上": "GR", "ＢＳ": "BS", "ＣＡＴＶ": "CS"}
HCHANNEL = re.compile(r"HCHANNEL:(\d+)")


@dataclass(frozen=True)
class Channel:
    id: str
    type: ChannelType
    name: str
    resource: Resource


async def list_channels() -> list[Channel]:
    """LAN の STB を UPnP で探し、ContentDirectory から DR モードのチャンネルを集める。"""
    channels: list[Channel] = []
    async with DLNAClient() as client:
        servers = [server for server in await client.discover() if server.description.model_name == MODEL_NAME]
        if not servers:
            raise DLNAError(f"LAN に {MODEL_NAME} が見つかりません")
        server = servers[0]
        for group in await server.browse_all(TUNER_ROOT):
            if group.title not in GROUPS:
                continue
            for mode in await server.browse_all(group.id):
                if mode.title != MODE:
                    continue
                for item in await server.browse_all(mode.id):
                    if not isinstance(item, Recording) or item.original_resource is None:
                        continue
                    resource = item.original_resource
                    match = HCHANNEL.search(resource.url)
                    if match is None:
                        continue
                    # タイトルは "011 ＮＨＫ総合１・東京" の形
                    name = item.title.split(" ", 1)[-1]
                    channels.append(Channel(match[1], GROUPS[group.title], name, resource))
    return channels
