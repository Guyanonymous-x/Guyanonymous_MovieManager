/* Guyanonymous Movie Manager: search screen. Plain JavaScript, no libraries. */
(() => {
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, opts) => {
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
};
const PAGE_VERSION = "0.7.1";   // keep in step with gmm/__init__.py
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

const LANGS = [["eng","English"],["fre","French"],["ger","German"],["spa","Spanish"],["ita","Italian"],["jpn","Japanese"],
  ["chi","Chinese"],["kor","Korean"],["rus","Russian"],["hin","Hindi"],["por","Portuguese"],["dut","Dutch"],["swe","Swedish"],
  ["dan","Danish"],["nor","Norwegian"],["fin","Finnish"],["pol","Polish"],["cze","Czech"],["hun","Hungarian"],["gre","Greek"],
  ["tur","Turkish"],["ara","Arabic"],["heb","Hebrew"],["tha","Thai"],["ind","Indonesian"],["vie","Vietnamese"],["tgl","Tagalog"]];
const LANG_NAME = Object.fromEntries(LANGS);
const FLAG_LABEL = { is3d: "3D", hdr: "HDR", edition: "Special editions", not_english: "Not English", subs: "Has subtitles" };
const STATUS_LABEL = { online: "Drive on", offline: "Drive off", not_in_jellyfin: "Gone from Jellyfin" };
const RES_LABEL = { "2160p": "4K", "1080p": "1080p", "720p": "720p", "576p": "576p", "480p": "480p" };

// ------------------------------------------------------------------ state
const blank = () => ({ q: "", kind: "movie", year_from: "", year_to: "", person: [], genre: [], not_genre: [], res: [],
  flags: [], audio_lang: "", sub_lang: "", country: [], tag: [], status: [], drive: [], played: "", review_text: "",
  sort: "", view: "grid", tab: "titles", set_source: "", set_incomplete: "", set_sort: "", tv_flag: "", tv_sort: "", dupe_kind: "", dupe_sort: "", dupe_ok: "" });
let S = blank();
let server = { local: false, drives: [] };
let page = 0, total = 0, loading = false, done = false, items = new Map(), seq = 0;

function fromHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  const s = blank();
  for (const [k, v] of p) {
    if (Array.isArray(s[k])) s[k].push(v); else if (k in s) s[k] = v;
  }
  S = s;
}
function toHash() {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(S)) {
    if (Array.isArray(v)) v.forEach(x => p.append(k, x));
    else if (v && !(k === "kind" && v === "movie") && !(k === "view" && v === "grid") && !(k === "tab" && v === "titles")) p.set(k, v);
  }
  const h = p.toString();
  if (location.hash.slice(1) !== h) history.replaceState(null, "", h ? "#" + h : location.pathname);
}
function apiParams(extra = {}) {
  const p = new URLSearchParams();
  if (S.q) p.set("q", S.q);
  p.set("kind", S.kind);
  ["year_from", "year_to", "audio_lang", "sub_lang", "played", "review_text"].forEach(k => S[k] && p.set(k, S[k]));
  ["person", "genre", "not_genre", "res", "country", "tag", "status", "drive"].forEach(k => S[k].forEach(v => p.append(k, v)));
  S.flags.forEach(f => p.set(f, "1"));
  if (S.sort) { const [s, d] = S.sort.split(":"); p.set("sort", s); if (d) p.set("dir", d); }
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  return p;
}

// ------------------------------------------------------------------ results
const grid = $("#grid"), more = $("#more");

