import io
import os
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageOps

import printer
from app import create_app, get_db


@pytest.fixture()
def app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "DATABASE": tmp_path / "inventory.sqlite",
            "UPLOAD_FOLDER": tmp_path / "photos",
            "QR_FOLDER": tmp_path / "qr",
        }
    )
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


def create_bin(client, name="Garage"):
    return client.post("/bins/new", data={"name": name, "description": "Tools"})


def test_creating_bin_generates_qr_code(client, app):
    response = create_bin(client)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/bins/1")
    with app.app_context():
        assert get_db().execute("SELECT qr_code_path FROM bins").fetchone()[0] == "qr/bin-1.png"
    assert (Path(app.config["QR_FOLDER"]) / "bin-1.png").exists()


def test_primary_views_return_fragments_for_htmx(client):
    create_bin(client)
    headers = {"HX-Request": "true"}

    bin_response = client.get("/bins/1", headers=headers)
    assert b'<section class="bin-header">' in bin_response.data
    assert b"<!doctype html>" not in bin_response.data

    create_response = client.get("/bins/new", headers=headers)
    assert b'<section id="create-bin">' in create_response.data
    assert b"<!doctype html>" not in create_response.data

    scan_response = client.get("/scan", headers=headers)
    assert b'<section id="scan-bin">' in scan_response.data
    assert b'id="scan-input"' in scan_response.data
    assert b"jsQR.min.js" in scan_response.data
    assert b"<!doctype html>" not in scan_response.data


def test_item_lifecycle_and_search(client):
    create_bin(client)
    response = client.post(
        "/bins/1/items",
        data={"name": "Hammer", "description": "Claw hammer", "quantity": "2"},
    )
    assert b"Hammer" in response.data
    response = client.post(
        "/items/1/edit",
        data={"name": "Mallet", "description": "Rubber", "quantity": "3"},
    )
    assert b"Mallet" in response.data
    assert b"Garage" in client.get("/search?q=Mallet").data
    assert b"No items in this bin" in client.post("/items/1/delete").data


def test_photo_upload_and_validation(client, app):
    create_bin(client)
    image = io.BytesIO()
    Image.new("RGB", (3000, 1000), "red").save(image, format="PNG")
    image.seek(0)
    response = client.post(
        "/bins/1/items",
        data={"name": "Tape", "photo": (image, "tape.png", "image/png")},
    )
    assert response.status_code == 200
    photos = list(Path(app.config["UPLOAD_FOLDER"]).iterdir())
    assert len(photos) == 1
    assert photos[0].suffix == ".jpg"
    with Image.open(photos[0]) as converted:
        assert converted.size == (2048, 683)
    edit_response = client.get("/items/1/edit")
    assert b'id="edit-photo-preview"' in edit_response.data
    assert b"photo_upload.js" in edit_response.data
    response = client.post(
        "/bins/1/items",
        data={"name": "Bad", "photo": (io.BytesIO(b"bad"), "bad.exe")},
    )
    assert response.status_code == 400


def test_not_found_and_missing_printer(client, monkeypatch):
    assert client.get("/bins/99").status_code == 404
    create_bin(client)
    client.post(
        "/settings/printer",
        data={"label_stock": "50x30", "font_size": "10", "qr_size": "80"},
    )

    async def discover(_address):
        raise RuntimeError("No Niimbot printer was advertising.")

    monkeypatch.setattr(printer, "discover_niimbot", discover)
    response = client.post("/bins/1/print_combined")
    assert response.status_code == 502
    assert b"No Niimbot printer was advertising" in response.data


