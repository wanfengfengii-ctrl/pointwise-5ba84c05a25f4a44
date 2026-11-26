import json
import sqlite3
from dataclasses import dataclass


SUPPLEMENT_SCHEMA = '''
CREATE TABLE IF NOT EXISTS walk_supplements (
    id INTEGER PRIMARY KEY,
    walk_id INTEGER NOT NULL REFERENCES walks(id),
    from_ordinal INTEGER NOT NULL CHECK (from_ordinal >= 0),
    to_ordinal INTEGER NOT NULL CHECK (to_ordinal > from_ordinal),
    hops INTEGER NOT NULL CHECK (hops > 0),
    marks TEXT NOT NULL,
    stations TEXT NOT NULL,
    positions TEXT NOT NULL,
    source TEXT NOT NULL
);
'''


@dataclass(frozen=True, slots=True)
class ApprovedSupplement:
    id: int
    walk_id: int
    from_ordinal: int
    to_ordinal: int
    hops: int
    marks: tuple[str, ...]
    stations: tuple[str, ...]
    positions: tuple[int, ...]
    source: str


def add_supplement(
    connection: sqlite3.Connection,
    walk_id: int,
    slip,
    stations: tuple[str, ...],
    positions: tuple[int, ...],
) -> ApprovedSupplement:
    cursor = connection.execute(
        '''INSERT INTO walk_supplements(
               walk_id, from_ordinal, to_ordinal, hops, marks, stations, positions, source
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
        (
            walk_id,
            slip.from_ordinal,
            slip.to_ordinal,
            slip.hops,
            json.dumps(slip.marks, ensure_ascii=False),
            json.dumps(stations, ensure_ascii=False),
            json.dumps(positions),
            slip.source,
        ),
    )
    return ApprovedSupplement(
        cursor.lastrowid,
        walk_id,
        slip.from_ordinal,
        slip.to_ordinal,
        slip.hops,
        tuple(slip.marks),
        tuple(stations),
        tuple(positions),
        slip.source,
    )


def list_supplements(connection: sqlite3.Connection, walk_id: int) -> tuple[ApprovedSupplement, ...]:
    rows = connection.execute(
        '''SELECT id, walk_id, from_ordinal, to_ordinal, hops, marks, stations, positions, source
           FROM walk_supplements WHERE walk_id = ? ORDER BY id''',
        (walk_id,),
    ).fetchall()
    return tuple(
        ApprovedSupplement(
            row[0], row[1], row[2], row[3], row[4],
            tuple(json.loads(row[5])),
            tuple(json.loads(row[6])),
            tuple(json.loads(row[7])),
            row[8],
        )
        for row in rows
    )
