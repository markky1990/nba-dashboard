"""Late-news alerts: spotting news, describing the pick changes, encrypting and signing the phone alert, and the subscribe endpoints."""
import base64, datetime as dt, json, hashlib, hmac
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient
import push, news, app

def test_only_new_out_or_doubtful_for_important_players_on_todays_teams():
    before = {"A": ("Day-To-Day", "BOS"), "B": ("Out", "BOS"), "C": ("Doubtful", "NY"), "E": ("Active", "LAL")}
    now = {"A": ("Out", "BOS"), "B": ("Out", "BOS"), "C": ("Out", "NY"), "D": ("Out", "MIA"), "E": ("Out", "LAL"), "F": ("Questionable", "BOS")}
    ev = news.changes(before, now, teams={"BOS", "NY", "LAL"}, important={"A", "B", "C", "D", "F"})
    assert sorted(e["player"] for e in ev) == ["A", "C"]           # B already out; D not playing soon; E not important; F only questionable

def test_message_says_what_changed():
    b = [dict(game_id="g", player_id="1", player="Tatum", stat="pra", side="over", line=38.5, p=.6, kind="leg"),
         dict(game_id="g", player_id="2", player="Brown", stat="pts", side="over", line=20.5, p=.7, kind="leg")]
    a = [b[0], dict(game_id="g", player_id="1", player="Tatum", stat="pra", side="over", line=40.5, p=.66, kind="call")]
    added, removed = news.pick_diff(b, a)
    assert added == ["New: Tatum Over 40.5 PRA (66%)"] and removed == ["Dropped: Brown Over 20.5 PTS"]
    m = news.message([dict(player="Jaylen Brown", team="BOS", new="Out")], added, removed)
    assert m["title"] == "Late news: Jaylen Brown (BOS) OUT" and "New: Tatum" in m["body"]
    assert news.message([dict(player="X", team="Y", new="Doubtful")], [], [])["body"] == "No change to the app's picks."

def _hk(salt, ikm, info, n):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest(); return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:n]

def test_alert_decrypts_like_a_phone_would():
    ua = ec.generate_private_key(ec.SECP256R1()); ua_pub = push._raw_pub(ua); auth = b"0123456789abcdef"
    body = push.encrypt(b'{"title":"hi"}', push.b64u(ua_pub), push.b64u(auth))
    salt, idlen = body[:16], body[20]; as_pub = body[21:21 + idlen]; ct = body[21 + idlen:]
    shared = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = _hk(auth, shared, b"WebPush: info\x00" + ua_pub + as_pub, 32)
    pt = AESGCM(_hk(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(_hk(salt, ikm, b"Content-Encoding: nonce\x00", 12), ct, None)
    assert pt == b'{"title":"hi"}\x02'

def test_vapid_signature_checks_out(tmp_path):
    key = push.load_key(str(tmp_path / "v.pem")); assert push.load_key(str(tmp_path / "v.pem")).private_numbers() == key.private_numbers()   # made once, then reused
    h = push.vapid_header(key, "https://fcm.googleapis.com/fcm/send/abc")
    jwt = h.split("t=")[1].split(",")[0]; head, body, sig = jwt.split(".")
    claims = json.loads(push.b64d(body)); assert claims["aud"] == "https://fcm.googleapis.com" and claims["sub"].startswith("https://")
    raw = push.b64d(sig); der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "t.db")); monkeypatch.setattr(app, "ACCESS_CODE", "full"); monkeypatch.setattr(app, "KIDS_CODE", "kid")
    monkeypatch.setattr(app, "RATE", (10**6, 60)); app.init(); return TestClient(app.app)

SUB = dict(endpoint="https://push.example/abc", keys=dict(p256dh="BPub", auth="Auth"))

