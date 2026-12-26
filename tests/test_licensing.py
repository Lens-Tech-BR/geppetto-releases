"""
Licenciamento (lado cliente): token GEP1 Ed25519, envelope GEPR1 da API, machine id, persistência,
revalidação remota e rotas locais `/api/license`.

As chaves são geradas aqui mesmo; nada de chave real nem de rede (httpx.MockTransport).
"""

import asyncio
import base64
import gzip
import json
import os
import subprocess
import threading
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from geppetto_app import licensing, proc, update
from geppetto_app.licensing import LicenseError, LicenseManager, b64url_encode

pytestmark = pytest.mark.usefixtures("remote_api_enabled")  # modo ligado (o padrão do app é desligado)

NOW = 1_800_000_000
MID = "GEP-AAAA-BBBB-CCCC-DDDD"
LID = "01JABCDEFGHJKMNPQRSTVWXYZ0"
LID2 = "01JABCDEFGHJKMNPQRSTVWXYZ1"


@pytest.fixture(autouse=True)
def _fixed_platform_tag(monkeypatch):
    # Linux não tem build oficial (platform_tag() = None); fixa para o teste ser portável.
    monkeypatch.setattr(update, "platform_tag", lambda: "macos-arm64")


# ------------------------------------------------------------------ fixtures assinadas
def _keypair():
    private = Ed25519PrivateKey.generate()
    raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return private, base64.b64encode(raw).decode()


PRIVATE, PUBLIC_B64 = _keypair()  # chaveiro de licenças (GEP1)
RESP_PRIVATE, RESP_PUBLIC_B64 = _keypair()  # chaveiro de respostas (GEPR1)
OTHER_PRIVATE, _ = _keypair()
KEYS = licensing.load_public_keys({"k1": PUBLIC_B64})
RKEYS = licensing.load_public_keys({"r1": RESP_PUBLIC_B64})
NONCE = "bm9uY2Utbm9uY2Utbm9uYw"


def claims(**overrides):
    base = {"v": 1, "kid": "k1", "lid": LID, "plan": "pro", "email": "a@b.c", "mid": MID, "seats": 1,
            "iat": NOW - 100, "nbf": NOW - 100, "exp": NOW + 86400, "ent": ["teams"]}
    base.update(overrides)
    return base


def make_token(payload=None, key=PRIVATE, prefix="GEP1", sign_prefix=None, raw=None):
    body = b64url_encode(raw if raw is not None else json.dumps(payload or claims()).encode())
    sig = key.sign(f"{sign_prefix or prefix}.{body}".encode())
    return f"{prefix}.{body}.{b64url_encode(sig)}"


def make_envelope(payload, key=RESP_PRIVATE, kid="r1", prefix="GEPR1", raw=None):
    body = b64url_encode(raw if raw is not None else json.dumps(payload).encode())
    return {"payload": body, "kid": kid, "sig": b64url_encode(key.sign(f"{prefix}.{body}".encode()))}


def envelope_ok(data, expected="x", nonce=NONCE, now=NOW):
    return licensing.verify_envelope(data, expected, nonce=nonce, keys=RKEYS, now=now)


def seed_envelope(path, *, iat=NOW, status="active", lid=LID, **extra):
    """Grava em license.json o envelope GEPR1 da última resposta online (autoridade do estado remoto)."""
    data = json.loads(path.read_text())
    data["remote_envelope"] = make_envelope({"type": "license_status", "iat": iat, "nonce": NONCE, "lid": lid,
                                             "status": status, "exp": None, **extra})
    path.write_text(json.dumps(data))


def activate(mgr, token=None, now=NOW):
    """Instala o token e simula um contato online bem-sucedido em `now` (licença ativa)."""
    mgr.install(token or make_token(), now=now)
    seed_envelope(mgr.path, iat=now)
    return mgr.status(now=now)


def verify(token, mid=MID, now=NOW):
    return licensing.verify_token(token, mid, keys=KEYS, now=now)


def code_of(fn, *args, **kwargs):
    with pytest.raises(LicenseError) as info:
        fn(*args, **kwargs)
    return info.value.code


# ------------------------------------------------------------------ token
def test_valid_token():
    lic = verify(make_token())
    assert (lic.lid, lic.plan, lic.mid, lic.exp, lic.ent) == (LID, "pro", MID, NOW + 86400, ["teams"])


def test_trial_token_and_machine_id_case_insensitive():
    assert verify(make_token(claims(plan="trial")), mid=MID.lower()).plan == "trial"


def test_tampered_payload_byte_is_rejected():
    token = make_token()
    prefix, body, sig = token.split(".")
    raw = bytearray(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    raw[raw.index(b"pro")] = ord("x")  # "pro" -> "xro": ainda é JSON válido, só a assinatura falha
    tampered = f"{prefix}.{b64url_encode(bytes(raw))}.{sig}"
    assert code_of(verify, tampered) == "bad_signature"


def test_signature_from_other_key_is_rejected():
    assert code_of(verify, make_token(key=OTHER_PRIVATE)) == "bad_signature"


def test_unknown_kid():
    assert code_of(verify, make_token(claims(kid="k9"))) == "unknown_kid"


def test_expired():
    assert code_of(verify, make_token(claims(exp=NOW - 1))) == "expired"


def test_nbf_in_future_respects_clock_skew():
    assert verify(make_token(claims(nbf=NOW + 299))).lid == LID
    assert code_of(verify, make_token(claims(nbf=NOW + 301))) == "not_yet_valid"


def test_wrong_machine():
    assert code_of(verify, make_token(), mid="GEP-ZZZZ-ZZZZ-ZZZZ-ZZZZ") == "wrong_machine"


def test_token_over_4kb_rejected_before_decoding(monkeypatch):
    monkeypatch.setattr(licensing, "b64url_decode", lambda *_: pytest.fail("decodificou token grande"))
    assert code_of(verify, "GEP1." + "A" * 5000 + ".AAAA") == "too_large"


def test_wrong_prefix():
    assert code_of(verify, make_token(prefix="GEP2", sign_prefix="GEP2")) == "bad_format"
    # assinatura de resposta (GEPR1) não vale como token
    assert code_of(verify, make_token(sign_prefix="GEPR1")) == "bad_signature"


@pytest.mark.parametrize("token", ["", "abc", "GEP1.a.b.c", "GEP1.***.AAAA", "GEP1.e30=.AAAA", None, 42,
                                   "GEP1." + b64url_encode(b"[1]") + ".AAAA", "GEP1.é.x"])
def test_malformed_tokens(token):
    assert code_of(verify, token) in ("bad_format", "bad_signature")


def test_bad_version_and_claim_types():
    assert code_of(verify, make_token(claims(v=2))) == "unsupported_version"
    assert code_of(verify, make_token(claims(v=True))) == "unsupported_version"
    assert code_of(verify, make_token(claims(exp="1"))) == "bad_format"
    assert code_of(verify, make_token(claims(plan="gold"))) == "bad_format"
    assert code_of(verify, make_token(claims(ent=[1]))) == "bad_format"


def test_placeholder_public_keys_accept_nothing():
    assert licensing.load_public_keys({"placeholder": "REPLACE_WITH_BASE64_RAW_32_BYTE_ED25519_LICENSE_PUBLIC_KEY"}) == {}
    assert licensing.load_public_keys({"placeholder": "REPLACE_WITH_BASE64_RAW_32_BYTE_ED25519_RESPONSE_PUBLIC_KEY"}) == {}
    assert code_of(licensing.verify_token, make_token(), MID) == "unknown_kid"
    env = make_envelope({"type": "x", "iat": int(time.time()), "nonce": NONCE}, kid="r-unknown")
    assert code_of(licensing.verify_envelope, env, "x", nonce=NONCE) == "unknown_kid"


# ------------------------------------------------------------------ C1: chaveiros separados
def test_c1_license_and_response_keyrings_are_separate(monkeypatch):
    monkeypatch.setattr(licensing, "LICENSE_KEYS", {"k1": PUBLIC_B64})
    monkeypatch.setattr(licensing, "RESPONSE_KEYS", {"r1": RESP_PUBLIC_B64})
    # cada chave no seu papel funciona (chaveiros padrão)
    assert licensing.verify_token(make_token(), MID, now=NOW).lid == LID
    good_env = make_envelope({"type": "x", "iat": NOW, "nonce": NONCE})
    assert licensing.verify_envelope(good_env, "x", nonce=NONCE, now=NOW)["type"] == "x"
    # token assinado com a chave de RESPOSTA (mesmo prefixo GEP1) é rejeitado
    assert code_of(licensing.verify_token, make_token(claims(kid="r1"), key=RESP_PRIVATE), MID, now=NOW) \
        == "unknown_kid"
    # envelope assinado com a chave de LICENÇA (mesmo prefixo GEPR1) é rejeitado
    bad_env = make_envelope({"type": "x", "iat": NOW, "nonce": NONCE}, key=PRIVATE, kid="k1")
    assert code_of(licensing.verify_envelope, bad_env, "x", nonce=NONCE, now=NOW) == "unknown_kid"
    # mesmo com o mesmo kid nos dois chaveiros, a chave de um não vale no outro
    monkeypatch.setattr(licensing, "RESPONSE_KEYS", {"k1": RESP_PUBLIC_B64})
    assert code_of(licensing.verify_token, make_token(key=RESP_PRIVATE), MID, now=NOW) == "bad_signature"
    crossed = make_envelope({"type": "x", "iat": NOW, "nonce": NONCE}, key=PRIVATE, kid="k1")
    assert code_of(licensing.verify_envelope, crossed, "x", nonce=NONCE, now=NOW) == "bad_signature"


# ------------------------------------------------------------------ C4: lid ULID
@pytest.mark.parametrize("lid", ["01JABCDEFGHJKMNPQRSTVWXYZI", "01jabcdefghjkmnpqrstvwxyz0", "01JABCDEFGHJKMNPQRSTVWXYZ",
                                 "01JABCDEFGHJKMNPQRSTVWXYZ00", "../../v1/updates/latest///", "01JABCDEFGHJKMNPQRSTVWXYZ\n",
                                 "01JABCDEFGHJKMNPQRSTVWXYZU", ""])
def test_c4_lid_must_be_ulid(lid):
    assert code_of(verify, make_token(claims(lid=lid))) == "bad_format"


async def test_c4_lid_checked_again_before_building_url(tmp_path, monkeypatch):
    mgr = LicenseManager(tmp_path / "license.json", keys=KEYS, response_keys=RKEYS, machine_id_fn=lambda: MID)
    mgr.install(make_token(), now=NOW)
    real_verify = mgr.verify

    def evil_verify(token, now=None):
        lic = real_verify(token, now=now)
        return licensing.License(**{**lic.__dict__, "lid": "../admin"})

    monkeypatch.setattr(mgr, "verify", evil_verify)
    calls = []
    async with _client(_status_handler({"type": "license_status", "lid": LID, "status": "active",
                                        "exp": None}, calls)) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW)
    assert calls == []


