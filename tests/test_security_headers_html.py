"""Security headers middleware HTML 500 golden (31 Dec 2026 live).

Render deploy log: GET /dashboard/login par 500. Wajah:
security_headers HTML jawab dobara banate waqt
Response(headers=<list>) de raha tha; naye Starlette me headers
dict maangta hai, list par AttributeError ('list' object has no
attribute 'items') aata hai. Har HTML page (login samet) toota tha,
JSON/health theek tha isliye deploy live dikha.

Ye test asal middleware ko chhote Starlette app par chalata hai:
HTML jawab 200 aaye, script par CSP nonce lage, security headers
lagein, aur duplicate Set-Cookie dono bachein (dict wala fix hota
to ek cookie gir jata).
"""
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.main import security_headers


async def _login_page(request):
    response = HTMLResponse(
        "<html><body><script>var x = 1;</script>Login</body></html>"
    )
    response.set_cookie("session_a", "1")
    response.set_cookie("session_b", "2")
    return response


async def _json_page(request):
    return JSONResponse({"ok": True})


def _client():
    app = Starlette(routes=[
        Route("/dashboard/login", _login_page),
        Route("/api/ping", _json_page),
    ])
    app.add_middleware(BaseHTTPMiddleware, dispatch=security_headers)
    return TestClient(app, raise_server_exceptions=False)


def test_html_login_200_nonce_headers_duplicate_cookie():
    response = _client().get("/dashboard/login")
    assert response.status_code == 200
    assert "Login" in response.text
    # Script par nonce laga ho aur wahi nonce CSP me ho.
    csp = response.headers["content-security-policy"]
    assert "script-src 'self' 'nonce-" in csp
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert f'nonce="{nonce}"' in response.text
    # Baaki security headers bhi lagein.
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"
    assert "max-age=31536000" in response.headers[
        "strict-transport-security"]
    # Duplicate Set-Cookie dono bachein, ek bhi na gire.
    cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith("session_a=1") for c in cookies), cookies
    assert any(c.startswith("session_b=2") for c in cookies), cookies
    # Content-length naye body ke hisaab se sahi ho.
    assert int(response.headers["content-length"]) == len(
        response.content)


def test_json_response_bhi_200_security_headers():
    response = _client().get("/api/ping")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "content-security-policy" in response.headers
    assert response.headers["x-frame-options"] == "DENY"
