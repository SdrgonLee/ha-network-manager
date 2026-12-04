"""SOCKS5 CONNECT broker bound to exactly one registered numeric endpoint."""

import asyncio
from contextlib import suppress
from ipaddress import ip_address
import socket

from policy import Device, parse_address


async def socks_destination(reader, writer):
    version, count = await reader.readexactly(2)
    if version != 5 or 0 not in await reader.readexactly(count):
        writer.write(b"\x05\xff")
        return None
    writer.write(b"\x05\x00")
    await writer.drain()
    version, command, reserved, kind = await reader.readexactly(4)
    if (version, command, reserved) != (5, 1, 0):
        return None
    if kind == 3:
        length = (await reader.readexactly(1))[0]
        host = (await reader.readexactly(length)).decode("ascii")
        # Chromium sends IP literals in the domain field.
        try:
            address = parse_address(host.removeprefix("[").removesuffix("]"))
        except ValueError:
            address = None
    elif kind in (1, 4):
        address = ip_address(await reader.readexactly(4 if kind == 1 else 16))
    else:
        return None
    return address, int.from_bytes(await reader.readexactly(2), "big")


async def copy_stream(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def proxy_connection(reader, writer, device: Device):
    upstream_writer = None
    transfers = []
    try:
        destination = await asyncio.wait_for(socks_destination(reader, writer), 5)
        if destination != (device.address, device.port):
            writer.write(b"\x05\x02\x00\x01" + bytes(6))
            await writer.drain()
            return
        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(
                    str(device.address), device.port,
                    family=socket.AF_INET if device.address.version == 4 else socket.AF_INET6,
                    flags=socket.AI_NUMERICHOST,
                ), 8,
            )
        except (OSError, TimeoutError):
            writer.write(b"\x05\x05\x00\x01" + bytes(6))
            await writer.drain()
            return
        writer.write(b"\x05\x00\x00\x01" + bytes(6))
        await writer.drain()
        transfers = [
            asyncio.create_task(copy_stream(reader, upstream_writer)),
            asyncio.create_task(copy_stream(upstream_reader, writer)),
        ]
        await asyncio.gather(*transfers)
    except (OSError, TimeoutError, asyncio.IncompleteReadError, UnicodeError):
        pass
    finally:
        for task in transfers:
            task.cancel()
        writer.close()
        if upstream_writer:
            upstream_writer.close()
        await asyncio.gather(*transfers, return_exceptions=True)
        for stream in (writer, upstream_writer):
            if stream:
                with suppress(OSError):
                    try:
                        await asyncio.wait_for(stream.wait_closed(), 1)
                    except TimeoutError:
                        stream.transport.abort()