# ------------------------------------------------------------------ C5: chaves duplicadas
def test_c5_duplicate_keys_rejected_in_token_envelope_and_fetch():
    raw = json.dumps(claims()).encode()[:-1] + b', "plan": "trial"}'
    assert code_of(verify, make_token(raw=raw)) == "bad_format"
    env = make_envelope(None, raw=b'{"type": "x", "iat": %d, "nonce": "%s", "type": "y"}' % (NOW, NONCE.encode()))
    assert code_of(envelope_ok, env) == "bad_response"
    good = make_envelope({"type": "x", "iat": NOW, "nonce": NONCE})
    outer = ('{"payload": "%s", "kid": "r1", "sig": "%s", "kid": "k9"}' % (good["payload"], good["sig"])).encode()

    async def go():
        async with _client(lambda r: httpx.Response(200, content=outer)) as client:
            await licensing.fetch_json(client, "https://api.example/x")

    with pytest.raises(LicenseError) as info:
        asyncio.run(go())
    assert info.value.code == "bad_response"


# ------------------------------------------------------------------ R1: base64url canônico
def test_r1_base64url_must_be_canonical():
    assert licensing.b64url_decode("AA") == b"\x00"
    for bad in ("AB", "AAB", "AAAA\n", "AA==", "A", " AA"):
        with pytest.raises(LicenseError):
            licensing.b64url_decode(bad)
    # assinatura com bits de sobra alterados decodifica nos MESMOS bytes, mas é rejeitada
    token = make_token()
    prefix, body, sig = token.split(".")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    twin = sig[:-1] + alphabet[alphabet.index(sig[-1]) ^ 1]
    assert base64.urlsafe_b64decode(twin + "==") == base64.urlsafe_b64decode(sig + "==")
    assert code_of(verify, f"{prefix}.{body}.{twin}") == "bad_signature"


# ------------------------------------------------------------------ envelope
def test_envelope_ok():
    payload = envelope_ok(make_envelope({"type": "x", "iat": NOW, "nonce": NONCE}))
    assert payload == {"type": "x", "iat": NOW, "nonce": NONCE}


def test_envelope_wrong_type():
    env = make_envelope({"type": "update", "iat": NOW, "nonce": NONCE})
    assert code_of(envelope_ok, env, "license_status") == "bad_type"


def test_envelope_iat_window():
    """C2: iat entre 3600 s no passado e 600 s no futuro."""
    assert envelope_ok(make_envelope({"type": "x", "iat": NOW + 600, "nonce": NONCE}))
    assert code_of(envelope_ok, make_envelope({"type": "x", "iat": NOW + 601, "nonce": NONCE})) == "iat_in_future"
    assert envelope_ok(make_envelope({"type": "x", "iat": NOW - 3600, "nonce": NONCE}))
    assert code_of(envelope_ok, make_envelope({"type": "x", "iat": NOW - 3601, "nonce": NONCE})) == "stale_response"


@pytest.mark.parametrize("echoed", [None, "", "outro", 123, NONCE + "x"])
def test_c2_envelope_must_echo_nonce(echoed):
    payload = {"type": "x", "iat": NOW}
    if echoed is not None:
        payload["nonce"] = echoed
    assert code_of(envelope_ok, make_envelope(payload)) == "bad_nonce"
    # nonce vazio do lado do pedido nunca casa
    assert code_of(envelope_ok, make_envelope({"type": "x", "iat": NOW, "nonce": ""}), nonce="") == "bad_nonce"


def test_envelope_token_signature_not_reusable():
    env = make_envelope({"type": "x", "iat": NOW, "nonce": NONCE}, prefix="GEP1")
    assert code_of(envelope_ok, env) == "bad_signature"


@pytest.mark.parametrize("data", [None, [], {}, {"payload": "e30", "kid": "r1"}, {"payload": 1, "kid": "r1", "sig": ""}])
def test_envelope_malformed(data):
    assert code_of(envelope_ok, data) in ("bad_response", "bad_signature")


# ------------------------------------------------------------------ API base
def test_api_base_requires_https(monkeypatch):
    monkeypatch.delenv("GEPPETTO_API_URL", raising=False)
    assert licensing.API_BASE == "https://api.lenstech.com.br"
    assert licensing.api_base() == "https://api.lenstech.com.br"
    monkeypatch.setenv("GEPPETTO_API_URL", "https://api.example.com/")
    assert licensing.api_base() == "https://api.example.com"
    for ok in ("http://127.0.0.1:8000", "http://localhost:9"):
        monkeypatch.setenv("GEPPETTO_API_URL", ok)
        assert licensing.api_base() == ok
    for bad in ("http://api.example.com", "ftp://x", "http://127.0.0.1.evil.com"):
        monkeypatch.setenv("GEPPETTO_API_URL", bad)
        assert code_of(licensing.api_base) == "bad_api_url"


@pytest.mark.parametrize("bad", ["https://user@api.example.com", "https://u:p@api.example.com",
                                 "https://api.example.com/?x=1", "https://api.example.com/#frag",
                                 "https://api.example.com?", "https://api.example.com:99999",
                                 "http://evil.com@127.0.0.1:8000"])
def test_r2_api_url_rejects_userinfo_query_and_fragment(monkeypatch, bad):
    monkeypatch.setenv("GEPPETTO_API_URL", bad)
    assert code_of(licensing.api_base) == "bad_api_url"


def test_r2_frozen_build_ignores_api_url_unless_dev(monkeypatch):
    monkeypatch.setenv("GEPPETTO_API_URL", "https://api.attacker.example")
    monkeypatch.setattr(licensing.sys, "frozen", True, raising=False)
    monkeypatch.delenv("GEPPETTO_DEV", raising=False)
    assert licensing.api_base() == licensing.API_BASE
    monkeypatch.setenv("GEPPETTO_DEV", "0")
    assert licensing.api_base() == licensing.API_BASE
    monkeypatch.setenv("GEPPETTO_DEV", "1")
    assert licensing.api_base() == "https://api.attacker.example"


# ------------------------------------------------------------------ machine id
def test_machine_id_format_is_stable_hash():
    formatted = licensing.format_machine_id("ABC-123")
    assert formatted == licensing.format_machine_id("ABC-123")
    assert formatted != licensing.format_machine_id("ABC-124")
    assert len(formatted) == len("GEP-XXXX-XXXX-XXXX-XXXX") and formatted.startswith("GEP-")
    import hashlib
    digest = hashlib.sha256(b"geppetto-mid-v1:ABC-123").digest()[:10]
    assert formatted.replace("GEP-", "").replace("-", "") == base64.b32encode(digest).decode()