def test_subscribe_needs_full_code_and_a_real_subscription(client):
    assert client.post("/api/push/subscribe", json=dict(sub=SUB), headers={"X-Code": "kid"}).status_code == 401
    assert client.post("/api/push/subscribe", json=dict(sub=dict(SUB, endpoint="http://x")), headers={"X-Code": "full"}).status_code == 400
    assert client.post("/api/push/subscribe", json=dict(sub=SUB), headers={"X-Code": "full", "X-User": "Mark"}).json() == {"ok": True}
    assert client.get("/api/push/key", headers={"X-Code": "full"}).json()["key"]
    assert client.post("/api/push/unsubscribe", json=dict(endpoint=SUB["endpoint"]), headers={"X-Code": "full"}).json() == {"ok": True}

def test_news_check_remembers_first_then_alerts_with_changes(client, monkeypatch):
    now = dt.datetime(2026, 12, 1, 0, 0, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(app, "projections_all", lambda: [dict(start="2026-12-01T02:00Z", team="BOS", opp="DAL")])
    monkeypatch.setattr(app, "_important", lambda c: {"Jaylen Brown"})
    report = {"Jaylen Brown": dict(status="Questionable", team="BOS")}
    monkeypatch.setattr(app.sl, "injuries_full", lambda: [dict(player=n, player_id="1", status=v["status"], team=v["team"], body="", injury="", side="", return_date="", note="", reported="") for n, v in report.items()])
    picks = [[dict(game_id="g", player_id="2", player="Brown", stat="pts", side="over", line=20.5, p=.7, kind="leg")]]
    monkeypatch.setattr(app, "current_picks", lambda: picks[0])
    sent = []; monkeypatch.setattr(app, "send_alert", lambda m: sent.append(m) or 1)
    assert app.news_check_once(now, wait=False) is None                     # first look only remembers
    report["Jaylen Brown"] = dict(status="Out", team="BOS")
    orig = app.current_picks; calls = iter([picks[0], []]); monkeypatch.setattr(app, "current_picks", lambda: next(calls))
    m = app.news_check_once(now, wait=False)
    assert m["title"] == "Late news: Jaylen Brown (BOS) OUT" and "Dropped: Brown Over 20.5 PTS" in m["body"] and sent
    assert client.get("/api/news", headers={"X-Code": "full"}).status_code == 200
    assert app.news_check_once(now, wait=False) is None                     # the same news is not sent twice

def test_an_unchanged_injury_report_writes_nothing(client, monkeypatch):
    import os
    now = dt.datetime(2026, 12, 1, 0, 0, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(app, "projections_all", lambda: [dict(start="2026-12-01T02:00Z", team="BOS", opp="DAL")])
    monkeypatch.setattr(app.sl, "injuries_full", lambda: [dict(player="X", player_id="1", status="Out", team="BOS", body="", injury="", side="", return_date="", note="", reported="")])
    app.news_check_once(now, wait=False)                                       # first look stores the report
    before = (os.stat(app.DB).st_mtime_ns, os.path.getsize(app.DB + "-wal") if os.path.exists(app.DB + "-wal") else 0)
    for _ in range(3): assert app.news_check_once(now, wait=False) is None
    after = (os.stat(app.DB).st_mtime_ns, os.path.getsize(app.DB + "-wal") if os.path.exists(app.DB + "-wal") else 0)
    assert before == after                                                     # no write, so pages do not have to work everything out again


def test_only_in_the_three_hours_before_a_game(client, monkeypatch):
    now = dt.datetime(2026, 12, 1, 0, 0, tzinfo=dt.timezone.utc); asked = []
    monkeypatch.setattr(app.sl, "injuries_full", lambda: asked.append(1) or [])
    monkeypatch.setattr(app, "projections_all", lambda: [dict(start="2026-12-01T03:30Z", team="BOS", opp="DAL")])     # 3.5 hours away
    assert app.news_check_once(now, wait=False) is None and not asked
    monkeypatch.setattr(app, "projections_all", lambda: [dict(start="2026-12-01T02:30Z", team="BOS", opp="DAL")])     # 2.5 hours away
    app.news_check_once(now, wait=False); assert asked
