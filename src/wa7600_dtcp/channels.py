import re
from dataclasses import dataclass
from typing import Literal

from pydtcpip import DLNAClient, Recording, Resource

type ChannelType = Literal["GR", "BS", "CS"]

DESCRIPTION_URL = "http://{host}:50001/"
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


async def list_channels(host: str) -> list[Channel]:
    """STB の ContentDirectory から DR モードのチャンネルを集める。"""
    channels: list[Channel] = []
    async with DLNAClient() as client:
        server = await client.get_server(DESCRIPTION_URL.format(host=host))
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
