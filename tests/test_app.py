import io
from pathlib import Path

import pytest
from PIL import Image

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


def test_not_found_and_unconfigured_printer(client):
    assert client.get("/bins/99").status_code == 404
    create_bin(client)
    assert client.post("/bins/1/print_combined").status_code == 503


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
    assert client.post("/login", data={"password": "wrong"}).status_code == 200
    assert b"Incorrect password" in client.post(
        "/login", data={"password": "wrong"}
    ).data
    assert client.post("/login", data={"password": "secret"}).status_code == 302
    assert client.get("/").status_code == 200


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
