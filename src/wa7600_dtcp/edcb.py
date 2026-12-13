import asyncio
import struct

RELOAD_EPG = 2
SUCCESS = 1


async def reload_epg(host: str, port: int) -> None:
    """EpgTimerSrv に EpgData を読み直させる。"""
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(struct.pack("<II", RELOAD_EPG, 0))
        await writer.drain()
        result, _ = struct.unpack("<II", await reader.readexactly(8))
    finally:
        writer.close()
        await writer.wait_closed()
    if result != SUCCESS:
        raise RuntimeError(f"EDCB が番組表の再読み込みを受け付けませんでした: {result}")
