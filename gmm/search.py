"""Turn search filters into SQL against the catalog."""

from __future__ import annotations

import re

SORTS = {
    "name": "COALESCE(t.sort_name, lower(t.name)), t.year",
    "year": "COALESCE(t.year, t.p_year) {dir}, COALESCE(t.sort_name, lower(t.name))",
    "added": "t.date_added {dir}",
    "runtime": "t.runtime_min {dir}",
    "rating": "t.community_rating {dir}",
    "size": "t.size_bytes {dir}",
    "drive": "t.drive, COALESCE(t.sort_name, lower(t.name)), t.year",
    "path": "lower(t.folder), lower(t.file_name)",
    "random": "random()",
}
DEFAULT_DIR = {"year": "DESC", "added": "DESC", "runtime": "DESC", "rating": "DESC", "size": "DESC"}

LIST_COLS = """t.jf_id, t.name, t.year, t.p_year, t.runtime_min, t.resolution, t.is_3d, t.status,
               t.drive, t.p_edition, t.kind, t.community_rating, t.played, t.p_season, t.p_episode,
               t.review IS NOT NULL AS needs_review, t.size_bytes, t.file_name, t.folder, t.imdb_id, t.path, t.p_title"""


def fts_query(text: str) -> str:
    """'harrison for' -> '"harrison"* "for"*'  (every word, prefix match)."""
    words = re.findall(r"[\w']+", text, flags=re.UNICODE)
    return " ".join('"' + w.replace('"', '') + '"*' for w in words)


def _vals(params, key):
    v = params.get(key)
    if v is None:
        return []
    vals = v if isinstance(v, list) else [v]
    return [x for x in vals if x not in ("", None)]


def build(params: dict):
    """Return (from_sql, where_sql, args, order_sql)."""
    where, args = [], []
    frm = "titles t"
    q = (params.get("q") or [""])[0] if isinstance(params.get("q"), list) else params.get("q") or ""
    q = q.strip()
    ranked = False
    if q:
        m = fts_query(q)
        if m:
            # CROSS JOIN forces SQLite to start from the text index
            frm = "(SELECT rowid, bm25(titles_fts, 10.0, 6.0, 2.0, 1.0, 0.5) AS rank FROM titles_fts WHERE titles_fts MATCH ?) f CROSS JOIN titles t ON t.id = f.rowid"
            args.append(m)
            ranked = True

    one = lambda k: (_vals(params, k) or [None])[0]

    kinds = _vals(params, "kind") or ["movie"]
    if "all" not in kinds:
        where.append(f"t.kind IN ({','.join('?' * len(kinds))})")
        args += kinds

    if one("year_from"):
        where.append("COALESCE(t.year, t.p_year) >= ?")
        args.append(int(one("year_from")))
    if one("year_to"):
        where.append("COALESCE(t.year, t.p_year) <= ?")
        args.append(int(one("year_to")))

    for kind in ("genre", "studio", "tag", "country"):
        for v in _vals(params, kind):
            where.append("t.id IN (SELECT tt.title_id FROM title_terms tt JOIN terms tm ON tm.id = tt.term_id "
                         "WHERE tm.kind = ? AND tm.value = ?)")
            args += [kind, v]
    for v in _vals(params, "not_genre"):
        where.append("t.id NOT IN (SELECT tt.title_id FROM title_terms tt JOIN terms tm ON tm.id = tt.term_id "
                     "WHERE tm.kind = 'genre' AND tm.value = ?)")
        args.append(v)

    for v in _vals(params, "person"):
        role = None
        if ":" in v and v.split(":", 1)[0] in ("Actor", "Director", "Writer", "Producer", "GuestStar"):
            role, v = v.split(":", 1)
        sub = "SELECT c.title_id FROM credits c JOIN people p ON p.id = c.person_id WHERE p.name = ?"
        a = [v]
        if role:
            sub += " AND c.type = ?"
            a.append(role)
        where.append(f"t.id IN ({sub})")
        args += a

    res = _vals(params, "res")
    if res:
        if "unknown" in res:
            where.append(f"(t.resolution IN ({','.join('?' * len(res))}) OR t.resolution IS NULL)")
        else:
            where.append(f"t.resolution IN ({','.join('?' * len(res))})")
        args += res
    if one("is3d") == "1":
        where.append("t.is_3d = 1")
    if one("hdr") == "1":
        where.append("t.hdr IS NOT NULL")
    if one("edition") == "1":
        where.append("t.p_edition IS NOT NULL")
    if one("subs") == "1":
        where.append("t.has_subtitles = 1")
    for lang in _vals(params, "sub_lang"):
        where.append("t.sub_langs LIKE ?")
        args.append(f"% {lang} %")
    for lang in _vals(params, "audio_lang"):
        where.append("t.audio_langs LIKE ?")
        args.append(f"% {lang} %")
    if one("not_english") == "1":
        where.append("t.audio_langs IS NOT NULL AND t.audio_langs NOT LIKE '% eng %' "
                     "AND t.audio_langs NOT LIKE '% und %'")
    status = _vals(params, "status")
    if status:
        where.append(f"t.status IN ({','.join('?' * len(status))})")
        args += status
    drives = _vals(params, "drive")
    if drives:
        where.append(f"t.drive IN ({','.join('?' * len(drives))})")
        args += drives
    if one("review") == "1":
        where.append("t.review IS NOT NULL")
    if one("review_text"):
        where.append("t.review LIKE ?")
        args.append(f"%{one('review_text')}%")
    if one("unidentified") == "1":
        where.append("t.imdb_id IS NULL AND t.tmdb_id IS NULL")
    if one("played") in ("0", "1"):
        where.append("COALESCE(t.played, 0) = ?")
        args.append(int(one("played")))
    if one("collection"):
        where.append("t.tmdb_collection = ?")
        args.append(one("collection"))
    if one("library") != "all":
        where.append("t.in_library = 1")

    sort = one("sort") or ("relevance" if ranked else "name")
    direction = (one("dir") or "").upper()
    if sort == "relevance" and ranked:
        order = "f.rank"
    else:
        tmpl = SORTS.get(sort, SORTS["name"])
        d = direction if direction in ("ASC", "DESC") else DEFAULT_DIR.get(sort, "ASC")
        order = tmpl.format(dir=d) + (" NULLS LAST" if "{dir}" in SORTS.get(sort, "") else "")
    return frm, (" AND ".join(where) or "1"), args, order


def search(con, params: dict, page: int = 0, size: int = 60):
    frm, where, args, order = build(params)
    total = con.execute(f"SELECT count(*) FROM {frm} WHERE {where}", args).fetchone()[0]
    rows = con.execute(f"SELECT {LIST_COLS} FROM {frm} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                       args + [size, page * size]).fetchall()
    return total, [dict(r) for r in rows]


def facet(con, params: dict, kind: str, limit: int = 40):
    """Counts of genre/country/etc. among the current results."""
    p = {k: v for k, v in params.items() if k != kind}
    frm, where, args, _ = build(p)
    return [dict(value=v, count=c) for v, c in con.execute(
        f"""SELECT tm.value, count(*) FROM {frm} JOIN title_terms tt ON tt.title_id = t.id
            JOIN terms tm ON tm.id = tt.term_id WHERE {where} AND tm.kind = ?
            GROUP BY tm.id ORDER BY count(*) DESC LIMIT ?""", args + [kind, limit])]
