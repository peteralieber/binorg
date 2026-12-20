"""Niimbot-compatible raster label generation and printer transports."""

import asyncio
import logging
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

NIIMBOT_SERVICE_UUID = "e7810a71-73ae-499d-8c15-faa9aef0c3f2"
NIIMBOT_CHARACTERISTIC_UUID = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"
DEFAULT_LABEL_FONT_SIZE = 18
MIN_LABEL_FONT_SIZE = 10
MAX_LABEL_FONT_SIZE = 100
DEFAULT_LABEL_QR_SIZE = 180
MIN_LABEL_QR_SIZE = 80
DEFAULT_LABEL_FLOW = "down"
LABEL_FLOWS = ("down", "right", "up", "left")
DEFAULT_NIIMBOT_LABEL_STOCK = "50x30"
DEFAULT_NIIMBOT_MODEL = "b1-pro"
_resolved_niimbot_addresses: dict[str, str] = {}


class LabelDoesNotFitError(ValueError):
    """Raised when rendered content exceeds the selected label stock."""


@dataclass(frozen=True)
class LabelProfile:
    printer_type: str
    name: str
    width_mm: float
    width_px: int
    max_qr_size: int
    description: str


@dataclass(frozen=True)
class LabelStock:
    key: str
    name: str
    width_mm: float
    length_mm: float
    notes: str = ""

    @property
    def printable_width_mm(self) -> float:
        return min(self.width_mm, 48)

    def width_px(self, model: "NiimbotPrinterModel") -> int:
        return round(self.printable_width_mm * model.dots_per_mm)

    def height_px(self, model: "NiimbotPrinterModel") -> int:
        return round(self.length_mm * model.dots_per_mm)


@dataclass(frozen=True)
class NiimbotPrinterModel:
    key: str
    name: str
    dpi: int
    raster_width_px: int

    @property
    def dots_per_mm(self) -> float:
        return self.dpi / 25.4


NIIMBOT_PRINTER_MODELS = {
    model.key: model
    for model in (
        NiimbotPrinterModel("b1", "B1 / B1 SE (203 dpi)", 203, 384),
        NiimbotPrinterModel("b1-pro", "B1 Pro (300 dpi)", 300, 576),
    )
}


NIIMBOT_LABEL_STOCKS = {
    stock.key: stock
    for stock in (
        LabelStock("50x30", "50 x 30 mm", 50, 30),
        LabelStock("50x50", "50 x 50 mm round", 50, 50, "Round stock"),
        LabelStock("50x70", "50 x 70 mm", 50, 70),
        LabelStock("50x80", "50 x 80 mm", 50, 80),
        LabelStock("40x30", "40 x 30 mm", 40, 30),
        LabelStock("40x60", "40 x 60 mm", 40, 60),
        LabelStock("40x70", "40 x 70 mm", 40, 70),
        LabelStock("34x34", "34 x 34 mm", 34, 34),
        LabelStock("31x76", "31 x 76 mm price tag", 31, 76),
        LabelStock("25x75", "25 x 75 mm jewelry tag", 25, 75, "30 + 45 mm tag"),
        LabelStock("54x80", "54 x 80 mm photo paper", 54, 80),
    )
}


LABEL_PROFILES = {
    "nimot": LabelProfile(
        "nimot",
        "Niimbot",
        48,
        576,
        535,
        "DPI follows the selected Niimbot model",
    ),
    "cups": LabelProfile(
        "cups",
        "CUPS",
        62,
        384,
        384,
        "Rendered to the configured 62 mm CUPS stock",
    ),
    "zpl": LabelProfile(
        "zpl",
        "ZPL",
        50.8,
        406,
        384,
        "203 dpi ZPL label",
    ),
}


