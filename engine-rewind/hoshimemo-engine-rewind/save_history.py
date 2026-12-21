"""Transactional, content-addressed histories for ordinary FVP saves."""
import hashlib
import sqlite3
import struct
from pathlib import Path

DISK_LIMIT = 256 << 20
ENTRY = struct.Struct("<I288s")
ROWS = 400


class SaveHistory:
    def __init__(self, live, game, *, history_dir=None):
        self.live = live
        self.game = game.resolve()
        self.before = {}
        path = (history_dir if history_dir is not None else game / ".rwbench") / "history.sqlite3"
        db = self.live.db
        db.execute("ATTACH DATABASE ? AS archive", (str(path),))
        db.execute("PRAGMA archive.auto_vacuum=FULL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS archive.saves(
                path TEXT PRIMARY KEY, digest BLOB, rows BLOB, stamp INTEGER);
            CREATE TABLE IF NOT EXISTS archive.entries(
                path TEXT, tag INTEGER, label BLOB, layout BLOB, size INTEGER,
                digest BLOB, PRIMARY KEY(path,tag));
            CREATE TABLE IF NOT EXISTS archive.blocks(digest BLOB PRIMARY KEY, data BLOB);
            CREATE TABLE IF NOT EXISTS archive.used(path TEXT, digest BLOB, PRIMARY KEY(path,digest));
        """)

    def path(self, raw, slot):
        path = Path(raw.decode("mbcs")).resolve()
        if not path.is_relative_to(self.game) or path.parent.name.lower() != "save" or path.name.lower() != f"s{slot:03}.bin":
            raise ValueError("Invalid ordinary save path")
        return path

    def fingerprint(self, path):
        try:
            with path.open("rb") as f:
                return hashlib.file_digest(f, "sha256").digest()
        except FileNotFoundError:
            return None

    def drop(self, key):
        db = self.live.db
        for table in ("entries", "used", "saves"):
            db.execute(f"DELETE FROM archive.{table} WHERE path=?", (key,))
        db.execute("DELETE FROM archive.blocks WHERE digest NOT IN (SELECT digest FROM archive.used)")

    def save(self, path, meta):
        if len(meta) < ROWS or (len(meta)-ROWS) % ENTRY.size:
            raise ValueError("Invalid history metadata")
        digest = self.fingerprint(path)
        if digest is None or path not in self.before or self.before.pop(path) == digest:
            return
        key = str(path.relative_to(self.game))
        db = self.live.db
        with db:
            self.drop(key)
            stamp = db.execute("SELECT coalesce(max(stamp),0)+1 FROM archive.saves").fetchone()[0]
            db.execute("INSERT INTO archive.saves VALUES(?,?,?,?)", (key,digest,meta[:ROWS],stamp))
            for tag,label in ENTRY.iter_unpack(meta[ROWS:]):
                point = db.execute("SELECT layout,size,digest FROM points WHERE slot=?", (tag,)).fetchone()
                if point is None:
                    continue
                db.execute("INSERT INTO archive.entries VALUES(?,?,?,?,?,?)",(key,tag,label,*point))
                db.executemany("INSERT OR IGNORE INTO archive.used VALUES(?,?)",
                               ((key,h) for h in self.live.block_keys(point[0])))
            db.execute("INSERT OR IGNORE INTO archive.blocks SELECT b.digest,b.data FROM main.blocks b JOIN archive.used u ON u.digest=b.digest WHERE u.path=?", (key,))
            while True:
                pages = db.execute("PRAGMA archive.page_count").fetchone()[0]-db.execute("PRAGMA archive.freelist_count").fetchone()[0]
                if pages * db.execute("PRAGMA archive.page_size").fetchone()[0] <= DISK_LIMIT:
                    break
                oldest = db.execute("SELECT path FROM archive.saves ORDER BY stamp LIMIT 1").fetchone()
                if not oldest: break
                self.drop(oldest[0])

    def load(self, path):
        db = self.live.db
        save = db.execute("SELECT path,rows FROM archive.saves WHERE digest=? ORDER BY (path=?) DESC,stamp DESC LIMIT 1",
                          (self.fingerprint(path),str(path.relative_to(self.game)))).fetchone()
        meta = bytearray(save[1] if save else bytes(ROWS))
        with db:
            db.execute("DELETE FROM points")
            db.execute("DELETE FROM main.blocks")
            db.execute("DELETE FROM anchors")
            if save:
                for tag,label,layout,size,digest in db.execute("SELECT tag,label,layout,size,digest FROM archive.entries WHERE path=? ORDER BY tag",(save[0],)):
                    db.execute("INSERT INTO points(slot,layout,size,digest) VALUES(?,?,?,?)",(tag,layout,size,digest))
                    for h in self.live.block_keys(layout):
                        db.execute("INSERT OR IGNORE INTO main.blocks SELECT digest,data,0 FROM archive.blocks WHERE digest=?",(h,))
                        db.execute("UPDATE main.blocks SET refs=refs+1 WHERE digest=?",(h,))
                    meta.extend(ENTRY.pack(tag,label))
        return meta
