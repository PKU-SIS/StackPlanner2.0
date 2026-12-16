"""Content addressed, atomically installed shared facts. Never includes model output."""

import fcntl, hashlib, json, zlib, os
from pathlib import Path
from .core import digest


def obtain(ctx, name, compute):
    root = Path(__file__).parent
    if not hasattr(ctx, "focus_source"):
        source = [
            ctx.manifest,
            ctx.source_inventory(),
            getattr(ctx, "derived_sources", {}),
        ]
        ctx.focus_source = digest(
            json.dumps(source, sort_keys=True, ensure_ascii=False).encode()
        )
    special = {
        "focus_cache.py",
        "focus_tables.py",
        "enhanced_tables.py",
        "enhanced_text.py",
        "geometric_tables.py",
        "tables.py",
        "core.py",
        "delimiters.py",
        "subject_drift.py",
        "structured_text.py",
        "punctuation_sources.py",
        "pdf_access.py",
        "m01_recall.py",
    }

    if name == "passages":
        special.update({"priority_passages.py", "focus_match.py"})
    if name == "text":
        special = {
            "focus_cache.py",
            "focus_match.py",
            "focus_score.py",
            "m01_recall.py",
            "reference_context.py",
            "structured_text.py",
            "core.py",
            "quality_signals.py",
            "shared_lexical_quality.py",
            "resources/jieba-0.42.1-dict.txt",
        }
    alg = digest(b"".join((root / f).read_bytes() for f in sorted(special)))
    from importlib.metadata import version

    key = digest(
        str(
            (
                name,
                ctx.focus_source,
                alg,
                [
                    version(n)
                    for n in ("pypdf", "pdfplumber", "pdfminer.six", "python-docx")
                ],
            )
        ).encode()
    )
    p = ctx.cache / (key + ".focus-" + name)
    with p.with_suffix(p.suffix + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if p.is_file():
            b = p.read_bytes()
            if hashlib.sha256(b[32:]).digest() == b[:32]:
                v = json.loads(zlib.decompress(b[32:]))
                ctx.warnings.extend(v["warnings"])
                return v["result"], True
        n = len(ctx.warnings)
        v = compute(ctx)
        b = zlib.compress(
            json.dumps(
                dict(result=v, warnings=ctx.warnings[n:]),
                ensure_ascii=False,
                allow_nan=False,
            ).encode(),
            2,
        )
        tmp = p.with_suffix(p.suffix + f".{os.getpid()}.partial")
        tmp.write_bytes(hashlib.sha256(b).digest() + b)
        tmp.replace(p)
        return v, False