def test_niimbot_print_uses_production_ble_path(client, app, monkeypatch):
    create_bin(client)
    client.post(
        "/settings/printer",
        data={"label_stock": "50x80", "font_size": "18", "qr_size": "180"},
    )

    class Characteristic:
        uuid = printer.NIIMBOT_CHARACTERISTIC_UUID
        properties = ["write-without-response", "notify"]

    class Services:
        def get_characteristic(self, uuid):
            if uuid.lower() == Characteristic.uuid:
                return Characteristic()
            return None

        def __iter__(self):
            return iter(())

    class Device:
        name = "B1 Pro-test"
        address = "12:34:56:78:9A:BC"

    writes = []
    response_types = {
        0x21: 0x31,
        0x23: 0x33,
        0x01: 0x02,
        0x03: 0x04,
        0x13: 0x14,
        0xE3: 0xE4,
        0xA3: 0xB3,
        0xF3: 0xF4,
    }

    class Client:
        def __init__(self, device, timeout):
            assert device is Device
            self.services = Services()
            self._notification_handler = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def start_notify(self, characteristic, handler):
            assert characteristic == Characteristic.uuid
            self._notification_handler = handler

        async def write_gatt_char(self, characteristic, data, response):
            assert characteristic == Characteristic.uuid
            assert response is False
            writes.append(bytes(data))
            command = data[3] if data[:1] == b"\x03" else data[2]
            if command in response_types:
                payload = (
                    b"\x00\x01" + bytes(8)
                    if command == 0xA3
                    else b"\x01"
                )
                self._notification_handler(
                    characteristic, printer.build_packet(response_types[command], payload)
                )

    async def discover(address):
        assert address == "12:34:56:78:9A:BC"
        return Device

    monkeypatch.setattr(printer, "discover_niimbot", discover)
    monkeypatch.setattr(printer, "BleakClient", Client)
    app.config.update(
        PRINTER_ADDRESS=Device.address,
        PRINTER_CHARACTERISTIC=Characteristic.uuid,
    )

    response = client.post("/bins/1/print_combined")

    assert response.status_code == 200
    assert response.data == b"Label print completed."
    assert any(packet[3] == 0xC1 for packet in writes if packet[:1] == b"\x03")
    assert (
        sum(
            packet[2] in {0x84, 0x85}
            for packet in writes
            if packet[:2] == b"\x55\x55"
        )
        < 200
    )
    start_packet = next(
        packet
        for packet in writes
        if packet[:2] == b"\x55\x55" and packet[2] == 0x01
    )
    assert start_packet[3] == 9
    row_packet = next(
        packet
        for packet in writes
        if packet[:2] == b"\x55\x55" and packet[2] == 0x85
    )
    assert len(row_packet[4:-3]) == 78
    assert int.from_bytes(row_packet[7:9], "little") >= 0
    assert any(packet[2] == 0xF3 for packet in writes if packet[:2] == b"\x55\x55")
    assert sum(packet[2] == 0xA3 for packet in writes) >= 1


@pytest.mark.skipif(
    not os.environ.get("BINORG_LIVE_PRINTER_TEST"),
    reason="BINORG_LIVE_PRINTER_TEST is not enabled",
)
def test_live_niimbot_print_uses_production_path(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "DATABASE": tmp_path / "inventory.sqlite",
            "UPLOAD_FOLDER": tmp_path / "photos",
            "QR_FOLDER": tmp_path / "qr",
            "PRINTER_ADDRESS": os.environ.get("BINORG_LIVE_PRINTER_ADDRESS", ""),
        }
    )
    client = app.test_client()
    assert create_bin(client, "Binorg live printer test").status_code == 302
    client.post(
        "/settings/printer",
        data={"label_stock": "50x30", "font_size": "10", "qr_size": "80"},
    )
    response = client.post("/bins/1/print_combined")
    assert response.status_code in {200, 202}, response.data.decode()


def test_thermal_print_button_exposes_request_status(client):
    create_bin(client)
    response = client.get("/bins/1")
    assert b"data-print-button" in response.data
    assert b'role="status"' in response.data
    assert b"print_status.js" in response.data
    assert b"/bins/1/label-preview.png" in response.data
    assert b"Niimbot preview" in response.data
    assert b"48 mm wide" in response.data
    assert b'"timeout": 45000' in response.data


def test_label_preview_matches_configured_printer(client, app):
    create_bin(client)
    response = client.get("/bins/1/label-preview.png")
    assert response.status_code == 200
    with Image.open(io.BytesIO(response.data)) as preview:
        assert preview.size[0] == 567
        assert preview.size[1] > 180
        if preview.mode == "RGB":
            assert not any(
                preview.getpixel((x, y)) == (255, 0, 0)
                for y in range(preview.height)
                for x in range(preview.width)
            )

    app.config["PRINTER_TYPE"] = "zpl"
    response = client.get("/bins/1/label-preview.png")
    with Image.open(io.BytesIO(response.data)) as preview:
        assert preview.size == (406, 600)
    print_response = client.get("/bins/1/print")
    assert b"ZPL" in print_response.data
    assert b"50.8 mm wide" in print_response.data
    assert b"Print labels" in print_response.data
    assert b"/bins/1/label-preview.png" in print_response.data


