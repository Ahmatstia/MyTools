import json
from pathlib import Path

from fastapi.testclient import TestClient

from removebg import api
from removebg.infrastructure.adblock_engine import (
    EXTENSION_DIR,
    AdBlockEngine,
    domain_in_set,
    normalize_domain,
    parse_blocklist_text,
)


def test_parse_blocklist_text_handles_hosts_plain_wildcard_and_adblock_formats():
    sample = """
    # Comment line
    ! Adblock comment
    0.0.0.0 ads.example.com tracker.example.net
    127.0.0.1 localhost
    *.pop.example.org
    ||banner.example.io^$third-party
    plain.adserver.test # inline comment
    @@||allow.example.com^
    """
    parsed = parse_blocklist_text(sample)
    assert parsed == {
        "ads.example.com",
        "tracker.example.net",
        "pop.example.org",
        "banner.example.io",
        "plain.adserver.test",
    }


def test_domain_in_set_matches_exact_and_subdomains_only():
    blocked = frozenset({"doubleclick.net", "exoclick.com"})
    assert domain_in_set("doubleclick.net", blocked)
    assert domain_in_set("googleads.g.doubleclick.net", blocked)
    assert not domain_in_set("notdoubleclick.net", blocked)
    assert not domain_in_set("example.com", blocked)


def test_adblock_engine_custom_rules_whitelist_and_persistence(tmp_path):
    engine = AdBlockEngine(base_dir=tmp_path)

    # Built-in and random hex domain are blocked by default
    blocked, reason = engine.should_block_url("https://ve.samletfalco.com/script.js", "serverhoss.com")
    assert blocked and reason == "builtin_ad_domain"

    blocked_hex, reason_hex = engine.should_block_url("https://738f74658a.c101f81619.com/a.js", "serverhoss.com")
    assert blocked_hex and reason_hex == "hex_ad_domain"

    # SmartLink redirect URLs (e.g. Monetag/PropellerAds smart.php?link=...&ymid=...)
    blocked_smart, reason_smart = engine.should_block_url(
        "https://unknown-smart.example/smart.php?link=12088638&var=364309&var_3=2320188_ID_340354&ymid=ED9C4990-FE05-11F1-9E93-9D0848522488",
        "serverhoss.com",
    )
    assert blocked_smart and reason_smart == "smartlink_ad"

    # Third-party 32-char hex ad loader script
    blocked_hex_js, reason_hex_js = engine.should_block_url(
        "https://randomcdn.example/f2d463b630a7367cbf10ddc14162acf9.js",
        "serverhoss.com",
    )
    assert blocked_hex_js and reason_hex_js == "hex_ad_script"

    # Forced Shopee affiliate hijack from an unrelated video site is blocked...
    blocked_aff, reason_aff = engine.should_block_url("https://s.shopee.co.id/abc123", "serverhoss.com")
    assert blocked_aff and reason_aff == "affiliate_hijack"
    blocked_ul, reason_ul = engine.should_block_url("https://shopee.co.id/universal-link/product", "serverhoss.com")
    assert blocked_ul and reason_ul == "affiliate_hijack"

    # ...while browsing Shopee directly on shopee.co.id remains allowed
    allowed_shopee, _ = engine.should_block_url("https://shopee.co.id/universal-link/product", "shopee.co.id")
    assert not allowed_shopee

    # Custom domain block
    engine.update_config({"add_block": "https://sub.annoying-pop.example/path"})
    blocked_custom, reason_custom = engine.should_block_url("https://a.sub.annoying-pop.example/x.js")
    assert blocked_custom and reason_custom == "custom_block"

    # Whitelist overrides built-in & custom blocks
    engine.update_config({"add_whitelist": "sub.annoying-pop.example"})
    blocked_after, reason_after = engine.should_block_url("https://sub.annoying-pop.example/x.js")
    assert not blocked_after and reason_after == "whitelisted"

    # Page-level whitelist exempts all requests on that page
    engine.update_config({"add_whitelist": "trusted-site.example"})
    blocked_on_trusted, reason_trusted = engine.should_block_url(
        "https://googleads.g.doubleclick.net/pagead/ads", "www.trusted-site.example"
    )
    assert not blocked_on_trusted and reason_trusted == "whitelisted"

    # Master disable turns off blocking
    engine.update_config({"enabled": False})
    blocked_off, _ = engine.should_block_url("https://ve.samletfalco.com/script.js")
    assert not blocked_off

    # Persistence check across reload
    reloaded = AdBlockEngine(base_dir=tmp_path)
    cfg = reloaded.get_public_config()
    assert cfg["enabled"] is False
    assert "trusted-site.example" in cfg["whitelist"]


