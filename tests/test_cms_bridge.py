"""The agent bridge must preserve existing CMS trust and revision boundaries."""

import io
import json
from urllib.error import HTTPError

import pytest

from scripts.cms_bridge import Bridge, BridgeError, NoRedirect, run_plan, validate_operation


def operation(**extra):
    return {
        "method": "PUT",
        "path": "/content/project/7",
        "body": {"title": "Reviewed"},
        "ifMatch": "2026-10-23T16:00:00Z",
        **extra,
    }


@pytest.mark.parametrize(
    "origin",
    [
        "http://tahamohamadi.ir",
        "https://evil.test",
        "https://tahamohamadi.ir@evil.test",
        "https://tahamohamadi.ir/path",
    ],
)
def test_origin_is_exact_https_owner_site(origin):
    with pytest.raises(BridgeError):
        Bridge(origin)


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.test/content/project",
        "//evil.test/x",
        "/auth/login",
        "/users",
        "/content/project/../users",
        "/content/project/%2e%2e/users",
        "/media/7",
    ],
)
def test_unrelated_or_ambiguous_write_paths_are_denied(path):
    with pytest.raises(BridgeError):
        validate_operation(operation(path=path))


def test_review_plan_makes_no_network_calls():
    class Offline:
        def request(self, *args, **kwargs):
            pytest.fail("review must be offline")

    result = run_plan(Offline(), {"operations": [operation()]}, apply=False)
    assert result["state"] == "review_only"


def test_all_operations_are_checked_before_any_write():
    class Offline:
        def request(self, *args, **kwargs):
            pytest.fail("invalid later operation must block earlier write")

    with pytest.raises(BridgeError):
        run_plan(Offline(), {"operations": [operation(), operation(ifMatch="")]}, apply=True)


def test_conflict_stops_without_retry_and_keeps_receipt():
    class Conflict:
        calls = []

        def request(self, method, path, **kwargs):
            self.calls.append((method, path, kwargs))
            if len(self.calls) == 2:
                raise BridgeError("HTTP_409")
            return {"id": 7, "updatedAt": "new"}

    client = Conflict()
    result = run_plan(client, {"operations": [operation(), operation(), operation()]}, apply=True)
    assert result["state"] == "partial_failure"
    assert len(result["completed"]) == 1
    assert len(client.calls) == 2
    assert client.calls[0][2]["if_match"] == "2026-10-23T16:00:00Z"


def test_pdf_hash_is_checked_even_during_review(tmp_path):
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.7\nexample")
    with pytest.raises(BridgeError):
        validate_operation(
            {
                "method": "POST",
                "path": "/media",
                "file": str(pdf),
                "sha256": "0" * 64,
                "title": "CV",
            }
        )


def test_redirects_never_forward_session_or_credentials():
    assert NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://evil.test/") is None