def test_label_style_is_saved_and_used_for_preview_and_print(client, app, monkeypatch):
    create_bin(client, "A longer bin name")
    small = client.get(
        "/bins/1/label-preview.png"
        "?font_size=12&bold=0&qr_size=180&label_stock=50x80"
    )
    large = client.get(
        "/bins/1/label-preview.png"
        "?font_size=100&bold=1&qr_size=384&label_stock=50x80"
    )
    with Image.open(io.BytesIO(small.data)) as small_preview:
        with Image.open(io.BytesIO(large.data)) as large_preview:
            assert large_preview.size[1] > small_preview.size[1]
            assert large_preview.size[0] == 567

    invalid = client.post("/settings/printer", data={"font_size": "101", "qr_size": "180"})
    assert invalid.status_code == 400
    invalid_qr = client.post(
        "/settings/printer", data={"font_size": "36", "qr_size": "600"}
    )
    assert invalid_qr.status_code == 400
    saved = client.post(
        "/settings/printer",
        data={"font_size": "72", "bold": "1", "qr_size": "320", "flow": "up"},
    )
    assert saved.status_code == 200
    assert b"72 px text, bold, 320 px QR code" in saved.data
    assert (
        b"/bins/1/label-preview.png?"
        b"font_size=72&amp;bold=1&amp;qr_size=320&amp;label_stock=50x30"
        b"&amp;model=b1-pro&amp;boundary=1&amp;flow=up"
        in saved.data
    )
    with app.app_context():
        rows = dict(
            get_db()
            .execute(
                """SELECT key, value FROM app_settings
                   WHERE key IN ('label_font_size', 'label_bold', 'label_qr_size')"""
            )
            .fetchall()
        )
        assert rows == {
            "label_font_size": "72",
            "label_bold": "1",
            "label_qr_size": "320",
        }

    captured = {}

    async def print_label(
        _address,
        _characteristic,
        _qr_path,
        _name,
        _description,
        font_size,
        bold,
        qr_size,
        label_stock,
        model,
        flow,
    ):
        captured.update(
            font_size=font_size,
            bold=bold,
            qr_size=qr_size,
            stock=label_stock.key,
            model=model.key,
            flow=flow,
        )
        return True

    monkeypatch.setattr("app.print_bin_label", print_label)
    assert client.post("/bins/1/print_combined").status_code == 200
    assert captured == {
        "font_size": 72,
        "bold": True,
        "qr_size": 320,
        "stock": "50x30",
        "model": "b1-pro",
        "flow": "up",
    }


@pytest.mark.parametrize("flow", ["down", "right", "up", "left"])
@pytest.mark.parametrize("font_size", [18, 100])
def test_label_flow_places_text_around_qr(tmp_path, flow, font_size):
    qr_path = tmp_path / "qr.png"
    Image.new("1", (80, 80), 0).save(qr_path)
    image = printer.generate_label_image(
        qr_path, "Storage", "Tools", font_size=font_size, qr_size=80, width_px=300, flow=flow
    )
    if flow == "down":
        qr_x, qr_y = 110, 16
    elif flow == "up":
        qr_x, qr_y = 110, image.height - 96
    else:
        qr_x = 204 if flow == "right" else 16
        qr_y = (image.height - 80) // 2
    assert image.crop((qr_x, qr_y, qr_x + 80, qr_y + 80)).getextrema() == (0, 0)
    text_only = image.copy()
    text_only.paste(1, (qr_x, qr_y, qr_x + 80, qr_y + 80))
    bounds = ImageOps.invert(text_only.convert("L")).getbbox()
    assert bounds is not None
    if flow == "down":
        assert bounds[1] >= qr_y + 80
    elif flow == "up":
        assert bounds[3] <= qr_y
    elif flow == "right":
        assert bounds[2] <= qr_x
    else:
        assert bounds[0] >= qr_x + 80


