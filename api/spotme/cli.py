"""Owner CLI: create events, index a folder of photos, list and delete events.

Exit codes: 0 success; 1 an operation failed (event missing, any photo failed to index,
confirmation declined); 2 usage error (bad arguments, duplicate slug).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import sys
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import psycopg.errors

from spotme import db, repo
from spotme.config import get_settings
from spotme.engine import FaceEngine
from spotme.images import ImageError, load_image
from spotme.storage import R2Storage, Storage, make_thumbnail

SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
WORKERS = 4
MAX_IN_FLIGHT = WORKERS * 2  # bounds how many originals are held in memory at once
# Originals are indexed at a larger size than selfies (1600): faces in group photos are small.
INDEX_MAX_SIDE = 2560
# Detector scan size for indexing (selfies keep the engine default of 640). The detector input
# is fixed at 640, so the engine tiles the larger image.
INDEX_DET_MAX_SIDE = 1280

CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
}
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


class CliError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


# -- object naming -----------------------------------------------------------------------


def _scan(folder: Path) -> list[Path]:
    found = []
    for root, _dirs, files in os.walk(folder):
        for f in files:
            if f.startswith("._"):  # macOS resource-fork litter
                continue
            p = Path(root) / f
            if p.suffix.lower() in CONTENT_TYPES and p.is_file():
                found.append(p)
    return sorted(found, key=lambda p: p.relative_to(folder).as_posix())


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def photo_names(folder: Path) -> dict[Path, str]:
    """Map each photo under `folder` to its URL-safe object name.

    Each path segment is reduced to [A-Za-z0-9._-] and the segments are joined with `__`.
    When different files end up with the same name, every one of them gets a short hash of
    its original relative path before the extension, so names stay deterministic.
    """
    folder = Path(folder)
    base: dict[Path, tuple[str, str]] = {}
    for p in _scan(folder):
        rel = p.relative_to(folder).as_posix()
        base[p] = (rel, "__".join(_UNSAFE.sub("_", seg) for seg in rel.split("/")))
    counts = Counter(name for _rel, name in base.values())
    names: dict[Path, str] = {}
    for p, (rel, name) in base.items():
        if counts[name] > 1:
            stem, dot, ext = name.rpartition(".")
            name = f"{stem}-{_short_hash(rel)}{dot}{ext}"
        names[p] = name
    return names


# -- indexing ----------------------------------------------------------------------------

INDEXED, SKIPPED, NO_FACE, FAILED = "indexed", "skipped", "no_face", "failed"


def _index_one(path, name, slug, event_id, pool, engine, storage) -> str:
    key = f"events/{slug}/orig/{name}"
    thumb_key = f"events/{slug}/thumb/{name}.jpg"
    with pool.connection() as conn:
        if repo.photo_exists(conn, event_id, key):
            return SKIPPED
    data = path.read_bytes()
    image = load_image(
        data, CONTENT_TYPES[path.suffix.lower()], max_bytes=None, max_side=INDEX_MAX_SIDE
    )
    faces = engine.embed_faces(image)
    thumb = make_thumbnail(image)
    # Upload first, DB row last: a crash never leaves a row pointing at a missing object.
    storage.put(key, data, CONTENT_TYPES[path.suffix.lower()])
    storage.put(thumb_key, thumb, "image/jpeg")
    with pool.connection() as conn:
        added = repo.add_photo(conn, event_id, key, thumb_key, [f.vector for f in faces])
    if added is None:  # another run indexed it meanwhile
        return SKIPPED
    return INDEXED if faces else NO_FACE


def _reason(exc: Exception) -> str:
    if isinstance(exc, ImageError):
        return f"unreadable image ({exc.code})"
    return f"{type(exc).__name__}: {exc}"


def cmd_index(args, pool, engine, storage) -> int:
    folder = Path(args.folder)
    if not folder.is_dir():
        raise CliError(f"{args.folder} is not a folder", 2)
    with pool.connection() as conn:
        event = repo.get_event(conn, args.slug)
    if event is None:
        raise CliError(f"no event with slug {args.slug!r} (create it with `spotme create-event`)")
    names = photo_names(folder)
    totals: Counter[str] = Counter()

    def record(path: Path, fut) -> None:
        rel = path.relative_to(folder).as_posix()
        try:
            outcome = fut.result()
        except Exception as e:  # one bad file must never abort the run
            outcome = FAILED
            print(f"failed: {rel}: {_reason(e)}")
        totals[outcome] += 1

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        pending: dict = {}
        for path, name in names.items():
            while len(pending) >= MAX_IN_FLIGHT:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for f in done:
                    record(pending.pop(f), f)
            fut = ex.submit(_index_one, path, name, event.slug, event.id, pool, engine, storage)
            pending[fut] = path
        for f in list(pending):
            record(pending.pop(f), f)

    print(
        f"indexed={totals[INDEXED] + totals[NO_FACE]} skipped={totals[SKIPPED]} "
        f"no_face={totals[NO_FACE]} failed={totals[FAILED]}"
    )
    return 1 if totals[FAILED] else 0


# -- other commands ----------------------------------------------------------------------


def _guest_url(slug: str) -> str | None:
    base = os.environ.get("PUBLIC_WEB_URL", "").strip().rstrip("/")
    return f"{base}/e/{slug}" if base else None


def cmd_create_event(args, pool, _engine, _storage) -> int:
    slug = secrets.token_urlsafe(12) if args.random_slug else args.slug
    try:
        with pool.connection() as conn:
            repo.create_event(conn, slug, args.name)
    except psycopg.errors.UniqueViolation:
        raise CliError(f"an event with slug {slug!r} already exists", 2) from None
    print(f"created event {args.name!r}")
    print(f"slug: {slug}")
    url = _guest_url(slug)
    if url:
        print(f"guest url: {url}")
    return 0


def cmd_list(_args, pool, _engine, _storage) -> int:
    with pool.connection() as conn:
        events = repo.list_events(conn)
        rows = [(e, repo.photo_count(conn, e.id)) for e in events]
    if not rows:
        print("no events yet")
    for e, n in rows:
        print(f"{e.slug}\t{e.name}\t{n} photos\tcreated {e.created_at:%Y-%m-%d}")
    return 0


def cmd_delete_event(args, pool, _engine, storage) -> int:
    with pool.connection() as conn:
        event = repo.get_event(conn, args.slug)
        count = repo.photo_count(conn, event.id) if event else 0
    if event is None:
        raise CliError(f"no event with slug {args.slug!r}")
    prefix = f"events/{event.slug}/"
    if not args.yes:
        answer = input(
            f"Delete event {event.slug!r} ({event.name}), its {count} photo(s) and all stored "
            f"files under {prefix}? This cannot be undone. [y/N] "
        )
        if answer.strip().lower() not in ("y", "yes"):
            raise CliError("aborted, nothing deleted")
    with pool.connection() as conn:
        repo.delete_event(conn, event.slug)
    print(f"deleted event {event.slug!r} and {count} photo(s) from the database")
    try:
        storage.delete_prefix(prefix)
    except Exception as e:
        raise CliError(
            f"database rows are gone but deleting storage prefix {prefix} failed "
            f"({_reason(e)}); remove it manually"
        ) from None
    print(f"deleted storage prefix {prefix}")
    return 0


# -- wiring ------------------------------------------------------------------------------


def _slug_arg(value: str) -> str:
    if not SLUG_RE.match(value):
        raise argparse.ArgumentTypeError(
            f"slug must be 1-64 characters from A-Z a-z 0-9 _ - (got {value!r})"
        )
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="spotme",
        description="SpotMe owner tools.",
        epilog="Exit codes: 0 ok; 1 failure (including any photo that failed to index); "
        "2 usage error or duplicate slug.",
    )
    sub = p.add_subparsers(dest="command", metavar="command")

    c = sub.add_parser("create-event", help="create an event")
    c.add_argument("--random-slug", action="store_true", help="generate an unguessable slug")
    c.add_argument(
        "items",
        nargs="+",
        metavar="slug_and_name",
        help="slug and name (name only with --random-slug)",
    )
    c.set_defaults(func=cmd_create_event, parser=c)

    i = sub.add_parser(
        "index",
        help="upload and index every photo under a folder (idempotent)",
        epilog="Prints `indexed=N skipped=N no_face=N failed=N`; exits 1 if any file failed.",
    )
    i.add_argument("slug", type=_slug_arg)
    i.add_argument("folder")
    i.set_defaults(func=cmd_index, needs_engine=True, needs_storage=True)

    sub.add_parser("list", help="list events").set_defaults(func=cmd_list)

    d = sub.add_parser("delete-event", help="delete an event, its photos and stored files")
    d.add_argument("slug", type=_slug_arg)
    d.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    d.set_defaults(func=cmd_delete_event, needs_storage=True)
    return p


def _build_engine() -> FaceEngine:
    kind = os.environ.get("SPOTME_ENGINE", "onnx").lower()
    if kind == "fake":
        from spotme.engine import FaceEmbedding, FakeEngine, seeded_vector
        from spotme.main import FAKE_FACE_SEED

        face = FaceEmbedding(seeded_vector(FAKE_FACE_SEED), area=1.0)
        return FakeEngine(lambda _image: [face], ready=True)
    if kind != "onnx":
        raise CliError(f"SPOTME_ENGINE must be 'fake' or 'onnx', got {kind!r}", 2)
    from spotme.engine.onnx_engine import OnnxEngine
    from spotme.main import DEFAULT_MODEL_DIR

    engine = OnnxEngine(
        Path(os.environ.get("SPOTME_MODEL_DIR") or DEFAULT_MODEL_DIR),
        det_max_side=INDEX_DET_MAX_SIDE,
    )
    try:
        engine.load()
    except FileNotFoundError as e:
        raise CliError(f"{e} (run `python -m spotme.engine.onnx_engine` to download models)") from e
    return engine


def _build_storage() -> Storage:
    s = get_settings()
    required = {
        "R2_ENDPOINT_URL": s.r2_endpoint_url,
        "R2_ACCESS_KEY_ID": s.r2_access_key_id,
        "R2_SECRET_ACCESS_KEY": s.r2_secret_access_key,
        "R2_BUCKET": s.r2_bucket,
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise CliError("missing storage settings: " + ", ".join(missing))
    return R2Storage(s)


def main(argv=None, *, engine=None, storage=None, pool=None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    if not getattr(args, "func", None):
        parser.print_usage(sys.stderr)
        print("spotme: error: a command is required", file=sys.stderr)
        return 2
    if args.func is cmd_create_event:
        want = 1 if args.random_slug else 2
        if len(args.items) != want:
            msg = (
                "give just a name with --random-slug"
                if args.random_slug
                else "give a slug and a name"
            )
            try:
                args.parser.error(msg)
            except SystemExit as e:
                return e.code
        if args.random_slug:
            args.slug, args.name = None, args.items[0]
        else:
            try:
                args.slug = _slug_arg(args.items[0])
            except argparse.ArgumentTypeError as e:
                print(f"spotme: error: {e}", file=sys.stderr)
                return 2
            args.name = args.items[1]

    own_pool = False
    try:
        if pool is None:
            if not get_settings().database_url:
                raise CliError("DATABASE_URL is not set")
            pool = db.get_pool()
            own_pool = True
        with pool.connection() as conn:
            db.migrate(conn)
        if getattr(args, "needs_engine", False):
            engine = engine or _build_engine()
            if not engine.ready:
                raise CliError("face engine is not ready")
        if getattr(args, "needs_storage", False):
            storage = storage or _build_storage()
        return args.func(args, pool, engine, storage)
    except CliError as e:
        print(f"spotme: error: {e}", file=sys.stderr)
        return e.code
    finally:
        if own_pool:
            pool.close()


if __name__ == "__main__":
    sys.exit(main())