def test_export_extension_rules_creates_valid_mv3_ruleset(tmp_path):
    engine = AdBlockEngine(base_dir=tmp_path / "adblock")
    engine.update_config({
        "add_block": "custom-ad.example",
        "add_whitelist": "safe-site.example",
    })
    out_ext = tmp_path / "ext"
    summary = engine.export_extension_rules(ext_dir=out_ext)

    assert summary["whitelist_count"] == 1
    assert summary["domains_exported"] >= 1
    rules_file = Path(summary["output_path"])
    assert rules_file.is_file()

    rules = json.loads(rules_file.read_text(encoding="utf-8"))
    assert len(rules) == summary["rules_count"]
    ids = [r["id"] for r in rules]
    assert len(ids) == len(set(ids))
    assert rules[0]["action"]["type"] == "allowAllRequests"
    assert rules[0]["condition"]["urlFilter"] == "||safe-site.example^"
    assert any("regexFilter" in r["condition"] for r in rules)
    assert any(r["action"]["type"] == "block" and r["condition"].get("urlFilter") == "||custom-ad.example^" for r in rules)


def test_chrome_extension_bundle_structure_and_manifest_integrity():
    manifest_path = EXTENSION_DIR / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["version"] == "2.5.0"
    assert "webRequest" in manifest["permissions"]
    assert manifest["background"]["service_worker"] == "background.js"

    for rel in (
        "background.js",
        "content-main.js",
        "content-cleaner.js",
        "popup.html",
        "popup.css",
        "popup.js",
        "icons/icon16.png",
        "icons/icon48.png",
        "icons/icon128.png",
        "rules/ad-rules.json",
    ):
        assert (EXTENSION_DIR / rel).is_file(), f"Missing extension asset: {rel}"

    rules = json.loads((EXTENSION_DIR / "rules" / "ad-rules.json").read_text(encoding="utf-8"))
    assert len(rules) >= 100
    assert len(rules) <= 30_000
    assert all(isinstance(r.get("id"), int) and r["id"] > 0 for r in rules[:200])
    # Essential shortlinks like t.co must never be exported into the blocklist
    assert not any(r.get("condition", {}).get("urlFilter") == "||t.co^" for r in rules)


def test_adblock_api_endpoints_enforce_token_and_work_end_to_end(tmp_path, monkeypatch):
    isolated = AdBlockEngine(base_dir=tmp_path / "adblock")
    monkeypatch.setattr(api, "adblock_engine", isolated)

    client = TestClient(api.app, base_url="http://127.0.0.1:7860")
    token = client.get("/api/session-token").json()["token"]
    headers = {"X-MyTools-Token": token}

    # Unauthenticated POST must be rejected
    unauth = client.post("/api/adblock/test-url", json={"url": "https://doubleclick.net/ad"})
    assert unauth.status_code == 403

    # GET config works
    cfg = client.get("/api/adblock/config")
    assert cfg.status_code == 200
    assert cfg.json()["enabled"] is True

    # Test URL endpoint
    tested = client.post("/api/adblock/test-url", json={"url": "https://googleads.g.doubleclick.net/x"}, headers=headers)
    assert tested.status_code == 200
    assert tested.json()["blocked"] is True

    # Add custom block domain via API
    updated = client.post("/api/adblock/config", json={"add_block": "spam-pop.example"}, headers=headers)
    assert updated.status_code == 200
    assert "spam-pop.example" in updated.json()["custom_block"]
    assert normalize_domain("https://WWW.Test.Example/path") == "test.example"

    # Auto-sync config update & clamping (1..30 days)
    synced_cfg = client.post(
        "/api/adblock/config",
        json={"auto_sync": False, "auto_sync_interval_days": 99},
        headers=headers,
    )
    assert synced_cfg.status_code == 200
    assert synced_cfg.json()["auto_sync"] is False
    assert synced_cfg.json()["auto_sync_interval_days"] == 30
    assert isolated.is_auto_sync_due() is False

    # Scoped Chrome extension origin bridge: allowed only for valid 32-char a-p IDs on safe routes with token
    valid_ext_origin = "chrome-extension://" + ("a" * 32)
    ext_ok = client.post(
        "/api/adblock/config",
        json={"add_block": "ext-sync.example"},
        headers={**headers, "Origin": valid_ext_origin},
    )
    assert ext_ok.status_code == 200
    assert "ext-sync.example" in ext_ok.json()["custom_block"]

    # Extension origin without token is still rejected
    ext_no_tok = client.post(
        "/api/adblock/config",
        json={"add_block": "no-token.example"},
        headers={"Origin": valid_ext_origin},
    )
    assert ext_no_tok.status_code == 403

    # Extension origin cannot hit destructive DELETE routes
    ext_del = client.delete(
        "/api/shopee/session",
        headers={**headers, "Origin": valid_ext_origin},
    )
    assert ext_del.status_code == 403

    # Malformed extension origin or external website origin is rejected
    assert client.get("/api/health", headers={"Origin": "chrome-extension://invalid"}).status_code == 403
    assert client.get("/api/health", headers={"Origin": "https://evil.example"}).status_code == 403

    # Export mobile ZIP package & plain text blocklist
    import io, zipfile
    zip_resp = client.get("/api/adblock/extension/download-zip")
    assert zip_resp.status_code == 200
    assert zip_resp.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "background.js", "content-main.js", "content-cleaner.js", "rules/ad-rules.json"} <= names

    list_resp = client.get("/api/adblock/export-list")
    assert list_resp.status_code == 200
    assert "||spam-pop.example^" in list_resp.text
