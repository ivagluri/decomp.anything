"""The page's cartridge-profile panel (project settings): GET /api/sms/profile shows what's declared and the mapper
evidence, POST declares it, and only then is source accepted."""

from __future__ import annotations

from starlette.testclient import TestClient

from decompnet.app.engine import RomNetwork
from decompnet.app.server import build

from .test_sms import make_rom


def test_the_settings_panel_declares_the_cartridge_mapping(tmp_path):
    net = RomNetwork(tmp_path / "d.db", tmp_path / "ws")
    slug = net.import_rom(make_rom(), name="game.sms", confirmed=True, log=lambda *_: None)
    assert net.overview(slug)["sms_profile"]["profile"]["mapper"] == "unknown"  # unresolved until declared
    mcp, _manager, security = build(net, tmp_path / ".decomp", 6501, "k")
    c = TestClient(mcp.streamable_http_app(transport_security=security, host="127.0.0.1"), base_url="http://127.0.0.1:6501")
    c.cookies.set("decomp_live", "k")
    h = {"X-Decomp": "1"}
    view = c.get("/api/sms/profile", params={"slug": slug}).json()
    assert "sega" in view["mappers"] and "suggestions" in view
    r = c.post("/api/sms/profile", json={"slug": slug, "mapper": "sega", "variant": "annotated-original",
                                         "reason": "The header and the bank writes say Sega mapping."}, headers=h)
    assert r.status_code == 200, r.text
    ov = net.overview(slug)
    assert ov["sms_profile"]["profile"]["mapper"] == "sega" and ov["sms_profile"]["supported"]
    net.sms.require(slug)  # (declared and supported: source is accepted now)