function fmtSize(b) { if (!b) return ""; const g = b / 1073741824; return g >= 1 ? g.toFixed(1) + " GB" : Math.round(b / 1048576) + " MB"; }
function fmtRun(m) { if (!m) return ""; m = Math.round(m); return m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m` : `${m}m`; }
function yearOf(it) { return it.year || it.p_year || ""; }
function initials(name) { return esc((name || "?").slice(0, 40)); }
function epLabel(it) { return it.kind === "episode" && it.p_episode != null ? `S${String(it.p_season ?? 0).padStart(2, "0")}E${String(it.p_episode).padStart(2, "0")}` : ""; }

function badges(it) {
  const b = [];
  if (it.resolution === "2160p") b.push('<span class="b k4">4K</span>');
  if (it.is_3d) b.push('<span class="b d3">3D</span>');
  if (it.p_edition) b.push(`<span class="b">${esc(it.p_edition.length > 14 ? it.p_edition.slice(0, 13) + "…" : it.p_edition)}</span>`);
  if (it.needs_review) b.push('<span class="b rv" title="Needs a look">!</span>');
  return b.join("");
}

function cardHTML(it) {
  const off = it.status !== "online";
  const sub = [yearOf(it), epLabel(it), fmtRun(it.runtime_min)].filter(Boolean).join(" · ");
  return `<div class="card${off ? " offline" : ""}${it.played ? " played" : ""}" data-id="${it.jf_id}" tabindex="0">
    <div class="poster">
      <div class="ph">${initials(it.name)}</div>
      <img loading="lazy" decoding="async" alt="" src="/img/${it.jf_id}?w=300" onerror="this.remove()">
      ${ckHTML(it.jf_id)}
      <div class="badges">${badges(it)}</div>
      <button class="more-btn" aria-label="Actions"><svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></svg></button>
      ${it.status === "offline" ? `<div class="offline-tag">Drive ${esc(it.drive)} off</div>` : it.status === "not_in_jellyfin" ? '<div class="offline-tag">Gone from Jellyfin</div>' : ""}
    </div>
    <div class="t" title="${esc(it.name)}">${esc(it.name)}</div>
    <div class="s">${esc(sub)}</div>
  </div>`;
}

function rowHTML(it) {
  return `<div class="row${it.status !== "online" ? " offline" : ""}${sel.has(it.jf_id) ? " picked" : ""}" data-id="${it.jf_id}" tabindex="0">
    ${selMode() ? `<div>${ckHTML(it.jf_id)}</div>` : ""}<img loading="lazy" alt="" src="/img/${it.jf_id}?w=80" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'mini'}))">
    <div style="min-width:0"><div class="nm">${esc(it.name)} ${badges(it).replace(/class="b/g, 'style="margin-left:4px" class="b')}</div>
      <div class="sub">${it.needs_review && it.p_title && (it.p_title.toLowerCase() !== (it.name || "").toLowerCase() || (it.p_year && it.year && it.p_year !== it.year))
        ? `<span class="fs">File says: ${esc(it.p_title)}${it.p_year ? " (" + esc(it.p_year) + ")" : ""}</span>`
        : esc([epLabel(it), it.p_edition].filter(Boolean).join(" · "))}</div></div>
    <div class="num">${esc(yearOf(it))}</div>
    <div class="num">${esc(fmtRun(it.runtime_min))}</div>
    <div class="num">${esc(RES_LABEL[it.resolution] || it.resolution || "")}</div>
    <div class="st ${it.status}">${esc(it.status === "online" ? "On " + it.drive : it.status === "offline" ? "Off " + it.drive : "Gone")}</div>
    <div class="num">${esc(fmtSize(it.size_bytes))}</div>
    <div class="path" title="${esc(it.path)}">&lrm;${esc(it.path)}&lrm;</div>
  </div>`;
}

async function load(reset) {
  if (S.tab !== "titles") return loadGroups(reset);
  if (reset) {
    page = 0; done = false; items.clear(); grid.scrollTop = 0;
    grid.className = "grid" + (S.view === "list" ? " list" : "") + (selMode() ? " selmode" : "");
    sel.clear(); lastCk = null;
    grid.innerHTML = S.view === "list" ? '<div class="row head">' + (selMode() ? "<div></div>" : "") + '<div></div><div>Title</div><div>Year</div><div>Length</div><div>Picture</div><div>Drive</div><div>Size</div><div>File</div></div>' : "";
    window.scrollTo({ top: 0 });
  }
  if (loading || done) return;
  loading = true;
  const my = ++seq;
  more.textContent = "Loading…";
  try {
    const r = await api("/api/search?" + apiParams({ page, size: 60 }));
    if (my !== seq) return;
    total = r.total;
    r.items.forEach(it => items.set(it.jf_id, it));
    grid.insertAdjacentHTML("beforeend", r.items.map(S.view === "list" ? rowHTML : cardHTML).join(""));
    page++;
    done = page * 60 >= total;
    $("#count").innerHTML = `<b>${total.toLocaleString()}</b> ${total === 1 ? "title" : "titles"}`;
    more.textContent = "";
    renderSelBar();
    if (!total) grid.innerHTML = '<div class="empty">Nothing matches these filters.</div>';
  } catch (e) {
    more.textContent = "Couldn't load: " + e.message;
  } finally {
    if (my === seq) loading = false;
  }
}
new IntersectionObserver(e => { if (e[0].isIntersecting) load(false); }, { rootMargin: "800px" }).observe(more);

// ------------------------------------------------------------------ sets + TV
let gpage = 0, gtotal = 0;
const pct = (a, b) => Math.max(0, Math.min(100, Math.round(100 * a / b)));
function setCardHTML(x) {
  const total = x.total ? `${x.owned} of ${x.total}` : `${x.owned} ${x.owned === 1 ? "film" : "films"}`;
  return `<div class="card stack" data-set="${x.id}" tabindex="0">
    <div class="poster"><div class="ph">${initials(x.name)}</div>
      ${x.poster_jf_id ? `<img loading="lazy" alt="" src="/img/${x.poster_jf_id}?w=300" onerror="this.remove()">` : ""}
      <span class="srcb">${x.source === "folder" ? "MY FOLDER" : "TMDB"}</span></div>
    <div class="t">${esc(x.name)}</div>
    <div class="s">${esc(total)}${x.online < x.owned ? ` · ${x.owned - x.online} on drives that are off` : ""}</div>
    ${x.total ? `<div class="progress${x.owned >= x.total ? " full" : ""}"><i style="width:${pct(x.owned, x.total)}%"></i></div>` : ""}
  </div>`;
}
function showCardHTML(x) {
  const warn = [x.gaps ? `${x.gaps} missing` : "", x.dupes ? `${x.dupes} with 2+ copies` : ""].filter(Boolean).join(" · ");
  return `<div class="card stack" data-show="${x.id}" tabindex="0">
    <div class="poster"><div class="ph">${initials(x.name)}</div>
      ${x.poster_jf_id ? `<img loading="lazy" alt="" src="/img/${x.poster_jf_id}?w=300" onerror="this.remove()">` : ""}</div>
    <div class="t">${esc(x.name)}${x.year ? ` (${x.year})` : ""}</div>
    <div class="s">${x.seasons} ${x.seasons === 1 ? "season" : "seasons"} · ${x.episodes} episodes</div>
    ${warn ? `<div class="warnline">${esc(warn)}</div>` : ""}
  </div>`;
}
async function loadGroups(reset) {
  if (reset) { gpage = 0; done = false; grid.className = S.tab === "dupes" ? "grid dupelist" : "grid"; grid.innerHTML = ""; dupeGroups.clear(); window.scrollTo({ top: 0 }); }
  if (loading || done) return;
  loading = true;
  const my = ++seq;
  const p = new URLSearchParams({ page: gpage, size: 60 });
  if (S.q) p.set("q", S.q);
  let url;
  if (S.tab === "sets") {
    if (S.set_source) p.set("source", S.set_source);
    if (S.set_incomplete) p.set("incomplete", "1");
    if (S.set_sort) p.set("sort", S.set_sort);
    p.set("min", "2");
    url = "/api/sets?" + p;
  } else if (S.tab === "dupes") {
    if (S.dupe_kind) p.set("kind", S.dupe_kind);
    if (S.dupe_sort) p.set("sort", S.dupe_sort);
    if (S.dupe_ok) p.set("show_ok", "1");
    url = "/api/dupes?" + p;
  } else {
    if (S.tv_flag) p.set(S.tv_flag, "1");
    if (S.tv_sort) p.set("sort", S.tv_sort);
    url = "/api/shows?" + p;
  }
  try {
    const r = await api(url);
    if (my !== seq) return;
    gtotal = r.total;
    if (S.tab === "dupes") r.items.forEach(g => dupeGroups.set(g.key, g));
    grid.insertAdjacentHTML("beforeend", r.items.map(S.tab === "sets" ? setCardHTML : S.tab === "dupes" ? dupeCardHTML : showCardHTML).join(""));
    gpage++;
    done = gpage * 60 >= gtotal;
    const noun = S.tab === "sets" ? (gtotal === 1 ? "set" : "sets") : S.tab === "dupes" ? (gtotal === 1 ? "film with copies" : "films with copies") : (gtotal === 1 ? "show" : "shows");
    $("#count").innerHTML = `<b>${gtotal.toLocaleString()}</b> ${noun}` + (S.tab === "dupes" && r.free ? ` · could free <b>${fmtSize(r.free)}</b>` : "");
    if (!gtotal) grid.innerHTML = `<div class="empty">${S.tab === "sets" && S.set_incomplete && !server.tmdb
      ? "Knowing which films a set is missing needs a TMDB API key (see the green dot menu)." : "Nothing matches."}</div>`;
  } catch (e) { more.textContent = "Couldn't load: " + e.message; }
  finally { if (my === seq) loading = false; }
}
function renderTabTools() {
  const t = $("#tabtools");
  if (S.tab === "sets") {
    t.innerHTML = `
      <button class="chip ${S.set_source === "folder" ? "on" : ""}" data-x="set_source" data-v="folder">My folders</button>
      <button class="chip ${S.set_source === "tmdb" ? "on" : ""}" data-x="set_source" data-v="tmdb">TMDB collections</button>
      <button class="chip warn ${S.set_incomplete ? "on" : ""}" data-x="set_incomplete" data-v="1">Incomplete</button>
      <select id="setSort"><option value="">Most films</option><option value="name">A–Z</option><option value="missing">Most missing</option></select>`;
    $("#setSort").value = S.set_sort;
    $("#setSort").onchange = e => { S.set_sort = e.target.value; refresh(true); };
  } else if (S.tab === "tv") {
    t.innerHTML = `
      <button class="chip warn ${S.tv_flag === "gaps" ? "on" : ""}" data-x="tv_flag" data-v="gaps">Missing episodes</button>
      <button class="chip warn ${S.tv_flag === "dupes" ? "on" : ""}" data-x="tv_flag" data-v="dupes">Duplicate episodes</button>
      <select id="tvSort"><option value="">Most episodes</option><option value="name">A–Z</option><option value="gaps">Most missing</option><option value="dupes">Most duplicates</option></select>`;
    $("#tvSort").value = S.tv_sort;
    $("#tvSort").onchange = e => { S.tv_sort = e.target.value; refresh(true); };
  } else if (S.tab === "dupes") {
    t.innerHTML = `
      <button class="chip ${S.dupe_kind === "same" ? "on" : ""}" data-x="dupe_kind" data-v="same" title="Copies whose file names agree">True copies</button>
      <button class="chip warn ${S.dupe_kind === "suspect" ? "on" : ""}" data-x="dupe_kind" data-v="suspect" title="File names suggest different films: probably wrong matches">Names differ · check matches</button>
      <button class="chip ${S.dupe_ok ? "on" : ""}" data-x="dupe_ok" data-v="1">Include “not duplicates”</button>
      <select id="dupeSort"><option value="">Most space to free</option><option value="count">Most copies</option><option value="name">A–Z</option></select>`;
    $("#dupeSort").value = S.dupe_sort;
    $("#dupeSort").onchange = e => { S.dupe_sort = e.target.value; refresh(true); };
  } else { t.innerHTML = ""; renderSelBar(); return; }
  $$("[data-x]", t).forEach(b => b.onclick = () => { S[b.dataset.x] = S[b.dataset.x] === b.dataset.v ? "" : b.dataset.v; refresh(true); });
}

const dupeGroups = new Map();
function dupeCardHTML(g) {
  const warn = [g.names_differ ? "File names differ: probably wrong matches, not copies" : "", g.editions ? "Different editions" : ""].filter(Boolean);
  return `<div class="dupe${g.ok ? " ok" : ""}" data-dupe="${g.key}" tabindex="0">
    <div class="dp"><div class="ph">${initials(g.title)}</div><img loading="lazy" alt="" src="/img/${g.poster}?w=120" onerror="this.remove()"></div>
    <div style="min-width:0">
      <div class="t">${esc(g.title || "?")}${g.year ? ` (${g.year})` : ""}</div>
      <div class="s">${g.copies} copies · ${esc(g.resolutions.map(r => RES_LABEL[r] || r).join(", "))} · ${fmtSize(g.size)} in all · drives ${esc(g.drives.map(d => d.replace("\\", "")).join(", "))}${g.offline ? ` · ${g.offline} on drives that are off` : ""}</div>
      ${warn.length ? `<div class="warnline">${esc(warn.join(" · "))}</div>` : ""}
      ${g.ok ? '<div class="num">Marked “not duplicates”</div>' : ""}
    </div>
    <div class="free"><b>${fmtSize(g.free)}</b><span>could be freed</span></div>
  </div>`;
}
async function openDupes(key) {
  const g = dupeGroups.get(key);
  if (!g) return;
  closeMenu();
  detail.classList.add("open", "wide"); $("#scrim").classList.add("open"); detail.setAttribute("aria-hidden", "false");
  $("#detailBody").innerHTML = '<div class="empty">Comparing…</div>';
  let d;
  try { d = await api("/api/dupes/compare?ids=" + g.jf_ids.join(",")); } catch (e) { $("#detailBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  const choice = {};
  d.copies.forEach(c => choice[c.jf_id] = c.removed_to ? "gone" : "keep");
  const B = (field, c) => (d.best[field] || []).includes(c.jf_id) ? " best" : "";
  const langs = xs => xs.map(l => LANG_NAME[l] || l).join(", ");
  function draw() {
    const live = d.copies.filter(c => choice[c.jf_id] !== "gone");
    const removing = live.filter(c => choice[c.jf_id] === "remove");
    const keeping = live.filter(c => choice[c.jf_id] === "keep");
    const row = (label, fn) => `<tr><th>${label}</th>${d.copies.map(c => `<td class="${choice[c.jf_id]}">${fn(c)}</td>`).join("")}</tr>`;
    $("#detailBody").innerHTML = `
      <div class="wb-head"><h2>${esc(g.title || "")}${g.year ? ` (${g.year})` : ""}</h2><span class="num">${d.copies.length} copies · best value in each row is highlighted</span></div>
      ${g.names_differ ? `<div class="alert" style="margin:12px 22px 0">The file names suggest these may be <b>different films</b> that Jellyfin matched to the same title. Use <b>Fix match</b> on the wrong ones instead of setting anything aside.${d.copies.some(c => c.parts > 1) ? " For a film split into parts, <b>Rename parts</b> to the <i>- part1</i> / <i>- part2</i> form lets Jellyfin join them into one film, which stops it matching part 2 as a TV episode." : ""}</div>` : ""}
      <div class="cmpwrap"><table class="cmp">
        <thead><tr><th></th>${d.copies.map(c => `<th class="${choice[c.jf_id]}">
          <div class="cp"><img loading="lazy" alt="" src="/img/${c.jf_id}?w=200" onerror="this.remove()"></div>
          ${c.jf_id === d.suggest && !g.names_differ ? '<div class="sugg">Suggested keep</div>' : '<div class="sugg blank"></div>'}
          <div class="col-acts">
            <button class="link" data-fix="${c.jf_id}">Fix match</button>
            ${c.removed_to ? "" : `<button class="link" data-ren="${c.jf_id}">${c.parts > 1 ? "Rename parts" : "Rename"}</button>`}
            <button class="link" data-det="${c.jf_id}">Details</button>
          </div>
          ${c.removed_to ? `<div class="gone-note">Set aside</div><button class="btn" data-restore="${c.jf_id}">Restore</button>`
            : `<div class="seg kr"><button data-kr="${c.jf_id}" data-v="keep" class="${choice[c.jf_id] === "keep" ? "on" : ""}">Keep</button><button data-kr="${c.jf_id}" data-v="remove" class="${choice[c.jf_id] === "remove" ? "on rm" : ""}">Remove</button></div>`}
        </th>`).join("")}</tr></thead>
        <tbody>
          ${row("Jellyfin says", c => `${esc(c.name)}${c.year ? ` (${c.year})` : ""}${c.imdb_id ? `<br><a href="https://www.imdb.com/title/${esc(c.imdb_id)}/" target="_blank" rel="noopener">${esc(c.imdb_id)}</a>` : ""}`)}
          ${row("File", c => `<span class="mono">${esc(c.file_name)}</span>${c.parts > 1 ? `<br><span class="num">${c.parts} parts</span>` : ""}`)}
          ${row("Folder", c => `<span class="mono small">${esc(c.folder)}</span>`)}
          ${row("Drive", c => `<span class="${B("status", c)}">${esc(c.drive)} ${c.status === "online" ? "on" : c.status === "removed" ? "· set aside" : "off"}</span>`)}
          ${row("Picture", c => `<span class="${B("resolution", c)}">${esc([RES_LABEL[c.resolution] || c.resolution, c.width && c.height ? c.width + "×" + c.height : ""].filter(Boolean).join(" · ") || "—")}</span>`)}
          ${row("Video", c => `${esc(c.video_codec || "—")}${c.hdr ? ` · <span class="best">${esc(c.hdr)}</span>` : ""}${c.is_3d ? " · 3D" : ""}`)}
          ${row("Source", c => `<span class="${B("source", c)}">${esc(c.source || "—")}</span>`)}
          ${row("Bitrate", c => `<span class="${B("bitrate", c)}">${c.bitrate ? c.bitrate + " Mb/s" : "—"}</span>`)}
          ${row("Size", c => esc(fmtSize(c.size)))}
          ${row("Length", c => `<span class="${B("runtime", c)}">${esc(fmtRun(c.runtime) || "—")}</span>`)}
          ${row("Audio", c => `<span class="${B("audio_channels", c)}">${c.audio_channels ? c.audio_channels + " ch" : "—"}</span>${c.audio_langs.length ? " · " + esc(langs(c.audio_langs)) : ""}`)}
          ${row("Subtitles", c => `<span class="${B("subtitles", c)}">${c.sub_langs.length ? esc(langs(c.sub_langs)) : c.has_subtitles ? "yes" : "none"}</span>`)}
          ${row("Edition", c => esc(c.edition || "—"))}
          ${row("Added", c => esc(c.added || "—"))}
          ${row("Watched", c => c.played ? "yes" : "—")}
          ${row("Flags", c => c.review ? `<span class="warnline">${esc(c.review)}</span>` : "—")}
        </tbody></table></div>
      <div class="cmp-foot">
        <button class="btn primary" id="dpGo" ${removing.length && keeping.length && server.can_edit ? "" : "disabled"}>${removing.length ? `Set aside ${removing.length} ${removing.length === 1 ? "copy" : "copies"} (${fmtSize(removing.reduce((a, c) => a + c.size, 0))})` : "Choose copies to remove"}</button>
        <button class="btn" id="dpOk">${g.ok ? "Show again as duplicates" : "Not duplicates · keep all"}</button>
        <span class="num">Set-aside copies go to <b>!Removed by Movie Manager</b> on the same drive, and can be restored. Nothing is deleted.${keeping.length ? "" : " Keep at least one copy."}${server.can_edit ? "" : " Changes can only be made from the main PC."}</span>
      </div>`;
    const body = $("#detailBody");
    $$("[data-kr]", body).forEach(b => b.onclick = () => { choice[b.dataset.kr] = b.dataset.v; draw(); });
    $$("[data-fix]", body).forEach(b => b.onclick = () => { openIdentify(b.dataset.fix); wbReturn = () => openDupes(key); });
    $$("[data-ren]", body).forEach(b => b.onclick = () => { openRename(b.dataset.ren, { afterFix: true }); wbReturn = () => openDupes(key); });
    $$("[data-det]", body).forEach(b => b.onclick = () => openDetail(b.dataset.det));
    $$("[data-restore]", body).forEach(b => b.onclick = async () => {
      b.disabled = true;
      try { await post("/api/dupes/restore", { id: b.dataset.restore }); toast("Restored"); openDupes(key); }
      catch (e) { toast(e.message); b.disabled = false; }
    });
    $("#dpOk").onclick = async () => {
      await post("/api/dupes/ok", { key, undo: g.ok });
      g.ok = !g.ok; toast(g.ok ? "Marked as not duplicates" : "Shown as duplicates again");
      closeOverlays(); refresh(true);
    };
    $("#dpGo").onclick = async () => {
      const ids = removing.map(c => c.jf_id);
      if (!confirm(`Move ${ids.length} ${ids.length === 1 ? "copy" : "copies"} to “!Removed by Movie Manager” on the same drive? You can restore ${ids.length === 1 ? "it" : "them"} later.`)) return;
      $("#dpGo").disabled = true; $("#dpGo").textContent = "Setting aside…";
      try {
        const r = await post("/api/dupes/remove", { ids });
        const bad = r.results.filter(x => x.error);
        const ok = r.results.filter(x => !x.error).map(x => x.jf_id);
        if (bad.length) toast(`${bad.length} couldn't be moved: ${bad[0].error}`);
        else toast(`Set aside ${ok.length} ${ok.length === 1 ? "copy" : "copies"}`, "Undo", async () => {
          for (const id of ok) await post("/api/dupes/restore", { id });
          toast("Restored"); refresh(true);
        });
        ok.forEach(id => { const c = d.copies.find(c => c.jf_id === id); if (c) { c.removed_to = "x"; c.status = "removed"; choice[id] = "gone"; } });
        draw();
      } catch (e) { toast(e.message); $("#dpGo").disabled = false; }
    };
  }
  draw();
}

