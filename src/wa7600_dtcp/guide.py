"""STB は番組表を配信しないので、J:COM の番組表サイトから番組を取る。"""

import itertools
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from wa7600_dtcp.channels import ChannelType
from wa7600_dtcp.eit import DAYS, Event

BASE_URL = "https://tvguide.myjcom.jp"
HEADERS = {"X-Requested-With": "XMLHttpRequest", "Referer": f"{BASE_URL}/table/"}
# 番組表サイトでの放送種別と、チャンネル一覧のうちサービス ID が入っている項目。地上波は既存のチューナーの番組表を使う
CHANNEL_TYPES: dict[ChannelType, tuple[int, str]] = {"BS": (3, "channel_id"), "CS": (120, "jcm_service_id")}
# 1 回の問い合わせに載せられるチャンネルと日の組の数
BATCH = 20

type ServiceKey = tuple[int, int, int]


def _event(program: dict[str, Any]) -> Event:
    start = datetime.strptime(str(program["programStart"]), "%Y%m%d%H%M%S")
    end = datetime.strptime(str(program["programEnd"]), "%Y%m%d%H%M%S")
    genre = program["sortGenre"]
    return Event(
        id=int(program["eventId"]),
        start=start,
        duration=end - start,
        title=program["title"],
        text=program["commentary"] or "",
        genre=int(genre, 16) if genre else None,
    )


async def fetch_events(services: list[dict[str, Any]], area: int, today: datetime) -> dict[ServiceKey, list[Event]]:
    """services.yml のサービスのうち番組表サイトにあるものの番組を、(network_id, transport_stream_id, service_id) ごとに返す。"""
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(BASE_URL, headers=HEADERS, raise_for_status=True, timeout=timeout) as session:
        queries: dict[str, ServiceKey] = {}
        for type, (channel_type, id_field) in CHANNEL_TYPES.items():
            params = {
                "channelType": channel_type,
                "area": area,
                "channelGenre": "",
                "course": "",
                "chart": "",
                "is_adult": "",
            }
            async with session.get("/api/mypage/getEpgChannelList/", params=params) as response:
                guide = await response.json()
            entries = [entry for parent in guide["header"] for entry in [parent, *parent.get("children", [])]]
            codes = {int(entry[id_field]): entry["service_code"] for entry in entries}
            for service in services:
                if service["type"] == type and service["service_id"] in codes:
                    key = (service["network_id"], service["transport_stream_id"], service["service_id"])
                    for day in range(min(guide["calendar_max"] + 1, DAYS)):
                        date = today + timedelta(days=day)
                        queries[f"{channel_type}_{codes[service['service_id']]}_{date:%Y%m%d}"] = key
        # 1 日分は翌朝までを含み、隣の日と重なるのでイベント ID でまとめる
        events: dict[ServiceKey, dict[int, Event]] = {key: {} for key in queries.values()}
        for batch in itertools.batched(queries, BATCH):
            params = {"channels": ",".join(batch), "rectime": "", "rec4k": ""}
            async with session.get("/api/getEpgInfo/", params=params) as response:
                for query, programs in (await response.json()).items():
                    events[queries[query]].update((event.id, event) for event in map(_event, programs))
    return {key: list(found.values()) for key, found in events.items() if found}
