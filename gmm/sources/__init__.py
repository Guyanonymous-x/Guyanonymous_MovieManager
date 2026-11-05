"""Where catalog data comes from. Each source yields ``Record`` objects."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Record:
    jf_id: str
    jf_type: str                      # Movie | Video | Trailer
    name: str
    path: str
    sort_name: str | None = None
    original_title: str | None = None
    year: int | None = None
    premiere_date: str | None = None
    runtime_min: float | None = None
    overview: str | None = None
    official_rating: str | None = None
    community_rating: float | None = None
    critic_rating: float | None = None
    imdb_id: str | None = None
    tmdb_id: str | None = None
    tmdb_collection: str | None = None
    extra_type: str | None = None
    date_added: str | None = None
    date_saved: str | None = None
    image_path: str | None = None
    size_bytes: int | None = None
    width: int | None = None
    height: int | None = None
    genres: list[str] = field(default_factory=list)
    studios: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)
    people: list[tuple[str, str, str | None, int | None]] = field(default_factory=list)  # name, type, role, order
    video_codec: str | None = None
    hdr: str | None = None
    audio_channels: int | None = None
    audio_langs: list[str] = field(default_factory=list)
    sub_langs: list[str] = field(default_factory=list)
    has_subtitles: bool = False
    played: bool | None = None


def provider_ids(raw) -> dict[str, str]:
    """Accept Jellyfin's 'Imdb=tt1|Tmdb=2' string or the API's dict."""
    if isinstance(raw, dict):
        return {k.lower(): str(v) for k, v in raw.items() if v}
    out = {}
    for part in (raw or "").split("|"):
        if "=" in part:
            k, v = part.split("=", 1)
            if v.strip():
                out[k.strip().lower()] = v.strip()
    return out


def hdr_label(transfer: str | None, dv_profile) -> str | None:
    if dv_profile:
        return "Dolby Vision"
    t = (transfer or "").lower()
    if t == "smpte2084":
        return "HDR10"
    if t == "arib-std-b67":
        return "HLG"
    return None


def norm_lang(code: str | None) -> str | None:
    if not code:
        return None
    c = code.strip().lower()
    return {"en": "eng", "fr": "fre", "fra": "fre", "de": "ger", "deu": "ger", "es": "spa",
            "it": "ita", "ja": "jpn", "zh": "chi", "zho": "chi", "ko": "kor", "ru": "rus",
            "nl": "dut", "nld": "dut", "pt": "por", "sv": "swe", "da": "dan", "no": "nor",
            "fi": "fin", "pl": "pol", "hi": "hin", "ar": "ara", "cs": "cze", "ces": "cze",
            "el": "gre", "ell": "gre", "tr": "tur", "he": "heb", "hu": "hun"}.get(c, c)


def summarise_streams(rec: Record, streams) -> None:
    """streams: iterable of dicts with type, codec, language, channels, transfer, dv, external."""
    audio, subs = [], []
    for s in streams:
        t = (s.get("type") or "").lower()
        if t == "video" and not rec.video_codec:
            rec.video_codec = (s.get("codec") or "").lower() or None
            rec.hdr = hdr_label(s.get("transfer"), s.get("dv"))
        elif t == "audio":
            lang = norm_lang(s.get("language"))
            if lang and lang not in audio:
                audio.append(lang)
            ch = s.get("channels")
            if ch and (rec.audio_channels or 0) < ch:
                rec.audio_channels = ch
        elif t == "subtitle":
            rec.has_subtitles = True
            lang = norm_lang(s.get("language"))
            if lang and lang not in subs:
                subs.append(lang)
    rec.audio_langs, rec.sub_langs = audio, subs
