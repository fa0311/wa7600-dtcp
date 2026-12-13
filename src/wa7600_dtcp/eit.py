"""番組表を EIT[schedule] にして、EDCB が EpgData として読める TS にする。"""

import struct
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from fastcrc import crc32

from wa7600_dtcp.psi import NIT_PID, PAT_PID, arib, packetize, section

EIT_PID = 0x12
TOT_PID = 0x14
SCHEDULE = 0x50
SEGMENT = timedelta(hours=3)
# 載せる日数。1 テーブルは 4 日分
DAYS = 8
SEGMENTS_PER_TABLE = 32
SEGMENTS = DAYS * 8
SECTIONS_PER_SEGMENT = 8
EVENTS_SIZE = 4096 - 18
MJD_EPOCH = date(1858, 11, 17).toordinal()


@dataclass(frozen=True)
class Event:
    id: int
    start: datetime
    duration: timedelta
    title: str
    text: str
    genre: int | None


def _bcd(*values: int) -> bytes:
    return bytes(value // 10 << 4 | value % 10 for value in values)


def _moment(moment: datetime) -> bytes:
    return struct.pack(">H", moment.toordinal() - MJD_EPOCH) + _bcd(moment.hour, moment.minute, moment.second)


def _event(event: Event) -> bytes:
    # 番組名は全角 40 字、番組記述は全角 80 字まで
    title = arib(event.title)[:80]
    text = arib(event.text)[:160]
    descriptors = bytes([0x4D, 5 + len(title) + len(text)]) + b"jpn" + bytes([len(title)]) + title
    descriptors += bytes([len(text)]) + text
    if event.genre is not None:
        descriptors += bytes([0x54, 2, event.genre, 0xFF])
    minutes, seconds = divmod(int(event.duration.total_seconds()), 60)
    duration = _bcd(*divmod(minutes, 60), seconds)
    return (
        struct.pack(">H", event.id)
        + _moment(event.start)
        + duration
        + struct.pack(">H", len(descriptors))
        + descriptors
    )


def _sections(
    network_id: int, transport_stream_id: int, service_id: int, events: Iterable[Event], today: datetime
) -> Iterator[bytes]:
    # セグメント (3 時間) ごとの、セクションに分けたイベント。日をまたいで放送中の番組は最初のセグメントに入れる
    segments: dict[int, list[bytes]] = {}
    for event in sorted(events, key=lambda event: event.start):
        index = max((event.start - today) // SEGMENT, 0)
        if index >= SEGMENTS:
            continue
        encoded = _event(event)
        chunks = segments.setdefault(index, [b""])
        if len(chunks[-1]) + len(encoded) > EVENTS_SIZE:
            chunks.append(b"")
        chunks[-1] += encoded
    last_table = SCHEDULE + max(segments) // SEGMENTS_PER_TABLE
    for index, chunks in segments.items():
        table, segment = divmod(index, SEGMENTS_PER_TABLE)
        first = segment * SECTIONS_PER_SEGMENT
        last = max(
            other % SEGMENTS_PER_TABLE * SECTIONS_PER_SEGMENT + len(segments[other]) - 1
            for other in segments
            if other // SEGMENTS_PER_TABLE == table
        )
        for number, chunk in enumerate(chunks, first):
            body = struct.pack(">HHBB", transport_stream_id, network_id, first + len(chunks) - 1, last_table) + chunk
            yield section(SCHEDULE + table, service_id, body, number, last)


def _tot(now: datetime) -> bytes:
    head = struct.pack(">BH", 0x73, 0x7000 | 11) + _moment(now) + b"\xf0\x00"
    return head + crc32.mpeg_2(head).to_bytes(4)


def epg_data(network_id: int, transport_stream_id: int, services: dict[int, list[Event]], now: datetime) -> bytes:
    """1 つのトランスポートストリームの番組表を TS にする。services はサービス ID ごとの番組。"""
    # EDCB は PAT でストリームを切り替え、TOT の時刻で EIT を受け取った時刻を決める
    data = packetize(PAT_PID, section(0x00, transport_stream_id, struct.pack(">HH", 0, 0xE000 | NIT_PID)), 0)
    data += packetize(TOT_PID, _tot(now), 0)
    today = datetime.combine(now.date(), time())
    for service_id, events in services.items():
        for eit in _sections(network_id, transport_stream_id, service_id, events, today):
            data += packetize(EIT_PID, eit, len(data) // 188)
    return data