def test_login_refreshes_rotated_csrf_and_does_not_return_credentials():
    client = Bridge()
    calls = []

    def transport(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if path == "/auth/csrf":
            return {"csrfToken": f"token-{len(calls)}"}
        return {"id": 1}

    client._send = transport
    assert client.login("owner", "hidden", "123456") == {"authenticated": True}
    assert [c[1] for c in calls] == ["/auth/csrf", "/auth/login", "/auth/csrf", "/auth/me"]
    assert client.csrf == "token-3"


def test_http_error_does_not_echo_sensitive_response():
    client = Bridge()

    class Failed:
        def open(self, *args, **kwargs):
            raise HTTPError(
                "https://tahamohamadi.ir",
                401,
                "Unauthorized",
                {},
                io.BytesIO(json.dumps({"password": "hidden"}).encode()),
            )

    client.opener = Failed()
    with pytest.raises(BridgeError, match="HTTP_401") as caught:
        client.request("GET", "/content/project")
    assert "hidden" not in str(caught.value)


def test_write_and_upload_require_explicit_activation():
    client = Bridge()
    with pytest.raises(BridgeError, match="--apply"):
        client.request("PUT", "/content/project/7", body={}, if_match="2026-10-23T16:00:00Z")
    with pytest.raises(BridgeError, match="--apply"):
        client.upload({})


@pytest.mark.django_db
def test_bridge_against_real_django_auth_create_update_and_stale_revision(tmp_path, settings):
    import hashlib
    import time

    from django.contrib.auth import get_user_model
    from django.test import Client
    from django_otp.oath import TOTP
    from django_otp.plugins.otp_totp.models import TOTPDevice

    owner = get_user_model().objects.create_user(
        username="bridge-owner",
        email="bridge@example.test",
        password="test-only",
        is_staff=True,
        is_superuser=True,
    )
    device = TOTPDevice.objects.create(user=owner, name="bridge-test", confirmed=True)
    generator = TOTP(device.bin_key, device.step, device.t0, device.digits, device.drift)
    generator.time = time.time()
    otp = str(generator.token()).zfill(device.digits)
    web = Client(enforce_csrf_checks=True)

    class Response(io.BytesIO):
        def __init__(self, response):
            from email.message import Message

            super().__init__(response.content)
            self.headers = Message()
            self.headers["Content-Type"] = response["Content-Type"]

    class DjangoTransport:
        def open(self, req, **kwargs):
            from urllib.parse import urlsplit

            path = urlsplit(req.full_url).path
            response = web.generic(
                req.method,
                path,
                data=req.data or b"",
                content_type=req.get_header("Content-type") or "application/json",
                HTTP_X_CSRFTOKEN=req.get_header("X-csrftoken") or "",
                HTTP_ORIGIN=req.get_header("Origin") or "",
                HTTP_IF_MATCH=req.get_header("If-match") or "",
            )
            if response.status_code >= 400:
                raise HTTPError(
                    req.full_url,
                    response.status_code,
                    "CMS rejection",
                    {},
                    io.BytesIO(response.content),
                )
            return Response(response)

    client = Bridge()
    client.opener = DjangoTransport()
    client.login("bridge@example.test", "test-only", otp)
    created = run_plan(
        client,
        {
            "operations": [
                {
                    "method": "POST",
                    "path": "/content/project",
                    "body": {
                        "locale": "en",
                        "slug": "bridge-test",
                        "title": "Draft",
                        "status": "draft",
                        "fields": {"objective": "Test"},
                    },
                }
            ]
        },
        apply=True,
    )
    record = created["completed"][0]["result"]
    path = f"/content/project/{record['id']}"
    updated = client.request(
        "PUT", path, body={"title": "Updated"}, if_match=record["updatedAt"], apply=True
    )
    assert updated["title"] == "Updated"
    assert updated["status"] == "draft"
    with pytest.raises(BridgeError, match="HTTP_409"):
        client.request(
            "PUT", path, body={"title": "Stale"}, if_match=record["updatedAt"], apply=True
        )
    assert client.request("GET", path)["title"] == "Updated"
    assert web.get("/api/projects/en").json()["count"] == 0
    settings.MEDIA_ROOT = tmp_path / "media"
    pdf = tmp_path / "approved.pdf"
    data = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    pdf.write_bytes(data)
    media = client.upload(
        {
            "method": "POST",
            "path": "/media",
            "file": str(pdf),
            "sha256": hashlib.sha256(data).hexdigest(),
            "title": "رزومه",
        },
        apply=True,
    )
    assert media["mime"] == "application/pdf"
    assert media["size"] == len(data)
    assert media["title"] == "رزومه"


def test_learning_import_is_allowed_but_publishing_is_not():
    for step in ("preview", "commit"):
        validate_operation(
            {"method": "POST", "path": f"/learning/courses/3/import/{step}", "body": {"text": "x"}}
        )
    for path in ("/learning/lessons/3/publish-pair", "/content/lesson/3/transition"):
        with pytest.raises(BridgeError):
            validate_operation({"method": "POST", "path": path, "body": {}})


def test_learning_import_body_is_capped():
    big = {"text": "x" * 2_000_001}
    with pytest.raises(BridgeError):
        validate_operation(
            {"method": "POST", "path": "/learning/courses/3/import/commit", "body": big}
        )


def test_bridge_accepts_book_talk_composition_and_webp_upload(tmp_path):
    import hashlib

    validate_operation({"method": "POST", "path": "/content/book", "body": {"title": "B"}})
    validate_operation({"method": "POST", "path": "/content/talk", "body": {"title": "T"}})
    validate_operation(
        {
            "method": "PUT",
            "path": "/composition/12",
            "ifMatch": "2026-12-01T00:00:00Z",
            "body": {"status": "draft", "sections": []},
        }
    )
    webp = tmp_path / "portrait.webp"
    raw = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 16
    webp.write_bytes(raw)
    validate_operation(
        {
            "method": "POST",
            "path": "/media",
            "file": str(webp),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "title": "Portrait",
            "altTextFa": "پرتره طه محمدی",
            "altTextEn": "Portrait of Taha Mohammadi",
        }
    )


def test_bridge_rejects_fake_image_bytes(tmp_path):
    import hashlib

    fake = tmp_path / "fake.png"
    raw = b"not a png file"
    fake.write_bytes(raw)
    with pytest.raises(BridgeError):
        validate_operation(
            {
                "method": "POST",
                "path": "/media",
                "file": str(fake),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "title": "Fake",
            }
        )


def test_bridge_allows_explicit_localhost_and_bearer_token():
    client = Bridge("http://127.0.0.1:8000", token="tm_adm_test_token_value")
    assert client.origin == "http://127.0.0.1:8000"
    assert client.token == "tm_adm_test_token_value"
    with pytest.raises(BridgeError):
        Bridge("https://tahamohamadi.ir", token="bad_prefix_token")
