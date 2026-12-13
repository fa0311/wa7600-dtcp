import asyncio
import contextlib
import logging
import sys

import typer
import yaml

from wa7600_dtcp.channels import list_channels
from wa7600_dtcp.epg import run as run_epg
from wa7600_dtcp.server import serve as run_server
from wa7600_dtcp.settings import EpgSettings, Settings
from wa7600_dtcp.stream import stream

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def main() -> None:
    """HUMAX WA-7600 の DTCP-IP 配信を Mirakurun のチューナーにする。"""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)


@app.command()
def channels() -> None:
    """Mirakurun の channels.yml の断片を出す。"""
    found = asyncio.run(list_channels(Settings().host))
    entries = [{"name": channel.name, "type": channel.type, "channel": channel.id} for channel in found]
    yaml.safe_dump(entries, sys.stdout, allow_unicode=True, sort_keys=False)


@app.command()
def rec(channel: str) -> None:
    """復号した TS を標準出力に出す。"""
    settings = Settings()

    async def write(data: bytes) -> None:
        sys.stdout.buffer.write(data)

    async def run() -> None:
        found = {item.id: item for item in await list_channels(settings.host)}
        if channel not in found:
            raise typer.BadParameter(f"STB に無いチャンネルです: {channel}")
        await stream(found[channel], settings.load_credentials(), write)

    with contextlib.suppress(BrokenPipeError):
        asyncio.run(run())


@app.command()
def serve() -> None:
    """復号した TS を HTTP で配信する。"""
    run_server(Settings())


@app.command()
def epg() -> None:
    """J:COM の番組表サイトの番組表を EDCB に入れ続ける。"""
    asyncio.run(run_epg(EpgSettings()))


if __name__ == "__main__":
    app()
