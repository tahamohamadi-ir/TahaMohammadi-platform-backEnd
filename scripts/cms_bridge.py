"""Local HTTPS client for the existing CMS; no listener, SSH or saved credentials."""

import argparse
import getpass
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ORIGIN = "https://tahamohamadi.ir"
ADMIN = "/api/v1/admin"
ENTITY = (
    r"(?:project|publication|profile|download|article|landing|research-topic|"
    r"research-statement)"
)
CONTENT = rf"/content/{ENTITY}"
LEARNING_IMPORT = r"/learning/courses/[1-9]\d*/import/(?:preview|commit)"
BUNDLE_MAX_BYTES = 2_000_000
WRITES = {
    "POST": [
        CONTENT,
        rf"{CONTENT}/[1-9]\d*/(?:transition|preview-link)",
        r"/site/(?:en|fa)/publish",
        r"/media",
        # Learning v2 B1-10: bundle import writes drafts only. Publishing
        # (publish-pair, transition) stays in the admin, never in the bridge.
        LEARNING_IMPORT,
    ],
    "PUT": [rf"{CONTENT}/[1-9]\d*(?:/case-study)?", r"/site(?:/(?:en|fa))?"],
}
READS = [
    r"/content/schema",
    rf"{CONTENT}(?:/[1-9]\d*(?:/case-study|/revisions)?)?",
    r"/site(?:/(?:en|fa))?",
    r"/media(?:/[1-9]\d*)?",
    r"/publication-jobs(?:/[0-9a-f-]{36})?",
    r"/content/(?:course|lesson)(?:/[1-9]\d*)?",
    r"/learning/courses/[1-9]\d*/chapters",
    r"/learning/build-status",
]


class BridgeError(Exception):
    """Safe diagnostic; never includes request bodies, cookies or credentials."""


def checked_path(method, path):
    if not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9/?=&_-]+", path):
        raise BridgeError("Invalid API path")
    parsed = urllib.parse.urlsplit(path)
    if parsed.netloc or parsed.scheme or "//" in path or ".." in path:
        raise BridgeError("Only relative CMS paths are allowed")
    patterns = READS if method == "GET" else WRITES.get(method, [])
    if not any(re.fullmatch(pattern, parsed.path) for pattern in patterns):
        raise BridgeError("Operation outside the content bridge allowlist")
    if parsed.query:
        allowed = {"locale", "page", "pageSize", "page_size", "status", "state", "q"}
        if method != "GET" or not set(urllib.parse.parse_qs(parsed.query)).issubset(allowed):
            raise BridgeError("Unsupported query parameters")
    return parsed.path


def pdf_bytes(operation):
    path = Path(operation["file"])
    if path.suffix.lower() != ".pdf" or not path.is_file() or path.stat().st_size > 20_000_000:
        raise BridgeError("Upload must be an existing PDF of at most 20 MB")
    data = path.read_bytes()
    if not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != operation.get("sha256"):
        raise BridgeError("PDF content/hash does not match the reviewed upload")
    return data


