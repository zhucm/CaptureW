"""Atomic local snapshots of the latest screenshot list."""

from base64 import b64decode
import json
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSaveFile, QSize
from PySide6.QtGui import QImage, QPainter, QPixmap, QTransform


DEFAULT_SESSION_PATH = Path(__file__).resolve().parents[1] / "data" / "session.json"


def session_snapshot(pins, shelves, cache=None):
    screens = {pin: screen.name() for screen, shelf in shelves.items() for pin in shelf.pins}
    snapshot = []
    for pin in pins:
        key = pin.image_version
        source = None
        drawings = []
        if cache is None or key not in cache:
            source = pin.source.toImage()
            if pin.document is not None:
                items = sorted(pin.document.annotations, key=lambda item: item.zValue())
                drawings = [(item.pos(), item.drawing()) for item in items]
        snapshot.append((key, source, drawings, pin.rotation, screens.get(pin, ""), pin.base_size))
    return snapshot


def compose_image(source, drawings, rotation):
    image = source
    if drawings:
        image = QImage(source.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        with QPainter(image) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            painter.drawImage(0, 0, source)
            for pos, drawing in drawings:
                painter.save()
                painter.translate(pos)
                drawing.draw(painter)
                painter.restore()
    return image.transformed(QTransform().rotate(rotation)) if rotation else image


def encode_png(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise OSError("无法编码截图")
    buffer.close()
    return data.toBase64()


def save_session(path, snapshot, cache):
    encoded = {}
    for key, source, drawings, rotation, _, _ in snapshot:
        if key not in encoded:
            encoded[key] = cache.get(key) or encode_png(compose_image(source, drawings, rotation))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    target = QSaveFile(str(path))
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(target.errorString())

    def write(data):
        if target.write(data) != len(data):
            target.cancelWriting()
            raise OSError(target.errorString())

    # Stream the already encoded Base64 bytes without copying the whole JSON payload.
    write(b'{"version": 1, "pins": [')
    for index, (key, _, _, _, screen, size) in enumerate(snapshot):
        if index:
            write(b', ')
        write(b'{"png": "')
        write(encoded[key])
        metadata = {"screen": screen, "width": size.width(), "height": size.height()}
        write(b'", ' + json.dumps(metadata, ensure_ascii=False).encode("utf-8")[1:])
    write(b']}')
    if not target.commit():
        raise OSError(target.errorString())
    cache.clear()
    cache.update(encoded)


def load_session(path, cache=None):
    path = Path(path)
    if not path.exists():
        return []
    content = json.loads(path.read_text(encoding="utf-8"))
    if content.get("version") != 1 or not isinstance(content.get("pins"), list):
        raise ValueError("不支持的截图列表格式")
    entries = []
    restored = {}
    for item in content["pins"]:
        image = QPixmap()
        encoded = item["png"].encode("ascii")
        image.loadFromData(b64decode(encoded, validate=True), "PNG")
        width, height = item["width"], item["height"]
        if image.isNull() or not isinstance(width, int) or not isinstance(height, int) or min(width, height) <= 0:
            raise ValueError("截图列表中包含无效图片或尺寸")
        entries.append((image, QSize(width, height), item["screen"]))
        if cache is not None:
            restored[image.cacheKey()] = encoded
    if cache is not None:
        cache.update(restored)
    return entries