def test_macos_machine_id_uses_proc_helper(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        out = '  "IOPlatformSerialNumber" = "X"\n  "IOPlatformUUID" = "1234-ABCD"\n'
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(proc, "run_hidden", fake_run)
    assert licensing._macos_platform_uuid() == "1234-ABCD"
    assert seen == [["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"]]  # B3: caminho absoluto


def test_machine_id_fallback_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path))
    monkeypatch.setattr(licensing.sys, "platform", "plan9")
    first = licensing.raw_machine_id()
    assert first == licensing.raw_machine_id()
    assert (tmp_path / "machine-id").read_text().strip() == first


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_b3_no_silent_file_fallback_on_macos_and_windows(tmp_path, monkeypatch, platform):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path))
    monkeypatch.setattr(licensing.sys, "platform", platform)
    monkeypatch.setattr(licensing, "_macos_platform_uuid", lambda: None)
    monkeypatch.setattr(licensing, "_windows_machine_guid", lambda: "  ")
    monkeypatch.setattr(licensing, "_MACHINE_ID", None)
    monkeypatch.setattr(licensing, "_MACHINE_ID_FAILED_AT", None)
    assert code_of(licensing.raw_machine_id) == "machine_id_unavailable"
    assert code_of(licensing.machine_id) == "machine_id_unavailable"
    assert not (tmp_path / "machine-id").exists()
    # a falha fica em cache: não roda o ioreg de novo a cada chamada
    monkeypatch.setattr(licensing, "_macos_platform_uuid", lambda: pytest.fail("repetiu o ioreg"))
    monkeypatch.setattr(licensing, "_windows_machine_guid", lambda: pytest.fail("repetiu o registro"))
    assert code_of(licensing.machine_id) == "machine_id_unavailable"
    # depois do intervalo, tenta de novo e se recupera
    monkeypatch.setattr(licensing, "_MACHINE_ID_FAILED_AT", time.monotonic() - licensing.MACHINE_ID_RETRY - 1)
    monkeypatch.setattr(licensing, "_macos_platform_uuid", lambda: "UUID-1")
    monkeypatch.setattr(licensing, "_windows_machine_guid", lambda: "UUID-1")
    assert licensing.machine_id() == licensing.format_machine_id("UUID-1")


def test_b3_status_exposes_machine_id_error_without_breaking(tmp_path):
    def broken():
        raise licensing.MachineIdError()

    ok = LicenseManager(tmp_path / "license.json", keys=KEYS, machine_id_fn=lambda: MID)
    ok.install(make_token(), now=NOW)
    mgr = LicenseManager(tmp_path / "license.json", keys=KEYS, machine_id_fn=broken)
    status = mgr.status(now=NOW)
    assert status["machine_id"] is None
    assert status["machine_id_error"]["code"] == "machine_id_unavailable"
    assert status["status"] == "invalid" and not status["valid"]
    assert status["error"]["code"] == "machine_id_unavailable" and status["lid"] == LID  # claims para exibição
    assert code_of(mgr.install, make_token(), now=NOW) == "machine_id_unavailable"
    mgr.warm()  # não levanta
    assert ok.status(now=NOW)["machine_id_error"] is None


# ------------------------------------------------------------------ persistência e status
@pytest.fixture
def mgr(tmp_path):
    return LicenseManager(tmp_path / "license.json", keys=KEYS, response_keys=RKEYS, machine_id_fn=lambda: MID)


def test_status_without_license(mgr):
    status = mgr.status(now=NOW)
    assert status["machine_id"] == MID and status["status"] == "none" and not status["installed"]
    assert set(status) == {"machine_id", "machine_id_error", "installed", "valid", "status", "plan", "email",
                           "lid", "seats", "ent", "iat", "nbf", "exp", "remote_status", "checked_at", "error",
                           "last_online_at", "revalidate_by", "offline_days_left"}


def test_install_saves_with_0600(mgr):
    status = activate(mgr)
    assert status["valid"] and status["status"] == "active" and status["plan"] == "pro"
    if os.name == "posix":
        assert (mgr.path.stat().st_mode & 0o777) == 0o600
    assert json.loads(mgr.path.read_text())["checked_at"] is None


def test_install_invalid_raises_and_keeps_nothing(mgr):
    assert code_of(mgr.install, make_token(claims(mid="GEP-OTHER")), now=NOW) == "wrong_machine"
    assert not mgr.path.exists()


def test_expired_token_still_shows_claims(mgr):
    mgr.install(make_token(claims(exp=NOW + 10)), now=NOW)
    status = mgr.status(now=NOW + 20)
    assert status["status"] == "expired" and not status["valid"]
    assert status["error"]["code"] == "expired" and status["lid"] == LID


def test_remove(mgr):
    mgr.install(make_token(), now=NOW)
    assert mgr.remove()["status"] == "none"
    assert not mgr.path.exists()


def test_corrupt_license_file_is_ignored(mgr):
    mgr.path.write_text("{not json")
    assert mgr.status(now=NOW)["status"] == "none"


# ------------------------------------------------------------------ revalidação remota
def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


def _status_handler(payload, calls=None, status_code=200, echo_nonce=True):
    def handler(request):
        if calls is not None:
            calls.append(request)
        body = {"iat": NOW, **payload}
        if echo_nonce:
            body.setdefault("nonce", request.url.params.get("nonce"))
        return httpx.Response(status_code, json=make_envelope(body))
    return handler


async def test_refresh_active_offline_and_get_only(mgr, monkeypatch):
    monkeypatch.setattr(licensing, "__version__", "0.9.6")
    monkeypatch.delenv("GEPPETTO_API_URL", raising=False)
    mgr.install(make_token(), now=NOW)
    calls = []
    payload = {"type": "license_status", "iat": NOW, "lid": LID, "status": "active", "exp": NOW + 86400}
    async with _client(_status_handler(payload, calls)) as client:
        assert await mgr.refresh(client=client, now=NOW)
        assert not await mgr.refresh(client=client, now=NOW + 10)  # só a cada 30 s
    assert len(calls) == 1 and calls[0].method == "GET"
    url = str(calls[0].url)
    nonce = calls[0].url.params["nonce"]
    assert calls[0].url.params["mid"] == MID
    assert calls[0].url.params["nonce"] == nonce
    assert "v" in calls[0].url.params
    assert "platform" in calls[0].url.params
    assert "uptime_s" in calls[0].url.params
    assert "a@b.c" not in url and "GEP1" not in url
    status = mgr.status(now=NOW)
    assert status["remote_status"] == "active" and status["valid"] and status["checked_at"] == NOW


# ------------------------------------------------------------------ renovação pelo status (3.6)
RENEWED_EXP = NOW + 2 * 86400


async def _refresh_with_token(mgr, token, status="active", **kw):
    payload = {"type": "license_status", "iat": NOW, "lid": LID, "status": status, "exp": RENEWED_EXP,
               "token": token}
    async with _client(_status_handler(payload)) as client:
        return await mgr.refresh(client=client, force=True, now=NOW, **kw)


def _saved(mgr):
    return json.loads(mgr.path.read_text())


async def test_renewal_token_from_status_is_installed(mgr):
    old = make_token()
    mgr.install(old, now=NOW)
    new = make_token(claims(exp=RENEWED_EXP, iat=NOW))
    assert await _refresh_with_token(mgr, new)
    saved = _saved(mgr)
    assert saved["token"] == new and saved["remote"]["status"] == "active" and saved["checked_at"] == NOW
    status = mgr.status(now=NOW)
    assert status["valid"] and status["exp"] == RENEWED_EXP and status["remote_status"] == "active"


async def test_status_without_token_does_not_extend_exp(mgr):
    mgr.install(make_token(), now=NOW)
    payload = {"type": "license_status", "iat": NOW, "lid": LID, "status": "active", "exp": RENEWED_EXP}
    async with _client(_status_handler(payload)) as client:
        assert await mgr.refresh(client=client, now=NOW)
    assert mgr.status(now=NOW)["exp"] == NOW + 86400


async def test_renewal_signed_with_response_key_is_rejected(mgr):
    old = make_token()
    mgr.install(old, now=NOW)
    forged = make_token(claims(exp=RENEWED_EXP), key=RESP_PRIVATE)
    forged_r1 = make_token(claims(exp=RENEWED_EXP, kid="r1"), key=RESP_PRIVATE)
    for bad in (forged, forged_r1):
        await _refresh_with_token(mgr, bad)
        assert _saved(mgr)["token"] == old
    assert mgr.status(now=NOW)["valid"]


@pytest.mark.parametrize("overrides", [
    {"lid": LID2},
    {"mid": "GEP-ZZZZ-ZZZZ-ZZZZ-ZZZZ"},
    {"exp": NOW + 86400},  # igual
    {"exp": NOW + 86399},  # menor
])
async def test_renewal_with_other_lid_mid_or_not_greater_exp_is_ignored(mgr, overrides):
    old = make_token()
    mgr.install(old, now=NOW)
    await _refresh_with_token(mgr, make_token(claims(**{"exp": RENEWED_EXP, **overrides})))
    assert _saved(mgr)["token"] == old
    assert mgr.status(now=NOW)["valid"]