def test_label_flow_settings_preview_and_cups_print(client, app, monkeypatch, tmp_path):
    app.static_folder = str(tmp_path)
    create_bin(client)
    app.config.update(PRINTER_TYPE="cups", PRINTER_CUPS_QUEUE="test")
    saved = client.post(
        "/settings/printer",
        data={"font_size": "18", "qr_size": "180", "flow": "right"},
    )
    assert saved.status_code == 200
    assert b'value="right"' in saved.data
    assert b'name="flow"' in saved.data
    with app.app_context():
        assert get_db().execute(
            "SELECT value FROM app_settings WHERE key = 'label_flow'"
        ).fetchone()[0] == "right"

    preview = client.get("/bins/1/label-preview.png")
    changed = client.get("/bins/1/label-preview.png?flow=left")
    with Image.open(io.BytesIO(preview.data)) as saved_image:
        with Image.open(io.BytesIO(changed.data)) as changed_image:
            assert ImageChops.difference(
                saved_image.convert("L"), changed_image.convert("L")
            ).getbbox() is not None
        expected = saved_image.copy()
    printed = []

    def run_lp(command, **_kwargs):
        with Image.open(command[-1]) as image:
            printed.append(image.copy())

    monkeypatch.setattr(printer.subprocess, "run", run_lp)
    assert client.post("/bins/1/print_combined").status_code == 200
    assert ImageChops.difference(expected.convert("L"), printed[0].convert("L")).getbbox() is None

    invalid = client.post(
        "/settings/printer", data={"font_size": "18", "qr_size": "180", "flow": "diagonal"}
    )
    assert invalid.status_code == 400
    assert client.get("/bins/1/label-preview.png?flow=diagonal").status_code == 400
    too_wide = client.get("/bins/1/label-preview.png?flow=right&qr_size=352")
    assert too_wide.status_code == 400
    assert b"Not enough room" in too_wide.data
    assert client.post(
        "/settings/printer", data={"font_size": "18", "qr_size": "352", "flow": "right"}
    ).status_code == 200
    blocked = client.post("/bins/1/print_combined")
    assert blocked.status_code == 409
    assert b"Not enough room" in blocked.data


def test_unconfirmed_niimbot_completion_is_not_reported_as_failure(client, monkeypatch):
    create_bin(client)

    async def print_label(*_args):
        return False

    monkeypatch.setattr("app.print_bin_label", print_label)
    response = client.post("/bins/1/print_combined")

    assert response.status_code == 202
    assert response.data == b"Label data was sent, but the printer did not confirm completion."


def test_niimbot_label_stock_marks_boundary_and_blocks_print(client, app):
    create_bin(client, "Oversized label")
    saved = client.post(
        "/settings/printer",
        data={
            "label_stock": "50x30",
            "font_size": "57",
            "bold": "1",
            "qr_size": "247",
        },
    )
    assert saved.status_code == 200
    assert b"on 50 x 30 mm" in saved.data

    preview = client.get("/bins/1/label-preview.png?boundary=1")
    with Image.open(io.BytesIO(preview.data)) as image:
        assert image.size[0] == 567
        assert image.size[1] > 354
        assert any(image.getpixel((x, 353)) != (255, 255, 255) for x in range(567))
        assert all(
            any(image.getpixel((x, y)) == (255, 0, 0) for x in range(567))
            for y in range(351, 354)
        )

    blocked = client.post("/bins/1/print_combined")
    assert blocked.status_code == 409
    assert b"only 30 mm long" in blocked.data

    with app.app_context():
        stock = get_db().execute(
            "SELECT value FROM app_settings WHERE key = 'niimbot_label_stock'"
        ).fetchone()
        assert stock["value"] == "50x30"


def test_niimbot_row_encoder_compresses_blank_and_repeated_rows():
        image = Image.new("1", (16, 210), 1)
        image.paste(0, (0, 20, 8, 40))
        image.paste(0, (0, 100, 8, 120))
        packets = printer.encode_image_rows(image)

        assert packets[:3] == [
            (0x84, b"\x00\x00\x14"),
            (0x85, b"\x00\x14\x00\x08\x00\x14" + b"\xff\x00"),
            (0x84, b"\x00\x28\x3c"),
        ]
        assert sum(payload[-1] if command == 0x84 else payload[5] for command, payload in packets) == 210


def test_niimbot_settings_reject_unknown_stock_and_use_narrow_width(client):
    create_bin(client)
    invalid = client.post(
        "/settings/printer",
        data={
            "label_stock": "99x99",
            "font_size": "18",
            "qr_size": "180",
        },
    )
    assert invalid.status_code == 400
    assert b"Choose a supported Niimbot label stock" in invalid.data

    saved = client.post(
        "/settings/printer",
        data={
            "label_stock": "40x30",
            "font_size": "18",
            "qr_size": "180",
        },
    )
    assert saved.status_code == 200
    with Image.open(
        io.BytesIO(client.get("/bins/1/label-preview.png?boundary=1").data)
    ) as image:
        assert image.size == (472, 354)
        assert any(image.getpixel((x, 353)) == (255, 0, 0) for x in range(472))


