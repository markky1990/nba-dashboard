"""Storage on the 1 GB volume: half-written copies removed, only 2 safety copies kept, compact copies only when there is room,
and old price snapshots thinned to each bookmaker's last price before tip-off."""
import os, sqlite3, datetime as dt
import pytest
import app, odds

@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "nba.db")); app.init()
    c = app.con(); odds.init(c)
    c.execute("CREATE TABLE IF NOT EXISTS games(game_id TEXT PRIMARY KEY, date TEXT, tip_utc TEXT)"); return c

def test_half_written_copies_go_and_two_copies_stay(db, tmp_path):
    d = tmp_path / "backups"; d.mkdir()
    for f in ("nba-20261126.db", "nba-20261127.db", "nba-20261128.db", "nba-20261201.db.tmp", "nba-20261201.db.tmp-journal"): (d / f).write_bytes(b"x")
    app.clear_stale_backups()
    assert sorted(os.listdir(d)) == ["nba-20261127.db", "nba-20261128.db"]

def test_compact_copy_and_no_copy_without_room(db, tmp_path, monkeypatch):
    out = app.backup_db(); assert os.path.exists(out) and not any(".tmp" in f for f in os.listdir(tmp_path / "backups"))
    os.remove(out)
    import shutil, collections
    monkeypatch.setattr(shutil, "disk_usage", lambda p: collections.namedtuple("u", "total used free")(10**9, 10**9, 10))
    with pytest.raises(RuntimeError): app.backup_db()
    assert not os.listdir(tmp_path / "backups")

def test_old_games_keep_only_the_last_price_before_tip(db):
    now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    db.execute("INSERT INTO games VALUES('old','2026-11-25','2026-11-26T00:00Z')"); db.execute("INSERT INTO games VALUES('new','2026-11-30','2026-12-01T00:00Z')")
    rows = [("2026-11-25T09:00:00+00:00", 1.90), ("2026-11-25T20:00:00+00:00", 1.85), ("2026-11-25T23:30:00+00:00", 1.80), ("2026-11-26T00:30:00+00:00", 1.50)]
    for g in ("old", "new"):
        for t, p in rows: db.execute("INSERT INTO odds_archive VALUES(?,?,?,?,?,?,?,?)", (t.replace("11-25", "11-25" if g == "old" else "11-30").replace("11-26", "11-26" if g == "old" else "12-01"), g, "p", "reb", 8.5, "over", p, "sportsbet"))
        db.execute("INSERT INTO odds_archive VALUES(?,?,?,?,?,?,?,?)", ("2026-11-25T20:00:00+00:00" if g == "old" else "2026-11-30T20:00:00+00:00", g, "p", "reb", 8.5, "over", 1.95, "tab"))
    db.commit()
    assert app.prune_archive(db, now) == 3                                   # 2 earlier + 1 after tip-off removed for the old game
    left = db.execute("SELECT book, price FROM odds_archive WHERE game_id='old' ORDER BY book").fetchall()
    assert [tuple(r) for r in left] == [("sportsbet", 1.80), ("tab", 1.95)]
    assert db.execute("SELECT count(*) FROM odds_archive WHERE game_id='new'").fetchone()[0] == 5      # recent game untouched
    assert app.prune_archive(db, now) == 0                                   # done once
    assert odds.closing_price(db, "old", "p", "reb", 8.5, "over", "sportsbet", "2026-11-26T00:00:00+00:00")[0] == 1.80
