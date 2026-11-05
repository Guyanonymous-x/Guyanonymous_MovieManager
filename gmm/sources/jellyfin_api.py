"""Read Jellyfin through its REST API (the normal way, on the main PC).

Only GET requests are used here; nothing in Jellyfin is changed.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

from . import Record, provider_ids, summarise_streams

FIELDS = ",".join([
    "Path", "ProviderIds", "Genres", "Studios", "Tags", "People", "MediaSources", "ProductionLocations",
    "OriginalTitle", "Overview", "DateCreated", "SortName", "Width", "Height", "DateLastSaved",
    "OfficialRating", "CriticRating", "PremiereDate",
])
PAGE = 300


class JellyfinClient:
    def __init__(self, url: str, api_key: str, timeout: int = 60):
        self.url = url.rstrip("/")
        self.key = api_key
        self.timeout = timeout

    def get(self, path: str, **params):
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(f"{self.url}{path}{'?' + q if q else ''}",
                                     headers={"X-Emby-Token": self.key, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def post(self, path: str, body=None, expect_json: bool = True):
        data = json.dumps(body if body is not None else {}).encode("utf-8")
        req = urllib.request.Request(f"{self.url}{path}", data=data, method="POST",
                                     headers={"X-Emby-Token": self.key, "Content-Type": "application/json",
                                              "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=max(self.timeout, 60)) as r:
            raw = r.read()
        if expect_json and raw:
            return json.loads(raw.decode("utf-8"))
        return None

    def get_bytes(self, path: str, **params) -> tuple[bytes, str]:
        q = urllib.parse.urlencode(params)
        req = urllib.request.Request(f"{self.url}{path}{'?' + q if q else ''}", headers={"X-Emby-Token": self.key})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read(), r.headers.get("Content-Type", "image/jpeg")

    def server_info(self):
        return self.get("/System/Info")

    def main_user_id(self, name: str | None = None) -> str | None:
        users = self.get("/Users")
        for u in users:
            if name and u.get("Name", "").lower() == name.lower():
                return u["Id"]
        admins = [u for u in users if u.get("Policy", {}).get("IsAdministrator")]
        return (admins or users or [{}])[0].get("Id")


def _record(it: dict) -> Record | None:
    path = it.get("Path")
    if not path:
        return None
    ids = provider_ids(it.get("ProviderIds") or {})
    src = (it.get("MediaSources") or [{}])[0]
    rec = Record(
        jf_id=it["Id"], jf_type=it.get("Type", "Movie"), name=it.get("Name") or "", path=path,
        sort_name=it.get("SortName"),
        original_title=it.get("OriginalTitle") if it.get("OriginalTitle") != it.get("Name") else None,
        year=it.get("ProductionYear"), premiere_date=(it.get("PremiereDate") or "")[:10] or None,
        runtime_min=round(it["RunTimeTicks"] / 600_000_000, 1) if it.get("RunTimeTicks") else None,
        overview=it.get("Overview"), official_rating=it.get("OfficialRating"),
        community_rating=it.get("CommunityRating"), critic_rating=it.get("CriticRating"),
        imdb_id=(ids.get("imdb") or "").lower() or None, tmdb_id=ids.get("tmdb"),
        tmdb_collection=ids.get("tmdbcollection"), extra_type=it.get("ExtraType"),
        date_added=(it.get("DateCreated") or "")[:19] or None,
        date_saved=(it.get("DateLastSaved") or "")[:19] or None,
        size_bytes=src.get("Size"), width=it.get("Width"), height=it.get("Height"),
        genres=it.get("Genres") or [], studios=[s["Name"] for s in it.get("Studios") or []],
        tags=it.get("Tags") or [], countries=it.get("ProductionLocations") or [],
        people=[(p.get("Name"), p.get("Type") or "Actor", p.get("Role"), i)
                for i, p in enumerate(it.get("People") or []) if p.get("Name")],
        played=(it.get("UserData") or {}).get("Played"),
    )
    summarise_streams(rec, [dict(type=s.get("Type"), codec=s.get("Codec"), language=s.get("Language"),
                                 channels=s.get("Channels"), transfer=s.get("ColorTransfer"),
                                 dv=s.get("DvProfile"), external=s.get("IsExternal"))
                            for s in src.get("MediaStreams") or []])
    return rec


def read(client: JellyfinClient, user_id: str | None = None, since: str | None = None, progress=None):
    if since:
        since = since.replace(" ", "T")
        # Jellyfin 10.9 fails (HTTP 500, "@MinDateLastSavedForUser") when MinDateLastSaved
        # is combined with a user, so changes are read without one; watched status is
        # read separately by read_played().
        user_id = None
    start = 0
    while True:
        page = client.get("/Items", Recursive="true", IncludeItemTypes="Movie,Video,Trailer",
                          Fields=FIELDS, StartIndex=start, Limit=PAGE, userId=user_id,
                          EnableImages="false", MinDateLastSaved=since, SortBy="SortName")
        items = page.get("Items") or []
        for it in items:
            r = _record(it)
            if r:
                yield r
        start += len(items)
        if progress:
            progress(start, page.get("TotalRecordCount"))
        if not items or start >= (page.get("TotalRecordCount") or 0):
            break


def read_boxsets(client: JellyfinClient):
    """(tmdb_collection, name, overview, jf_id) for each box set with a TMDB id."""
    page = client.get("/Items", Recursive="true", IncludeItemTypes="BoxSet",
                      Fields="ProviderIds,Overview", EnableImages="false")
    for it in page.get("Items") or []:
        tmdb = provider_ids(it.get("ProviderIds") or {}).get("tmdb")
        if tmdb:
            yield (tmdb, it.get("Name"), it.get("Overview"), it["Id"])


def read_one(client: JellyfinClient, jf_id: str, user_id: str | None = None) -> Record | None:
    page = client.get("/Items", Ids=jf_id, Fields=FIELDS, userId=user_id, EnableImages="false")
    items = page.get("Items") or []
    return _record(items[0]) if items else None


def read_played(client: JellyfinClient, user_id: str) -> set[str]:
    """Ids of every movie/video the user has watched (ids only, so it's quick)."""
    out, start = set(), 0
    while True:
        page = client.get("/Items", Recursive="true", IncludeItemTypes="Movie,Video", IsPlayed="true",
                          userId=user_id, StartIndex=start, Limit=5000, EnableImages="false",
                          EnableUserData="false", Fields="")
        items = page.get("Items") or []
        out.update(i["Id"] for i in items)
        start += len(items)
        if not items or start >= (page.get("TotalRecordCount") or 0):
            return out