@pytest.mark.parametrize("bad", ["GEP1.xx", "", "lixo", 123, ["GEP1"], {"a": 1}, None])
async def test_malformed_renewal_token_does_not_break_license(mgr, bad):
    old = make_token()
    mgr.install(old, now=NOW)
    await _refresh_with_token(mgr, bad)
    status = mgr.status(now=NOW)
    assert _saved(mgr)["token"] == old and status["valid"] and status["remote_status"] == "active"


async def test_renewal_is_not_applied_to_revoked_status(mgr):
    old = make_token()
    mgr.install(old, now=NOW)
    await _refresh_with_token(mgr, make_token(claims(exp=RENEWED_EXP)), status="revoked")
    assert _saved(mgr)["token"] == old and mgr.status(now=NOW)["status"] == "revoked"


async def test_renewal_does_not_log_token_or_email(mgr, caplog):
    mgr.install(make_token(), now=NOW)
    bad = make_token(claims(exp=NOW, email="segredo@x.y"))
    with caplog.at_level("DEBUG", logger=licensing.logger.name):
        await _refresh_with_token(mgr, bad)
        await _refresh_with_token(mgr, make_token(claims(exp=RENEWED_EXP, email="segredo@x.y")))
    assert "segredo@x.y" not in caplog.text and "GEP1." not in caplog.text


def test_renewal_commit_never_overwrites_a_concurrent_install(mgr):
    old, other = make_token(), make_token(claims(lid=LID2))
    mgr.install(old, now=NOW)
    mgr.install(other, now=NOW)  # usuário trocou o token durante o GET
    assert not mgr._commit_remote(old, LID, "active", None, NOW, NOW, make_token(claims(exp=RENEWED_EXP)))
    assert _saved(mgr)["token"] == other


async def test_refresh_network_failure_keeps_license_valid(mgr):
    activate(mgr)

    def boom(request):
        raise httpx.ConnectError("offline", request=request)

    async with _client(boom) as client:
        assert not await mgr.refresh(client=client, now=NOW)
    status = mgr.status(now=NOW)
    assert status["valid"] and status["checked_at"] is None


async def test_remote_revoked_invalidates(mgr):
    mgr.install(make_token(), now=NOW)
    payload = {"type": "license_status", "iat": NOW, "lid": LID, "status": "revoked", "exp": NOW + 86400}
    async with _client(_status_handler(payload)) as client:
        assert await mgr.refresh(client=client, now=NOW)
    status = mgr.status(now=NOW)
    assert status["status"] == "revoked" and not status["valid"] and status["error"]["code"] == "revoked"


async def test_status_with_other_lid_is_rejected(mgr):
    activate(mgr)
    payload = {"type": "license_status", "iat": NOW, "lid": "01OTHEROTHEROTHEROTHEROTHE", "status": "revoked",
               "exp": NOW}
    async with _client(_status_handler(payload)) as client:
        assert not await mgr.refresh(client=client, now=NOW)
    assert mgr.status(now=NOW)["valid"]


@pytest.mark.parametrize("payload", [
    {"type": "update", "iat": NOW, "lid": LID, "status": "revoked", "exp": NOW},  # tipo errado
    {"type": "license_status", "iat": NOW + 3600, "lid": LID, "status": "revoked", "exp": NOW},  # iat futuro
    {"type": "license_status", "iat": NOW, "lid": LID, "status": "weird", "exp": NOW},
])
async def test_bad_status_responses_are_ignored(mgr, payload):
    activate(mgr)
    async with _client(_status_handler(payload)) as client:
        assert not await mgr.refresh(client=client, now=NOW)
    assert mgr.status(now=NOW)["valid"]


async def test_c2_refresh_sends_fresh_nonce_and_requires_echo(mgr):
    activate(mgr)
    calls = []
    payload = {"type": "license_status", "lid": LID, "status": "revoked", "exp": None}
    # resposta antes válida, gravada e reenviada (nonce de outro pedido): rejeitada
    async with _client(_status_handler({**payload, "nonce": "AAAAAAAAAAAAAAAAAAAAAA"}, calls)) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW)
    async with _client(_status_handler(payload, calls, echo_nonce=False)) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW)
    async with _client(_status_handler({**payload, "iat": NOW - 3601}, calls)) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW)
    assert mgr.status(now=NOW)["valid"]
    async with _client(_status_handler(payload, calls)) as client:
        assert await mgr.refresh(client=client, force=True, now=NOW)
    nonces = [c.url.params["nonce"] for c in calls]
    assert len(set(nonces)) == len(nonces) == 4  # um nonce novo por pedido
    assert all(len(licensing.b64url_decode(n)) == 16 for n in nonces)
    assert mgr.status(now=NOW)["status"] == "revoked"


async def test_status_replay_with_older_iat_is_ignored(mgr):
    mgr.install(make_token(), now=NOW)
    revoked = {"type": "license_status", "iat": NOW, "lid": LID, "status": "revoked", "exp": NOW}
    replay = {"type": "license_status", "iat": NOW - 10, "lid": LID, "status": "active", "exp": NOW}
    async with _client(_status_handler(revoked)) as client:
        await mgr.refresh(client=client, now=NOW)
    async with _client(_status_handler(replay)) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW + 1)
    assert mgr.status(now=NOW)["status"] == "revoked"


async def test_oversized_and_malformed_responses(mgr):
    activate(mgr)
    handlers = [
        lambda r: httpx.Response(200, content=b"x" * (licensing.MAX_RESPONSE_BYTES + 1)),
        lambda r: httpx.Response(200, content=b"{not json"),
        lambda r: httpx.Response(302, headers={"Location": "https://evil.example/"}),
        lambda r: httpx.Response(500),
    ]
    for handler in handlers:
        async with _client(handler) as client:
            assert not await mgr.refresh(client=client, force=True, now=NOW)
    assert mgr.status(now=NOW)["valid"]


def test_new_client_is_safe():
    client = licensing.new_client()
    try:
        assert client.follow_redirects is False
        assert client.timeout.connect == licensing.HTTP_TIMEOUT
        assert client.headers["accept-encoding"] == "identity"  # C6
    finally:
        asyncio.run(client.aclose())


async def test_c6_size_limit_is_on_raw_bytes_and_compression_is_refused():
    bomb = gzip.compress(b"0" * (10 * 1024 * 1024))  # ~10 KB que viram 10 MB
    assert len(bomb) < licensing.MAX_RESPONSE_BYTES

    async def stream(data, chunk=8192):
        for i in range(0, len(data), chunk):
            yield data[i:i + chunk]

    cases = [
        (lambda r: httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(bomb)),
         "bad_encoding"),
        (lambda r: httpx.Response(200, content=stream(b" " * (licensing.MAX_RESPONSE_BYTES + 1))), "too_large"),
    ]
    for handler, code in cases:
        async with _client(handler) as client:
            with pytest.raises(LicenseError) as info:
                await licensing.fetch_json(client, "https://api.example/x")
        assert info.value.code == code
    seen = []

    def plain(request):
        seen.append(request.headers.get("accept-encoding"))
        return httpx.Response(200, content=stream(b'{"ok": true}'))

    async with licensing.new_client(transport=httpx.MockTransport(plain)) as client:
        assert await licensing.fetch_json(client, "https://api.example/x") == {"ok": True}
    assert seen == ["identity"]


async def test_b1_total_deadline_is_network_error(monkeypatch):
    monkeypatch.setattr(licensing, "REQUEST_DEADLINE", 0.05)

    async def trickle():  # cada bloco chega antes do timeout por operação, mas o total não acaba
        for _ in range(100):
            await asyncio.sleep(0.02)
            yield b" "

    async with _client(lambda r: httpx.Response(200, content=trickle())) as client:
        started = time.monotonic()
        with pytest.raises(licensing.Unreachable):
            await licensing.fetch_json(client, "https://api.example/x")
    assert time.monotonic() - started < 1


async def test_c3_status_and_transport_errors_are_not_unreachable():
    def broken(request):
        raise httpx.RemoteProtocolError("truncado", request=request)

    for handler, code in [(lambda r: httpx.Response(503), "http_status"), (broken, "transport_error")]:
        async with _client(handler) as client:
            with pytest.raises(LicenseError) as info:
                await licensing.fetch_json(client, "https://api.example/x")
        assert info.value.code == code
    for error in (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout):
        def offline(request, error=error):
            raise error("x", request=request)
        async with _client(offline) as client:
            with pytest.raises(licensing.Unreachable):
                await licensing.fetch_json(client, "https://api.example/x")


