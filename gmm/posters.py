"""Fetch posters from Jellyfin into the app's own cache, so they keep
showing while drives are switched off.

    python -m gmm.posters          # every title whose drive is on
    python -m gmm.posters --small  # list-view thumbnails too

Already-cached posters are skipped, so it can be stopped and re-run.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from .config import data_dir, load_config
from .sources.jellyfin_api import JellyfinClient


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Cache posters from Jellyfin.")
    ap.add_argument("--small", action="store_true", help="also cache list-view thumbnails")
    ap.add_argument("--threads", type=int, default=6)
    args = ap.parse_args(argv)
    cfg = load_config()
    jf = cfg.get("jellyfin", {})
    client = JellyfinClient(jf["url"], jf["api_key"], timeout=30)
    base = data_dir(cfg)
    con = sqlite3.connect(f"file:{base / 'catalog.db'}?mode=ro", uri=True)
    ids = [r[0] for r in con.execute(
        "SELECT jf_id FROM titles WHERE status = 'online' AND kind IN ('movie','episode') AND in_library = 1")]
    con.close()
    sizes = [("m", 400)] + ([("s", 120)] if args.small else [])
    jobs = [(i, s, w) for i in ids for s, w in sizes
            if not (base / "posters" / i[:2] / f"{i}-{s}.jpg").is_file()]
    print(f"{len(ids):,} titles on drives that are on; {len(jobs):,} posters to fetch.")
    done = failed = 0
    t0 = time.time()

    def fetch(job):
        i, s, w = job
        try:
            data, _ = client.get_bytes(f"/Items/{i}/Images/Primary", fillWidth=w, quality=82)
            f = base / "posters" / i[:2] / f"{i}-{s}.jpg"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
            return True
        except Exception:       # noqa: BLE001  no poster in Jellyfin, or a hiccup
            return False

    with ThreadPoolExecutor(args.threads) as ex:
        for ok in ex.map(fetch, jobs):
            done += 1
            failed += not ok
            if done % 500 == 0 or done == len(jobs):
                rate = done / max(time.time() - t0, 0.1)
                print(f"  {done:,} / {len(jobs):,}  ({failed:,} without a poster)  "
                      f"~{(len(jobs) - done) / rate / 60:.0f} min left", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
