"""Shared snapshot transport, independent of the game loader and GUI."""
import struct

SNAPSHOT_MAX = 16 * 1024 * 1024


def serve_memory_request(db, connection, history, layout=None):
    command, number = connection.recv_bytes(64).decode("ascii").split()
    tag = int(number)
    if command == "P" and tag == 0 and layout is not None:
        connection.send_bytes(layout)
        return
    if command in ("B", "S", "L", "X") and 0 <= tag < 800:
        path = history.path(connection.recv_bytes(1024), tag)
        if command == "B":
            history.before[path] = history.fingerprint(path)
        elif command == "S":
            history.save(path, connection.recv_bytes(32 << 20))
        elif command == "X":
            if not path.exists():
                with db.db:
                    history.drop(str(path.relative_to(history.game)))
        else:
            meta = history.load(path)
            connection.send_bytes(struct.pack("<I", len(meta)))
            connection.send_bytes(meta)
            return
        connection.send_bytes(b"Y")
        return
    if not 0 < tag < 1 << 32:
        raise ValueError("Invalid checkpoint ID")
    if command == "D":
        with db.db:
            for point, layout in db.db.execute(
                "SELECT id,layout FROM points WHERE slot>?", (tag,)
            ).fetchall():
                db.remove(point, layout)
        connection.send_bytes(b"Y")
    elif command == "R":
        data = db.get(tag)
        connection.send_bytes(struct.pack("<I", len(data) if data else 0))
        if data:
            connection.send_bytes(data)
    elif command == "W":
        db.put(tag, connection.recv_bytes(SNAPSHOT_MAX))
        oldest, = db.db.execute("SELECT min(slot) FROM points").fetchone()
        connection.send_bytes(struct.pack("<I", oldest or 0))
    else:
        raise ValueError("Unknown checkpoint command")