# ------------------------------------------------------------------ B4 e M4: gravação
async def test_b4_reinstall_same_lid_keeps_remote_revocation(mgr):
    mgr.install(make_token(), now=NOW)
    payload = {"type": "license_status", "lid": LID, "status": "revoked", "exp": None}
    async with _client(_status_handler(payload)) as client:
        assert await mgr.refresh(client=client, now=NOW)
    # reinstalar o mesmo token (ou outro token do mesmo lid) não apaga a revogação
    status = mgr.install(make_token(claims(exp=NOW + 999_999)), now=NOW + 5)
    assert status["status"] == "revoked" and status["checked_at"] == NOW
    # token de outro lid começa sem status remoto
    status = mgr.install(make_token(claims(lid=LID2)), now=NOW + 6)
    assert status["status"] == "revalidation_required" and status["remote_status"] is None
    assert status["checked_at"] is None


def test_m4_concurrent_writes_use_unique_temps(mgr):
    tokens = [make_token(), make_token(claims(lid=LID2))]
    errors = []

    def worker(n):
        try:
            for i in range(25):
                if (n + i) % 5 == 4:
                    mgr.remove()
                else:
                    mgr.install(tokens[(n + i) % 2], now=NOW)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert [p.name for p in mgr.path.parent.iterdir() if p.name.endswith(".tmp")] == []
    if mgr.path.exists():
        assert json.loads(mgr.path.read_text())["token"] in tokens
        if os.name == "posix":
            assert (mgr.path.stat().st_mode & 0o777) == 0o600


def test_m4_refresh_commit_never_overwrites_a_concurrent_install(mgr, monkeypatch):
    old, new = make_token(), make_token(claims(lid=LID2))
    mgr.install(old, now=NOW)
    original_load = mgr._load
    inside = threading.Event()

    def slow_load():
        data = original_load()
        if threading.current_thread().name == "commit":
            inside.set()
            time.sleep(0.3)  # janela do TOCTOU: entre reler/comparar e salvar
        return data

    monkeypatch.setattr(mgr, "_load", slow_load)
    results = []
    commit = threading.Thread(name="commit", target=lambda: results.append(
        mgr._commit_remote(old, LID, "active", None, NOW, NOW)))
    commit.start()
    assert inside.wait(2)
    mgr.install(new, now=NOW)  # precisa esperar o commit; senão o commit gravaria o token antigo por cima
    commit.join()
    saved = json.loads(mgr.path.read_text())
    assert saved["token"] == new and saved["remote"] is None
    assert results == [True]


def online(lic, status="active"):
    """Faz o LicenseManager falar com uma API falsa (MockTransport) que responde `status` com iat atual."""
    def handler(request):
        body = {"type": "license_status", "iat": int(time.time()), "lid": LID, "status": status, "exp": None,
                "nonce": request.url.params.get("nonce")}
        return httpx.Response(200, json=make_envelope(body))

    lic._response_keys = RKEYS
    lic._client_factory = lambda: _client(handler)
    return lic


# ------------------------------------------------------------------ rotas locais
@pytest.fixture
async def http(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    manager = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="agent-t",
                      state_path=tmp_path / "ws.json")
    lic = online(LicenseManager(tmp_path / "license.json", keys=KEYS, machine_id_fn=lambda: MID))
    app = create_app(manager, restore=False, license_manager=lic, ui_token="ui-t")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer ui-t"}) as client:
        client.manager = manager
        yield client


async def test_license_routes(http):
    assert (await http.get("/api/license", headers={"Authorization": "Bearer x"})).status_code == 401
    assert (await http.get("/api/license", headers={"Authorization": "Bearer agent-t"})).status_code == 401
    status = (await http.get("/api/license")).json()
    assert status["machine_id"] == MID and status["status"] == "none"

    bad = await http.put("/api/license", json={"token": make_token(claims(kid="nope"))})
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "unknown_kid"

    # usa o relógio real: o token precisa valer agora
    import time
    now = int(time.time())
    token = make_token(claims(iat=now, nbf=now, exp=now + 3600))
    ok = await http.put("/api/license", json={"token": token})
    assert ok.status_code == 200 and ok.json()["valid"] and ok.json()["plan"] == "pro"
    assert (await http.get("/api/license")).json()["lid"] == LID

    gone = await http.delete("/api/license")
    assert gone.status_code == 200 and gone.json()["status"] == "none"



# ------------------------------------------------------------------ M2: token da UI separado
async def test_m2_agent_token_cannot_touch_license_or_ui_routes(http):
    from geppetto_app.manager import Agent

    http.manager.agents["ag_x"] = Agent(
        id="ag_x", workspace_id="nada", role="orchestrator", profile_id="p", provider_id="p", adapter="claude",
        model="m", title="t", cwd=".", status="idle")
    agent = {"Authorization": f"Bearer {http.manager.issue_agent_token('ag_x')}"}
    for method, path in [("GET", "/api/license"), ("PUT", "/api/license"), ("DELETE", "/api/license"),
                         ("GET", "/api/state"), ("GET", "/api/settings"), ("PUT", "/api/settings"),
                         ("POST", "/api/scan"), ("POST", "/api/workspaces")]:
        res = await http.request(method, path, headers=agent, json={})
        assert res.status_code == 401, (method, path)
        res = await http.request(method, path, headers={"X-Geppetto-Token": "agent-t", "Authorization": ""},
                                 json={})
        assert res.status_code == 401, (method, path)
        assert (await http.request(method, path + "?token=agent-t", headers={"Authorization": ""},
                                   json={})).status_code == 401
    # hooks, statusLine e MCP: só o token dos agentes
    assert (await http.post("/hook/nada/Stop", json={})).status_code == 401  # token da UI
    assert (await http.post("/hook/ag_x/Stop", json={}, headers=agent)).status_code == 200
    assert (await http.post("/hook/ag_x/Stop", json={}, headers={"Authorization": "Bearer agent-t"})).status_code == 401
    assert (await http.post("/statusline/nada", json={})).status_code == 401
    assert (await http.post("/statusline/nada", json={}, headers=agent)).status_code == 403  # de outro agente
    assert (await http.post("/statusline/ag_x", json={}, headers=agent)).status_code == 200
    assert (await http.get("/mcp/nada/agents")).status_code == 401
    assert (await http.get("/mcp/nada/agents", headers=agent)).status_code == 404  # passou do auth
    assert (await http.get("/api/state")).status_code == 200


async def test_m2_license_broadcast_has_no_email(http):
    queue = http.manager.subscribe()
    now = int(time.time())
    assert (await http.put("/api/license", json={"token": make_token(claims(iat=now, nbf=now, exp=now + 60))})
            ).status_code == 200
    await http.delete("/api/license")
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    licenses = [e for e in events if e.get("type") == "license"]
    assert [e["license"] for e in licenses] == [{"status": "active", "plan": "pro", "exp": now + 60},
                                                {"status": "none", "plan": None, "exp": None}]
    assert "a@b.c" not in json.dumps(events)


def test_m2_websocket_requires_ui_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    manager = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="agent-t",
                      state_path=tmp_path / "ws.json")
    app = create_app(manager, restore=False, ui_token="ui-t",
                     license_manager=LicenseManager(tmp_path / "l.json", keys=KEYS, machine_id_fn=lambda: MID))
    client = TestClient(app, base_url="http://127.0.0.1")
    for bad in ("agent-t", "", "x"):
        with pytest.raises(WebSocketDisconnect) as info:
            with client.websocket_connect(f"/ws?token={bad}") as ws:
                ws.receive_json()
        assert info.value.code == 4401
    with client.websocket_connect("/ws?token=ui-t") as ws:
        assert "workspaces" in ws.receive_json()


def test_m2_desktop_backend_uses_distinct_ui_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path))
    from geppetto_app import desktop

    backend = desktop.Backend(port=1)
    assert backend.ui_token and backend.token and backend.ui_token != backend.token
    assert backend.manager.token == backend.token  # é este que vai para env/hooks/MCP dos CLIs


# ------------------------------------------------------------------ B6: machine id fora do event loop
async def test_b6_machine_id_never_runs_on_event_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    from geppetto_app import update
    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    async def no_updates(manager, client=None):
        await asyncio.sleep(3600)

    monkeypatch.setattr(update, "check_for_updates", no_updates)
    loop_thread = threading.get_ident()
    threads = []
    warmed = threading.Event()

    def mid():
        threads.append(threading.get_ident())
        warmed.set()
        return MID

    lic = LicenseManager(tmp_path / "license.json", keys=KEYS, response_keys=RKEYS, machine_id_fn=mid)
    manager = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                      state_path=tmp_path / "ws.json")
    app = create_app(manager, restore=False, license_manager=lic)
    async with app.router.lifespan_context(app):
        assert await asyncio.to_thread(warmed.wait, 2)  # sem token salvo: só o aquecimento chama o machine id
        now = int(time.time())
        await asyncio.to_thread(lic.install, make_token(claims(iat=now, nbf=now, exp=now + 3600)))
        payload = {"type": "license_status", "lid": LID, "status": "active", "exp": None}

        def handler(request):
            return httpx.Response(200, json=make_envelope({"iat": int(time.time()), **payload,
                                                           "nonce": request.url.params["nonce"]}))

        async with _client(handler) as client:
            assert await lic.refresh(client=client, force=True)
        tasks_before = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
    assert threads and loop_thread not in threads
    # no shutdown as tarefas de fundo foram canceladas E aguardadas (nada pendente)
    assert all(t.done() for t in tasks_before if "revalidate" in repr(t) or "no_updates" in repr(t))


