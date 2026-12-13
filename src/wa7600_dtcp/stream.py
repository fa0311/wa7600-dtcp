import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator

from pydtcpip import DeviceCredentials, DLNAError, DTCPClient

from wa7600_dtcp.channels import Channel
from wa7600_dtcp.psi import Program, PSIInjector, parse_pat

_LOGGER = logging.getLogger(__name__)

SYNC_BYTE = 0x47
# 188 バイトの TS パケットの前に 4 バイトのヘッダが付く
M2TS_PACKET_SIZE = 192
# PSI を足し直す間隔 (パケット数)
PSI_INTERVAL = 512
# データが来なくなってから切るまでの秒数
STALL_TIMEOUT = 20
# STB は直後の再接続を 404 で弾くので、少し待ってやり直す
RETRY_COUNT = 6
RETRY_INTERVAL = 5


class Remuxer:
    """M2TS を TS に直し、PSI を足す。"""

    def __init__(self, channel: Channel, on_program: Callable[[Program], None]) -> None:
        self._channel = channel
        self._on_program = on_program
        self._buffer = bytearray()
        self._injector: PSIInjector | None = None
        self._count = 0

    def feed(self, chunk: bytes) -> bytes:
        output = bytearray()
        for packet in self._packets(chunk):
            # 最初の PAT から TSID / サービス ID / PMT PID を取る
            if self._injector is None and (program := parse_pat(packet)) is not None:
                self._injector = PSIInjector(program, self._channel.type, self._channel.name)
                self._on_program(program)
                output += self._injector.packets()
            output += packet
            if self._injector is not None:
                self._count += 1
                if self._count % PSI_INTERVAL == 0:
                    output += self._injector.packets()
        return bytes(output)

    def _packets(self, chunk: bytes) -> Iterator[bytes]:
        buffer = self._buffer
        buffer += chunk
        while len(buffer) >= M2TS_PACKET_SIZE:
            if buffer[4] != SYNC_BYTE:
                # 同期バイトが 3 パケット続く位置をパケット境界とみなす
                offsets = [4 + M2TS_PACKET_SIZE * i for i in range(3)]
                start = next(
                    (
                        start
                        for start in range(len(buffer) - offsets[-1])
                        if all(buffer[start + offset] == SYNC_BYTE for offset in offsets)
                    ),
                    None,
                )
                if start is None:
                    del buffer[: -M2TS_PACKET_SIZE * 3]
                    return
                del buffer[:start]
            yield bytes(buffer[4:M2TS_PACKET_SIZE])
            del buffer[:M2TS_PACKET_SIZE]


async def stream(
    channel: Channel,
    credentials: DeviceCredentials,
    write: Callable[[bytes], Awaitable[None]],
    on_program: Callable[[Program], None] = lambda _: None,
) -> None:
    """復号した TS を write に渡し続ける。最初の PAT を読んだら on_program を呼ぶ。"""
    loop = asyncio.get_running_loop()
    remuxer = Remuxer(channel, on_program)
    has_received = False

    async with asyncio.timeout(STALL_TIMEOUT) as stall, DTCPClient(credentials, timeout=15) as client:

        async def on_data(chunk: bytes) -> None:
            nonlocal has_received
            has_received = True
            stall.reschedule(loop.time() + STALL_TIMEOUT)
            if packets := remuxer.feed(chunk):
                await write(packets)

        for attempt in range(RETRY_COUNT):
            stall.reschedule(loop.time() + STALL_TIMEOUT)
            try:
                await client.stream(channel.resource, on_data)
                return
            except DLNAError as error:
                if has_received or error.http_status not in (None, 404) or attempt == RETRY_COUNT - 1:
                    raise
                _LOGGER.info("%s に接続できません。%d 秒後にやり直します: %s", channel.name, RETRY_INTERVAL, error)
                await asyncio.sleep(RETRY_INTERVAL)