function openDrawer(html) {
  closeMenu();
  detail.classList.add("open"); $("#scrim").classList.add("open"); detail.setAttribute("aria-hidden", "false");
  $("#detailBody").innerHTML = html;
}
async function openSet(id) {
  openDrawer('<div class="empty">Loading…</div>');
  let d; try { d = await api("/api/set/" + id); } catch (e) { return openDrawer(`<div class="empty">${esc(e.message)}</div>`); }
  const head = d.total ? `${d.owned} of ${d.total} films` : `${d.owned} ${d.owned === 1 ? "film" : "films"}`;
  const tmdbNote = d.source === "tmdb" && !d.total
    ? `<div class="num" style="margin-top:8px">${server.tmdb ? "Not looked up on TMDB yet." : "Add a TMDB API key to see which films this set is missing."}</div>` : "";
  openDrawer(`
    <div class="hero">
      <div class="poster"><div class="ph">${initials(d.name)}</div>${d.poster_jf_id ? `<img alt="" src="/img/${d.poster_jf_id}?w=400" onerror="this.remove()">` : ""}</div>
      <div><div class="badges" style="position:static;margin-bottom:6px"><span class="b">${d.source === "folder" ? "MY FOLDER" : "TMDB COLLECTION"}</span></div>
        <h2>${esc(d.name)}</h2><div class="meta"><span>${esc(head)}</span>${d.online < d.owned ? `<span>${d.owned - d.online} on drives that are off</span>` : ""}</div>
        ${d.total ? `<div class="progress${d.owned >= d.total ? " full" : ""}" style="max-width:220px"><i style="width:${pct(d.owned, d.total)}%"></i></div>` : ""}
        ${tmdbNote}
      </div>
    </div>
    ${d.overview ? `<div class="dsec"><div class="overview">${esc(d.overview)}</div></div>` : ""}
    <div class="dsec"><h4>${d.source === "folder" ? "In your folder order" : "In release order"}</h4><div class="members">
      ${d.members.map(m => `<div class="mrow" data-open="${m.jf_id}">
        <img loading="lazy" alt="" src="/img/${m.jf_id}?w=80" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'mini'}))">
        <div><div class="mt">${esc(m.name)}</div><div class="ms">${esc([m.year, RES_LABEL[m.resolution] || m.resolution, m.p_edition, m.is_3d ? "3D" : ""].filter(Boolean).join(" · "))}</div></div>
        <div class="st ${m.status}">${m.status === "online" ? "On " + esc(m.drive) : m.status === "offline" ? "Off " + esc(m.drive) : "Gone"}</div>
      </div>`).join("")}
      ${d.missing.map(m => `<div class="mrow missing">
        ${m.poster ? `<img loading="lazy" alt="" src="https://image.tmdb.org/t/p/w92${esc(m.poster)}" onerror="this.remove()">` : '<div class="mini"></div>'}
        <div><div class="mt">${esc(m.title)}</div><div class="ms">${esc(m.year || "")}</div></div>
        <a class="link" href="https://www.themoviedb.org/movie/${esc(m.tmdb_id)}" target="_blank" rel="noopener">TMDB</a>
      </div>`).join("")}
    </div></div>`);
  $$("[data-open]", $("#detailBody")).forEach(b => b.onclick = () => openDetail(b.dataset.open));
}
async function openShow(id) {
  openDrawer('<div class="empty">Loading…</div>');
  let d; try { d = await api("/api/show/" + id); } catch (e) { return openDrawer(`<div class="empty">${esc(e.message)}</div>`); }
  const seasonHTML = s => {
    const owned = s.episodes.filter(e => e.files.length).length;
    const gaps = s.episodes.length - owned;
    return `<div class="season"><h5>${s.season === 0 ? "Specials" : "Season " + s.season}<span>${owned} episodes${gaps ? ` · ${gaps} missing` : ""}</span></h5>
      <div class="eps">${s.episodes.map(e => {
        if (!e.files.length) return `<span class="ep gap" title="Missing">${e.n}</span>`;
        const f = e.files[0], off = e.files.every(x => x.status !== "online");
        const tip = e.files.map(x => x.path).join("\n");
        return `<button class="ep${e.files.length > 1 ? " dupe" : ""}${off ? " off" : ""}" data-open="${f.jf_id}" title="${esc(tip)}">${e.n}${e.files.length > 1 ? "×" + e.files.length : ""}</button>`;
      }).join("")}</div>
      ${s.unnumbered.length ? `<div class="num" style="margin-top:6px">${s.unnumbered.length} files without an episode number</div>` : ""}</div>`;
  };
  openDrawer(`
    <div class="hero">
      <div class="poster"><div class="ph">${initials(d.name)}</div>${d.poster_jf_id ? `<img alt="" src="/img/${d.poster_jf_id}?w=400" onerror="this.remove()">` : ""}</div>
      <div><h2>${esc(d.name)}${d.year ? ` (${d.year})` : ""}</h2>
        <div class="meta"><span>${d.seasons} ${d.seasons === 1 ? "season" : "seasons"}</span><span>${d.episodes} episodes</span><span>${d.files} files</span></div>
        ${d.gaps || d.dupes ? `<div class="warnline" style="margin-top:6px">${esc([d.gaps ? d.gaps + " missing inside the seasons you have" : "", d.dupes ? d.dupes + " episodes with more than one copy" : ""].filter(Boolean).join(" · "))}</div>` : ""}
        <div class="num" style="margin-top:8px;word-break:break-all">${esc(d.folder)}</div>
      </div>
    </div>
    <div class="dsec"><div class="legend"><span><span class="ep">5</span> have it</span><span><span class="ep gap">5</span> missing</span><span><span class="ep dupe">5×2</span> 2 copies</span><span><span class="ep off">5</span> drive off</span></div>
      ${d.season_list.map(seasonHTML).join("")}
      <div class="num">Missing means a gap inside the seasons you have; later episodes or whole seasons you don't have aren't counted.</div>
    </div>`);
  $$("[data-open]", $("#detailBody")).forEach(b => b.onclick = () => openDetail(b.dataset.open));
}