# ------------------------------------------------------------------ Vetor Oficial e Novas Features
OFFICIAL_VECTOR = {
    "license_keys": {
        "l1": "_AsSZrEqJtc0TxgdTMZpie2htgVCwVZzaCVIEWwNxuQ"
    },
    "response_keys": {
        "r1": "SGWS8Lu2ZCZRPRpQY6DR4e1v-PS9PoQOzrNtzPBrEZQ"
    },
    "token": "GEP1.eyJ2IjoxLCJraWQiOiJsMSIsImxpZCI6IjAxQVJaM05ERUtUU1Y0UlJGRlE2OUc1RkFWIiwicGxhbiI6InBybyIsImVtYWlsIjoiY2xpZW50ZUBleGFtcGxlLmNvbSIsIm1pZCI6IkdFUC1HT1lGLU1XUEEtMkZOSS00UFZDIiwic2VhdHMiOjIsImlhdCI6MTc5NDY2NTUxMCwibmJmIjoxNzk0NjY1MjEwLCJleHAiOjE3OTc1MTY3MTAsImVudCI6W119.5kj5aRVGbVisQWiUowNNbya1r0O4UQeGTNjqpUtgpc1VoXukvCOIx4JGDzHWamTCW8MY8yuZjtqxzw56XvupAA",
    "request_nonce": "-N3ETJynjCLswPSyEJG85w",
    "envelope": {
        "payload": "eyJ0eXBlIjoidXBkYXRlIiwiaWF0IjoxNzk0NjY1NTEwLCJub25jZSI6Ii1OM0VUSnluakNMc3dQU3lFSkc4NXciLCJwbGF0Zm9ybSI6Im1hY29zLWFybTY0IiwiY2hhbm5lbCI6InN0YWJsZSIsInZlcnNpb24iOiIxLjQuMCIsInJlbGVhc2VkX2F0IjoiMjAyNi0xMS0xMFQxNDowMDowMFoiLCJub3Rlc191cmwiOiJodHRwczovL2dlcHBldHRvLmV4YW1wbGUvbm90YXMvMS40LjAiLCJkb3dubG9hZF91cmwiOiJodHRwczovL2Rvd25sb2Fkcy5nZXBwZXR0by5leGFtcGxlL0dlcHBldHRvLTEuNC4wLW1hY29zLWFybTY0LmRtZyIsInNoYTI1NiI6IjAxMjM0NTY3ODlhYmNkZWYwMTIzNDU2Nzg5YWJjZGVmMDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWYiLCJtaW5fc3VwcG9ydGVkIjoiMS4yLjAifQ",
        "kid": "r1",
        "sig": "euM-jjsOGRey0eRxIpzCR7H-XkHmPMQ4YkNwtFUawxHApM2hDxZzmuc5pXFW0bZYI8ruogI9TgssySbq5DOoBA"
    },
    "mid": {
        "hardware_id": "12345678-90AB-CDEF-1234-567890ABCDEF",
        "mid": "GEP-GOYF-MWPA-2FNI-4PVC"
    }
}


def test_official_integration_vectors():
    # 1. Machine ID derivation
    assert licensing.format_machine_id(OFFICIAL_VECTOR["mid"]["hardware_id"]) == OFFICIAL_VECTOR["mid"]["mid"]

    # 2. Token verification with license keys
    lic = licensing.verify_token(
        OFFICIAL_VECTOR["token"],
        OFFICIAL_VECTOR["mid"]["mid"],
        keys=licensing.load_public_keys(OFFICIAL_VECTOR["license_keys"]),
        now=1794665510,
    )
    assert lic.lid == "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert lic.plan == "pro"
    assert lic.seats == 2

    # 3. Token verification with response keys fails
    with pytest.raises(LicenseError):
        licensing.verify_token(
            OFFICIAL_VECTOR["token"],
            OFFICIAL_VECTOR["mid"]["mid"],
            keys=licensing.load_public_keys(OFFICIAL_VECTOR["response_keys"]),
            now=1794665510,
        )

    # 4. Envelope verification with response keys
    env = licensing.verify_envelope(
        OFFICIAL_VECTOR["envelope"],
        "update",
        nonce=OFFICIAL_VECTOR["request_nonce"],
        keys=licensing.load_public_keys(OFFICIAL_VECTOR["response_keys"]),
        now=1794665510,
    )
    assert env.get("version") == "1.4.0"

    # 5. Envelope verification with license keys fails
    with pytest.raises(LicenseError):
        licensing.verify_envelope(
            OFFICIAL_VECTOR["envelope"],
            "update",
            nonce=OFFICIAL_VECTOR["request_nonce"],
            keys=licensing.load_public_keys(OFFICIAL_VECTOR["license_keys"]),
            now=1794665510,
        )


def test_dev_keys_and_api_base(monkeypatch):
    lkeys = licensing.load_public_keys(licensing.LICENSE_KEYS)
    assert "l1" in lkeys
    assert "lic-dev-01" not in lkeys
    rkeys = licensing.load_public_keys(licensing.RESPONSE_KEYS)
    assert "r1" in rkeys
    assert "res-dev-01" not in rkeys

    monkeypatch.setenv("GEPPETTO_API_URL", "http://geppetto-api.test")
    assert licensing.api_base() == "http://geppetto-api.test"

    monkeypatch.setenv("GEPPETTO_API_URL", "http://geppetto-api.test:8080")
    assert licensing.api_base() == "http://geppetto-api.test:8080"


async def test_clock_rollback_protection(mgr):
    activate(mgr)
    # Relógio avança
    st = mgr.status(now=NOW + 2000)
    assert st["valid"] and st["status"] == "active"
    saved = json.loads(mgr.path.read_text())
    assert saved["max_seen_time"] == NOW + 2000

    # Relógio recua mais que CLOCK_ROLLBACK_TOLERANCE (600s): NOW < 2000 - 600
    st_rollback = mgr.status(now=NOW)
    assert not st_rollback["valid"]
    assert st_rollback["status"] == "invalid"
    assert st_rollback["error"]["code"] == "clock_rollback"
    assert st_rollback["lid"] == LID and st_rollback["plan"] == "pro"
    assert mgr.due(now=NOW) is True

    # Instalação com token de iat antigo (< max_seen_time) levanta clock_rollback
    with pytest.raises(LicenseError) as exc_info:
        mgr.install(make_token(claims(iat=NOW - 100, nbf=NOW - 100)), now=NOW)
    assert exc_info.value.code == "clock_rollback"

    # Instalação com token de iat >= max_seen_time passa (não levanta) e avança max_seen_time
    new_token = make_token(claims(iat=NOW + 3000, nbf=NOW - 100, exp=NOW + 86400 * 2))
    st_installed = mgr.install(new_token, now=NOW)
    assert json.loads(mgr.path.read_text())["max_seen_time"] == NOW + 3000
    # Como o relógio ainda está em NOW (< 3000 - 600), status fica invalid com clock_rollback
    assert st_installed["error"]["code"] == "clock_rollback"
    # Quando o relógio local é ajustado para o tempo do novo token, fica ativo
    st_adjusted = mgr.status(now=NOW + 3000)
    assert st_adjusted["valid"] and st_adjusted["status"] == "active"

    # Força rollback novamente (recua para NOW + 1000 < 3000 - 600)
    assert mgr.status(now=NOW + 1000)["error"]["code"] == "clock_rollback"

    # Refresh online bem-sucedido ressincroniza max_seen_time e destrava o rollback
    payload = {"type": "license_status", "iat": NOW + 1000, "lid": LID, "status": "active", "exp": NOW + 86400 * 2}
    async with _client(_status_handler(payload)) as client:
        refreshed = await mgr.refresh(client=client, now=NOW + 1000)
        assert refreshed

    st_after = mgr.status(now=NOW + 1000)
    assert st_after["valid"] and st_after["status"] == "active"
    assert st_after["error"] is None


