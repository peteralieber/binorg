"""Home inventory web application."""

from __future__ import annotations

import asyncio
import io
import os
import secrets
import sqlite3
import uuid
from pathlib import Path

import qrcode
from PIL import Image, ImageOps, UnidentifiedImageError
from flask import (
    Flask,
    abort,
    current_app,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

from printer import (
    DEFAULT_LABEL_FLOW,
    DEFAULT_LABEL_FONT_SIZE,
    DEFAULT_LABEL_QR_SIZE,
    DEFAULT_NIIMBOT_MODEL,
    DEFAULT_NIIMBOT_LABEL_STOCK,
    LABEL_PROFILES,
    LABEL_FLOWS,
    LabelDoesNotFitError,
    MAX_LABEL_FONT_SIZE,
    MIN_LABEL_FONT_SIZE,
    MIN_LABEL_QR_SIZE,
    NIIMBOT_LABEL_STOCKS,
    NIIMBOT_PRINTER_MODELS,
    generate_label_preview,
    print_bin_label,
    print_via_cups,
    print_via_zpl_network,
)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("BINORG_SECRET_KEY", secrets.token_hex(32)),
        AUTH_PASSWORD=os.environ.get("BINORG_AUTH_PASSWORD"),
        CSRF_ENABLED=os.environ.get("BINORG_CSRF_ENABLED", "").lower() in {"1", "true", "yes"},
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
        DATABASE=Path(app.instance_path) / "inventory.sqlite",
        UPLOAD_FOLDER=Path(app.static_folder) / "photos",
        QR_FOLDER=Path(app.static_folder) / "qr",
        PRINTER_ADDRESS=os.environ.get("BINORG_PRINTER_ADDRESS"),
        PRINTER_TYPE=os.environ.get("BINORG_PRINTER_TYPE", "nimot"),
        PRINTER_CUPS_QUEUE=os.environ.get("BINORG_PRINTER_CUPS_QUEUE"),
        PRINTER_ZPL_HOST=os.environ.get("BINORG_PRINTER_ZPL_HOST"),
        PRINTER_ZPL_PORT=int(os.environ.get("BINORG_PRINTER_ZPL_PORT", "9100")),
        LABEL_FONT_SIZE=int(
            os.environ.get("BINORG_LABEL_FONT_SIZE", str(DEFAULT_LABEL_FONT_SIZE))
        ),
        LABEL_QR_SIZE=int(
            os.environ.get("BINORG_LABEL_QR_SIZE", str(DEFAULT_LABEL_QR_SIZE))
        ),
        LABEL_BOLD=os.environ.get("BINORG_LABEL_BOLD", "").lower()
        in {"1", "true", "yes"},
        PRINTER_CHARACTERISTIC=os.environ.get(
            "BINORG_PRINTER_CHARACTERISTIC",
            "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
        ),
    )
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["QR_FOLDER"]).mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()

    @app.context_processor
    def inject_csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(32)
        return {"csrf_token": session["csrf_token"]}

    @app.before_request
    def enforce_local_auth_and_csrf():
        if request.endpoint == "static":
            return None
        password = current_app.config["AUTH_PASSWORD"]
        if password and request.endpoint != "login" and not session.get("authenticated"):
            if request.method == "GET":
                session["after_login"] = request.full_path.rstrip("?")
                return redirect(url_for("login"))
            abort(401)
        if (
            current_app.config["CSRF_ENABLED"]
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        ):
            supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            if not supplied or not secrets.compare_digest(supplied, session.get("csrf_token", "")):
                abort(400, "Invalid or missing CSRF token.")

    @app.route("/login", methods=("GET", "POST"))
    def login():
        password = current_app.config["AUTH_PASSWORD"]
        if not password:
            return redirect(url_for("index"))
        error = None
        if request.method == "POST":
            if secrets.compare_digest(request.form.get("password", ""), password):
                session["authenticated"] = True
                destination = session.pop("after_login", url_for("index"))
                return redirect(destination)
            error = "Incorrect password."
        return render_template("login.html", error=error)

    @app.route("/logout", methods=("POST",))
    def logout():
        session.pop("authenticated", None)
        return redirect(url_for("login"))

    @app.route("/")
    def index():
        return render_template("index.html", bins=query_db("SELECT * FROM bins ORDER BY name"))

    @app.route("/bins/new", methods=("GET", "POST"))
    def create_bin():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            description = request.form.get("description", "").strip()
            if not name:
                return (
                    render_view(
                        "create_bin_page.html",
                        "fragments/create_bin_form.html",
                        error="A bin name is required.",
                    ),
                    400,
                )
            db = get_db()
            cursor = db.execute(
                """INSERT INTO bins (name, description, created_at, updated_at)
                   VALUES (?, ?, datetime('now'), datetime('now'))""",
                (name, description),
            )
            db.commit()
            bin_id = cursor.lastrowid
            qr_filename = f"bin-{bin_id}.png"
            qrcode.make(url_for("scan_redirect", bin_id=bin_id, _external=True)).save(
                Path(current_app.config["QR_FOLDER"]) / qr_filename
            )
            db.execute("UPDATE bins SET qr_code_path = ? WHERE id = ?", (f"qr/{qr_filename}", bin_id))
            db.commit()
            if request.form.get("continue") == "add-item":
                return redirect(url_for("new_item", bin_id=bin_id))
            return redirect(url_for("view_bin", bin_id=bin_id))
        return render_view("create_bin_page.html", "fragments/create_bin_form.html")

    @app.route("/items/new", methods=("GET",))
    def choose_item_bin():
        bin_id = request.args.get("bin_id", type=int)
        if bin_id:
            get_bin(bin_id)
            return redirect(url_for("new_item", bin_id=bin_id))
        return render_view(
            "choose_item_bin_page.html",
            "fragments/choose_item_bin.html",
            bins=query_db("SELECT * FROM bins ORDER BY name"),
        )

    @app.route("/bins/<int:bin_id>/items/new", methods=("GET",))
    def new_item(bin_id: int):
        bin_data = get_bin(bin_id)
        return render_view(
            "add_item_page.html",
            "fragments/add_item_form.html",
            bin=bin_data,
        )

    @app.route("/bins/<int:bin_id>")
    def view_bin(bin_id: int):
        bin_data = get_bin(bin_id)
        return render_view(
            "bin_page.html",
            "fragments/bin.html",
            bin=bin_data,
            items=query_db("SELECT * FROM items WHERE bin_id = ? ORDER BY name", (bin_id,)),
            label_profile=configured_label_profile(),
            label_width_mm=configured_label_width_mm(),
        )

    @app.route("/bins/<int:bin_id>/items", methods=("POST",))
    def add_item(bin_id: int):
        get_bin(bin_id)
        name = request.form.get("name", "").strip()
        if not name:
            return "An item name is required.", 400
        quantity = request.form.get("quantity", "1")
        try:
            quantity = max(0, int(quantity))
        except ValueError:
            return "Quantity must be a whole number.", 400
        photo_path = save_photo(request.files.get("photo"))
        db = get_db()
        cursor = db.execute(
            """INSERT INTO items (
                   bin_id, name, description, quantity, photo_path, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))""",
            (bin_id, name, request.form.get("description", "").strip(), quantity, photo_path),
        )
        if photo_path:
            db.execute(
                """INSERT INTO image_metadata (
                       item_id, photo_path, embedding_status, created_at, updated_at
                   ) VALUES (?, ?, 'not_requested', datetime('now'), datetime('now'))""",
                (cursor.lastrowid, photo_path),
            )
        db.execute(
            "UPDATE bins SET updated_at = datetime('now') WHERE id = ?", (bin_id,)
        )
        db.commit()
        return render_template(
            "bin_items.html",
            items=query_db("SELECT * FROM items WHERE bin_id = ? ORDER BY name", (bin_id,)),
        )

    @app.route("/items/<int:item_id>/edit", methods=("GET", "POST"))
    def edit_item(item_id: int):
        item = get_item(item_id)
        if request.method == "GET":
            return render_template("edit_item.html", item=item)
        name = request.form.get("name", "").strip()
        if not name:
            return "An item name is required.", 400
        try:
            quantity = max(0, int(request.form.get("quantity", "1")))
        except ValueError:
            return "Quantity must be a whole number.", 400
        photo_path = save_photo(request.files.get("photo")) or item["photo_path"]
        if request.files.get("photo") and photo_path != item["photo_path"]:
            delete_photo(item["photo_path"])
        db = get_db()
        db.execute(
            """UPDATE items SET name = ?, description = ?, quantity = ?, photo_path = ?, updated_at = datetime('now')
               WHERE id = ?""",
            (name, request.form.get("description", "").strip(), quantity, photo_path, item_id),
        )
        if photo_path and photo_path != item["photo_path"]:
            db.execute(
                """INSERT INTO image_metadata (
                       item_id, photo_path, embedding_status, created_at, updated_at
                   ) VALUES (?, ?, 'not_requested', datetime('now'), datetime('now'))""",
                (item_id, photo_path),
            )
        db.commit()
        return render_template("item_row.html", item=get_item(item_id))

    @app.route("/items/<int:item_id>/cancel")
    def cancel_edit(item_id: int):
        return render_template("item_row.html", item=get_item(item_id))

    @app.route("/items/<int:item_id>/delete", methods=("POST",))
    def delete_item(item_id: int):
        item = get_item(item_id)
        delete_photo(item["photo_path"])
        db = get_db()
        db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        db.commit()
        return render_template(
            "bin_items.html",
            items=query_db("SELECT * FROM items WHERE bin_id = ? ORDER BY name", (item["bin_id"],)),
        )

    @app.route("/items/<int:item_id>/quantity", methods=("POST",))
    def change_quantity(item_id: int):
        item = get_item(item_id)
        try:
            delta = int(request.form.get("delta", "0"))
        except ValueError:
            abort(400, "Quantity change must be a whole number.")
        quantity = max(0, item["quantity"] + delta)
        db = get_db()
        db.execute(
            "UPDATE items SET quantity = ?, updated_at = datetime('now') WHERE id = ?",
            (quantity, item_id),
        )
        db.commit()
        return render_template("item_row.html", item=get_item(item_id))

    @app.route("/search")
    def search():
        query = request.args.get("q", "").strip()
        items = []
        if query:
            like_query = f"%{query}%"
            items = query_db(
                """SELECT items.*, bins.name AS bin_name FROM items
                   JOIN bins ON bins.id = items.bin_id
                   WHERE items.name LIKE ? COLLATE NOCASE
                      OR items.description LIKE ? COLLATE NOCASE
                      OR bins.name LIKE ? COLLATE NOCASE
                   ORDER BY items.name""",
                (like_query, like_query, like_query),
            )
        return render_template("search_results.html", items=items, query=query)

    @app.route("/scan")
    def scan_page():
        return render_view("scan_page.html", "fragments/scan.html")

    @app.route("/scan/<int:bin_id>")
    def scan_redirect(bin_id: int):
        get_bin(bin_id)
        return redirect(url_for("view_bin", bin_id=bin_id))

    @app.route("/bins/<int:bin_id>/print")
    def print_bin_labels(bin_id: int):
        return render_template(
            "print_labels.html",
            bins=[get_bin(bin_id)],
            label_profile=configured_label_profile(),
            label_width_mm=configured_label_width_mm(),
        )

    @app.route("/bins/print_all")
    def print_all_labels():
        return render_template(
            "print_labels.html",
            bins=query_db("SELECT * FROM bins ORDER BY name"),
            label_profile=configured_label_profile(),
            label_width_mm=configured_label_width_mm(),
        )

    @app.route("/bins/<int:bin_id>/label-preview.png")
    def label_preview(bin_id: int):
        bin_data = get_bin(bin_id)
        printer_type = current_app.config["PRINTER_TYPE"].lower()
        font_size = request.args.get("font_size", type=int) or configured_label_font_size()
        bold = request.args.get("bold", type=int)
        if bold is None:
            bold = configured_label_bold()
        qr_size = request.args.get("qr_size", type=int) or configured_label_qr_size()
        flow = request.args.get("flow", configured_label_flow())
        show_boundary = bool(request.args.get("boundary", type=int))
        model = configured_niimbot_model(request.args.get("model"))
        stock_key = request.args.get("label_stock")
        label_stock = (
            NIIMBOT_LABEL_STOCKS.get(stock_key)
            if stock_key in NIIMBOT_LABEL_STOCKS
            else configured_niimbot_label_stock()
        )
        try:
            image = generate_label_preview(
                printer_type,
                Path(current_app.static_folder) / bin_data["qr_code_path"],
                bin_data["name"],
                bin_data["description"],
                clamp_label_font_size(font_size),
                bool(bold),
                clamp_label_qr_size(
                    qr_size,
                    label_stock.key if label_stock else None,
                    model.key if model else None,
                ),
                label_stock.width_px(model) if label_stock and model else 384,
                label_stock.height_px(model) if label_stock and model else None,
                show_boundary,
                flow,
            )
        except ValueError as error:
            return str(error), 400
        output = io.BytesIO()
        image.save(output, format="PNG")
        output.seek(0)
        return send_file(
            output,
            mimetype="image/png",
            download_name=f"bin-{bin_id}-label-preview.png",
        )

    @app.route("/settings/printer", methods=("GET", "POST"))
    def printer_settings():
        message = None
        if request.method == "POST":
            label_stock_key = request.form.get("label_stock")
            model_key = request.form.get("niimbot_model")
            if not label_stock_key and current_app.config["PRINTER_TYPE"].lower() == "nimot":
                label_stock_key = configured_niimbot_label_stock().key
            if not model_key and current_app.config["PRINTER_TYPE"].lower() == "nimot":
                model_key = configured_niimbot_model().key
            if (
                current_app.config["PRINTER_TYPE"].lower() == "nimot"
                and model_key not in NIIMBOT_PRINTER_MODELS
            ):
                return (
                    printer_settings_view(error="Choose a supported Niimbot model."),
                    400,
                )
            if (
                current_app.config["PRINTER_TYPE"].lower() == "nimot"
                and label_stock_key not in NIIMBOT_LABEL_STOCKS
            ):
                return (
                    printer_settings_view(error="Choose a supported Niimbot label stock."),
                    400,
                )
            font_size = request.form.get("font_size", type=int)
            if font_size is None or not MIN_LABEL_FONT_SIZE <= font_size <= MAX_LABEL_FONT_SIZE:
                return (
                    printer_settings_view(
                        error=(
                            f"Choose a font size from {MIN_LABEL_FONT_SIZE} to "
                            f"{MAX_LABEL_FONT_SIZE}."
                        )
                    ),
                    400,
                )
            qr_size = request.form.get("qr_size", type=int)
            flow = request.form.get("flow", configured_label_flow())
            if flow not in LABEL_FLOWS:
                return printer_settings_view(error="Choose a supported label flow direction."), 400
            max_qr_size = maximum_label_qr_size(label_stock_key, model_key)
            if qr_size is None or not MIN_LABEL_QR_SIZE <= qr_size <= max_qr_size:
                return (
                    printer_settings_view(
                        error=(
                            f"Choose a QR size from {MIN_LABEL_QR_SIZE} to "
                            f"{max_qr_size} px."
                        )
                    ),
                    400,
                )
            db = get_db()
            db.executemany(
                """INSERT INTO app_settings (key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (
                    ("label_font_size", str(font_size)),
                    ("label_bold", "1" if request.form.get("bold") else "0"),
                    ("label_qr_size", str(qr_size)),
                    ("label_flow", flow),
                    *(
                        (("niimbot_model", model_key),)
                        if model_key in NIIMBOT_PRINTER_MODELS
                        else ()
                    ),
                    *(
                        (("niimbot_label_stock", label_stock_key),)
                        if label_stock_key in NIIMBOT_LABEL_STOCKS
                        else ()
                    ),
                ),
            )
            db.commit()
            message = (
                f"Label settings saved: {font_size} px text, "
                f"{'bold' if request.form.get('bold') else 'regular'}, "
                f"{qr_size} px QR code"
                + (
                    f" on {NIIMBOT_LABEL_STOCKS[label_stock_key].name}"
                    if label_stock_key in NIIMBOT_LABEL_STOCKS
                    else ""
                )
                + (
                    f" with the {NIIMBOT_PRINTER_MODELS[model_key].name}"
                    if model_key in NIIMBOT_PRINTER_MODELS
                    else ""
                )
                + "."
            )

        return printer_settings_view(message=message)

    def printer_settings_view(**context):
        printer_type = current_app.config["PRINTER_TYPE"]
        label_stock = configured_niimbot_label_stock()
        model = configured_niimbot_model()
        preview_bin = get_db().execute(
            "SELECT id, name FROM bins "
            "WHERE qr_code_path IS NOT NULL ORDER BY id LIMIT 1"
        ).fetchone()
        return render_view(
            "printer_settings_page.html",
            "fragments/printer_settings.html",
            printer_type=printer_type,
            printer_address=configured_printer_address(),
            cups_queue=current_app.config["PRINTER_CUPS_QUEUE"],
            zpl_host=current_app.config["PRINTER_ZPL_HOST"],
            zpl_port=current_app.config["PRINTER_ZPL_PORT"],
            label_profile=configured_label_profile(),
            label_font_size=configured_label_font_size(),
            min_label_font_size=MIN_LABEL_FONT_SIZE,
            max_label_font_size=MAX_LABEL_FONT_SIZE,
            label_bold=configured_label_bold(),
            label_qr_size=configured_label_qr_size(),
            label_flow=configured_label_flow(),
            min_label_qr_size=MIN_LABEL_QR_SIZE,
            max_label_qr_size=maximum_label_qr_size(
                label_stock.key if label_stock else None,
                model.key if model else None,
            ),
            label_stocks=NIIMBOT_LABEL_STOCKS.values(),
            label_stock=label_stock,
            niimbot_models=NIIMBOT_PRINTER_MODELS.values(),
            niimbot_model=model,
            label_width_mm=(
                label_stock.printable_width_mm
                if label_stock
                else configured_label_profile().width_mm
            ),
            label_preview_url=(
                url_for(
                    "label_preview",
                    bin_id=preview_bin["id"],
                    font_size=configured_label_font_size(),
                    bold=int(configured_label_bold()),
                    qr_size=configured_label_qr_size(),
                    label_stock=label_stock.key if label_stock else "",
                    model=model.key if model else "",
                    boundary=1,
                    flow=configured_label_flow(),
                )
                if preview_bin
                else None
            ),
            preview_bin=preview_bin,
            **context,
        )

    @app.route("/bins/<int:bin_id>/print_combined", methods=("POST",))
    def print_combined(bin_id: int):
        bin_data = get_bin(bin_id)
        printer_type = current_app.config["PRINTER_TYPE"].lower()
        try:
            qr_path = Path(current_app.static_folder) / bin_data["qr_code_path"]
            if printer_type == "nimot":
                confirmed = asyncio.run(
                    print_bin_label(
                        current_app.config["PRINTER_ADDRESS"] or "",
                        current_app.config["PRINTER_CHARACTERISTIC"],
                        qr_path,
                        bin_data["name"],
                        bin_data["description"],
                        configured_label_font_size(),
                        configured_label_bold(),
                        configured_label_qr_size(),
                        configured_niimbot_label_stock(),
                        configured_niimbot_model(),
                        configured_label_flow(),
                    )
                )
                if not confirmed:
                    return (
                        "Label data was sent, but the printer did not confirm completion.",
                        202,
                    )
            elif printer_type == "cups":
                queue = current_app.config["PRINTER_CUPS_QUEUE"]
                if not queue:
                    return "Set BINORG_PRINTER_CUPS_QUEUE before printing.", 503
                print_via_cups(
                    qr_path,
                    bin_data["name"],
                    bin_data["description"],
                    queue,
                    configured_label_font_size(),
                    configured_label_bold(),
                    configured_label_qr_size(),
                    configured_label_flow(),
                )
                return "Label submitted to CUPS."
            elif printer_type == "zpl":
                host = current_app.config["PRINTER_ZPL_HOST"]
                if not host:
                    return "Set BINORG_PRINTER_ZPL_HOST before printing.", 503
                print_via_zpl_network(
                    host,
                    current_app.config["PRINTER_ZPL_PORT"],
                    qr_path,
                    bin_data["name"],
                    bin_data["description"],
                    configured_label_font_size(),
                    configured_label_bold(),
                    configured_label_qr_size(),
                    configured_label_flow(),
                )
                return "Label data sent to the ZPL printer."
            else:
                return f"Unknown printer type: {printer_type}.", 400
        except LabelDoesNotFitError as error:
            return str(error), 409
        except Exception as error:
            current_app.logger.exception("Thermal printer request failed")
            return f"Unable to print the label: {error}", 502
        return "Label print completed."

    return app


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    get_db().executescript(
        """
        CREATE TABLE IF NOT EXISTS bins (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            qr_code_path TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY,
            bin_id INTEGER NOT NULL REFERENCES bins(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity >= 0),
            photo_path TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS image_metadata (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            photo_path TEXT NOT NULL,
            provider TEXT,
            model TEXT,
            embedding_status TEXT NOT NULL DEFAULT 'not_requested',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    db = get_db()
    migrate_columns(db, "bins", ("created_at", "TEXT"), ("updated_at", "TEXT"))
    migrate_columns(db, "items", ("created_at", "TEXT"), ("updated_at", "TEXT"))
    db.execute("UPDATE bins SET created_at = COALESCE(created_at, datetime('now'))")
    db.execute("UPDATE bins SET updated_at = COALESCE(updated_at, datetime('now'))")
    db.execute("UPDATE items SET created_at = COALESCE(created_at, datetime('now'))")
    db.execute("UPDATE items SET updated_at = COALESCE(updated_at, datetime('now'))")
    db.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_bins_name ON bins(name COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_items_name ON items(name COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_items_description ON items(description COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS idx_items_bin ON items(bin_id);
        CREATE INDEX IF NOT EXISTS idx_image_metadata_item ON image_metadata(item_id);
        """
    )
    db.commit()


def migrate_columns(db: sqlite3.Connection, table: str, *columns: tuple[str, str]) -> None:
    existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
    for name, column_type in columns:
        if name not in existing:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")


def query_db(query: str, parameters: tuple = ()) -> list[sqlite3.Row]:
    return get_db().execute(query, parameters).fetchall()


def render_view(page_template: str, fragment_template: str, **context):
    template = fragment_template if request.headers.get("HX-Request") == "true" else page_template
    return render_template(template, **context)


def get_bin(bin_id: int) -> sqlite3.Row:
    bin_data = get_db().execute("SELECT * FROM bins WHERE id = ?", (bin_id,)).fetchone()
    if bin_data is None:
        abort(404)
    return bin_data


def get_item(item_id: int) -> sqlite3.Row:
    item = get_db().execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if item is None:
        abort(404)
    return item


def configured_printer_address() -> str:
    address = current_app.config["PRINTER_ADDRESS"]
    if not address:
        return ""
    if ":" not in address:
        return address
    parts = address.split(":")
    return ":".join(parts[:2] + ["**"] * max(0, len(parts) - 2))


def configured_label_profile():
    return LABEL_PROFILES.get(current_app.config["PRINTER_TYPE"].lower())


def configured_niimbot_label_stock():
    if current_app.config["PRINTER_TYPE"].lower() != "nimot":
        return None
    setting = get_db().execute(
        "SELECT value FROM app_settings WHERE key = 'niimbot_label_stock'"
    ).fetchone()
    stock_key = setting["value"] if setting else DEFAULT_NIIMBOT_LABEL_STOCK
    if stock_key in NIIMBOT_LABEL_STOCKS:
        return NIIMBOT_LABEL_STOCKS[stock_key]
    current_app.logger.warning(
        "Ignoring invalid stored Niimbot label stock %s.", stock_key
    )
    return NIIMBOT_LABEL_STOCKS[DEFAULT_NIIMBOT_LABEL_STOCK]


def configured_niimbot_model(requested_key: str | None = None):
    if current_app.config["PRINTER_TYPE"].lower() != "nimot":
        return None
    if requested_key in NIIMBOT_PRINTER_MODELS:
        return NIIMBOT_PRINTER_MODELS[requested_key]
    setting = get_db().execute(
        "SELECT value FROM app_settings WHERE key = 'niimbot_model'"
    ).fetchone()
    model_key = setting["value"] if setting else DEFAULT_NIIMBOT_MODEL
    if model_key in NIIMBOT_PRINTER_MODELS:
        return NIIMBOT_PRINTER_MODELS[model_key]
    current_app.logger.warning(
        "Ignoring invalid stored Niimbot printer model %s.", model_key
    )
    return NIIMBOT_PRINTER_MODELS[DEFAULT_NIIMBOT_MODEL]


def configured_label_width_mm() -> float:
    stock = configured_niimbot_label_stock()
    return stock.printable_width_mm if stock else configured_label_profile().width_mm


def maximum_label_qr_size(
    stock_key: str | None = None,
    model_key: str | None = None,
) -> int:
    if current_app.config["PRINTER_TYPE"].lower() == "nimot":
        stock = NIIMBOT_LABEL_STOCKS.get(
            stock_key or configured_niimbot_label_stock().key
        )
        model = configured_niimbot_model(model_key)
        return stock.width_px(model) - 32
    return configured_label_profile().max_qr_size


def configured_label_font_size() -> int:
    setting = get_db().execute(
        "SELECT value FROM app_settings WHERE key = 'label_font_size'"
    ).fetchone()
    if setting:
        try:
            return clamp_label_font_size(int(setting["value"]))
        except ValueError:
            current_app.logger.warning("Ignoring invalid stored label font size.")
    return clamp_label_font_size(current_app.config["LABEL_FONT_SIZE"])


def clamp_label_font_size(font_size: int) -> int:
    return max(MIN_LABEL_FONT_SIZE, min(font_size, MAX_LABEL_FONT_SIZE))


def configured_label_bold() -> bool:
    setting = get_db().execute(
        "SELECT value FROM app_settings WHERE key = 'label_bold'"
    ).fetchone()
    if setting:
        return setting["value"] == "1"
    return current_app.config["LABEL_BOLD"]


def configured_label_qr_size() -> int:
    setting = get_db().execute(
        "SELECT value FROM app_settings WHERE key = 'label_qr_size'"
    ).fetchone()
    if setting:
        try:
            return clamp_label_qr_size(int(setting["value"]))
        except ValueError:
            current_app.logger.warning("Ignoring invalid stored label QR size.")
    return clamp_label_qr_size(current_app.config["LABEL_QR_SIZE"])


def configured_label_flow() -> str:
    setting = get_db().execute(
        "SELECT value FROM app_settings WHERE key = 'label_flow'"
    ).fetchone()
    if setting:
        if setting["value"] in LABEL_FLOWS:
            return setting["value"]
        current_app.logger.warning("Ignoring invalid stored label flow direction.")
    return DEFAULT_LABEL_FLOW


def clamp_label_qr_size(
    qr_size: int,
    stock_key: str | None = None,
    model_key: str | None = None,
) -> int:
    return max(
        MIN_LABEL_QR_SIZE,
        min(qr_size, maximum_label_qr_size(stock_key, model_key)),
    )


def delete_photo(photo_path: str | None) -> None:
    if not photo_path:
        return
    relative = Path(photo_path)
    if relative.is_absolute() or ".." in relative.parts:
        return
    (Path(current_app.static_folder) / relative).unlink(missing_ok=True)


def save_photo(photo) -> str | None:
    if photo is None or not photo.filename:
        return None
    filename = secure_filename(photo.filename)
    if not filename:
        return None
    extension = Path(filename).suffix.lower()
    allowed_types = {"image/jpeg", "image/png", "image/gif", "image/webp"}
    if extension not in {".jpg", ".jpeg", ".png", ".gif", ".webp"} or photo.mimetype not in allowed_types:
        abort(400, "Photos must be JPG, PNG, GIF, or WebP files.")
    try:
        photo.stream.seek(0)
        with Image.open(photo.stream) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            stored_name = f"{uuid.uuid4().hex}.jpg"
            image.save(
                Path(current_app.config["UPLOAD_FOLDER"]) / stored_name,
                format="JPEG",
                quality=86,
                optimize=True,
            )
    except (UnidentifiedImageError, OSError):
        abort(400, "The selected file could not be read as an image.")
    return f"photos/{stored_name}"


app = create_app()


if __name__ == "__main__":
    app.run()
