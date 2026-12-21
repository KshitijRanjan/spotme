"""Seed a synthetic event for the Playwright e2e run (idempotent).

Creates the event plus N "matching" photos (face vector seeded_vector(1), which is what the
SPOTME_ENGINE=fake selfie maps to) and M "other" photos (a different vector, must never show
up in results). Originals and thumbnails are written to a LOCAL directory using the same key
layout as production (events/<slug>/orig|thumb/<name>), to be served by scripts/serve_photos.py.

    python scripts/seed_test_event.py --ensure-db      # needs DATABASE_URL (or --database-url)
"""

from __future__ import annotations

import argparse
import colorsys
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run without installing

import psycopg
from PIL import Image, ImageDraw
from psycopg import sql

from spotme import db, repo  # noqa: E402
from spotme.engine import seeded_vector  # noqa: E402
from spotme.images import load_image  # noqa: E402
from spotme.main import FAKE_FACE_SEED  # noqa: E402
from spotme.storage import make_thumbnail  # noqa: E402

OTHER_SEED = FAKE_FACE_SEED + 1


def ensure_database(url: str) -> None:
    """Create the target database (and the vector extension) if missing."""
    info = psycopg.conninfo.conninfo_to_dict(url)
    name = info["dbname"]
    admin = psycopg.conninfo.make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")


def make_jpeg(index: int, kind: str) -> bytes:
    """A distinct, valid JPEG per photo (different bytes, so ZIP entries differ)."""
    hue = (index * 0.618) % 1.0
    r, g, b = (int(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.55, 0.9))
    img = Image.new("RGB", (640, 480), (r, g, b))
    d = ImageDraw.Draw(img)
    d.ellipse((220, 100, 420, 300), fill=(250, 220, 190))
    d.text((20, 20), f"{kind} {index}", fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def write(root: Path, key: str, data: bytes) -> None:
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def seed(conn, root: Path, slug: str, name: str, matching: int, other: int) -> tuple[int, int]:
    """Returns (photos added, photos already present)."""
    event = repo.get_event(conn, slug)
    event_id = event.id if event else repo.create_event(conn, slug, name)
    added = existing = 0
    plan = [("match", i, FAKE_FACE_SEED) for i in range(1, matching + 1)]
    plan += [("other", i, OTHER_SEED) for i in range(1, other + 1)]
    for kind, i, seed_no in plan:
        photo_name = f"{kind}-{i:03d}.jpg"
        key = f"events/{slug}/orig/{photo_name}"
        thumb_key = f"events/{slug}/thumb/{photo_name}.jpg"
        data = make_jpeg(i + (0 if kind == "match" else 1000), kind)
        thumb = make_thumbnail(load_image(data, "image/jpeg", max_bytes=None, max_side=2560))
        write(root, key, data)  # files first, DB row last (same order as the CLI)
        write(root, thumb_key, thumb)
        if repo.add_photo(conn, event_id, key, thumb_key, [seeded_vector(seed_no)]) is None:
            existing += 1
        else:
            added += 1
    return added, existing


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--slug", default="e2e-test")
    p.add_argument("--name", default="E2E Test Event")
    p.add_argument("--matching", type=int, default=30, help="photos the fake selfie matches")
    p.add_argument("--other", type=int, default=5, help="photos that must NOT match")
    p.add_argument("--dir", default=".e2e-photos", help="local directory for originals/thumbs")
    p.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    p.add_argument("--ensure-db", action="store_true", help="create the database + extension")
    args = p.parse_args(argv)
    if not args.database_url:
        print("seed: DATABASE_URL (or --database-url) is required", file=sys.stderr)
        return 2
    os.environ["DATABASE_URL"] = args.database_url
    if args.ensure_db:
        ensure_database(args.database_url)
    with psycopg.connect(args.database_url) as conn:
        db.migrate(conn)
    from pgvector.psycopg import register_vector

    with psycopg.connect(args.database_url) as conn:
        register_vector(conn)
        added, existing = seed(
            conn, Path(args.dir), args.slug, args.name, args.matching, args.other
        )
    print(f"seeded event {args.slug!r}: added={added} already_present={existing} dir={args.dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