def test_zpl_print_sends_preview_raster(client, app, monkeypatch):
    create_bin(client)
    sent = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def sendall(self, data):
            sent.append(data)

    monkeypatch.setattr(
        printer.socket,
        "create_connection",
        lambda endpoint, timeout: Connection(),
    )
    app.config.update(PRINTER_TYPE="zpl", PRINTER_ZPL_HOST="printer.local")
    assert client.post(
        "/settings/printer", data={"font_size": "18", "qr_size": "180", "flow": "left"}
    ).status_code == 200
    preview = client.get("/bins/1/label-preview.png")
    with Image.open(io.BytesIO(preview.data)) as image:
        expected_raster = printer.convert_image_to_raster(image).hex().upper().encode()

    response = client.post("/bins/1/print_combined")

    assert response.data == b"Label data sent to the ZPL printer."
    assert len(sent) == 1
    zpl = sent[0]
    assert b"^PW406^LL600" in zpl
    assert b"^GFA,30600,30600,51," in zpl
    assert expected_raster in zpl
    assert zpl.startswith(b"^XA")
    assert zpl.endswith(b"^XZ")


def test_add_item_flow_selects_existing_or_new_bin(client):
    create_bin(client)
    response = client.get("/items/new")
    assert b"Add an item" in response.data
    assert b"Scan a bin" in response.data
    assert b"Create a new bin" in response.data
    assert b"Garage" in response.data

    response = client.get("/bins/1/items/new")
    assert b"Add an item to Garage" in response.data
    assert b'id="voice-name"' in response.data
    assert b'capture="environment"' in response.data


def test_create_bin_can_continue_to_add_item(client):
    response = client.post(
        "/bins/new",
        data={"name": "Pantry", "description": "Dry goods", "continue": "add-item"},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/bins/1/items/new")


def test_optional_authentication(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "AUTH_PASSWORD": "secret",
            "DATABASE": tmp_path / "inventory.sqlite",
            "UPLOAD_FOLDER": tmp_path / "photos",
            "QR_FOLDER": tmp_path / "qr",
        }
    )
    client = app.test_client()
    assert client.get("/").status_code == 302
    assert b'class="console-nav"' in client.get("/login").data
    assert client.post("/login", data={"password": "wrong"}).status_code == 200
    assert b"Incorrect password" in client.post(
        "/login", data={"password": "wrong"}
    ).data
    assert client.post("/login", data={"password": "secret"}).status_code == 302
    response = client.get("/")
    assert response.status_code == 200
    assert b'class="console-nav authenticated"' in response.data


def test_csrf_rejects_mutating_requests_when_enabled(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "CSRF_ENABLED": True,
            "DATABASE": tmp_path / "inventory.sqlite",
            "UPLOAD_FOLDER": tmp_path / "photos",
            "QR_FOLDER": tmp_path / "qr",
        }
    )
    client = app.test_client()
    assert client.post("/bins/new", data={"name": "Pantry"}).status_code == 400


def test_quantity_controls_and_printer_settings(client):
    create_bin(client)
    client.post(
        "/bins/1/items",
        data={"name": "Hammer", "quantity": "2"},
    )
    response = client.post("/items/1/quantity", data={"delta": "-1"})
    assert b"Quantity: 1" in response.data
    response = client.post("/items/1/quantity", data={"delta": "1"})
    assert b"Quantity: 2" in response.data

    response = client.get("/settings/printer")
    assert b"Printer settings" in response.data
    assert b"nimot" in response.data
    assert b"red dotted line" in response.data
    assert b"red dotted line is the label end" in response.data
    assert b"name=\"niimbot_model\"" in response.data
    assert b"B1 Pro (300 dpi)" in response.data
    assert b"B1 / B1 SE (203 dpi)" in response.data
    assert b'name="font_size"' in response.data
    assert b'name="bold"' in response.data
    assert b'name="qr_size"' in response.data
    assert b'name="label_stock"' in response.data
    assert b"50 x 30 mm" in response.data
    assert b"40 x 30 mm" in response.data
    assert b'max="100"' in response.data
    assert b'max="535"' in response.data
    assert b'id="settings-label-preview"' in response.data
    content = response.data.decode()
    assert content.index('name="qr_size"') < content.index('id="settings-label-preview"')
    assert content.index('id="settings-label-preview"') < content.index('name="bold"')
    assert content.index('name="bold"') < content.index('name="font_size"')
    assert content.index('name="font_size"') < content.index("Save label settings")