def generate_label_image(
    qr_path: Path,
    name: str,
    description: str,
    font_size: int = DEFAULT_LABEL_FONT_SIZE,
    bold: bool = False,
    qr_size: int = DEFAULT_LABEL_QR_SIZE,
    width_px: int = 384,
    flow: str = DEFAULT_LABEL_FLOW,
) -> Image.Image:
    if flow not in LABEL_FLOWS:
        raise ValueError("Choose a supported label flow direction.")
    width, padding = width_px, 16
    qr_size = max(MIN_LABEL_QR_SIZE, min(qr_size, width - padding * 2))
    with Image.open(qr_path) as qr_source:
        qr = qr_source.convert("1").resize((qr_size, qr_size))
    font = ImageFont.load_default(size=font_size)
    stroke_width = 1 if bold else 0
    horizontal = flow in {"left", "right"}
    text_width = width - padding * (3 if horizontal else 2) - (qr_size if horizontal else 0)
    if horizontal and any(part.strip() for part in (name, description)):
        widest_character = max(
            font.getlength(character)
            for character in name + description
            if not character.isspace()
        )
        if text_width < widest_character + stroke_width * 2:
            raise LabelDoesNotFitError(
                "Not enough room beside the QR code for text. Reduce the QR code or text size."
            )
    text = "\n".join(
        line
        for part in (name, description)
        if part
        for line in _wrap_text(part, font, text_width - (stroke_width * 2 if horizontal else 0))
    )
    canvas = Image.new("1", (width, 1), 1)
    text_box = ImageDraw.Draw(canvas).multiline_textbbox(
        (0, 0), text, font=font, align="center", stroke_width=stroke_width
    )
    text_height = text_box[3] - text_box[1]
    if horizontal:
        label = Image.new("1", (width, max(qr_size, text_height) + padding * 2), 1)
        qr_x = width - padding - qr_size if flow == "right" else padding
        text_x = padding if flow == "right" else padding * 2 + qr_size
        label.paste(qr, (qr_x, (label.height - qr_size) // 2))
        draw = ImageDraw.Draw(label)
        draw.multiline_text(
            (text_x + (text_width - (text_box[2] - text_box[0])) // 2 - text_box[0],
             (label.height - text_height) // 2 - text_box[1]),
            text,
            font=font,
            fill=0,
            align="center",
            stroke_width=stroke_width,
            stroke_fill=0,
        )
        return label
    label = Image.new("1", (width, qr_size + text_height + padding * 3), 1)
    draw = ImageDraw.Draw(label)
    qr_y = padding if flow == "down" else text_height + padding * 2
    text_y = qr_size + padding * 2 if flow == "down" else padding - text_box[1]
    label.paste(qr, ((width - qr.width) // 2, qr_y))
    draw.multiline_text(
        (width // 2, text_y),
        text,
        font=font,
        fill=0,
        anchor="ma",
        align="center",
        stroke_width=stroke_width,
        stroke_fill=0,
    )
    return label


def _wrap_text(text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    chunks: list[str] = []
    for word in words:
        if font.getlength(word) <= max_width:
            chunks.append(word)
            continue
        chunk = ""
        for character in word:
            candidate = f"{chunk}{character}"
            if chunk and font.getlength(candidate) > max_width:
                chunks.append(chunk)
                chunk = character
            else:
                chunk = candidate
        chunks.append(chunk)
    line = chunks[0]
    for word in chunks[1:]:
        candidate = f"{line} {word}"
        if font.getlength(candidate) <= max_width:
            line = candidate
        else:
            lines.append(line)
            line = word
    lines.append(line)
    return lines


def generate_zpl_label_image(
    qr_path: Path,
    name: str,
    description: str,
    font_size: int = DEFAULT_LABEL_FONT_SIZE,
    bold: bool = False,
    qr_size: int = DEFAULT_LABEL_QR_SIZE,
    flow: str = DEFAULT_LABEL_FLOW,
) -> Image.Image:
    label = Image.new("1", (406, 600), 1)
    content = generate_label_image(qr_path, name, description, font_size, bold, qr_size, flow=flow)
    label = Image.new("1", (406, max(600, content.height + 32)), 1)
    label.paste(content, (11, 16))
    return label


def generate_label_preview(
    printer_type: str,
    qr_path: Path,
    name: str,
    description: str,
    font_size: int = DEFAULT_LABEL_FONT_SIZE,
    bold: bool = False,
    qr_size: int = DEFAULT_LABEL_QR_SIZE,
    width_px: int = 384,
    max_height_px: int | None = None,
    show_boundary: bool = False,
    flow: str = DEFAULT_LABEL_FLOW,
) -> Image.Image:
    if printer_type in {"nimot", "cups"}:
        label = generate_label_image(
            qr_path,
            name,
            description,
            font_size,
            bold,
            qr_size,
            width_px,
            flow,
        )
        if printer_type == "nimot" and max_height_px is not None and show_boundary:
            label = label.convert("RGB")
            if label.height < max_height_px:
                bounded = Image.new("RGB", (label.width, max_height_px), "white")
                bounded.paste(label, (0, 0))
                label = bounded
            draw = ImageDraw.Draw(label)
            boundary_y = max_height_px - 1
            for x in range(0, label.width, 16):
                draw.rectangle(
                    (
                        x,
                        boundary_y - 2,
                        min(x + 9, label.width - 1),
                        boundary_y,
                    ),
                    fill="red",
                )
        return label
    if printer_type == "zpl":
        return generate_zpl_label_image(
            qr_path, name, description, font_size, bold, qr_size, flow
        )
    raise ValueError(f"Unknown printer type: {printer_type}.")


def convert_image_to_raster(image: Image.Image) -> bytes:
    image = image.convert("1")
    width, height = image.size
    raster = bytearray()
    pixels = image.load()
    row_size = (width + 7) // 8
    for y in range(height):
        for byte_index in range(row_size):
            byte = 0
            for bit in range(8):
                x = byte_index * 8 + bit
                if x < width and pixels[x, y] == 0:
                    byte |= 1 << (7 - bit)
            raster.append(byte)
    return bytes(raster)


def pad_label_to_printhead(
    image: Image.Image, model: NiimbotPrinterModel
) -> Image.Image:
    if image.width == model.raster_width_px:
        return image
    if image.width > model.raster_width_px:
        raise ValueError(
            f"Niimbot {model.name} printhead is {model.raster_width_px} pixels wide."
        )
    padded = Image.new("1", (model.raster_width_px, image.height), 1)
    padded.paste(image, ((model.raster_width_px - image.width) // 2, 0))
    return padded


def encode_image_rows(image: Image.Image) -> list[tuple[int, bytes]]:
    width, height = image.size
    row_size = (width + 7) // 8
    raster = convert_image_to_raster(image)
    packets: list[tuple[int, bytes]] = []
    run_row: bytes | None = None
    run_start = 0
    run_length = 0

    for row in range(height):
        row_data = raster[row * row_size : (row + 1) * row_size]
        if row_data == run_row and run_length < 200:
            run_length += 1
            continue
        if run_row is not None:
            packets.extend(
                _encode_row_run(run_start, run_row, run_length, row_size)
            )
        run_row = row_data
        run_start = row
        run_length = 1

    if run_row is not None:
        packets.extend(_encode_row_run(run_start, run_row, run_length, row_size))
    return packets


def _encode_row_run(
    row: int, row_data: bytes, repeat: int, row_size: int
) -> list[tuple[int, bytes]]:
    packets: list[tuple[int, bytes]] = []
    position = row
    while repeat > 0:
        chunk_repeat = min(repeat, 200)
        row_data = row_data[:row_size]
        if not any(row_data):
            packets.append((0x84, position.to_bytes(2, "big") + bytes((chunk_repeat,))))
        else:
            black_dots = sum(value.bit_count() for value in row_data)
            packets.append(
                (
                    0x85,
                    position.to_bytes(2, "big")
                    + b"\x00"
                    + black_dots.to_bytes(2, "little")
                    + bytes((chunk_repeat,))
                    + row_data,
                )
            )
        position += chunk_repeat
        repeat -= chunk_repeat
    return packets


def build_packet(command: int, payload: bytes = b"") -> bytes:
    checksum = command ^ len(payload)
    for value in payload:
        checksum ^= value
    return bytes((0x55, 0x55, command, len(payload))) + payload + bytes(
        (checksum, 0xAA, 0xAA)
    )


def _decode_notifications(data: bytes) -> list[tuple[int, bytes]]:
    packets: list[tuple[int, bytes]] = []
    buffer = bytearray(data)
    while len(buffer) >= 7:
        if buffer[:2] != b"\x55\x55":
            del buffer[0]
            continue
        packet_length = buffer[3] + 7
        if len(buffer) < packet_length:
            break
        packet = bytes(buffer[:packet_length])
        del buffer[:packet_length]
        packets.append((packet[2], packet[4:-3]))
    return packets


def _same_niimbot_device(configured: str, candidate: str) -> bool:
    configured_parts = configured.upper().split(":")
    candidate_parts = candidate.upper().split(":")
    return (
        len(configured_parts) == len(candidate_parts) == 6
        and configured_parts[:3] == candidate_parts[:3]
        and configured_parts[4:] == candidate_parts[4:]
    )


async def discover_niimbot(address: str, timeout: float = 5) -> BLEDevice:
    devices = await BleakScanner.discover(timeout=timeout)
    for device in devices:
        if device.address.upper() == address.upper():
            return device
    for device in devices:
        if address and _same_niimbot_device(address, device.address):
            return device
    named = [
        device
        for device in devices
        if device.name
        and (
            device.name.upper().startswith("NIIMBOT")
            or device.name.upper().startswith("B1")
            or device.name.upper().startswith("B21")
        )
    ]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        matches = ", ".join(device.name or device.address for device in named)
        raise RuntimeError(f"Multiple Niimbot printers found: {matches}. Configure the address.")
    if address:
        raise RuntimeError(
            f"Niimbot printer {address} was not advertising. Turn it on and keep it nearby."
        )
    raise RuntimeError(
        "No Niimbot printer was advertising. Turn it on and keep it nearby."
    )


def select_write_characteristic(client: BleakClient, configured: str) -> str:
    configured_characteristic = client.services.get_characteristic(configured)
    if configured_characteristic and "write" in configured_characteristic.properties:
        return configured_characteristic.uuid
    preferred_characteristic = client.services.get_characteristic(NIIMBOT_CHARACTERISTIC_UUID)
    if preferred_characteristic:
        return preferred_characteristic.uuid
    for service in client.services:
        for characteristic in service.characteristics:
            if (
                "write" in characteristic.properties
                or "write-without-response" in characteristic.properties
            ):
                if "notify" in characteristic.properties:
                    return characteristic.uuid
    raise RuntimeError("The Niimbot write characteristic was not found.")


async def _wait_for_packet(
    responses: asyncio.Queue[bytes], expected_type: int, timeout: float = 8
) -> bytes:
    buffer = bytearray()
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError(f"Niimbot did not acknowledge command 0x{expected_type - 1:02X}.")
        buffer.extend(await asyncio.wait_for(responses.get(), timeout=remaining))
        while len(buffer) >= 7:
            if buffer[:2] != b"\x55\x55":
                del buffer[0]
                continue
            packet_length = buffer[3] + 7
            if len(buffer) < packet_length:
                break
            packet = bytes(buffer[:packet_length])
            del buffer[:packet_length]
            if packet[2] == expected_type:
                return packet


async def _command(
    client: BleakClient,
    characteristic: str,
    responses: asyncio.Queue[bytes],
    command: int,
    payload: bytes = b"",
    response: int | None = None,
) -> bytes | None:
    await client.write_gatt_char(characteristic, build_packet(command, payload), response=False)
    if response is not None:
        return await _wait_for_packet(responses, response)
    return None


async def print_bin_label(
    address: str,
    characteristic: str,
    qr_path: Path,
    name: str,
    description: str,
    font_size: int = DEFAULT_LABEL_FONT_SIZE,
    bold: bool = False,
    qr_size: int = DEFAULT_LABEL_QR_SIZE,
    label_stock: LabelStock = NIIMBOT_LABEL_STOCKS[DEFAULT_NIIMBOT_LABEL_STOCK],
    model: NiimbotPrinterModel = NIIMBOT_PRINTER_MODELS[DEFAULT_NIIMBOT_MODEL],
    flow: str = DEFAULT_LABEL_FLOW,
) -> bool:
    image = generate_label_image(
        qr_path,
        name,
        description,
        font_size,
        bold,
        qr_size,
        label_stock.width_px(model),
        flow,
    )
    width, height = image.size
    if height > label_stock.height_px(model):
        raise LabelDoesNotFitError(
            f"Label is {image.height / model.dots_per_mm:.1f} mm long, but the selected "
            f"{label_stock.name} stock is only {label_stock.length_mm:g} mm long. "
            "Reduce the QR code or text size, or select a longer stock in Printer settings."
        )
    image = pad_label_to_printhead(image, model)
    row_packets = encode_image_rows(image)

    cache_key = address.upper() if address else "auto"
    cached_address = _resolved_niimbot_addresses.get(cache_key)
    if cached_address:
        logger.info("Using previously discovered Niimbot address %s", cached_address)
        target: BLEDevice | str = cached_address
    else:
        logger.info("Discovering Niimbot printer")
        device = await discover_niimbot(address)
        target = device
        _resolved_niimbot_addresses[cache_key] = device.address
    logger.info("Connecting to Niimbot printer %s", target)
    try:
        return await _print_niimbot_image(
            target, characteristic, image, row_packets, model
        )
    except Exception:
        _resolved_niimbot_addresses.pop(cache_key, None)
        raise


async def _print_niimbot_image(
    target: BLEDevice | str,
    characteristic: str,
    image: Image.Image,
    row_packets: list[tuple[int, bytes]],
    model: NiimbotPrinterModel,
) -> bool:
    width, height = image.size
    async with BleakClient(target, timeout=15) as client:
        write_characteristic = select_write_characteristic(client, characteristic)
        logger.info("Using Niimbot characteristic %s", write_characteristic)
        responses: asyncio.Queue[bytes] = asyncio.Queue()

        def receive_notification(_sender, data: bytes) -> None:
            responses.put_nowait(data)
            for command, payload in _decode_notifications(data):
                logger.debug(
                    "Niimbot notification command=0x%02X payload=%s",
                    command,
                    payload.hex(),
                )

        await client.start_notify(write_characteristic, receive_notification)
        connect_packet = b"\x03" + build_packet(0xC1, b"\x01")
        await client.write_gatt_char(write_characteristic, connect_packet, response=False)
        await asyncio.sleep(0.2)

        logger.info("Initializing Niimbot print job")
        await _command(client, write_characteristic, responses, 0x21, b"\x03", 0x31)
        await _command(client, write_characteristic, responses, 0x23, b"\x01", 0x33)
        print_start_payload = b"\x00\x01" + bytes(7) if model.key == "b1-pro" else b"\x01"
        await _command(
            client,
            write_characteristic,
            responses,
            0x01,
            print_start_payload,
            0x02,
        )
        if model.key == "b1-pro":
            await client.write_gatt_char(
                write_characteristic, build_packet(0xA3, b"\x01"), response=False
            )
            await asyncio.sleep(0.03)
        await _command(client, write_characteristic, responses, 0x03, b"\x01", 0x04)
        dimensions = (
            height.to_bytes(2, "big")
            + width.to_bytes(2, "big")
            + b"\x00\x01"
            + bytes(7)
        )
        await _command(client, write_characteristic, responses, 0x13, dimensions, 0x14)

        logger.info("Sending %s image rows to Niimbot printer", height)
        logger.info("Compressing image into %s Niimbot row packets", len(row_packets))
        for command, payload in row_packets:
            await client.write_gatt_char(
                write_characteristic, build_packet(command, payload), response=False
            )
            await asyncio.sleep(0.01)

        try:
            await _command(client, write_characteristic, responses, 0xE3, b"\x01", 0xE4)
        except TimeoutError:
            logger.warning("Niimbot did not acknowledge the end of image data")
        if model.key == "b1-pro":
            completed_pages = 0
            deadline = asyncio.get_running_loop().time() + 15
            while completed_pages < 1:
                status_packet = await _command(
                    client,
                    write_characteristic,
                    responses,
                    0xA3,
                    b"\x01",
                    response=0xB3,
                )
                assert status_packet is not None
                status_payload = status_packet[4:-3]
                if len(status_payload) >= 2:
                    completed_pages = int.from_bytes(status_payload[:2], "big")
                logger.info("Niimbot page completion count: %s", completed_pages)
                if completed_pages >= 1:
                    break
                if asyncio.get_running_loop().time() >= deadline:
                    raise TimeoutError(
                        "Niimbot did not finish printing the label in time."
                    )
                await asyncio.sleep(0.04)
        try:
            await _command(client, write_characteristic, responses, 0xF3, b"\x01", 0xF4)
        except TimeoutError:
            logger.warning("Niimbot did not confirm print completion after accepting the job")
            return False
        logger.info("Niimbot print job completed")
        return True


def print_via_cups(
    qr_path: Path,
    name: str,
    description: str,
    queue: str,
    font_size: int = DEFAULT_LABEL_FONT_SIZE,
    bold: bool = False,
    qr_size: int = DEFAULT_LABEL_QR_SIZE,
    flow: str = DEFAULT_LABEL_FLOW,
) -> None:
    image = generate_label_image(qr_path, name, description, font_size, bold, qr_size, flow=flow)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as temporary:
        image.save(temporary.name)
        temporary_path = temporary.name
    try:
        subprocess.run(
            ["lp", "-d", queue, "-o", "fit-to-page", "-o", "media=Custom.62x100mm", temporary_path],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
    finally:
        Path(temporary_path).unlink(missing_ok=True)


def print_via_zpl_network(
    host: str,
    port: int,
    qr_path: Path,
    name: str,
    description: str,
    font_size: int = DEFAULT_LABEL_FONT_SIZE,
    bold: bool = False,
    qr_size: int = DEFAULT_LABEL_QR_SIZE,
    flow: str = DEFAULT_LABEL_FLOW,
) -> None:
    image = generate_zpl_label_image(qr_path, name, description, font_size, bold, qr_size, flow)
    width, height = image.size
    row_size = (width + 7) // 8
    raster = convert_image_to_raster(image)
    hex_raster = raster.hex().upper()
    zpl = (
        "^XA"
        f"^PW{width}^LL{height}"
        "^FO0,0"
        f"^GFA,{len(raster)},{len(raster)},{row_size},{hex_raster}"
        "^FS"
        "^CI28"
    )
    zpl += "^XZ"
    with socket.create_connection((host, port), timeout=10) as connection:
        connection.sendall(zpl.encode("utf-8"))