async def test_telemetry_params_and_uptime_reset(mgr, monkeypatch):
    monkeypatch.setattr(licensing, "__version__", "0.9.6")
    mgr.install(make_token(), now=NOW)
    calls = []
    payload = {"type": "license_status", "iat": NOW, "lid": LID, "status": "active", "exp": NOW + 86400}
    async with _client(_status_handler(payload, calls)) as client:
        await mgr.refresh(client=client, now=NOW)

    assert len(calls) == 1
    params = calls[0].url.params
    assert params["mid"] == MID
    assert "v" in params
    assert "platform" in params
    assert "uptime_s" in params
    assert int(params["uptime_s"]) >= 0

    saved = json.loads(mgr.path.read_text())
    assert saved["uptime_s"] == 0


async def test_post_license_refresh_route(tmp_path):
    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    real_now = int(time.time())
    token = make_token(claims(iat=real_now, nbf=real_now, exp=real_now + 86400))
    lic = LicenseManager(tmp_path / "license.json", keys=KEYS, response_keys=RKEYS, machine_id_fn=lambda: MID)
    lic.install(token, now=real_now)
    manager = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                      state_path=tmp_path / "ws.json")
    app = create_app(manager, restore=False, license_manager=lic)

    payload = {"type": "license_status", "iat": real_now, "lid": LID, "status": "active", "exp": real_now + 86400}

    def handler(request):
        body = {"iat": real_now, **payload, "nonce": request.url.params.get("nonce")}
        return httpx.Response(200, json=make_envelope(body))

    lic._client_factory = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
        # Sem auth falha 401
        res = await client.post("/api/license/refresh")
        assert res.status_code == 401

        # Com auth passa
        res = await client.post("/api/license/refresh", headers={"Authorization": "Bearer t"})
        assert res.status_code == 200
        data = res.json()
        assert data["valid"] is True
        assert data["lid"] == LID
        assert data["remote_status"] == "active"


# ------------------------------------------------------------------ bloqueio sem licença ativa
from test_desktop_app import FakeTerminal, _settings_dict, fake_claude_on_path  # noqa: E402,F401


def _valid_token(**over):
    now = int(time.time())
    return make_token(claims(iat=now, nbf=now, exp=now + 3600, **over))


async def _gate(tmp_path, monkeypatch, *, open_sessions=True, token=None):
    """App com restore=True, sessão aberta (com RC) gravada em disco e licença (ou não) em `license.json`."""
    from geppetto_app import update
    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))

    async def no_updates(_manager):
        return None

    monkeypatch.setattr(update, "check_for_updates", no_updates)
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings_dict())
    cwd = tmp_path / "proj"
    cwd.mkdir()
    state = tmp_path / "ws.json"

    seed = Manager(store, base_url="http://127.0.0.1:1", token="agent-t", terminal_factory=FakeTerminal,
                   state_path=state)
    await seed.start(restore=False)
    ws = await seed.create_workspace("Proj", str(cwd))
    seed.agents[ws.orchestrator_id].remote_control = True
    if not open_sessions:
        await seed.close_workspace(ws.id)
    seed._save_state()
    await seed.shutdown()
    FakeTerminal.instances.clear()

    manager = Manager(store, base_url="http://127.0.0.1:1", token="agent-t", terminal_factory=FakeTerminal,
                      state_path=state)

    async def no_scan():
        return {}

    manager.scan = no_scan
    lic = online(LicenseManager(tmp_path / "license.json", keys=KEYS, machine_id_fn=lambda: MID))
    if token:
        lic.install(token)  # o envelope GEPR1 vem do boot (API falsa), como num contato online real
    app = create_app(manager, restore=True, license_manager=lic, ui_token="ui-t")
    return app, manager, lic, ws


def _ui(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
                             headers={"Authorization": "Bearer ui-t"})


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_startup_without_license_starts_no_cli(tmp_path, monkeypatch):
    app, manager, _lic, ws = await _gate(tmp_path, monkeypatch)
    async with app.router.lifespan_context(app):
        assert ws.id in manager.workspaces and manager.workspaces[ws.id].open
        assert FakeTerminal.instances == []
        assert not any(a.terminal for a in manager.agents.values())
        assert manager.snapshot()["license"] == {"status": "none", "plan": None, "exp": None}


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_startup_with_expired_license_starts_no_cli(tmp_path, monkeypatch):
    now = int(time.time())
    expired = make_token(claims(iat=now - 7200, nbf=now - 7200, exp=now - 3600))
    app, manager, lic, _ws = await _gate(tmp_path, monkeypatch)
    lic._save({"token": expired})
    async with app.router.lifespan_context(app):
        assert FakeTerminal.instances == []
        assert manager.snapshot()["license"]["status"] == "expired"


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_startup_with_license_resumes_open_sessions(tmp_path, monkeypatch):
    app, manager, _lic, ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    async with app.router.lifespan_context(app):
        assert len(FakeTerminal.instances) == 1
        assert any("--remote-control=" in a for a in FakeTerminal.instances[0].argv)
        assert manager.snapshot()["license"]["status"] == "active"


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_activating_license_starts_open_orchestrators(tmp_path, monkeypatch):
    app, manager, _lic, ws = await _gate(tmp_path, monkeypatch)
    async with app.router.lifespan_context(app), _ui(app) as http:
        assert FakeTerminal.instances == []
        ok = await http.put("/api/license", json={"token": _valid_token()})
        assert ok.status_code == 200
        assert len(FakeTerminal.instances) == 1
        assert manager.agents[manager.workspaces[ws.id].orchestrator_id].terminal is not None


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_removing_license_kills_running_terminals(tmp_path, monkeypatch):
    app, manager, _lic, ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    async with app.router.lifespan_context(app), _ui(app) as http:
        term = FakeTerminal.instances[0]
        assert not term.killed
        assert (await http.delete("/api/license")).status_code == 200
        assert term.killed
        await asyncio.sleep(0.05)
        assert not any(a.terminal for a in manager.agents.values())
        assert manager.workspaces[ws.id].open  # a sessão fica salva, só sem processo
        # voltando a ter licença, a sessão sobe de novo
        assert (await http.put("/api/license", json={"token": _valid_token()})).status_code == 200
        assert len(FakeTerminal.instances) == 2 and not FakeTerminal.instances[1].killed


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_revoked_license_on_refresh_kills_terminals(tmp_path, monkeypatch):
    app, manager, lic, _ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    async with app.router.lifespan_context(app), _ui(app) as http:
        term = FakeTerminal.instances[0]
        revoked = {"valid": False, "status": "revoked", "plan": "pro", "exp": 1}
        monkeypatch.setattr(lic, "status", lambda now=None: revoked)

        async def changed(**_kw):
            return True

        lic.refresh = changed
        res = await http.post("/api/license/refresh")
        assert res.status_code == 200
        assert term.killed
        assert manager.snapshot()["license"]["status"] == "revoked"


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_routes_blocked_without_license(tmp_path, monkeypatch):
    app, manager, _lic, ws = await _gate(tmp_path, monkeypatch)
    orch = ws.orchestrator_id
    async with app.router.lifespan_context(app), _ui(app) as http:
        blocked = [
            ("POST", "/api/workspaces", {"name": "x", "cwd": str(tmp_path)}),
            ("POST", f"/api/workspaces/{ws.id}/resume", {}),
            ("POST", f"/api/workspaces/{ws.id}/orchestrator", {}),
            ("POST", f"/api/workspaces/{ws.id}/sessions", {"provider": "claude"}),
            ("POST", f"/api/workspaces/{ws.id}/demand", {"text": "oi"}),
            ("POST", f"/api/agents/{orch}/reopen", {}),
            ("POST", f"/api/agents/{orch}/remote-control", {"enabled": True}),
        ]
        for method, path, body in blocked:
            res = await http.request(method, path, json=body)
            assert res.status_code == 403, path
            assert res.json()["detail"] == "Licença ativa necessária."
        agent = {"Authorization": f"Bearer {manager.issue_agent_token(orch)}"}
        for path, body in [(f"/mcp/{ws.id}/spawn", {"executor": "x", "prompt": "p"}),
                           (f"/mcp/{ws.id}/send", {"agent_id": orch, "message": "m"})]:
            assert (await http.post(path, json=body, headers=agent)).status_code in (401, 403), path  # sem licença o CLI já foi encerrado (token revogado)
        assert FakeTerminal.instances == []
        # continuam abertas
        for method, path in [("GET", "/api/state"), ("GET", "/api/settings"), ("GET", "/api/license")]:
            assert (await http.request(method, path)).status_code == 200, path


