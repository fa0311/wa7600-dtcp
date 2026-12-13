"""STB のストリームは PAT と PMT しか持たないため、Mirakurun がサービスを認識できるよう最低限の PSI を足す。"""

import struct
import unicodedata
from dataclasses import dataclass

from fastcrc import crc32

from wa7600_dtcp.channels import ChannelType

PAT_PID = 0x00
NIT_PID = 0x10
SDT_PID = 0x11
# BS は実際の値。地上波は放送局ごとに違い、同じ値にすると既存の地上波チューナーのサービスと重なるので仮の値にする
# ＣＡＴＶ はケーブルテレビのリマックスの値で、STB からは確かめられない
NETWORK_IDS: dict[ChannelType, int] = {"GR": 0x0001, "BS": 0x0004, "CS": 0xFFFE}
PROVIDER = b"WA-7600"
_FULLWIDTH = {0x20: 0x3000} | {code: code + 0xFEE0 for code in range(0x21, 0x7F)}
# Windows 系の符号位置で来る記号を JIS X 0208 の符号位置に寄せる
_JIS_X_0208 = str.maketrans("－～∥￠￡￢", "−〜‖¢£¬")


@dataclass(frozen=True)
class Program:
    transport_stream_id: int
    service_id: int
    pmt_pid: int


def parse_pat(packet: bytes) -> Program | None:
    """PAT の先頭パケットなら最初のサービスを返す。"""
    if not packet[1] & 0x40 or (packet[1] & 0x1F) << 8 | packet[2] != PAT_PID:
        return None
    section = packet[5:]
    end = 3 + ((section[1] & 0x0F) << 8 | section[2])
    if section[0] != 0x00 or not 12 <= end <= len(section):
        return None
    transport_stream_id = int.from_bytes(section[3:5])
    for service_id, pid in struct.iter_unpack(">HH", section[8 : end - 4]):
        if service_id:
            return Program(transport_stream_id, service_id, pid & 0x1FFF)
    return None


def _section(table_id: int, extension: int, body: bytes) -> bytes:
    payload = struct.pack(">HBBB", extension, 0xC1, 0, 0) + body
    section = struct.pack(">BH", table_id, 0xB000 | len(payload) + 4) + payload
    return section + crc32.mpeg_2(section).to_bytes(4)


def _packet(pid: int, section: bytes, counter: int) -> bytes:
    header = struct.pack(">BHB", 0x47, 0x4000 | pid, 0x10 | counter)
    return header + (b"\x00" + section).ljust(184, b"\xff")


def _arib(text: str) -> bytes:
    """ARIB の既定の状態 (漢字集合) で読めるよう、全角に揃えて JIS X 0208 にする。"""
    text = unicodedata.normalize("NFKC", text).translate(_FULLWIDTH).translate(_JIS_X_0208)
    encoded = (char.encode("euc_jp", errors="ignore") for char in text)
    return bytes(byte & 0x7F for char in encoded if len(char) == 2 for byte in char)


class PSIInjector:
    """PAT / NIT / SDT のパケットを作る。"""

    def __init__(self, program: Program, type: ChannelType, name: str) -> None:
        network_id = NETWORK_IDS[type]
        pat = struct.pack(">HHHH", 0, 0xE000 | NIT_PID, program.service_id, 0xE000 | program.pmt_pid)
        service_name = _arib(name)
        descriptor = (
            bytes([0x48, 3 + len(PROVIDER) + len(service_name), 0x01, len(PROVIDER)])
            + PROVIDER
            + bytes([len(service_name)])
            + service_name
        )
        service = struct.pack(">HBH", program.service_id, 0xFC, 0x8000 | len(descriptor)) + descriptor
        self._sections = {
            PAT_PID: _section(0x00, program.transport_stream_id, pat),
            NIT_PID: _section(0x40, network_id, bytes(4)),
            SDT_PID: _section(0x42, program.transport_stream_id, struct.pack(">HB", network_id, 0xFF) + service),
        }
        self._counter = 0

    def packets(self) -> bytes:
        packets = b"".join(_packet(pid, section, self._counter) for pid, section in self._sections.items())
        self._counter = (self._counter + 1) & 0x0F
        return packets
