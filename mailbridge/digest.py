"""Operator-only scheduled header digest; no external delivery."""

import json
import os
import tempfile
from pathlib import Path
from mailbridge import server, store


def save(target):
    report = server.mailbox_digest(rules=json.loads(os.getenv("DIGEST_RULES", "[]")))
    with tempfile.NamedTemporaryFile(dir=target.parent, mode="w", delete=False) as fp:
        json.dump(dict(report, generated=store.now()), fp, ensure_ascii=True)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(fp.name, target)


if __name__ == "__main__":
    save(Path(os.getenv("AUDIT_DB", "/data/audit.db")).with_name("latest-digest.json"))