def test_websocket_snapshot_has_license_and_input_is_blocked(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    manager = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="agent-t",
                      state_path=tmp_path / "ws.json")
    lic = online(LicenseManager(tmp_path / "license.json", keys=KEYS, machine_id_fn=lambda: MID))
    written = []
    manager.write_input = lambda agent_id, data: written.append(data)
    app = create_app(manager, restore=False, license_manager=lic, ui_token="ui-t")
    with TestClient(app, base_url="http://127.0.0.1") as client, client.websocket_connect("/ws?token=ui-t") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert snap["license"] == {"status": "none", "plan": None, "exp": None}
        ws.send_json({"type": "input", "id": "a1", "data": "x"})
        ws.send_json({"type": "resize", "id": "a1", "rows": 1, "cols": 1})
        # ativar a licença libera o input
        assert client.put("/api/license", json={"token": _valid_token()},
                          headers={"Authorization": "Bearer ui-t"}).status_code == 200
        ws.send_json({"type": "input", "id": "a1", "data": "y"})
        for _ in range(100):
            if written:
                break
            time.sleep(0.02)
        assert written == ["y"]


# ------------------------------------------------------------------ revalidação ao abrir o app
async def test_boot_checks_status_online_before_manager_start(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    from geppetto_app import update
    from geppetto_app.manager import Manager
    from geppetto_app.server import create_app
    from geppetto_app.settings import SettingsStore

    async def no_updates(manager, client=None):
        await asyncio.sleep(3600)

    monkeypatch.setattr(update, "check_for_updates", no_updates)
    calls = []

    def handler(request):
        calls.append(request)
        body = {"type": "license_status", "iat": int(time.time()), "lid": LID, "status": "revoked",
                "exp": None, "nonce": request.url.params["nonce"]}
        return httpx.Response(200, json=make_envelope(body))

    lic = LicenseManager(tmp_path / "license.json", keys=KEYS, response_keys=RKEYS, machine_id_fn=lambda: MID,
                         client_factory=lambda: _client(handler))
    now = int(time.time())
    lic.install(make_token(claims(iat=now, nbf=now, exp=now + 3600)))
    data = json.loads(lic.path.read_text())
    data["checked_at"] = now - 10  # checado há 10 s: o intervalo de 24 h NÃO venceu
    lic.path.write_text(json.dumps(data))

    manager = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                      state_path=tmp_path / "ws.json")
    seen = {}
    original_start = manager.start

    async def spy_start(restore=True):
        seen["licensed_at_start"] = manager.is_licensed()
        seen["calls_at_start"] = len(calls)
        await original_start(restore=restore)

    monkeypatch.setattr(manager, "start", spy_start)
    app = create_app(manager, restore=False, license_manager=lic)
    async with app.router.lifespan_context(app):
        pass
    assert seen["calls_at_start"] == 1 and calls[0].method == "GET"
    assert calls[0].url.path == f"/v1/licenses/{LID}/status"
    assert seen["licensed_at_start"] is False  # revogada: nada sobe no boot


async def test_refresh_expired_local_token_still_queries_and_installs_renewal(mgr):
    mgr.install(make_token(), now=NOW)
    later = NOW + 86400 + 100  # token local já expirou
    assert mgr.status(now=later)["status"] == "expired"
    new = make_token(claims(exp=later + 86400, iat=later, nbf=later - 300))
    payload = {"type": "license_status", "iat": later, "lid": LID, "status": "active", "exp": later + 86400,
               "token": new}
    calls = []
    async with _client(_status_handler(payload, calls)) as client:
        assert await mgr.refresh(client=client, force=True, now=later)
    assert len(calls) == 1 and _saved(mgr)["token"] == new
    assert mgr.status(now=later)["valid"]


async def test_refresh_expired_token_of_other_machine_is_not_queried(mgr):
    mgr.install(make_token(), now=NOW)
    other = LicenseManager(mgr.path, keys=KEYS, response_keys=RKEYS, machine_id_fn=lambda: "GEP-OTHR-OTHR-OTHR-OTHR")
    calls = []
    payload = {"type": "license_status", "iat": NOW, "lid": LID, "status": "active", "exp": None}
    async with _client(_status_handler(payload, calls)) as client:
        assert not await other.refresh(client=client, force=True, now=NOW + 86400 + 100)
    assert calls == []


# ------------------------------------------------------------------ corte imediato (released, telemetria, polling)
def _payload(status, **kw):
    return {"type": "license_status", "lid": LID, "status": status, "exp": NOW + 86400, **kw}


async def test_remote_released_invalidates(mgr):
    mgr.install(make_token(), now=NOW)
    async with _client(_status_handler(_payload("released"))) as client:
        assert await mgr.refresh(client=client, now=NOW)
    status = mgr.status(now=NOW)
    assert status["status"] == "released" and not status["valid"]
    assert status["remote_status"] == "released" and status["error"]["code"] == "released"


async def test_reinstall_newer_iat_clears_released(mgr):
    mgr.install(make_token(), now=NOW)
    async with _client(_status_handler(_payload("released"))) as client:
        assert await mgr.refresh(client=client, now=NOW)
    # mesmo token / iat não maior: segue liberado
    assert mgr.install(make_token(), now=NOW + 5)["status"] == "released"
    # token novo (iat maior) do mesmo lid: reativação
    status = mgr.install(make_token(claims(iat=NOW + 2)), now=NOW + 6)
    # reativação limpa o "released" e exige um contato online novo antes de valer
    assert status["status"] == "revalidation_required" and not status["valid"]
    assert status["remote_status"] is None and status["checked_at"] is None
    seed_envelope(mgr.path, iat=NOW + 6)
    assert mgr.status(now=NOW + 6)["status"] == "active"


async def test_telemetry_only_on_first_check_and_hourly(mgr, monkeypatch):
    monkeypatch.setattr(licensing, "__version__", "0.9.6")
    monkeypatch.delenv("GEPPETTO_API_URL", raising=False)
    mgr.install(make_token(), now=NOW)
    calls = []
    handler = _status_handler(_payload("active"), calls)
    async with _client(handler) as client:
        assert await mgr.refresh(client=client, now=NOW)
        data = _saved(mgr)
        data["uptime_s"] = 500
        mgr.path.write_text(json.dumps(data))
        await mgr.refresh(client=client, now=NOW + 30)
        await mgr.refresh(client=client, now=NOW + 60)
        assert _saved(mgr)["uptime_s"] == 500  # acumulador preservado
        await mgr.refresh(client=client, now=NOW + licensing.TELEMETRY_INTERVAL)
    assert len(calls) == 4
    first, mid1, mid2, hourly = (c.url.params for c in calls)
    assert {"v", "platform", "uptime_s"} <= set(first)
    for params in (mid1, mid2):
        assert set(params) == {"mid", "nonce"}
    assert {"v", "platform", "uptime_s"} <= set(hourly) and int(hourly["uptime_s"]) >= 500
    assert _saved(mgr)["uptime_s"] == 0 and _saved(mgr)["telemetry_checked_at"] == NOW + licensing.TELEMETRY_INTERVAL


@pytest.mark.parametrize("version", ["0.9.6-beta.1", "0.9.6.1"])
async def test_telemetry_omits_v_for_non_xyz_versions(mgr, monkeypatch, version):
    monkeypatch.setattr(licensing, "__version__", version)
    mgr.install(make_token(), now=NOW)
    calls = []
    async with _client(_status_handler(_payload("active"), calls)) as client:
        assert await mgr.refresh(client=client, now=NOW)
    assert len(calls) == 1
    params = calls[0].url.params
    assert "v" not in params
    assert "platform" in params and "uptime_s" in params
    assert mgr.status(now=NOW)["remote_status"] == "active"


async def _run_loop(mgr, events, *, until, poll=0.01, timeout=3):
    task = asyncio.create_task(mgr.revalidate_forever(events.append, poll=poll))
    try:
        for _ in range(int(timeout / 0.01)):
            if until():
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_revalidate_forever_fires_when_token_expires_locally(mgr, monkeypatch):
    real = time.time()
    activate(mgr, make_token(claims(iat=int(real) - 100, nbf=int(real) - 100, exp=int(real) + 2)), now=int(real))

    async def no_refresh(*a, **k):
        return False
    monkeypatch.setattr(mgr, "refresh", no_refresh)
    events = []
    await _run_loop(mgr, events, until=lambda: bool(events), poll=30)
    assert events and events[0]["license"]["status"] == "expired"


@pytest.mark.parametrize("remote", ["revoked", "released"])
async def test_revalidate_forever_fires_on_remote_revocation(mgr, monkeypatch, remote):
    real = time.time()
    mgr.install(make_token(claims(iat=int(real) - 100, nbf=int(real) - 100, exp=int(real) + 86400)), now=real)
    monkeypatch.setattr(licensing, "RECHECK_INTERVAL", 0)
    payload = _payload(remote)
    events = []

    def handler(request):
        body = {"iat": int(time.time()), "nonce": request.url.params.get("nonce"), **payload}
        return httpx.Response(200, json=make_envelope(body))

    orig = mgr.refresh

    async def refresh(**k):
        async with _client(handler) as client:
            return await orig(client=client, force=True)
    monkeypatch.setattr(mgr, "refresh", refresh)
    await _run_loop(mgr, events, until=lambda: bool(events))
    assert events and events[0]["license"]["status"] == remote
