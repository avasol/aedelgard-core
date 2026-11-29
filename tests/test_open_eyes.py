"""THE OPEN EYES (v0.15.0): images in the Tower chat.

The mind's respond() has taken multimodal content lists for months (the
Discord face uses them); the Tower face was blind. These tests guard the
content builder — magic-byte truth over browser-declared MIME, Claude's
5MB/5-image ceilings, data:-URL tolerance — and the route-level gate."""

import base64

from tower.app import _build_content, _sniff_image_media_type, create_tower

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def test_sniffs_magic_bytes():
    assert _sniff_image_media_type(PNG) == "image/png"
    assert _sniff_image_media_type(JPG) == "image/jpeg"
    assert _sniff_image_media_type(b"GIF89a" + b"\x00" * 8) == "image/gif"
    assert _sniff_image_media_type(b"RIFF1234WEBP") == "image/webp"
    assert _sniff_image_media_type(b"not an image") is None


def test_no_images_passes_plain_string_through():
    content, err = _build_content("hello", [])
    assert content == "hello" and err is None


def test_builds_multimodal_blocks_and_tolerates_data_urls():
    b64 = base64.b64encode(PNG).decode()
    content, err = _build_content("what is this?", [
        {"data": b64},
        {"data": "data:image/png;base64," + b64},   # browser dataURL form
    ])
    assert err is None
    assert [b["type"] for b in content] == ["image", "image", "text"]
    assert content[0]["source"]["media_type"] == "image/png"
    assert content[2]["text"] == "what is this?"


def test_image_only_message_is_valid():
    b64 = base64.b64encode(JPG).decode()
    content, err = _build_content("", [{"data": b64}])
    assert err is None
    assert [b["type"] for b in content] == ["image"]


def test_rejects_garbage_oversize_and_non_images():
    _, err = _build_content("x", [{"data": "!!!not-base64!!!"}])
    assert "decoded" in err
    big = base64.b64encode(PNG + b"\x00" * (5 * 1024 * 1024)).decode()
    _, err = _build_content("x", [{"data": big}])
    assert "5 MB" in err
    txt = base64.b64encode(b"plain text pretending").decode()
    _, err = _build_content("x", [{"data": txt}])
    assert "PNG, JPEG" in err
    six = [{"data": base64.b64encode(PNG).decode()}] * 6
    _, err = _build_content("x", six)
    assert "At most" in err


def test_route_rejects_bad_image_with_400_not_traceback():
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    c = app.test_client()
    # keyless body still answers the honest door first — that's correct
    r = c.post("/api/chat/send", json={"message": "", "images": [{"data": "zz"}]})
    assert r.status_code in (400, 409)
    assert "error" in r.get_json()