// ------------------------------------------------------------------ identify workbench
let wbId = null;
function queueIds() { return S.tab === "titles" ? [...items.keys()] : []; }
async function openIdentify(id, q) {
  closeMenu();
  wbId = id;
  detail.classList.add("open", "wide"); $("#scrim").classList.add("open"); detail.setAttribute("aria-hidden", "false");
  $("#detailBody").innerHTML = '<div class="empty">Looking up candidates…</div>';
  let d;
  try { d = await api(`/api/identify/${id}` + (q ? "?q=" + encodeURIComponent(q) : "")); }
  catch (e) { $("#detailBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (wbId !== id) return;
  const f = d.file;
  const ids = queueIds(), pos = ids.indexOf(id);
  const flags = f.review ? f.review.split("; ") : [];
  const backup = d.backup ? `Last Jellyfin backup: ${esc(d.backup[0].replace("Jellyfin-backup-", ""))} (${d.backup[1] < 1 ? "today" : Math.round(d.backup[1]) + " days ago"})` : "No Jellyfin backup found";
  const backupOld = !d.backup || d.backup[1] > 14;
  const canAct = server.local && f.status === "online";
  const searchQ = encodeURIComponent(`${f.p_title || f.name} ${f.p_year || ""} film`);
  const pill = (txt, cls) => `<span class="pill ${cls || ""}">${esc(txt)}</span>`;
  const cands = d.candidates.map((c, i) => {
    const yd = c.year_diff;
    const yp = yd == null ? "" : yd === 0 ? pill("Same year", "good") : Math.abs(yd) === 1 ? pill(`${yd > 0 ? "+" : ""}${yd} year`, "mid") : pill(`${yd > 0 ? "+" : ""}${yd} years`, "bad");
    const rp = !c.runtime ? "" : c.runtime_note === "match" ? pill(`${c.runtime} min · matches the file`, "good")
      : c.runtime_note === "close" ? pill(`${c.runtime} min · close`, "mid") : c.runtime_note === "far" ? pill(`${c.runtime} min · file is ${Math.round(f.runtime_min)}`, "bad") : pill(`${c.runtime} min`);
    return `<div class="cand${i === 0 && !c.current ? " best" : ""}${c.current ? " cur" : ""}">
      <div class="cp">${c.poster ? `<img loading="lazy" alt="" src="${esc(c.poster)}" onerror="this.remove()">` : ""}</div>
      <div style="min-width:0">
        <h4>${esc(c.title)}${c.year ? ` (${c.year})` : ""}</h4>
        ${c.original_title ? `<div class="ot">${esc(c.original_title)}</div>` : ""}
        <div class="pills">${c.current ? pill("Jellyfin's current match", "cur") : ""}${yp}${rp}${c.language ? pill(c.language.toUpperCase()) : ""}${(c.countries || []).slice(0, 3).map(x => pill(x)).join("")}${c.collection ? pill(c.collection) : ""}</div>
        ${c.directors && c.directors.length ? `<div class="who"><b>Directed by</b> ${esc(c.directors.join(", "))}</div>` : ""}
        ${c.cast && c.cast.length ? `<div class="who"><b>With</b> ${esc(c.cast.slice(0, 5).join(", "))}</div>` : ""}
        ${c.overview ? `<div class="ov">${esc(c.overview)}</div>` : ""}
      </div>
      <div class="go">
        ${c.current
          ? `<button class="btn primary" data-keep="1" title="Jellyfin already has this film; nothing in Jellyfin changes">This is it</button>`
          : `<button class="btn primary" data-use="${i}" ${d.can_edit ? "" : "disabled"} title="${d.can_edit ? "" : "Changes can only be made from the main PC"}">This is it</button>`}
        ${c.imdb_id ? `<a class="link" href="https://www.imdb.com/title/${esc(c.imdb_id)}/" target="_blank" rel="noopener">IMDb</a>` : ""}
        ${c.tmdb_id ? `<a class="link" href="https://www.themoviedb.org/movie/${esc(c.tmdb_id)}" target="_blank" rel="noopener">TMDB</a>` : ""}
      </div>
    </div>`;
  }).join("");
  $("#detailBody").innerHTML = `
    <div class="wb-head">
      <h2>Fix the match</h2>
      <span class="num">${pos >= 0 ? `${pos + 1} of ${ids.length}${total > ids.length ? "+" : ""} in this list` : ""}</span>
      <button class="btn" id="wbPrev" ${pos > 0 ? "" : "disabled"}>‹ Previous</button>
      <button class="btn" id="wbNext" ${pos >= 0 && pos < ids.length - 1 ? "" : "disabled"}>Next ›</button>
    </div>
    <div class="wb-cols">
      <section class="wb-file">
        ${d.frames ? `<div class="frames">${[0, 1, 2, 3, 4].map(i => `<a href="/api/frame/${f.jf_id}/${i}" target="_blank" title="Open larger"><img loading="lazy" alt="" src="/api/frame/${f.jf_id}/${i}" onerror="this.remove()"></a>`).join("")}</div>`
          : `<div class="wb-note">${f.status === "online" ? "Frames need Jellyfin's ffmpeg (set jellyfin.ffmpeg in config.json)." : `Drive ${esc(f.drive)} is off, so no frames from the file.`}</div>`}
        <h3>${esc(f.file_name)}</h3>
        <div class="mono">${esc(f.folder)}</div>
        <dl class="kv">
          <dt>Name says</dt><dd>${esc([f.p_title, f.p_year && "(" + f.p_year + ")", f.p_edition].filter(Boolean).join(" ") || "—")}${f.p_imdb_id ? ` · ${esc(f.p_imdb_id)}` : ""}</dd>
          <dt>File length</dt><dd>${esc(fmtRun(f.runtime_min) || "unknown")}</dd>
          <dt>Picture</dt><dd>${esc(RES_LABEL[f.resolution] || f.resolution || "—")}</dd>
          <dt>Size</dt><dd>${esc(fmtSize(f.size_bytes))}</dd>
        </dl>
        <div class="wb-cur"><small>Jellyfin currently says</small><b>${esc(f.name)}</b>${f.year ? ` (${f.year})` : ""}
          ${f.imdb_id ? ` · <a href="https://www.imdb.com/title/${esc(f.imdb_id)}/" target="_blank" rel="noopener">${esc(f.imdb_id)}</a>` : " · not identified"}</div>
        ${flags.length ? `<div class="alert"><b>Why it's flagged</b><ul>${flags.map(r => `<li>${esc(r)}</li>`).join("")}</ul></div>` : ""}
        <div class="actions">
          <button class="btn" data-wb="play" ${canAct ? "" : "disabled"}>Play</button>
          <button class="btn" data-wb="open" ${canAct ? "" : "disabled"}>Open folder</button>
          <a class="btn" href="https://www.google.com/search?q=${searchQ}" target="_blank" rel="noopener">Web search</a>
        </div>
        <div class="actions">
          ${flags.length ? `<button class="btn" data-wb="dismiss">Jellyfin is right · clear the flag</button>` : ""}
          <button class="btn" data-wb="rename" ${canAct ? "" : "disabled"}>Rename files…</button>
          ${d.last_change && d.can_edit ? `<button class="btn" data-wb="undo">Undo my last change (back to ${esc(d.last_change.before.title || "?")})</button>` : ""}
        </div>
        <div class="wb-note${backupOld ? " bad" : ""}">${backup}</div>
      </section>
      <section class="wb-cands">
        <form class="wb-search" id="wbForm"><input id="wbQ" value="${esc(d.query_text)}" placeholder="Title and year, or an IMDb / TMDB link or ID"><button class="btn primary">Search</button></form>
        <div class="wb-hint">Tip: paste an IMDb link (or tt1234567) to go straight to the right film.${d.source ? ` Results from ${esc(d.source)}.` : ""}</div>
        ${d.error ? `<div class="alert">${esc(d.error)}</div>` : ""}
        ${cands || (d.error ? "" : '<div class="empty">No films found. Try a shorter title, or paste an IMDb link.</div>')}
        ${d.source === "TMDB" ? '<div class="tmdb-credit">This product uses the TMDB API but is not endorsed or certified by TMDB.</div>' : ""}
      </section>
    </div>`;
  const body = $("#detailBody");
  $("#wbForm").onsubmit = e => { e.preventDefault(); openIdentify(id, $("#wbQ").value.trim()); };
  if ($("#wbPrev")) $("#wbPrev").onclick = () => openIdentify(ids[pos - 1]);
  if ($("#wbNext")) $("#wbNext").onclick = () => openIdentify(ids[pos + 1]);
  $$("[data-wb]", body).forEach(b => b.onclick = async () => {
    const w = b.dataset.wb;
    try {
      if (w === "play" || w === "open") return act(w, { ...items.get(id), ...f, jf_id: id });
      if (w === "rename") return openRename(id, {});
      b.disabled = true;
      if (w === "dismiss") { await post(`/api/review/${id}/dismiss`); toast("Flag cleared"); return advance(id); }
      if (w === "undo") { b.textContent = "Undoing…"; const r = await post(`/api/identify/${id}/undo`); toast(`Restored: ${r.title || "previous match"}`); openIdentify(id); }
    } catch (e) { toast(e.message); b.disabled = false; }
  });
  $$("[data-keep]", body).forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await post(`/api/review/${id}/dismiss`); toast("Kept Jellyfin's match and cleared the flag"); advance(id); }
    catch (e) { toast(e.message); b.disabled = false; }
  });
  $$("[data-use]", body).forEach(b => b.onclick = async () => {
    const c = d.candidates[+b.dataset.use];
    b.disabled = true; b.textContent = "Updating Jellyfin…";
    const send = force => post(`/api/identify/${id}/apply`, { candidate: c, force });
    try {
      let r;
      try { r = await send(false); }
      catch (e) {
        if (e.message !== "backup") throw e;
        if (!confirm("There's no Jellyfin backup from the last two weeks.\n\nChange the match anyway?")) { b.disabled = false; b.textContent = "This is it"; return; }
        r = await send(true);
      }
      toast(r.updated ? `Fixed: ${r.title}${r.year ? " (" + r.year + ")" : ""}` : "Sent to Jellyfin; it may take a moment to update");
      openRename(id, { afterFix: true });
    } catch (e) { toast(e.message); b.disabled = false; b.textContent = "This is it"; }
  });
}
// ------------------------------------------------------------------ rename files
const prefIds = () => { try { return localStorage.getItem("gmm.addIds") === "1"; } catch { return false; } };
async function openRename(id, opts) {
  closeMenu();
  detail.classList.add("open", "wide"); $("#scrim").classList.add("open"); detail.setAttribute("aria-hidden", "false");
  $("#detailBody").innerHTML = '<div class="empty">Working out the new names…</div>';
  wbId = id;
  let addIds = prefIds(), folderVal = null, fileVal = null, plan;
  const qs = () => {
    const p = new URLSearchParams();
    if (addIds) p.set("ids", "1");
    if (folderVal != null) p.set("folder", folderVal);
    if (fileVal != null) p.set("file", fileVal);
    return p;
  };
  const stemOf = n => n.replace(/\.[^.]+$/, "");
  const extOf = n => (n.match(/\.[^.]+$/) || [""])[0];
  async function fetchPlan() { plan = await api(`/api/rename/${id}/preview?` + qs()); }
  function draw() {
    const m = plan.match, h = plan.history;
    const ok = plan.changed && !plan.problems.length && plan.can_edit;
    $("#detailBody").innerHTML = `
      <div class="wb-head"><h2>Rename the files${opts.afterFix ? " too?" : ""}</h2><span class="num">${esc(m.title || "")}${m.year ? " (" + m.year + ")" : ""}${m.imdb_id ? " · " + esc(m.imdb_id) : ""}</span></div>
      <div class="rn">
        <p class="num" style="margin-top:0">Jellyfin is told about the new names and keeps this match. A history file in the folder records the original names and every rename.</p>
        <div class="rn-grid">
          <div class="rn-lbl">Folder</div>
          <div><div class="rn-old">${esc(plan.folder_name)}</div>
            ${plan.folder_note ? `<div class="rn-note">Stays as it is: ${esc(plan.folder_note)}.</div>`
              : `<input id="rnFolder" class="rn-in" value="${esc(folderVal != null ? folderVal : plan.new_folder_name)}" spellcheck="false">`}</div>
          <div class="rn-lbl">File</div>
          <div><div class="rn-old">${esc(plan.file_name)}</div>
            <div class="rn-row"><input id="rnFile" class="rn-in" value="${esc(fileVal != null ? fileVal : plan.edit_stem)}" spellcheck="false"><span class="rn-ext">${plan.parts.length ? " - part1…" : ""}${esc(extOf(plan.file_name))}</span></div></div>
          ${plan.parts.length ? `<div class="rn-lbl">Parts</div><div><div class="rn-note" style="margin-bottom:4px">A film split into ${plan.parts.length} files: all parts are renamed together, in the form Jellyfin joins back into one film.</div>${plan.parts.map(x => `<div class="rn-side"><span>${esc(x.old)}</span> → <span>${esc(x.new)}</span></div>`).join("")}</div>` : ""}
          ${plan.sidecars.length ? `<div class="rn-lbl">Also</div><div>${plan.sidecars.map(x => `<div class="rn-side"><span>${esc(x.old)}</span> → <span>${esc(x.new)}</span></div>`).join("")}</div>` : ""}
        </div>
        ${plan.folder_note ? "" : `<label class="rn-check"><input type="checkbox" id="rnIds" ${addIds ? "checked" : ""} ${m.imdb_id ? "" : "disabled"}> Add the IMDb ID to the folder name, e.g. <code>[imdbid-${esc(m.imdb_id || "tt…")}]</code>, so Jellyfin always identifies it correctly</label>`}
        ${h && h.original_folder ? `<div class="rn-hist">Originally: <b>${esc(h.original_folder)}</b> / <b>${esc(h.original_file)}</b> · renamed ${h.renames} ${h.renames === 1 ? "time" : "times"} <button class="link" id="rnOrig">Use the original names</button></div>` : ""}
        ${plan.pending ? '<div class="alert">Jellyfin is still catching up with the last rename of this title.</div>' : ""}
        ${plan.problems.length ? `<div class="alert"><ul>${plan.problems.map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
        ${!plan.changed && !plan.problems.length ? '<div class="num">The names are already like this.</div>' : ""}
        ${plan.can_edit ? "" : '<div class="alert">Renaming can only be done from the main PC.</div>'}
        <div class="actions" style="margin-top:16px">
          <button class="btn primary" id="rnGo" ${ok ? "" : "disabled"}>Rename</button>
          <button class="btn" id="rnSkip">${opts.afterFix ? "Not now" : "Cancel"}</button>
          <button class="link" id="rnReset">Back to suggested names</button>
        </div>
      </div>`;
    let t;
    const live = () => { clearTimeout(t); t = setTimeout(async () => {
      if ($("#rnFolder")) folderVal = $("#rnFolder").value;
      fileVal = $("#rnFile").value;
      const active = document.activeElement && document.activeElement.id, pos = document.activeElement && document.activeElement.selectionStart;
      await fetchPlan(); draw();
      if (active && $("#" + active)) { $("#" + active).focus(); try { $("#" + active).setSelectionRange(pos, pos); } catch {} }
    }, 350); };
    if ($("#rnFolder")) $("#rnFolder").oninput = live;
    $("#rnFile").oninput = live;
    if ($("#rnIds")) $("#rnIds").onchange = async e => { addIds = e.target.checked; try { localStorage.setItem("gmm.addIds", addIds ? "1" : "0"); } catch {} folderVal = null; await fetchPlan(); draw(); };
    if ($("#rnOrig")) $("#rnOrig").onclick = async () => { folderVal = h.original_folder; fileVal = stemOf(h.original_file); addIds = false; await fetchPlan(); draw(); };
    $("#rnReset").onclick = async () => { folderVal = fileVal = null; await fetchPlan(); draw(); };
    $("#rnSkip").onclick = () => opts.afterFix || wbReturn ? advance(id) : openDetail(id);
    $("#rnGo").onclick = async () => {
      $("#rnGo").disabled = true; $("#rnGo").textContent = "Renaming…";
      try {
        const body = { add_ids: addIds };
        if (folderVal != null && !plan.folder_note) body.folder = folderVal;
        if (fileVal != null) body.file = fileVal;
        const r = await post(`/api/rename/${id}`, body);
        const it = items.get(id); if (it) { it.path = r.new_path; it.file_name = r.new_path.split("\\").pop(); }
        toast(r.status === "jellyfin_notified" ? "Renamed. Jellyfin is updating its entry." : r.status === "renamed" ? "Renamed." : r.status);
        opts.afterFix || wbReturn ? advance(id) : openDetail(id);
      } catch (e) { toast(e.message); $("#rnGo").disabled = false; $("#rnGo").textContent = "Rename"; }
    };
  }
  try { await fetchPlan(); } catch (e) { $("#detailBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (wbId === id) draw();
}

let wbReturn = null;      // where to go back to after a fix started elsewhere (the duplicates comparison)
function advance(id) {
  if (wbReturn) { const back = wbReturn; wbReturn = null; return back(); }
  const ids = queueIds(), pos = ids.indexOf(id);
  const next = pos >= 0 ? ids[pos + 1] : null;
  if (S.review_text) {            // it no longer belongs in a "needs a look" list
    items.delete(id);
    const el = grid.querySelector(`[data-id="${id}"]`); if (el) el.remove();
    total = Math.max(0, total - 1);
    $("#count").innerHTML = `<b>${total.toLocaleString()}</b> ${total === 1 ? "title" : "titles"}`;
  }
  if (next) openIdentify(next); else closeOverlays();
}

// ------------------------------------------------------------------ bulk "these are correct"
const sel = new Set();
let lastCk = null;
const selMode = () => S.tab === "titles" && !!S.review_text;
function ckHTML(id) { return selMode() ? `<label class="ck" title="Select (Shift-click for a range)"><input type="checkbox" data-ck="${id}" ${sel.has(id) ? "checked" : ""}></label>` : ""; }
function renderSelBar() {
  if (!selMode()) return;
  const t = $("#tabtools");
  const shown = [...items.keys()];
  const all = shown.length && shown.every(i => sel.has(i));
  t.innerHTML = `
    <label class="chip selall"><input type="checkbox" id="ckAll" ${all ? "checked" : ""}> Select all shown (${shown.length.toLocaleString()})</label>
    <span class="num">${sel.size.toLocaleString()} selected</span>
    <button class="btn primary" id="bulkOk" ${sel.size ? "" : "disabled"}>Mark selected as correct</button>
    ${sel.size ? '<button class="link" id="bulkClear">Clear selection</button>' : ""}`;
  $("#ckAll").onchange = e => { shown.forEach(i => e.target.checked ? sel.add(i) : sel.delete(i)); syncChecks(); };
  if ($("#bulkClear")) $("#bulkClear").onclick = () => { sel.clear(); syncChecks(); };
  $("#bulkOk").onclick = async () => {
    const ids = [...sel];
    if (ids.length > 25 && !confirm(`Mark ${ids.length.toLocaleString()} titles as correct and clear their flags?`)) return;
    try {
      const r = await post("/api/review/bulk", { action: "dismiss", ids });
      ids.forEach(i => { items.delete(i); const el = grid.querySelector(`[data-id="${i}"]`); if (el) el.remove(); });
      total = Math.max(0, total - ids.length);
      $("#count").innerHTML = `<b>${total.toLocaleString()}</b> ${total === 1 ? "title" : "titles"}`;
      sel.clear(); renderSelBar();
      toast(`Marked ${r.count.toLocaleString()} as correct`, "Undo", async () => {
        await post("/api/review/bulk", { action: "restore", ids }); toast("Flags restored"); refresh(true);
      });
      if (items.size < 30 && !done) load(false);
    } catch (e) { toast(e.message); }
  };
}
function syncChecks() {
  $$("[data-ck]", grid).forEach(c => c.checked = sel.has(c.dataset.ck));
  $$("[data-id]", grid).forEach(el => el.classList.toggle("picked", sel.has(el.dataset.id)));
  renderSelBar();
}

let refreshTimer;
function refresh(now) {
  clearTimeout(refreshTimer);
  const go = () => { seq++; loading = false; toHash(); renderFilters(); load(true); if (S.tab === "titles") loadGenres(); };
  now ? go() : (refreshTimer = setTimeout(go, 220));
}

// ------------------------------------------------------------------ filters UI
function toggle(arr, v) { const i = arr.indexOf(v); i >= 0 ? arr.splice(i, 1) : arr.push(v); }

function renderFilters() {
  document.body.className = "tab-" + S.tab;
  $$("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === S.tab));
  renderTabTools();
  $("#q").value !== S.q && ($("#q").value = S.q);
  $("#sort").value = S.sort;
  $("#yearFrom").value = S.year_from; $("#yearTo").value = S.year_to;
  $$("#kindSeg button").forEach(b => b.classList.toggle("on", b.dataset.kind === S.kind));
  $$("#viewSeg button").forEach(b => b.classList.toggle("on", b.dataset.view === S.view));
  $$("[data-res]").forEach(b => b.classList.toggle("on", S.res.includes(b.dataset.res)));
  $$("[data-flag]").forEach(b => b.classList.toggle("on", S.flags.includes(b.dataset.flag)));
  $$("[data-status]").forEach(b => b.classList.toggle("on", S.status.includes(b.dataset.status)));
  $$("[data-drive]").forEach(b => b.classList.toggle("on", S.drive.includes(b.dataset.drive)));
  $$("[data-played]").forEach(b => b.classList.toggle("on", S.played === b.dataset.played));
  $$("[data-review]").forEach(b => b.classList.toggle("on", S.review_text === b.dataset.review));
  $$("#decades .chip").forEach(b => b.classList.toggle("on", S.year_from === b.dataset.from && S.year_to === b.dataset.to));
  $("#audioLang").value = S.audio_lang; $("#subLang").value = S.sub_lang;

  const tags = [];
  const add = (label, rm, cls = "") => tags.push({ label, rm, cls });
  if (S.q) add(`“${S.q}”`, () => S.q = "");
  if (S.tab !== "titles") { const box = $("#active"); box.innerHTML = tags.map((t, i) => `<span class="tag">${esc(t.label)}<button data-i="${i}" aria-label="Remove">×</button></span>`).join(""); $$("button", box).forEach(b => b.onclick = () => { tags[+b.dataset.i].rm(); refresh(true); }); return; }
  if (S.year_from || S.year_to) add(`${S.year_from || "…"}–${S.year_to || "…"}`, () => { S.year_from = S.year_to = ""; });
  S.person.forEach(p => add(p.includes(":") ? `${p.split(":")[1]} (${p.split(":")[0].toLowerCase()})` : p, () => toggle(S.person, p)));
  S.genre.forEach(g => add(g, () => toggle(S.genre, g)));
  S.not_genre.forEach(g => add("not " + g, () => toggle(S.not_genre, g), "not"));
  S.res.forEach(r => add(RES_LABEL[r] || r, () => toggle(S.res, r)));
  S.flags.forEach(f => add(FLAG_LABEL[f], () => toggle(S.flags, f)));
  if (S.audio_lang) add("Audio: " + (LANG_NAME[S.audio_lang] || S.audio_lang), () => S.audio_lang = "");
  if (S.sub_lang) add("Subtitles: " + (LANG_NAME[S.sub_lang] || S.sub_lang), () => S.sub_lang = "");
  S.country.forEach(c => add(c, () => toggle(S.country, c)));
  S.tag.forEach(t => add("#" + t, () => toggle(S.tag, t)));
  S.status.forEach(s => add(STATUS_LABEL[s], () => toggle(S.status, s)));
  S.drive.forEach(d => add("Drive " + d, () => toggle(S.drive, d)));
  if (S.played) add(S.played === "1" ? "Watched" : "Unwatched", () => S.played = "");
  if (S.review_text) add("Needs a look: " + ($(`[data-review="${CSS.escape(S.review_text)}"]`)?.textContent || S.review_text), () => S.review_text = "");
  const box = $("#active");
  box.innerHTML = tags.map((t, i) => `<span class="tag ${t.cls}">${esc(t.label)}<button data-i="${i}" aria-label="Remove">×</button></span>`).join("");
  $$("button", box).forEach(b => b.onclick = () => { tags[+b.dataset.i].rm(); refresh(true); });
}

async function loadGenres() {
  try {
    const list = await api("/api/facet?" + apiParams({ facet: "genre" }));
    const seen = new Set(list.map(g => g.value));
    const extra = [...S.genre, ...S.not_genre].filter(g => !seen.has(g)).map(value => ({ value, count: 0 }));
    $("#genres").innerHTML = [...extra, ...list].map(g => {
      const st = S.genre.includes(g.value) ? "on" : S.not_genre.includes(g.value) ? "not" : "";
      return `<button class="chip ${st}" data-genre="${esc(g.value)}">${esc(g.value)}${g.count ? `<small>${g.count.toLocaleString()}</small>` : ""}</button>`;
    }).join("");
    $$("#genres .chip").forEach(b => b.onclick = () => {
      const g = b.dataset.genre;
      if (S.genre.includes(g)) { toggle(S.genre, g); S.not_genre.push(g); }
      else if (S.not_genre.includes(g)) toggle(S.not_genre, g);
      else S.genre.push(g);
      refresh(true);
    });
  } catch (e) { /* ignore */ }
}

function autocomplete(input, list, fetcher, pick) {
  let items = [], hi = -1, t;
  const close = () => { list.classList.remove("open"); hi = -1; };
  const draw = () => {
    list.innerHTML = items.map((x, i) => `<button class="${i === hi ? "hi" : ""}" data-i="${i}">${esc(x.label)}<small>${esc(x.note || "")}</small></button>`).join("");
    list.classList.toggle("open", items.length > 0);
    $$("button", list).forEach(b => b.onmousedown = e => { e.preventDefault(); choose(+b.dataset.i); });
  };
  const choose = i => { if (items[i]) { pick(items[i]); input.value = ""; close(); } };
  input.addEventListener("input", () => {
    clearTimeout(t);
    const q = input.value.trim();
    if (q.length < 2) { items = []; return close(); }
    t = setTimeout(async () => { items = await fetcher(q).catch(() => []); hi = -1; draw(); }, 160);
  });
  input.addEventListener("keydown", e => {
    if (e.key === "ArrowDown") { hi = Math.min(hi + 1, items.length - 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { hi = Math.max(hi - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === "Enter") { choose(hi < 0 ? 0 : hi); e.preventDefault(); }
    else if (e.key === "Escape") close();
  });
  input.addEventListener("blur", () => setTimeout(close, 120));
}

let role = "";
function addPerson(name, r = role) { const v = r ? `${r}:${name}` : name; if (!S.person.includes(v)) S.person.push(v); refresh(true); }

function setupFilters() {
  const dec = [];
  for (let d = 2020; d >= 1920; d -= 10) dec.push(`<button class="chip" data-from="${d}" data-to="${d + 9}">${d}s</button>`);
  dec.push('<button class="chip" data-from="1880" data-to="1919">Silent era</button>');
  $("#decades").innerHTML = dec.join("");
  $$("#decades .chip").forEach(b => b.onclick = () => {
    const on = S.year_from === b.dataset.from && S.year_to === b.dataset.to;
    S.year_from = on ? "" : b.dataset.from; S.year_to = on ? "" : b.dataset.to; refresh(true);
  });
  const opts = LANGS.map(([c, n]) => `<option value="${c}">${n}</option>`).join("");
  $("#audioLang").insertAdjacentHTML("beforeend", opts);
  $("#subLang").insertAdjacentHTML("beforeend", opts);
  $("#audioLang").onchange = e => { S.audio_lang = e.target.value; refresh(true); };
  $("#subLang").onchange = e => { S.sub_lang = e.target.value; refresh(true); };

  $("#q").addEventListener("input", e => { S.q = e.target.value.trim(); refresh(false); });
  $("#sort").onchange = e => { S.sort = e.target.value; refresh(true); };
  $("#yearFrom").onchange = e => { S.year_from = e.target.value; refresh(true); };
  $("#yearTo").onchange = e => { S.year_to = e.target.value; refresh(true); };
  $$("#kindSeg button").forEach(b => b.onclick = () => { S.kind = b.dataset.kind; refresh(true); });
  $$("#tabs button").forEach(b => b.onclick = () => { closeOverlays(); if (S.tab !== b.dataset.tab) { S.tab = b.dataset.tab; S.q = ""; refresh(true); } });
  $$("#viewSeg button").forEach(b => b.onclick = () => { S.view = b.dataset.view; refresh(true); });
  $$("#roleSeg button").forEach(b => b.onclick = () => { role = b.dataset.role; $$("#roleSeg button").forEach(x => x.classList.toggle("on", x === b)); });
  $$("[data-res]").forEach(b => b.onclick = () => { toggle(S.res, b.dataset.res); refresh(true); });
  $$("[data-flag]").forEach(b => b.onclick = () => { toggle(S.flags, b.dataset.flag); refresh(true); });
  $$("[data-status]").forEach(b => b.onclick = () => { toggle(S.status, b.dataset.status); refresh(true); });
  $$("[data-played]").forEach(b => b.onclick = () => { S.played = S.played === b.dataset.played ? "" : b.dataset.played; refresh(true); });
  $$("[data-review]").forEach(b => b.onclick = () => { S.review_text = S.review_text === b.dataset.review ? "" : b.dataset.review; refresh(true); });
  $("#clearAll").onclick = () => { const v = S.view; S = blank(); S.view = v; refresh(true); };

  autocomplete($("#personInput"), $("#personList"),
    async q => (await api("/api/people?q=" + encodeURIComponent(q))).map(p => ({ label: p.name, note: `${p.n} · ${p.roles.replace(/,/g, ", ").toLowerCase()}` })),
    x => addPerson(x.label));
  autocomplete($("#countryInput"), $("#countryList"),
    async q => (await api("/api/terms?kind=country&q=" + encodeURIComponent(q))).map(t => ({ label: t.value, note: t.n.toLocaleString() })),
    x => { if (!S.country.includes(x.label)) S.country.push(x.label); refresh(true); });
  autocomplete($("#tagInput"), $("#tagList"),
    async q => (await api("/api/terms?kind=tag&q=" + encodeURIComponent(q))).map(t => ({ label: t.value, note: t.n.toLocaleString() })),
    x => { if (!S.tag.includes(x.label)) S.tag.push(x.label); refresh(true); });

  $("#filtersBtn").onclick = () => { $("#filters").classList.add("open"); $("#scrim").classList.add("open"); };
  $("#closeFilters").onclick = closeOverlays;
}

// ------------------------------------------------------------------ detail
const detail = $("#detail");
async function openDetail(id) {
  closeMenu();
  detail.classList.remove("wide");
  detail.classList.add("open"); $("#scrim").classList.add("open"); detail.setAttribute("aria-hidden", "false");
  $("#detailBody").innerHTML = '<div class="empty">Loading…</div>';
  let d;
  try { d = await api("/api/title/" + id); } catch (e) { $("#detailBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  items.set(d.jf_id, { ...items.get(d.jf_id), ...d });
  const directors = d.credits.filter(c => c.type === "Director");
  const writers = d.credits.filter(c => c.type === "Writer");
  const cast = d.credits.filter(c => c.type === "Actor" || c.type === "GuestStar");
  const producers = d.credits.filter(c => c.type === "Producer");
  const pBtn = (c, note) => `<button class="person" data-person="${esc(c.name)}" data-role="${esc(c.type)}"><b>${esc(c.name)}</b>${note ? `<span>${esc(note)}</span>` : ""}</button>`;
  const termChips = (kind, label) => (d.terms[kind] || []).length ? `<div class="dsec"><h4>${label}</h4><div class="chips">${d.terms[kind].map(v => `<button class="chip" data-term="${kind}" data-v="${esc(v)}">${esc(v)}</button>`).join("")}</div></div>` : "";
  const meta = [d.year || d.p_year, fmtRun(d.runtime_min), d.official_rating, d.community_rating ? "★ " + (+d.community_rating).toFixed(1) : "",
    d.critic_rating ? d.critic_rating + "% critics" : "", d.played ? "Watched" : ""].filter(Boolean);
  const review = d.review ? `<div class="alert"><b>Needs a look</b><ul>${d.review.split("; ").map(r => `<li>${esc(r)}</li>`).join("")}</ul></div>` : "";
  const canAct = server.local && d.status === "online";
  const why = !server.local ? "Only on the main PC" : d.status !== "online" ? `Drive ${d.drive} is off` : "";
  const searchQ = encodeURIComponent(`${d.p_title || d.name} ${d.p_year || d.year || ""} film`);
  $("#detailBody").innerHTML = `
    <div class="hero">
      <div class="poster"><div class="ph">${initials(d.name)}</div><img alt="" src="/img/${d.jf_id}?w=400" onerror="this.remove()"></div>
      <div>
        <div class="badges" style="position:static;margin-bottom:6px">${badges(d)}</div>
        <h2>${esc(d.name)}</h2>
        ${d.original_title ? `<div class="orig">${esc(d.original_title)}</div>` : ""}
        <div class="meta">${meta.map(m => `<span>${esc(m)}</span>`).join("")}</div>
        <div class="actions">
          <button class="btn${d.review ? "" : " primary"}" data-act="open" ${canAct ? "" : `disabled title="${esc(why)}"`}>Open folder</button>
          <button class="btn" data-act="play" ${canAct ? "" : `disabled title="${esc(why)}"`}>Play</button>
          <button class="btn${d.review ? " primary" : ""}" data-act="identify">Fix match</button>
          <button class="btn" data-act="rename" ${canAct ? "" : `disabled title="${esc(why)}"`}>Rename…</button>
          <button class="btn" data-act="copy">Copy path</button>
          ${d.imdb_id ? `<a class="btn" href="https://www.imdb.com/title/${esc(d.imdb_id)}/" target="_blank" rel="noopener">IMDb</a>` : ""}
          <a class="btn" href="https://www.google.com/search?q=${searchQ}" target="_blank" rel="noopener">Web search</a>
        </div>
      </div>
    </div>
    ${review}
    ${d.overview ? `<div class="dsec"><div class="overview">${esc(d.overview)}</div></div>` : ""}
    ${directors.length || writers.length ? `<div class="dsec"><h4>Made by</h4><div class="people">${directors.map(c => pBtn(c, "Director")).join("")}${writers.slice(0, 6).map(c => pBtn(c, "Writer")).join("")}</div></div>` : ""}
    ${cast.length ? `<div class="dsec"><h4>Cast</h4><div class="people">${cast.slice(0, 30).map(c => pBtn(c, c.role)).join("")}</div>${cast.length > 30 ? `<div class="num" style="margin-top:6px">and ${cast.length - 30} more</div>` : ""}</div>` : ""}
    ${termChips("genre", "Genres")}
    ${termChips("country", "Countries")}
    ${d.collection.length > 1 ? `<div class="dsec"><h4>In this collection</h4><div class="mini-list">${d.collection.map(c => `<button data-open="${c.jf_id}"><span>${esc(c.name)}</span><span class="num">${esc(c.year || "")}${c.status !== "online" ? " · drive off" : ""}</span></button>`).join("")}</div></div>` : ""}
    ${d.versions.length ? `<div class="dsec"><h4>Other copies of this title</h4><div class="mini-list">${d.versions.map(v => `<button data-open="${v.jf_id}"><span>${esc(v.p_edition || v.name)}</span><span class="num">${esc(RES_LABEL[v.resolution] || v.resolution || "")} · ${esc(v.path.split("\\")[0])}</span></button>`).join("")}</div></div>` : ""}
    <div class="dsec"><h4>File</h4><dl class="kv">
      <dt>Path</dt><dd class="mono">${esc(d.path)}</dd>
      <dt>Drive</dt><dd>${esc(d.drive)} · ${d.status === "online" ? "on" : d.status === "offline" ? `switched off${d.last_seen ? ` (last seen ${esc(d.last_seen.slice(0, 10))})` : ""}` : "no longer listed by Jellyfin"}</dd>
      <dt>Size</dt><dd>${esc(fmtSize(d.size_bytes))}</dd>
      <dt>Picture</dt><dd>${esc([d.width && d.height ? `${d.width}×${d.height}` : "", RES_LABEL[d.resolution] || d.resolution, d.video_codec, d.hdr].filter(Boolean).join(" · "))}</dd>
      <dt>Audio</dt><dd>${esc((d.audio_langs || "").trim().split(" ").filter(Boolean).map(l => LANG_NAME[l] || l).join(", ") || "—")}${d.audio_channels ? ` · ${d.audio_channels} ch` : ""}</dd>
      <dt>Subtitles</dt><dd>${esc((d.sub_langs || "").trim().split(" ").filter(Boolean).map(l => LANG_NAME[l] || l).join(", ") || (d.has_subtitles ? "yes" : "none"))}</dd>
      <dt>Name says</dt><dd>${esc([d.p_title, d.p_year, d.p_edition, d.p_resolution && (RES_LABEL[d.p_resolution] || d.p_resolution), d.p_imdb_id].filter(Boolean).join(" · ") || "—")}</dd>
      <dt>IDs</dt><dd>${d.imdb_id ? `<a href="https://www.imdb.com/title/${esc(d.imdb_id)}/" target="_blank" rel="noopener">${esc(d.imdb_id)}</a>` : "no IMDb"} · ${d.tmdb_id ? `<a href="https://www.themoviedb.org/movie/${esc(d.tmdb_id)}" target="_blank" rel="noopener">TMDB ${esc(d.tmdb_id)}</a>` : "no TMDB"}</dd>
      <dt>Added</dt><dd>${esc((d.date_added || "").slice(0, 10))}</dd>
    </dl></div>
    ${termChips("studio", "Studios")}
    ${(d.terms.tag || []).length ? `<div class="dsec"><h4>Keywords</h4><div class="chips">${d.terms.tag.slice(0, 40).map(v => `<button class="chip" data-term="tag" data-v="${esc(v)}">${esc(v)}</button>`).join("")}</div></div>` : ""}
    ${producers.length ? `<div class="dsec"><h4>Producers</h4><div class="people">${producers.slice(0, 10).map(c => pBtn(c, "")).join("")}</div></div>` : ""}
  `;
  const body = $("#detailBody");
  $$("[data-person]", body).forEach(b => b.onclick = () => { closeOverlays(); addPerson(b.dataset.person, b.dataset.role === "GuestStar" ? "" : b.dataset.role); });
  $$("[data-term]", body).forEach(b => b.onclick = () => {
    const k = b.dataset.term, v = b.dataset.v;
    const key = k === "genre" ? "genre" : k === "country" ? "country" : k === "tag" ? "tag" : null;
    if (key && !S[key].includes(v)) S[key].push(v);
    if (k === "studio") S.q = v;
    closeOverlays(); refresh(true);
  });
  $$("[data-open]", body).forEach(b => b.onclick = () => openDetail(b.dataset.open));
  $$("[data-act]", body).forEach(b => b.onclick = () => act(b.dataset.act, d));
}

function closeOverlays() {
  wbReturn = null;
  detail.classList.remove("open", "wide"); detail.setAttribute("aria-hidden", "true");
  $("#filters").classList.remove("open"); $("#scrim").classList.remove("open");
  $("#statusPanel").classList.remove("open"); closeMenu();
}
$("#closeDetail").onclick = closeOverlays;
$("#scrim").onclick = closeOverlays;

// ------------------------------------------------------------------ actions + context menu
function toast(msg, actionLabel, action) {
  const t = $("#toast");
  t.innerHTML = esc(msg) + (actionLabel ? ` <button class="link" id="toastAct">${esc(actionLabel)}</button>` : "");
  if (actionLabel) $("#toastAct").onclick = () => { t.classList.remove("show"); action(); };
  t.classList.add("show"); clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.remove("show"), actionLabel ? 9000 : 2600);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); }
  catch { const ta = Object.assign(document.createElement("textarea"), { value: text }); document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
  toast("Copied: " + (text.length > 70 ? "…" + text.slice(-68) : text));
}
async function act(what, it) {
  const folder = it.path.slice(0, it.path.lastIndexOf("\\"));
  try {
    if (what === "open") { await post("/api/open-folder", { id: it.jf_id }); toast("Opened in Explorer"); }
    else if (what === "play") { await post("/api/play", { id: it.jf_id }); toast("Opening in your default player"); }
    else if (what === "copy") copy(it.path);
    else if (what === "copyFolder") copy(folder);
    else if (what === "imdb" && it.imdb_id) window.open(`https://www.imdb.com/title/${it.imdb_id}/`, "_blank", "noopener");
    else if (what === "web") window.open(`https://www.google.com/search?q=${encodeURIComponent(`${it.p_title || it.name} ${it.p_year || it.year || ""} film`)}`, "_blank", "noopener");
    else if (what === "details") openDetail(it.jf_id);
    else if (what === "identify") openIdentify(it.jf_id);
    else if (what === "rename") openRename(it.jf_id, {});
    else if (what === "similar" ) { S = { ...blank(), view: S.view, q: it.p_title || it.name }; refresh(true); }
  } catch (e) { toast(e.message); }
}

const menu = $("#menu");
function closeMenu() { menu.classList.remove("open"); }
function openMenu(it, x, y) {
  const off = it.status !== "online";
  const why = !server.local ? "main PC only" : off ? `drive ${it.drive} off` : "";
  menu.innerHTML = `<div class="mh">${esc(it.name)}${yearOf(it) ? ` (${esc(yearOf(it))})` : ""}</div>
    <button data-a="details">Show details</button>
    <button data-a="identify">Fix match…</button>
    <button data-a="rename" ${server.local && !off ? "" : "disabled"}>Rename files…</button><hr>
    <button data-a="open" ${server.local && !off ? "" : "disabled"}>Open folder in Explorer${why ? `<small>${esc(why)}</small>` : ""}</button>
    <button data-a="play" ${server.local && !off ? "" : "disabled"}>Play in default player${why ? `<small>${esc(why)}</small>` : ""}</button>
    <button data-a="copyFolder">Copy folder path</button>
    <button data-a="copy">Copy file path</button><hr>
    <button data-a="imdb" ${it.imdb_id ? "" : "disabled"}>Open on IMDb${it.imdb_id ? "" : "<small>no ID</small>"}</button>
    <button data-a="web">Search the web for this title</button>
    <button data-a="similar">Find other copies by name</button>`;
  menu.classList.add("open");
  const r = menu.getBoundingClientRect();
  menu.style.left = Math.max(8, Math.min(x, innerWidth - r.width - 8)) + "px";
  menu.style.top = Math.max(8, Math.min(y, innerHeight - r.height - 8)) + "px";
  $$("button", menu).forEach(b => b.onclick = () => { closeMenu(); act(b.dataset.a, it); });
}

grid.addEventListener("click", e => {
  const ck = e.target.closest("[data-ck]");
  if (ck) {
    e.stopPropagation();
    const ids = [...items.keys()], id = ck.dataset.ck;
    if (e.shiftKey && lastCk && ids.includes(lastCk)) {
      const [a, b] = [ids.indexOf(lastCk), ids.indexOf(id)].sort((x, y) => x - y);
      ids.slice(a, b + 1).forEach(i => ck.checked ? sel.add(i) : sel.delete(i));
    } else ck.checked ? sel.add(id) : sel.delete(id);
    lastCk = id; syncChecks(); return;
  }
  if (e.target.closest(".ck")) return;
  const dp = e.target.closest("[data-dupe]");
  if (dp) return openDupes(dp.dataset.dupe);
  const g = e.target.closest("[data-set],[data-show]");
  if (g) return g.dataset.set ? openSet(g.dataset.set) : openShow(g.dataset.show);
  const el = e.target.closest("[data-id]"); if (!el) return;
  const it = items.get(el.dataset.id);
  if (e.target.closest(".more-btn")) { const r = e.target.closest(".more-btn").getBoundingClientRect(); openMenu(it, r.left, r.bottom + 4); e.stopPropagation(); return; }
  openDetail(el.dataset.id);
});
grid.addEventListener("contextmenu", e => {
  const el = e.target.closest("[data-id]"); if (!el) return;
  e.preventDefault(); openMenu(items.get(el.dataset.id), e.clientX, e.clientY);
});
grid.addEventListener("keydown", e => {
  if (e.key !== "Enter") return;
  const g = e.target.closest("[data-set],[data-show]");
  if (g) return g.dataset.set ? openSet(g.dataset.set) : openShow(g.dataset.show);
  const el = e.target.closest("[data-id]"); if (el) openDetail(el.dataset.id);
});
document.addEventListener("click", e => { if (!menu.contains(e.target)) closeMenu(); if (!e.target.closest("#statusPanel,#statusBtn")) $("#statusPanel").classList.remove("open"); });
document.addEventListener("keydown", e => {
  if (e.key === "Escape") closeOverlays();
  if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); $("#q").focus(); }
});
addEventListener("scroll", closeMenu, { passive: true });

// ------------------------------------------------------------------ status + sync
async function loadStatus() {
  try { server = await api("/api/status"); } catch { return; }
  if (server.version !== PAGE_VERSION && !$("#staleBanner")) {
    document.body.insertAdjacentHTML("afterbegin", `<div id="staleBanner" class="stale">The Movie Manager program running on the main PC is version ${esc(server.version)}, but this page is ${PAGE_VERSION}. Close the Movie Manager window and start <b>Movie Manager.cmd</b> again to finish updating.</div>`);
  }
  const dot = $("#syncDot");
  dot.className = "dot " + (server.sync.running ? "busy" : "ok");
  $("#driveChips").innerHTML = server.drives.map(d => `<button class="chip" data-drive="${esc(d.drive)}" title="${d.titles.toLocaleString()} titles">${esc(d.drive.replace("\\", ""))}${d.offline && !d.online ? " ·off" : ""}</button>`).join("");
  $$("[data-drive]").forEach(b => { b.classList.toggle("on", S.drive.includes(b.dataset.drive)); b.onclick = () => { toggle(S.drive, b.dataset.drive); refresh(true); }; });
  const p = $("#statusPanel");
  const ls = server.last_sync ? new Date(server.last_sync).toLocaleString() : "never";
  p.innerHTML = `<h3>Library</h3>
    <div class="num">${(server.counts.movie || 0).toLocaleString()} movie files · ${(server.counts.episode || 0).toLocaleString()} episode files</div>
    <div class="num">${((server.sets || {}).tmdb || 0).toLocaleString()} TMDB sets · ${((server.sets || {}).folder || 0).toLocaleString()} folder sets · ${(server.shows || 0).toLocaleString()} TV shows</div>
    <div class="num">Last synced with Jellyfin: ${esc(ls)}</div>
    ${server.tmdb ? "" : '<div class="num">Set completeness (\"3 of 5\") needs a free TMDB API key in config.json.</div>'}
    <div class="drives">${server.drives.map(d => `<span>${esc(d.drive)}</span><span class="num">${d.titles.toLocaleString()} titles</span><span class="st ${d.online ? "online" : "offline"}">${d.online ? "on" : "off"}</span>`).join("")}</div>
    ${server.sync.running ? syncProgressHTML(server.sync) : server.sync.message ? `<div class="num sync-done">${esc(server.sync.message)}</div>` : ""}
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      ${server.sync.running
        ? `<button class="btn" id="stopBtn" ${server.sync.cancel ? "disabled" : ""}>${server.sync.cancel ? "Stopping…" : "Stop"}</button>`
        : `<button class="btn primary" id="syncBtn" ${!server.jellyfin ? "disabled" : ""}>Sync with Jellyfin</button>`}
      <button class="btn" id="reviewBtn">${server.review.toLocaleString()} need a look</button>
    </div>
    ${server.sync.running ? "" : `<button class="link" id="fullSyncBtn" style="margin-top:8px;font-size:12.5px" ${!server.jellyfin ? "disabled" : ""}>Full sync (re-read everything; finds titles removed from Jellyfin)</button>`}
    ${server.jellyfin ? "" : '<div class="num" style="margin-top:8px">Add your Jellyfin API key to config.json to sync.</div>'}`;
  const startSync = async (full, btn) => {
    btn.disabled = true; btn.textContent = "Starting…";
    try { const r = await post("/api/sync", { full }); toast(r.started ? "Sync started" : "A sync is already running"); }
    catch (e) { toast(e.message); }
    pollSync();
  };
  if ($("#syncBtn")) $("#syncBtn").onclick = () => startSync(false, $("#syncBtn"));
  if ($("#fullSyncBtn")) $("#fullSyncBtn").onclick = () => { if (confirm("A full sync re-reads all ~114,000 items from Jellyfin and can take a while. Start it?")) startSync(true, $("#fullSyncBtn")); };
  if ($("#stopBtn")) $("#stopBtn").onclick = async () => { $("#stopBtn").disabled = true; $("#stopBtn").textContent = "Stopping…"; try { await post("/api/sync/stop"); } catch (e) { toast(e.message); } };
  renderSyncBar();
  $("#reviewBtn").onclick = () => { S = { ...blank(), view: "list", review_text: "Jellyfin matched" }; closeOverlays(); refresh(true); };
}
function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  return h ? `${h} h ${m} min` : m ? `${m} min ${String(s).padStart(2, "0")} s` : `${s} s`;
}
function syncFraction(st) {
  const within = st.total ? Math.min(1, (st.done || 0) / st.total) : 0;
  return Math.min(1, ((st.stage_no || 0) + within) / (st.stages || 8));
}
function syncProgressHTML(st) {
  const now = Date.now() / 1000;
  const elapsed = now - (st.started || now);
  const known = st.total && st.done != null;
  let left = "";
  if (known && st.done > 0) {
    const rate = st.done / Math.max(1, now - st.stage_started);
    left = ` · this step: about ${fmtDur((st.total - st.done) / rate)} left`;
  }
  const pct = known ? Math.round(100 * st.done / st.total) : null;
  return `<div class="syncbox">
    <div class="sync-stage">Step ${(st.stage_no || 0) + 1} of ${st.stages || 8} · <b>${esc(st.stage || "Starting")}</b></div>
    <div class="num">${known ? `${st.done.toLocaleString()} of ${st.total.toLocaleString()} (${pct}%)` : st.done ? `${st.done.toLocaleString()} so far` : "Working…"}</div>
    <div class="progress big${known ? "" : " busy"}"><i style="width:${known ? pct : 100}%"></i></div>
    <div class="num">Elapsed ${fmtDur(elapsed)}${left}</div>
  </div>`;
}
function renderSyncBar() {
  let bar = $("#syncBar");
  if (!bar) { document.body.insertAdjacentHTML("beforeend", '<div id="syncBar" class="syncbar"><i></i></div>'); bar = $("#syncBar"); }
  const st = server.sync || {};
  bar.classList.toggle("on", !!st.running);
  if (st.running) {
    $("i", bar).style.width = Math.max(3, Math.round(100 * syncFraction(st))) + "%";
    bar.title = `Syncing: ${st.stage || ""}${st.total ? ` ${(st.done || 0).toLocaleString()} of ${st.total.toLocaleString()}` : ""}`;
  }
}
let polling = false;
function pollSync() {
  if (polling) return;
  polling = true;
  const tick = () => loadStatus().then(() => {
    if (server.sync.running) return setTimeout(tick, 1000);
    polling = false;
    toast(server.sync.message || "Sync finished");
    refresh(true);
  });
  tick();
}
$("#statusBtn").onclick = e => { e.stopPropagation(); loadStatus(); $("#statusPanel").classList.toggle("open"); };

// ------------------------------------------------------------------ start
fromHash();
setupFilters();
loadStatus().then(() => { refresh(true); if (server.sync && server.sync.running) pollSync(); });
addEventListener("hashchange", () => { closeOverlays(); fromHash(); refresh(true); });
})();
