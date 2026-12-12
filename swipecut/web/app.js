/* swipecut web app — no build step, no dependencies. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let S = null;                 // last /ui/state
  let tab = localStorage.getItem("sc.tab") || "stories";
  let muted = true;
  const gone = new Set();       // ids removed optimistically, until the server agrees
  const rendered = { stories: "", videos: "" };
  const listSig = {};
  let pollTimer = null;
  let sheetKind = null;
  const SPK = '<path d="M4 9h4l5-4v14l-5-4H4z" fill="currentColor"/>';
  const ICON = {
    muted: `<svg viewBox="0 0 24 24">${SPK}<path d="M16 9l5 6M21 9l-5 6" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`,
    sound: `<svg viewBox="0 0 24 24">${SPK}<path d="M16 8.5a5 5 0 010 7M18.5 6a8.5 8.5 0 010 12" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round"/></svg>`,
  };

  // ---------------------------------------------------------------- api
  async function api(path, body) {
    const res = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
    });
    if (res.status === 401 && path !== "/ui/login") { showLogin(); throw new Error("login required"); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || `HTTP ${res.status}`);
    return data;
  }

  // ---------------------------------------------------------------- login
  function showLogin() {
    clearTimeout(pollTimer);
    $("#app").hidden = true;
    $("#login").hidden = false;
    $("#password").focus();
  }
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#login-error").hidden = true;
    try {
      await api("/ui/login", { password: $("#password").value });
      $("#password").value = "";
      start();
    } catch (err) {
      $("#login-error").textContent = err.message; $("#login-error").hidden = false;
    }
  });

  // ---------------------------------------------------------------- polling
  async function refresh() {
    try {
      S = await api("/ui/state");
      for (const id of [...gone]) {
        if (![...S.stories, ...S.videos].some((i) => i.id === id)) gone.delete(id);
      }
      $("#conn").classList.remove("off");
      render();
    } catch (err) {
      if (err.message !== "login required") $("#conn").classList.add("off");
    }
  }
  function schedule() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => { if (!document.hidden) await refresh(); schedule(); }, 3000);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden && S) refresh(); });

  async function start() {
    $("#login").hidden = true;
    $("#app").hidden = false;
    setTab(tab);
    await refresh();
    schedule();
  }

  // ---------------------------------------------------------------- tabs
  function setTab(name) {
    tab = name; localStorage.setItem("sc.tab", name);
    $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
    $$("video").forEach((v) => { if (!v.closest(`#view-${name}`) && !v.closest("#player")) v.pause(); });
    if (name === "videos") { const v = $("#deck-videos .card.top video"); if (v) v.play().catch(() => {}); }
  }
  $("#tabs").addEventListener("click", (e) => { const b = e.target.closest(".tab"); if (b) setTab(b.dataset.tab); });

  // ---------------------------------------------------------------- render
  function render() {
    const badge = (t, n) => { $(`.tab[data-tab="${t}"] .badge`).textContent = n ? n : ""; };
    const visible = (k) => S[k].filter((i) => !gone.has(i.id));
    badge("stories", visible("stories").length);
    badge("videos", visible("videos").length);
    badge("prep", S.jobs.length);
    badge("validated", S.validated.length);
    badge("issues", S.issues.length);
    renderDeck("stories", visible("stories"));
    renderDeck("videos", visible("videos"));
    renderWaiting();
    renderList("prep", S.jobs, prepHTML);
    renderList("validated", [S.validated, S.posted], validatedHTML);
    renderList("issues", S.issues, issuesHTML);
    for (const kind of ["stories", "videos"]) {
      $(`#view-${kind} [data-act="rewind"]`).disabled = !S.can_undo[kind === "stories" ? "story" : "video"];
      const empty = visible(kind).length === 0;
      $$(`#view-${kind} [data-act="approve"], #view-${kind} [data-act="reject"], #view-${kind} [data-act="changes"]`)
        .forEach((b) => (b.disabled = empty));
    }
  }

  function renderWaiting() {
    for (const [kind, k] of [["stories", "story"], ["videos", "video"]]) {
      const w = S.waiting_revision.filter((i) => i.kind === k);
      $(`#waiting-${kind}`).textContent = w.length
        ? `⏳ ${w.length} waiting for the AI's new version: ${w.map((i) => i.title).join(" · ")}`
        : "";
    }
  }

  function renderDeck(kind, items) {
    const deck = $(`#deck-${kind}`);
    const top = items.slice(0, 3);
    const sig = top.map((i) => i.id + ":" + i.version).join("|");
    if (sig === rendered[kind]) return;
    rendered[kind] = sig;
    deck.innerHTML = "";
    if (!top.length) {
      const jobs = S.jobs.length;
      deck.innerHTML = `<div class="empty"><div class="glyph">✓</div><div class="big">All caught up</div>
        <div class="muted">${kind === "stories" ? "New stories show up here as the AI writes them."
          : jobs ? `${jobs} video${jobs > 1 ? "s" : ""} in preparation.` : "Approved stories turn into videos here."}</div></div>`;
      return;
    }
    [...top].reverse().forEach((item, idx, arr) => {
      const pos = arr.length - 1 - idx; // 0 = top
      const el = document.createElement("article");
      el.className = `card ${kind === "stories" ? "story-card" : "video-card"} ${pos === 0 ? "top" : pos === 1 ? "behind" : "behind2"}`;
      el.dataset.id = item.id;
      el.innerHTML = (kind === "stories" ? storyHTML(item) : videoHTML(item, pos === 0)) +
        `<div class="stamp yes">APPROVE</div><div class="stamp no">REJECT</div>`;
      deck.appendChild(el);
      if (pos === 0) attachSwipe(el, kind);
    });
    if (kind === "videos") {
      const v = $(".card.top video", deck);
      if (v) { v.muted = muted; if (tab === "videos") v.play().catch(() => {}); }
    }
  }

  function storyHTML(i) {
    const words = (i.body || "").split(/\s+/).filter(Boolean).length;
    return `<div class="story-head"><div class="meta">
        ${i.version > 1 ? `<span class="pill v2">v${i.version}</span>` : ""}
        <span class="pill">${words} words · ~${Math.max(1, Math.round(words / 2.6))}s read</span>
        <span class="pill">${ago(i.created_at)}</span></div>
        <h2 class="story-title">${esc(i.title)}</h2></div>
      ${i.revision_note ? `<div class="asked">You asked: “${esc(i.revision_note)}”</div>` : ""}
      <div class="story-body">${esc(i.body)}</div>`;
  }

  function videoHTML(i, isTop) {
    const dur = i.duration ? fmtDur(i.duration) : "?";
    const media = isTop
      ? `<video src="${i.media_url}" ${i.poster_url ? `poster="${i.poster_url}"` : ""} loop playsinline muted preload="auto"></video>`
      : `<div style="position:absolute;inset:0;background:#000 center/cover ${i.poster_url ? `url('${i.poster_url}')` : ""}"></div>`;
    return `${media}
      <div class="vtime"><span class="pill ${i.too_short ? "warn" : ""}" title="${i.too_short ? "Under " + S.settings.min_video_seconds + "s: TikTok Creator Rewards won't pay for it" : ""}">
        ${dur}${i.too_short ? " · short" : ""}</span>${i.version > 1 ? ` <span class="pill v2" style="background:rgba(0,0,0,.55)">v${i.version}</span>` : ""}</div>
      ${isTop ? `<button class="mute" data-mute aria-label="sound">${muted ? ICON.muted : ICON.sound}</button>` : ""}
      <div class="video-overlay">
        ${i.revision_note ? `<div class="asked" style="margin:0 0 8px">You asked: “${esc(i.revision_note)}”</div>` : ""}
        <h4>${esc(i.title)}</h4>
        <div class="desc">${esc(i.description)}</div>
        <div class="tags">${esc((i.hashtags || []).join(" "))}</div>
      </div>`;
  }

  function renderList(name, data, fn) {
    const sig = JSON.stringify(data, (k, v) => (k === "server_time" ? undefined : v));
    if (listSig[name] === sig && name !== "prep") return;
    listSig[name] = sig;
    $(`#list-${name}`).innerHTML = fn(data);
  }

  function prepHTML(jobs) {
    if (!jobs.length) return emptyList("◔", "Nothing in preparation", "When you approve a story, the AI starts its video and you can follow it here.");
    return jobs.map((j) => {
      const stages = j.stages && j.stages.length ? j.stages : j.stage ? [j.stage] : [];
      const cur = stages.indexOf(j.stage);
      const chips = stages.map((s, n) => `<span class="stage ${n < cur ? "done" : n === cur ? "now" : ""}">${n < cur ? "✓ " : ""}${esc(s)}</span>`).join("");
      const p = Math.round(j.progress || 0);
      return `<div class="row"><div class="grow">
        <h4>${esc(j.title)}</h4>
        <div class="meta"><span class="pill">${p}%</span><span class="pill">updated ${ago(j.updated_at)}</span>
          <span class="pill">started ${ago(j.created_at)}</span></div>
        ${chips ? `<div class="stages">${chips}</div>` : ""}
        <div class="bar ${p === 0 ? "indet" : ""}"><i style="width:${p}%"></i></div>
        ${j.message ? `<div class="muted small" style="margin-top:8px">${esc(j.message)}</div>` : ""}
      </div></div>`;
    }).join("");
  }

  function validatedHTML([validated, posted]) {
    let html = "";
    if (!validated.length) html += emptyList("✓", "No videos waiting to be posted", "Approved videos land here, ready to download and post.");
    html += validated.map((v) => `<div class="row">
        <div class="thumb" data-play="${v.id}" style="background-image:url('${v.poster_url || ""}')"></div>
        <div class="grow">
          <h4>${esc(v.title)}</h4>
          <div class="meta"><span class="pill ${v.too_short ? "warn" : ""}">${v.duration ? fmtDur(v.duration) : "?"}</span>
            <span class="pill">approved ${ago(v.decided_at)}</span>${v.version > 1 ? `<span class="pill v2">v${v.version}</span>` : ""}</div>
          <div class="caption-preview">${esc(v.caption)}</div>
          <div class="btns">
            <button class="btn small" data-copy="${v.id}">Copy caption</button>
            <a class="btn small" href="${v.download_url}" download>Download</a>
            <button class="btn small primary" data-posted="${v.id}">Mark posted</button>
          </div>
          ${v.validated_path ? `<div class="path">${esc(v.validated_path)}</div>` : ""}
        </div></div>`).join("");
    if (posted.length) {
      html += `<div class="section-title">Posted</div>` + posted.map((v) => `<div class="row" style="opacity:.7">
        <div class="grow"><h4>${esc(v.title)}</h4>
        <div class="meta"><span class="pill">posted ${ago(v.posted_at)}</span></div></div>
        <button class="btn small ghost" data-unposted="${v.id}">Undo</button></div>`).join("");
    }
    return html;
  }

  function issuesHTML(issues) {
    if (!issues.length) return emptyList("✓", "No open issues", "If anything breaks — a failed job, a stalled render, a webhook down — it shows up here.");
    return issues.map((i) => `<div class="row issue"><div class="grow">
        <div class="meta"><span class="src">${esc(i.source)}</span><span class="pill">${ago(i.updated_at)}</span>
          ${i.occurrences > 1 ? `<span class="pill">×${i.occurrences}</span>` : ""}<span class="pill">${esc(i.id)}</span></div>
        <h4 style="margin-top:8px">${esc(i.title)}</h4>
        ${i.detail ? `<pre>${esc(i.detail)}</pre>` : ""}
        <div class="btns"><button class="btn small" data-copyissue="${i.id}">Copy for chat</button></div>
        <div class="muted small" style="margin-top:6px">Paste it to your AI; it closes the issue once it's fixed.</div>
      </div></div>`).join("");
  }

  const emptyList = (g, t, s) => `<div class="row" style="justify-content:center;text-align:center;padding:40px 20px"><div>
      <div style="font-size:30px;color:var(--approve);font-family:var(--mono)">${g}</div>
      <h4 style="margin:10px 0 6px;font-family:var(--serif);font-size:22px">${t}</h4><div class="muted small">${s}</div></div></div>`;

  // ---------------------------------------------------------------- swipe
  function attachSwipe(card, kind) {
    let sx = 0, sy = 0, dx = 0, dy = 0, dragging = false, id = null, moved = false;
    const yes = $(".stamp.yes", card), no = $(".stamp.no", card);
    card.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button, a")) return;
      sx = e.clientX; sy = e.clientY; dx = dy = 0; id = e.pointerId; dragging = false; moved = false;
    });
    card.addEventListener("pointermove", (e) => {
      if (e.pointerId !== id) return;
      dx = e.clientX - sx; dy = e.clientY - sy;
      if (!dragging) {
        const horiz = Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy);
        const up = kind === "videos" && dy < -14 && Math.abs(dy) > Math.abs(dx);
        if (!horiz && !up) return;
        dragging = true; moved = true; card.classList.add("dragging");
        try { card.setPointerCapture(id); } catch (_) {}
      }
      card.style.transform = `translate(${dx}px, ${dy * (kind === "videos" ? 0.6 : 0.15)}px) rotate(${dx / 18}deg)`;
      yes.style.opacity = Math.max(0, Math.min(1, dx / 110));
      no.style.opacity = Math.max(0, Math.min(1, -dx / 110));
    });
    const end = (e) => {
      if (e.pointerId !== id) return;
      id = null;
      if (!dragging) {
        if (!moved && kind === "videos" && e.type === "pointerup" && !e.target.closest("button, a")) togglePlay(card);
        return;
      }
      dragging = false; card.classList.remove("dragging");
      const w = card.offsetWidth;
      if (dx > Math.min(110, w * 0.28)) return decide(kind, "approve");
      if (dx < -Math.min(110, w * 0.28)) return decide(kind, "reject");
      if (kind === "videos" && dy < -110 && Math.abs(dx) < 80) { snap(card); return openSheet(kind); }
      snap(card);
    };
    card.addEventListener("pointerup", end);
    card.addEventListener("pointercancel", (e) => { if (e.pointerId === id) { id = null; dragging = false; card.classList.remove("dragging"); snap(card); } });
  }
  function snap(card) {
    card.style.transform = "";
    $$(".stamp", card).forEach((s) => (s.style.opacity = 0));
  }
  function togglePlay(card) {
    const v = $("video", card); if (!v) return;
    if (v.paused) v.play().catch(() => {}); else v.pause();
  }
  document.addEventListener("click", (e) => {
    const m = e.target.closest("[data-mute]");
    if (!m) return;
    muted = !muted;
    const v = $("#deck-videos .card.top video"); if (v) { v.muted = muted; v.play().catch(() => {}); }
    m.innerHTML = muted ? ICON.muted : ICON.sound;
  });

  // ---------------------------------------------------------------- decisions
  const LABEL = { approve: "Approved", reject: "Rejected", request_changes: "Sent back to the AI" };
  async function decide(kind, action, note) {
    const card = $(`#deck-${kind} .card.top`);
    if (!card) return;
    const id = card.dataset.id;
    const item = S[kind].find((i) => i.id === id);
    const dir = action === "approve" ? 1 : action === "reject" ? -1 : 0;
    card.classList.remove("dragging");
    card.style.transform = dir ? `translate(${dir * 150}%, 40px) rotate(${dir * 24}deg)` : `translateY(-120%) scale(.9)`;
    card.style.opacity = "0";
    $("video", card)?.pause();
    if (navigator.vibrate) navigator.vibrate(12);
    gone.add(id);
    setTimeout(() => { rendered[kind] = ""; render(); }, 220);
    try {
      await api("/ui/decide", { item_id: id, action, note });
      undoToast(`${LABEL[action]}: ${item ? item.title : ""}`, kind);
      refresh();
    } catch (err) {
      gone.delete(id); rendered[kind] = ""; render();
      toast(err.message, true);
    }
  }

  async function rewind(kind) {
    try {
      const it = await api("/ui/undo", { kind: kind === "stories" ? "story" : "video" });
      gone.delete(it.id);
      rendered[kind] = "";
      await refresh();
      toast(`Rewound: ${it.title}${it.undo_was_committed ? " — the AI was told" : ""}`);
    } catch (err) { toast(err.message, true); }
  }

  // ---------------------------------------------------------------- change-request sheet
  const CHIPS = {
    stories: ["Stronger hook", "Shorter", "Longer — over a minute", "Change the ending", "More emotional", "Simpler words", "Add a twist"],
    videos: ["Stronger first 2 seconds", "Different voice", "Better visuals", "Fix subtitles", "Faster pace", "Make it over 61s", "Rewrite the caption", "Other hashtags"],
  };
  function openSheet(kind) {
    const card = $(`#deck-${kind} .card.top`); if (!card) return;
    const item = S[kind].find((i) => i.id === card.dataset.id);
    sheetKind = kind;
    $("#sheet-target").textContent = item ? `${item.title}${item.version > 1 ? ` (v${item.version})` : ""}` : "";
    $("#sheet-chips").innerHTML = CHIPS[kind].map((c) => `<button type="button" class="chip">${c}</button>`).join("");
    $("#sheet-note").value = "";
    $("#sheet").hidden = false;
    setTimeout(() => $("#sheet-note").focus(), 50);
  }
  $("#sheet-chips").addEventListener("click", (e) => {
    const c = e.target.closest(".chip"); if (!c) return;
    const t = $("#sheet-note");
    t.value = (t.value.trim() ? t.value.trim() + ". " : "") + c.textContent;
    t.focus();
  });
  $("#sheet-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const note = $("#sheet-note").value.trim();
    if (!note) { $("#sheet-note").focus(); return; }
    $("#sheet").hidden = true;
    decide(sheetKind, "request_changes", note);
  });
  $$("#sheet [data-close], #player [data-close]").forEach((el) => el.addEventListener("click", () => {
    $("#sheet").hidden = true; $("#player").hidden = true; $("#player-video").pause();
  }));

  // ---------------------------------------------------------------- action buttons
  $$(".deck-view .actions").forEach((bar) => bar.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]"); if (!b) return;
    const kind = bar.closest(".view").id.replace("view-", "");
    const a = b.dataset.act;
    if (a === "rewind") rewind(kind);
    else if (a === "changes") openSheet(kind);
    else decide(kind, a);
  }));

  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea")) { if (e.key === "Escape") $("#sheet").hidden = true; return; }
    if (!$("#sheet").hidden || !$("#player").hidden) { if (e.key === "Escape") { $("#sheet").hidden = $("#player").hidden = true; } return; }
    const n = Number(e.key);
    if (n >= 1 && n <= 5) return setTab(["stories", "videos", "prep", "validated", "issues"][n - 1]);
    if (tab !== "stories" && tab !== "videos") return;
    if (e.key === "ArrowRight") decide(tab, "approve");
    else if (e.key === "ArrowLeft") decide(tab, "reject");
    else if (e.key === "ArrowUp" || e.key === "e") { e.preventDefault(); openSheet(tab); }
    else if (e.key === "z" || e.key === "Backspace") rewind(tab);
    else if (e.key === " " && tab === "videos") { e.preventDefault(); togglePlay($("#deck-videos .card.top")); }
  });

  // ---------------------------------------------------------------- list actions
  document.addEventListener("click", async (e) => {
    const t = e.target.closest("[data-copy], [data-posted], [data-unposted], [data-copyissue], [data-play]");
    if (!t) return;
    try {
      if (t.dataset.copy) {
        const v = S.validated.find((x) => x.id === t.dataset.copy);
        await copy(v.caption); toast("Caption copied");
      } else if (t.dataset.posted) {
        await api("/ui/posted", { item_id: t.dataset.posted, posted: true }); toast("Marked as posted"); refresh();
      } else if (t.dataset.unposted) {
        await api("/ui/posted", { item_id: t.dataset.unposted, posted: false }); toast("Back in Validated"); refresh();
      } else if (t.dataset.copyissue) {
        const i = S.issues.find((x) => x.id === t.dataset.copyissue);
        await copy(`swipecut issue ${i.id} (${i.source}): ${i.title}\n${i.detail || ""}\nPlease fix it, then resolve the issue in swipecut.`);
        toast("Copied — paste it in your AI chat");
      } else if (t.dataset.play) {
        const v = S.validated.find((x) => x.id === t.dataset.play);
        const pv = $("#player-video"); pv.src = v.media_url; pv.muted = false; $("#player").hidden = false; pv.play().catch(() => {});
      }
    } catch (err) { toast(err.message, true); }
  });

  async function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand("copy"); ta.remove();
    if (!ok) throw new Error("copy failed");
  }

  // ---------------------------------------------------------------- toasts
  let toastTimer = null;
  function toast(msg, err = false) {
    const t = $("#toast");
    clearTimeout(toastTimer);
    t.className = "toast" + (err ? " err" : "");
    t.innerHTML = `<span>${esc(msg)}</span>`;
    t.hidden = false;
    toastTimer = setTimeout(() => (t.hidden = true), err ? 4500 : 2200);
  }
  function undoToast(msg, kind) {
    const t = $("#toast");
    const grace = (S && S.settings.undo_grace) || 10;
    clearTimeout(toastTimer);
    t.className = "toast";
    t.innerHTML = `<span>${esc(msg)}</span><button>Undo</button><i class="count" style="width:100%"></i>`;
    t.hidden = false;
    $("button", t).onclick = () => { t.hidden = true; rewind(kind); };
    const bar = $(".count", t);
    bar.style.transition = `width ${grace}s linear`;
    requestAnimationFrame(() => requestAnimationFrame(() => (bar.style.width = "0%")));
    toastTimer = setTimeout(() => (t.hidden = true), grace * 1000);
  }

  // ---------------------------------------------------------------- utils
  function ago(ts) {
    if (!ts) return "";
    const now = S ? S.server_time : Date.now() / 1000;
    const s = Math.max(0, now - ts);
    if (s < 60) return `${Math.round(s)}s ago`;
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} d ago`;
  }
  const fmtDur = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

  if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
  start();
})();