def validate_operation(operation):
    if not isinstance(operation, dict) or set(operation) - {
        "method",
        "path",
        "body",
        "ifMatch",
        "file",
        "sha256",
        "title",
    }:
        raise BridgeError("Invalid operation fields")
    method = operation.get("method")
    path = checked_path(method, operation.get("path"))
    if method not in {"POST", "PUT"}:
        raise BridgeError("Plans contain POST/PUT operations only")
    needs_match = method == "PUT" or path.endswith(("/transition", "/publish"))
    if needs_match and not operation.get("ifMatch"):
        raise BridgeError("Existing-record writes require reviewed ifMatch")
    if operation.get("ifMatch") and not re.fullmatch(r'[0-9T:.Z+" -]+', operation["ifMatch"]):
        raise BridgeError("Invalid ifMatch timestamp")
    if path == "/media":
        if "body" in operation or not isinstance(operation.get("file"), str):
            raise BridgeError("Media create requires a hash-pinned PDF")
        if not isinstance(operation.get("title"), str) or not operation["title"].strip():
            raise BridgeError("PDF title is required")
        pdf_bytes(operation)
    elif "file" in operation or not isinstance(operation.get("body"), dict):
        raise BridgeError("Content operations require a JSON object body")
    if re.fullmatch(LEARNING_IMPORT, path):
        if len(json.dumps(operation["body"]).encode("utf-8")) > BUNDLE_MAX_BYTES:
            raise BridgeError("Bundle import body is larger than 2 MB")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Bridge:
    def __init__(self, origin=ORIGIN):
        if origin.rstrip("/") != ORIGIN:
            raise BridgeError("Only the configured owner's HTTPS origin is allowed")
        self.origin = ORIGIN
        self.csrf = None
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPCookieProcessor(self.cookies)
        )

    def _send(self, method, path, *, body=None, if_match=None, content_type=None):
        headers = {"Accept": "application/json", "User-Agent": "Taha-CMS-Bridge/1.0"}
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            headers["Content-Type"] = content_type or "application/json"
        if method != "GET":
            headers.update(
                {
                    "Origin": self.origin,
                    "Referer": self.origin + "/admin/",
                    "X-CSRFToken": self.csrf or "",
                }
            )
        if if_match:
            headers["If-Match"] = if_match
        req = urllib.request.Request(self.origin + ADMIN + path, data, headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as response:
                if response.headers.get_content_type() != "application/json":
                    raise BridgeError("Expected JSON from CMS; no credentials forwarded")
                result = json.load(response)
                if not isinstance(result, dict):
                    raise BridgeError("Expected a CMS object response")
                return result
        except urllib.error.HTTPError as exc:
            raise BridgeError(f"HTTP_{exc.code}; stopped without retry") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise BridgeError(
                "Transport/JSON failure; inspect CMS before retrying writes"
            ) from None

    def refresh_csrf(self):
        self.csrf = self._send("GET", "/auth/csrf").get("csrfToken")
        if not isinstance(self.csrf, str) or not self.csrf:
            raise BridgeError("CMS did not issue a CSRF token")

    def login(self, username, password, otp=""):
        self.refresh_csrf()
        self._send(
            "POST", "/auth/login", body={"email": username, "password": password, "otpToken": otp}
        )
        self.refresh_csrf()  # Django rotates the CSRF secret at login.
        self._send("GET", "/auth/me")
        return {"authenticated": True}

    def request(self, method, path, *, body=None, if_match=None, apply=False):
        checked_path(method, path)
        if method != "GET":
            if not apply:
                raise BridgeError("Writes require explicit --apply")
            validate_operation({"method": method, "path": path, "body": body, "ifMatch": if_match})
            self.refresh_csrf()
        return self._send(method, path, body=body, if_match=if_match)

    def upload(self, operation, *, apply=False):
        if not apply:
            raise BridgeError("Uploads require explicit --apply")
        validate_operation(operation)
        data = pdf_bytes(operation)
        boundary = "cms-" + uuid.uuid4().hex
        # Fixed ASCII filename avoids header injection and disclosing local source paths.
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="title"\r\n\r\n'
            f"{operation['title']}\r\n--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="cv.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + data
        body += f"\r\n--{boundary}--\r\n".encode()
        self.refresh_csrf()
        return self._send(
            "POST", "/media", body=body, content_type=f"multipart/form-data; boundary={boundary}"
        )

    def doctor(self):
        results = {}
        for path in ["/health/", ADMIN + "/auth/me", "/api/projects/en", "/api/projects/fa"]:
            req = urllib.request.Request(self.origin + path, headers={"User-Agent": "Mozilla/5.0"})
            try:
                with self.opener.open(req, timeout=20) as response:
                    results[path] = response.status
            except urllib.error.HTTPError as exc:
                results[path] = exc.code
            except (urllib.error.URLError, TimeoutError, OSError):
                results[path] = "unreachable"
        return results


def run_plan(client, plan, *, apply=False):
    if not isinstance(plan, dict) or not isinstance(plan.get("operations"), list):
        raise BridgeError("Plan must contain operations array")
    for operation in plan["operations"]:
        validate_operation(operation)
    if not apply:
        return {
            "state": "review_only",
            "operations": [
                {"method": op["method"], "path": op["path"]} for op in plan["operations"]
            ],
        }
    receipts = []
    for index, operation in enumerate(plan["operations"]):
        try:
            if "file" in operation:
                result = client.upload(operation, apply=True)
            else:
                result = client.request(
                    operation["method"],
                    operation["path"],
                    body=operation["body"],
                    if_match=operation.get("ifMatch"),
                    apply=True,
                )
            receipts.append({"index": index, "path": operation["path"], "result": result})
        except BridgeError as exc:
            return {
                "state": "partial_failure",
                "failedIndex": index,
                "error": str(exc),
                "completed": receipts,
            }
    return {"state": "cms_accepted_public_release_unverified", "completed": receipts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--doctor", action="store_true")
    action.add_argument("--get", metavar="ADMIN_RELATIVE_PATH")
    action.add_argument("--plan", type=Path)
    parser.add_argument("--apply", action="store_true", help="Execute the reviewed mutation plan")
    parser.add_argument("--interactive", action="store_true", help="Prompt for existing CMS login")
    args = parser.parse_args()
    if args.apply and args.plan is None:
        parser.error("--apply requires --plan")
    try:
        if args.interactive and not sys.stdin.isatty():
            raise BridgeError("Interactive login requires a local terminal with hidden input")
        client = Bridge()
        if args.doctor:
            result = client.doctor()
        else:
            plan = json.loads(args.plan.read_text(encoding="utf-8-sig")) if args.plan else None
            if plan is not None:
                result = run_plan(client, plan, apply=False)
            if args.get or args.apply:
                username = os.environ.get("TAHA_CMS_USERNAME", "")
                password = os.environ.get("TAHA_CMS_PASSWORD", "")
                otp = os.environ.get("TAHA_CMS_OTP", "")
                if args.interactive:
                    username = username or input("CMS username: ")
                    password = password or getpass.getpass("CMS password: ")
                    otp = otp or getpass.getpass("Existing MFA code (blank if not enabled): ")
                if not username or not password:
                    raise BridgeError("CMS login required: --interactive or process environment")
                client.login(username, password, otp)
                password = otp = ""
                result = (
                    client.request("GET", args.get)
                    if args.get
                    else run_plan(client, plan, apply=True)
                )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("state") == "partial_failure" else 0
    except BridgeError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    except (OSError, ValueError, EOFError):
        # Do not echo arbitrary exception text: invalid input can contain credentials.
        print(json.dumps({"error": "Invalid input/access; inspect CMS state before retry."}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
