/* GucciClips front end: no build step, no dependencies. */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  const state = {
    config: null,
    desktop: false,     // running inside the GucciClips desktop window
    source: null,       // {type:'file', sourceId, name, info} | {type:'url', url, videoId, name, duration}
    uploading: false,
    ytPlayer: null,
    thumb: null,
    job: null,          // render job
    capJob: null,       // caption job
    caps: null,         // {chunks, clipStart, clipEnd, key, language}
    highlight: "pink",
    previewStop: null,
    projectId: null,    // current saved project
    restoring: false,   // true while a project is being re-opened (no autosave)
    clips: [],          // history of exported clips in this project
    zoomByMode: { smart: 1, blur: 0, bars: 0 },
    track: null,        // smart-framing analysis {key, data}
    trackBusy: false,
  };
  const video = $("#video");
  const canvas = $("#frame-preview");
  const ctx = canvas.getContext("2d");

  // ------------------------------------------------------------ utils
  function parseTime(text) {
    text = String(text).trim();
    if (!text) return null;
    if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(text)) return NaN;
    return text.split(":").reduce((acc, p) => acc * 60 + parseFloat(p), 0);
  }
  function fmt(sec, { ms = true } = {}) {
    sec = Math.max(0, sec || 0);
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const ss = ms && Math.abs(s - Math.round(s)) > 0.001 ? s.toFixed(1).padStart(4, "0") : String(Math.round(s)).padStart(2, "0");
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${ss}`;
  }
  const short = (sec) => (sec >= 3600 ? fmt(sec, { ms: false }) : fmt(sec, { ms: false }).slice(3));
  const mmss = (sec) => { sec = Math.max(0, sec); return `${String(Math.floor(sec / 60)).padStart(2, "0")}:${(sec % 60).toFixed(1).padStart(4, "0")}`; };
  const bytes = (n) => (n > 1e9 ? `${(n / 1e9).toFixed(2)} GB` : `${(n / 1e6).toFixed(1)} MB`);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const radio = (name) => $(`input[name=${name}]:checked`).value;
  const selectedPlatforms = () => $$("input[name=platform]:checked").map((i) => i.value);

  async function api(path, body) {
    const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
    return data;
  }

  // Poll a job until it finishes. onTick gets every update.
  function pollJob(id, onTick) {
    return new Promise((resolve, reject) => {
      const tick = async () => {
        let job;
        try { job = await api(`/api/jobs/${id}`); } catch (e) { return reject(new Error("Lost contact with GucciClips. Is it still running?")); }
        onTick(job);
        if (job.status === "done") return resolve(job);
        if (job.status === "error") return reject(new Error(job.message));
        setTimeout(tick, 700);
      };
      tick();
    });
  }

  // ---------------------------------------------------------- player API
  const player = {
    now() {
      if (state.source?.type === "url" && state.ytPlayer?.getCurrentTime) return state.ytPlayer.getCurrentTime();
      return video.currentTime || 0;
    },
    playing() {
      if (state.source?.type === "url") return state.ytPlayer?.getPlayerState?.() === 1;
      return !video.paused;
    },
    duration() {
      if (state.source?.type === "url") return state.ytPlayer?.getDuration?.() || state.source.duration || 0;
      return state.source?.info?.duration || video.duration || 0;
    },
    seek(t) {
      if (state.source?.type === "url") state.ytPlayer?.seekTo?.(t, true);
      else video.currentTime = t;
    },
    play() { state.source?.type === "url" ? state.ytPlayer?.playVideo?.() : video.play(); },
    pause() { state.source?.type === "url" ? state.ytPlayer?.pauseVideo?.() : video.pause(); },
  };

  // ------------------------------------------------------------------ tabs
  $$(".tab").forEach((tab) =>
    tab.addEventListener("click", () => {
      $$(".tab").forEach((t) => t.classList.toggle("active", t === tab));
      $$(".tabpanel").forEach((p) => p.classList.toggle("hidden", p.dataset.panel !== tab.dataset.tab));
    })
  );

  // ---------------------------------------------------------- local files
  const dz = $("#dropzone");
  const fileInput = $("#file-input");
  ["dragenter", "dragover"].forEach((e) => dz.addEventListener(e, (ev) => { ev.preventDefault(); dz.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((e) => dz.addEventListener(e, (ev) => { ev.preventDefault(); dz.classList.remove("drag"); }));
  dz.addEventListener("drop", (ev) => ev.dataTransfer.files[0] && uploadFile(ev.dataTransfer.files[0]));
  fileInput.addEventListener("change", () => fileInput.files[0] && uploadFile(fileInput.files[0]));

  // Desktop app: use the native file picker and read the file in place (no copy).
  dz.addEventListener("click", async (ev) => {
    if (!state.desktop) return;
    ev.preventDefault();
    const res = await window.pywebview.api.pick_video();
    if (!res) return;
    if (res.error) { alert(res.error); return; }
    showVideoPlayer();
    resetSource();
    state.source = { type: "file", sourceId: res.source_id, name: res.name, info: res.source };
    video.src = res.media_url;
    afterSourceReady(res.source);
  });

  function showVideoPlayer() {
    $("#yt-player").classList.add("hidden");
    video.classList.remove("hidden");
    $("#player-wrap").classList.remove("hidden");
  }

  function uploadFile(file) {
    resetSource();
    state.source = { type: "file", name: file.name.replace(/\.[^.]+$/, ""), info: null, sourceId: null };
    showVideoPlayer();
    video.src = URL.createObjectURL(file);  // preview instantly while uploading

    const prog = $("#upload-progress");
    prog.classList.remove("hidden");
    state.uploading = true;
    updateReady();
    const form = new FormData();
    form.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/uploads");
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const pct = (e.loaded / e.total) * 100;
      $(".bar i", prog).style.width = `${pct}%`;
      $("span", prog).textContent = pct >= 100 ? "Checking video…" : `Loading… ${pct.toFixed(0)}%`;
    };
    xhr.onload = () => {
      state.uploading = false;
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch {}
      if (xhr.status !== 200) {
        $("span", prog).textContent = data.detail || "Upload failed.";
        state.source = null;
      } else {
        prog.classList.add("hidden");
        state.source.sourceId = data.source_id;
        state.source.info = data.source;
        afterSourceReady(data.source);
      }
      updateReady();
    };
    xhr.onerror = () => { state.uploading = false; $("span", prog).textContent = "Upload failed. Is GucciClips still running?"; updateReady(); };
    xhr.send(form);
  }

  function afterSourceReady(info) {
    $("#source-missing")?.remove();
    showSourceMeta(info);
    const end = parseTime($("#end").value);
    if (!state.restoring && !(end <= info.duration)) $("#end").value = fmt(Math.min(30, info.duration));
    updateReady();
    scheduleSave();
    maybeAnalyze();
  }

  // ---------------------------------------------------------- YouTube URL
  function ytId(url) {
    try {
      const u = new URL(url.trim());
      if (u.hostname.endsWith("youtu.be")) return u.pathname.slice(1, 12);
      const m = u.pathname.match(/^\/(shorts|live|embed)\/([\w-]{11})/);
      if (m) return m[2];
      return u.searchParams.get("v");
    } catch { return null; }
  }

  function loadYouTubeApi() {
    if (window.YT?.Player) return Promise.resolve();
    return new Promise((resolve, reject) => {
      window.onYouTubeIframeAPIReady = resolve;
      const s = document.createElement("script");
      s.src = "https://www.youtube.com/iframe_api";
      s.onerror = () => reject(new Error("Couldn't load the YouTube player (are you offline?)."));
      document.head.append(s);
    });
  }

  $("#url-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    loadUrl($("#url-input").value);
  });

  async function loadUrl(url) {
    const id = ytId(url);
    if (!id || !/^[\w-]{11}$/.test(id)) { alert("That doesn't look like a YouTube video link."); return; }
    resetSource();
    state.source = { type: "url", url, videoId: id, name: `youtube-${id}` };
    video.classList.add("hidden");
    $("#player-wrap").classList.remove("hidden");
    state.thumb = new Image();
    state.thumb.src = `https://i.ytimg.com/vi/${id}/hqdefault.jpg`;
    try {
      await loadYouTubeApi();
      const holder = document.createElement("div");
      $("#yt-player").replaceWith(holder);
      holder.id = "yt-player";
      state.ytPlayer = new YT.Player("yt-player", {
        videoId: id,
        playerVars: { rel: 0, modestbranding: 1, playsinline: 1 },
        events: {
          onReady: () => {
            const d = state.ytPlayer.getDuration();
            state.source.duration = d;
            $("#source-meta").innerHTML = `<span class="pill">YouTube · ${id}</span><span class="pill">${short(d)}</span><span class="pill good">Downloads best quality up to 4K</span>`;
            $("#source-meta").classList.remove("hidden");
            updateReady();
          },
        },
      });
    } catch (err) {
      $("#source-meta").innerHTML = `<span class="pill warn">${esc(err.message)} You can still type start/end times.</span>`;
      $("#source-meta").classList.remove("hidden");
    }
    updateReady();
    scheduleSave();
    maybeAnalyze();
  }

  function resetSource() {
    if (state.ytPlayer?.destroy) state.ytPlayer.destroy();
    state.ytPlayer = null;
    state.thumb = null;
    if (video.src.startsWith("blob:")) URL.revokeObjectURL(video.src);
    video.removeAttribute("src");
    video.load();
    $("#source-meta").classList.add("hidden");
    state.track = null;
    clearCaptions();
  }

  function showSourceMeta(s) {
    const is4k = Math.min(s.width, s.height) >= 2160;
    const qcls = is4k ? "good" : Math.min(s.width, s.height) >= 1080 ? "" : "warn";
    $("#source-meta").innerHTML = [
      `<span class="pill ${qcls}">${s.width}×${s.height}${is4k ? " · 4K" : ""}</span>`,
      `<span class="pill">${s.fps} fps</span>`,
      `<span class="pill">${short(s.duration)}</span>`,
      s.has_audio ? "" : `<span class="pill warn">No audio</span>`,
    ].join("");
    $("#source-meta").classList.remove("hidden");
  }

  // ---------------------------------------------------------- trimming
  $$("[data-mark]").forEach((btn) =>
    btn.addEventListener("click", () => {
      if (!state.source) return;
      $(`#${btn.dataset.mark}`).value = fmt(Math.round(player.now() * 10) / 10);
      updateReady();
    })
  );
  ["#start", "#end"].forEach((s) => $(s).addEventListener("input", updateReady));
  ["#start", "#end"].forEach((s) => $(s).addEventListener("change", () => { if (state.source?.type === "file") player.seek(parseTime($(s).value) || 0); }));

  $("#preview-clip").addEventListener("click", () => {
    const start = parseTime($("#start").value), end = parseTime($("#end").value);
    if (!(end > start)) return;
    clearInterval(state.previewStop);
    player.seek(start);
    player.play();
    state.previewStop = setInterval(() => {
      if (player.now() >= end) { player.pause(); clearInterval(state.previewStop); }
    }, 100);
  });

  const sourceKey = () => `${state.source?.sourceId || state.source?.url}|${$("#start").value}|${$("#end").value}`;
  const capsOn = () => $("#cap-on").checked;
  const capsReady = () => state.caps && state.caps.key === sourceKey();

  function updateReady() {
    const start = parseTime($("#start").value);
    const end = parseTime($("#end").value);
    const dur = player.duration();
    const len = end - start;
    let problem = "";
    if (!state.source) problem = "Add a source video to get started.";
    else if (state.uploading) problem = "Waiting for the video to finish loading…";
    else if (state.source.type === "file" && !state.source.sourceId) problem = "Loading failed. Try the file again.";
    else if (Number.isNaN(start) || Number.isNaN(end) || start === null || end === null) problem = "Enter valid start and end times.";
    else if (len < 1) problem = "End time must be at least 1 second after the start.";
    else if (dur && start >= dur) problem = `Start is past the end of the video (${short(dur)}).`;
    else if (!selectedPlatforms().length) problem = "Choose at least one platform.";

    $("#clip-length").textContent = len > 0 ? short(len) : "—";
    $("#preview-clip").disabled = !state.source || !(len > 0);

    const badges = [];
    if (len > 0) {
      const tk = len <= 600 ? ["good", "TikTok ✓"] : len <= 3600 ? ["warn", "TikTok: desktop upload only (over 10 min)"] : ["bad", "TikTok: over 60 min"];
      const ig = len <= 180 ? ["good", "Reels ✓"] : len <= 1200 ? ["warn", "Reels: over 3 min, not recommended to new viewers"] : ["bad", "Reels: over 20 min"];
      if (selectedPlatforms().includes("tiktok")) badges.push(tk);
      if (selectedPlatforms().includes("instagram")) badges.push(ig);
    }
    $("#fit-badges").innerHTML = badges.map(([c, t]) => `<span class="pill ${c}">${t}</span>`).join("");

    // captions
    const capBusy = state.capJob === "running";
    const timesOk = !problem || problem === "Choose at least one platform.";
    $("#cap-generate").disabled = !capsOn() || !timesOk || capBusy;
    $("#cap-generate").textContent = state.caps ? "↻ Regenerate captions" : "✨ Generate captions";
    $("#cap-stale").classList.toggle("hidden", !(capsOn() && state.caps && !capsReady()));
    if (!problem && capsOn() && !capsReady()) {
      problem = capBusy ? "Making captions…" : "Generate captions first (or switch captions off).";
    }

    $("#render-btn").disabled = !!problem || state.job?.status === "running";
    const q = radio("quality") === "4k" ? "4K (2160×3840)" : "1080p (1080×1920)";
    const withCaps = capsOn() && capsReady() ? " with captions" : "";
    $("#render-hint").textContent = problem || `Renders one ${q} MP4 per platform${withCaps}, ${short(len)} long.`;
  }

  // ------------------------------------------------------------ captions
  function setupCaptionControls(cfg) {
    const c = cfg.captions;
    $("#cap-language").innerHTML = Object.entries(c.languages).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    $("#cap-model").innerHTML = Object.entries(c.models).map(([k, m]) =>
      `<option value="${k}" ${k === "small" ? "selected" : ""}>${esc(m.label.split(" (")[0])}${m.downloaded ? " ✓" : ""}</option>`).join("");
    $("#cap-model").title = Object.values(c.models).map((m) => m.label).join("\n");
    $("#swatches").innerHTML = Object.entries(c.highlights).map(([k, hex]) =>
      `<button class="swatch ${k === state.highlight ? "active" : ""} ${k === "navy" ? "dark" : ""}" data-hl="${k}" title="${k}" style="background:#${hex}"></button>`).join("");
    $$(".swatch").forEach((b) => b.addEventListener("click", () => {
      state.highlight = b.dataset.hl;
      scheduleSave();
      $$(".swatch").forEach((x) => x.classList.toggle("active", x === b));
    }));
  }

  $("#cap-on").addEventListener("change", () => {
    $("#cap-body").classList.toggle("hidden", !capsOn());
    $(".switch b").textContent = capsOn() ? "On" : "Off";
    updateReady();
  });

  $$("input[name=cap-style]").forEach((i) => i.addEventListener("change", async () => {
    $("#hl-field").classList.toggle("disabled", radio("cap-style") !== "pop");
    if (!state.caps?.chunks.length) return;
    try {
      const res = await api("/api/captions/regroup", { chunks: collectChunks(true), style: radio("cap-style") });
      state.caps.chunks = res.chunks;
      renderCaptionList();
      scheduleSave();
    } catch (e) { console.warn(e); }
  }));

  $("#cap-generate").addEventListener("click", async () => {
    const body = {
      start: $("#start").value, end: $("#end").value, model: $("#cap-model").value,
      language: $("#cap-language").value, style: radio("cap-style"),
    };
    if (state.source.type === "file") body.source_id = state.source.sourceId; else body.url = state.source.url;
    const key = sourceKey();
    const prog = $("#cap-progress");
    prog.classList.remove("hidden", "error");
    $("#cap-cancel").classList.remove("hidden");
    $(".bar i", prog).style.width = "0%";
    $("#cap-message").textContent = "Starting…";
    state.capJob = "running";
    updateReady();
    try {
      const job = await api("/api/captions", body);
      state.capJobId = job.id;
      const done = await pollJob(job.id, (j) => {
        $(".bar i", prog).style.width = `${Math.round(j.progress * 100)}%`;
        $("#cap-message").textContent = j.message;
      });
      const r = done.result;
      state.caps = { chunks: r.chunks, clipStart: r.clip_start, clipEnd: r.clip_end, key, language: r.language_name };
      $("#cap-cancel").classList.add("hidden");
      $("#cap-message").textContent = done.message + (done.warnings.length ? ` ${done.warnings.join(" ")}` : "");
      renderCaptionList();
      scheduleSave();
      // mark model as downloaded
      const opt = $(`#cap-model option[value="${body.model}"]`);
      if (opt && !opt.textContent.endsWith("✓")) opt.textContent += " ✓";
    } catch (e) {
      prog.classList.add("error");
      $("#cap-message").textContent = e.message;
      $("#cap-cancel").classList.add("hidden");
    }
    state.capJob = null;
    updateReady();
  });
  $("#cap-cancel").addEventListener("click", () => state.capJobId && api(`/api/jobs/${state.capJobId}/cancel`, {}));

  function clearCaptions() {
    state.caps = null;
    $("#cap-editor").classList.add("hidden");
    $("#cap-progress").classList.add("hidden");
    $("#cap-list").innerHTML = "";
  }

  function renderCaptionList() {
    const list = $("#cap-list");
    list.innerHTML = "";
    const chunks = state.caps.chunks;
    $("#cap-count").textContent = `${chunks.length} captions · ${state.caps.language}`;
    chunks.forEach((c, i) => {
      const li = document.createElement("li");
      li.dataset.i = i;
      li.innerHTML = `<time title="Jump here">${mmss(c.start)} – ${mmss(c.end)}</time><input value="${esc(c.text)}" aria-label="Caption ${i + 1}">`;
      $("time", li).addEventListener("click", () => player.seek(state.caps.clipStart + c.start));
      $("input", li).addEventListener("input", (e) => {
        c.text = e.target.value;
        li.classList.toggle("removed", !c.text.trim());
      });
      list.append(li);
    });
    $("#cap-editor").classList.toggle("hidden", !chunks.length);
  }

  function collectChunks(keepEmpty = false) {
    return (state.caps?.chunks || []).filter((c) => keepEmpty || c.text.trim())
      .map((c) => ({ start: c.start, end: c.end, text: c.text, words: c.words }));
  }

  // Which caption (and word) is on screen at clip-relative time t?
  function captionAt(t) {
    if (!state.caps || !capsOn()) return null;
    const c = state.caps.chunks.find((x) => t >= x.start && t < x.end && x.text.trim());
    if (!c) return null;
    const words = c.text.trim().split(/\s+/);
    const orig = (c.words || []).map((w) => w.w).join(" ");
    let active = -1;
    if (orig === c.text.trim()) active = c.words.findIndex((w, i) => t >= (i === 0 ? c.start : w.s) && t < (c.words[i + 1]?.s ?? c.end));
    else active = Math.min(words.length - 1, Math.floor(((t - c.start) / (c.end - c.start)) * words.length));
    return { chunk: c, words, active };
  }

  // ------------------------------------------------------ format controls
  $$("input[name=platform], input[name=quality]").forEach((i) => i.addEventListener("change", updateReady));
  const ZOOMABLE = new Set(["smart", "blur", "bars"]);
  function updateFramingControls() {
    const f = radio("framing");
    $("#crop-pos-wrap").classList.toggle("hidden", !["crop", "blur", "bars"].includes(f));
    $("#zoom-wrap").classList.toggle("hidden", !ZOOMABLE.has(f));
    if (ZOOMABLE.has(f)) $("#zoom").value = state.zoomByMode[f];
    updateZoomLabel();
    if (!["smart", "split"].includes(f)) $("#track-status").textContent = "";
    maybeAnalyze();
  }
  function updateZoomLabel() {
    const z = parseFloat($("#zoom").value);
    $("#zoom-label").textContent = z >= 0.99 ? "Fill screen" : z <= 0.01 ? "Whole frame" : `${Math.round(z * 100)}%`;
  }
  $$("input[name=framing]").forEach((i) => i.addEventListener("change", updateFramingControls));
  $("#zoom").addEventListener("input", () => {
    const f = radio("framing");
    if (ZOOMABLE.has(f)) state.zoomByMode[f] = parseFloat($("#zoom").value);
    updateZoomLabel();
  });
  $("#crop-pos").addEventListener("input", () => {
    const v = parseFloat($("#crop-pos").value);
    $("#crop-pos-label").textContent = v < 0.4 ? "Left" : v > 0.6 ? "Right" : "Center";
  });

  // ---- smart framing analysis (runs automatically for Smart follow / Split)
  let analyzeTimer = null;
  function maybeAnalyze() {
    clearTimeout(analyzeTimer);
    if (!["smart", "split"].includes(radio("framing")) || !state.source || state.uploading) return;
    if (state.source.type === "file" && !state.source.sourceId) return;
    const start = parseTime($("#start").value), end = parseTime($("#end").value);
    if (!(end - start >= 1)) return;
    const key = sourceKey();
    if (state.track?.key === key || state.trackBusy) return;
    analyzeTimer = setTimeout(() => runAnalysis(key), 900);
  }
  async function runAnalysis(key) {
    if (key !== sourceKey()) return maybeAnalyze();  // times changed while waiting
    state.trackBusy = true;
    const st = $("#track-status");
    st.className = "hint track-status busy";
    st.textContent = state.source.type === "url" ? "Getting the video ready to find the main subject…" : "Finding the main subject…";
    const body = { start: $("#start").value, end: $("#end").value };
    if (state.source.type === "file") body.source_id = state.source.sourceId; else body.url = state.source.url;
    try {
      const job = await api("/api/framing", body);
      const done = await pollJob(job.id, (j) => { st.textContent = j.message; });
      state.track = { key, data: done.result };
      st.className = "hint track-status";
      st.textContent = `✓ ${done.message}`;
    } catch (e) {
      st.className = "hint track-status";
      st.textContent = `Couldn't analyse the video (${e.message}). The clip will be centred.`;
    }
    state.trackBusy = false;
    if (state.track?.key !== sourceKey()) maybeAnalyze();  // times changed meanwhile
  }
  ["#start", "#end"].forEach((sel) => $(sel).addEventListener("input", maybeAnalyze));

  function trackCenterAt(t) {
    const d = state.track?.key === sourceKey() ? state.track.data : null;
    if (!d) return 0.5;
    const cuts = d.cuts || [];
    const segStart = Math.max(0, ...cuts.filter((c) => c <= t));
    const later = cuts.filter((c) => c > t);
    const segEnd = later.length ? later[0] : Infinity;
    const pts = d.times.map((tt, i) => [tt, d.centers[i]]).filter(([tt]) => tt >= segStart && tt < segEnd);
    if (!pts.length) return d.centers[0] ?? 0.5;
    if (t <= pts[0][0]) return pts[0][1];
    for (let i = 1; i < pts.length; i++) {
      if (t <= pts[i][0]) {
        const [t0, c0] = pts[i - 1], [t1, c1] = pts[i];
        return c0 + (c1 - c0) * (t - t0) / (t1 - t0);
      }
    }
    return pts.at(-1)[1];
  }

  // Live 9:16 preview, drawn with the same geometry ffmpeg uses.
  function drawPreview() {
    const W = canvas.width, H = canvas.height;
    let src = null, sw = 16, sh = 9;
    if (state.source?.type === "file" && video.videoWidth) { src = video; sw = video.videoWidth; sh = video.videoHeight; }
    else if (state.thumb?.complete && state.thumb.naturalWidth) { src = state.thumb; sw = state.thumb.naturalWidth; sh = sw * 9 / 16; }
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, W, H);
    const draw = (x, y, w, h) => {
      if (src === state.thumb && src) { const nh = src.naturalHeight; ctx.drawImage(src, 0, (nh - sh) / 2, sw, sh, x, y, w, h); }
      else if (src) ctx.drawImage(src, x, y, w, h);
      else {
        const g = ctx.createLinearGradient(x, y, x + w, y + h);
        g.addColorStop(0, "#FF3E9A"); g.addColorStop(1, "#FF8FC7");
        ctx.fillStyle = g; ctx.fillRect(x, y, w, h);
        ctx.fillStyle = "rgba(20,6,14,.8)"; ctx.font = "800 15px 'GC Poppins', sans-serif"; ctx.textAlign = "center";
        ctx.fillText("16:9 source", x + w / 2, y + h / 2 + 5);
      }
    };
    const framing = radio("framing");
    const blurBg = (px, py, pw, ph) => {   // blurred fill of a panel
      const bs = Math.max(pw / sw, ph / sh);
      ctx.save();
      ctx.beginPath(); ctx.rect(px, py, pw, ph); ctx.clip();
      ctx.filter = "blur(10px) brightness(0.85) saturate(1.15)";
      draw(px - (sw * bs - pw) / 2, py - (sh * bs - ph) / 2, sw * bs, sh * bs);
      ctx.restore();
    };
    // Draw the source scaled to vw×vh, showing a cw×ch window at offset (ox, oy), at (rx, ry).
    const windowed = (vw, vh, cw, ch, ox, oy, rx, ry) => {
      ctx.save();
      ctx.beginPath(); ctx.rect(rx, ry, cw, ch); ctx.clip();
      draw(rx - ox, ry - oy, vw, vh);
      ctx.restore();
    };
    const clipT = player.now() - (parseTime($("#start").value) || 0);
    const followX = (vw, cw) => Math.min(Math.max(trackCenterAt(clipT) * vw - cw / 2, 0), vw - cw);

    if (framing === "split") {
      const Ht = Math.round(H / 2), Hb = H - Ht;
      blurBg(0, 0, W, Ht);
      let tw = W, th = sh * W / sw;
      if (th > Ht) { th = Ht; tw = sw * Ht / sh; }
      draw((W - tw) / 2, (Ht - th) / 2, tw, th);
      const bs = Math.max(W / sw, Hb / sh) * 1.35, bw = sw * bs, bh = sh * bs;
      windowed(bw, bh, W, Hb, followX(bw, W), Math.max(0, (bh - Hb) * 0.35), 0, Ht);
    } else {
      const zoom = framing === "crop" ? 1 : ZOOMABLE.has(framing) ? parseFloat($("#zoom").value) : 0;
      const fit = Math.min(W / sw, H / sh), fill = Math.max(W / sw, H / sh);
      const sc = fit * (fill / fit) ** zoom;
      const vw = sw * sc, vh = sh * sc, cw = Math.min(vw, W), ch = Math.min(vh, H);
      if (cw < W - 0.5 || ch < H - 0.5) {
        if (framing === "bars") { ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H); } else blurBg(0, 0, W, H);
      }
      const ox = framing === "smart" ? followX(vw, cw) : (vw - cw) * parseFloat($("#crop-pos").value);
      windowed(vw, vh, cw, ch, ox, (vh - ch) / 2, (W - cw) / 2, (H - ch) / 2);
    }
    drawCaption(W, H);
  }

  const HL = { pink: "#FF3E9A", yellow: "#FFD60A", green: "#39FF88", white: "#FFFFFF", navy: "#091A39" };
  const DARK_HL = new Set(["navy"]);  // these get a white outline so they stay readable
  function drawCaption(W, H) {
    if (!state.caps) return;
    const cur = captionAt(player.now() - state.caps.clipStart);
    if (!cur) return;
    const style = radio("cap-style");
    const spec = {
      pop: { font: "GC Montserrat Black", size: 0.064, upper: true, outline: 0.0068 },
      bold: { font: "GC Anton", size: 0.085, upper: true, outline: 0.0065 },
      clean: { font: "GC Poppins", size: 0.043, upper: false, outline: 0, weight: 800 },
    }[style];
    const size = Math.round(H * spec.size);
    ctx.font = `${spec.weight || 400} ${size}px "${spec.font}", sans-serif`;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    let words = cur.words.map((w) => (spec.upper ? w.toUpperCase().replace(/[.,;:]+$/, "") : w));
    const maxW = W * 0.82;
    // simple word wrap
    const lines = [[]];
    for (let i = 0; i < words.length; i++) {
      const test = [...lines.at(-1).map((j) => words[j]), words[i]].join(" ");
      if (lines.at(-1).length && ctx.measureText(test).width > maxW) lines.push([]);
      lines.at(-1).push(i);
    }
    const lh = size * 1.15;
    const pos = $("#cap-position").value;
    const blockH = lh * lines.length;
    let y0 = pos === "middle" ? H / 2 - blockH / 2 : pos === "top" ? H * 0.14 : H * (1 - 0.24) - blockH;
    lines.forEach((ln, li) => {
      const text = ln.map((j) => words[j]).join(" ");
      const tw = ctx.measureText(text).width;
      let x = (W - tw) / 2;
      const y = y0 + lh * li + lh / 2;
      if (style === "clean") {
        ctx.fillStyle = "rgba(0,0,0,.62)";
        const pad = H * 0.013;
        ctx.fillRect(x - pad, y - lh / 2 - pad / 2, tw + pad * 2, lh + pad);
      }
      for (const j of ln) {
        const w = words[j];
        const ww = ctx.measureText(w + " ").width;
        const lit = style === "pop" && j === cur.active;
        if (spec.outline) {
          ctx.lineJoin = "round";
          ctx.lineWidth = H * spec.outline * 2;
          ctx.strokeStyle = lit && DARK_HL.has(state.highlight) ? "#fff" : "#000";
          ctx.strokeText(w, x, y);
        }
        ctx.fillStyle = lit ? HL[state.highlight] : "#fff";
        ctx.fillText(w, x, y);
        x += ww;
      }
    });
    // highlight the matching row in the editor
    $$("#cap-list li.live").forEach((li) => li.classList.remove("live"));
    const idx = state.caps.chunks.indexOf(cur.chunk);
    $(`#cap-list li[data-i="${idx}"]`)?.classList.add("live");
  }

  let lastDraw = 0;
  (function loop(ts) {
    if (ts - lastDraw > 33) { drawPreview(); lastDraw = ts; }
    requestAnimationFrame(loop);
  })(0);

  // ------------------------------------------------------------- render
  $("#render-btn").addEventListener("click", async () => {
    const body = {
      start: $("#start").value, end: $("#end").value,
      platforms: selectedPlatforms(), quality: radio("quality"), framing: radio("framing"),
      crop_position: parseFloat($("#crop-pos").value), preset: $("#preset").value,
      zoom: ZOOMABLE.has(radio("framing")) ? parseFloat($("#zoom").value) : null,
      name: state.source.name,
    };
    if (state.source.type === "file") body.source_id = state.source.sourceId; else body.url = state.source.url;
    if (capsOn() && capsReady()) {
      body.captions = { chunks: collectChunks(), style: radio("cap-style"), position: $("#cap-position").value, highlight: state.highlight };
    }

    const out = $("#step-output");
    out.classList.remove("hidden");
    $("#job-progress").classList.remove("error", "hidden");
    $("#job-warnings").innerHTML = "";
    $("#outputs").innerHTML = "";
    setProgress(0, "Starting…");
    $("#cancel-btn").classList.remove("hidden");
    out.scrollIntoView({ behavior: "smooth", block: "start" });

    try {
      const job = await api("/api/jobs", body);
      state.job = { id: job.id, status: "running" };
      updateReady();
      const done = await pollJob(job.id, (j) => {
        setProgress(j.progress, j.message);
        $("#job-warnings").innerHTML = j.warnings.map((w) => `<li>${esc(w)}</li>`).join("");
      });
      state.job.status = "done";
      $("#cancel-btn").classList.add("hidden");
      renderOutputs(done);
      // remember exported clips in the project
      const now = Date.now();
      state.clips = [...done.outputs.map((o) => ({
        label: o.label, file: o.file, saved_to: o.saved_to, bytes: o.bytes, width: o.width,
        height: o.height, duration: o.duration, captions: o.captions, date: now,
      })), ...state.clips].slice(0, 50);
      renderClipHistory();
      saveNow();
    } catch (e) {
      $("#job-progress").classList.add("error");
      setProgress(1, e.message);
      $("#cancel-btn").classList.add("hidden");
      if (state.job) state.job.status = "error";
    }
    updateReady();
  });

  $("#cancel-btn").addEventListener("click", () => state.job && api(`/api/jobs/${state.job.id}/cancel`, {}));

  function setProgress(frac, msg) {
    $("#job-progress .bar i").style.width = `${Math.round(frac * 100)}%`;
    $("#job-message").textContent = msg;
  }

  function renderOutputs(job) {
    const tpl = $("#output-tpl");
    $("#outputs").innerHTML = "";
    for (const o of job.outputs) {
      const node = tpl.content.cloneNode(true);
      $("video", node).src = o.url;
      $("h3", node).textContent = o.label;
      $(".meta", node).textContent = `${o.width}×${o.height} · ${o.fps} fps · ${short(o.duration)} · ${bytes(o.bytes)}${o.captions ? " · captions" : ""}`;
      $(".warnings", node).innerHTML = o.warnings.map((w) => `<li>${esc(w)}</li>`).join("");
      const dl = $(".dl", node), reveal = $(".reveal", node), srt = $(".srt", node);
      if (state.desktop && o.saved_to) {
        dl.classList.add("hidden");
        reveal.classList.remove("hidden");
        reveal.addEventListener("click", () => window.pywebview.api.reveal(job.id, o.file));
        const saved = $(".saved", node);
        saved.textContent = `Saved to ${o.saved_to}${o.srt_url ? " (+ .srt captions file)" : ""}`;
        saved.classList.remove("hidden");
      } else {
        dl.href = o.url;
        dl.setAttribute("download", o.file);
        dl.textContent = `Download for ${o.label}`;
        if (o.srt_url) { srt.href = o.srt_url; srt.classList.remove("hidden"); }
      }
      $("#outputs").append(node);
    }
  }

  // -------------------------------------------------- clip history
  function renderClipHistory() {
    const list = $("#clip-history");
    const past = state.clips;
    $("#history-wrap").classList.toggle("hidden", !past.length);
    list.innerHTML = "";
    for (const c of past) {
      const li = document.createElement("li");
      const when = new Date(c.date).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
      li.innerHTML = `<div><b>${esc(c.label)}</b> <span class="muted">${c.width}×${c.height} · ${short(c.duration)} · ${bytes(c.bytes)}${c.captions ? " · captions" : ""}</span><br><small class="muted">${esc(when)}</small></div>`;
      if (state.desktop && c.saved_to && c.exists !== false) {
        const b = document.createElement("button");
        b.className = "btn ghost small";
        b.textContent = "Show in folder";
        b.addEventListener("click", async () => {
          if (!(await window.pywebview.api.reveal_path(c.saved_to))) { b.textContent = "File moved or deleted"; b.disabled = true; }
        });
        li.append(b);
      } else if (c.exists === false) {
        li.insertAdjacentHTML("beforeend", `<small class="muted">File moved or deleted</small>`);
      }
      list.append(li);
    }
    if (past.length) $("#step-output").classList.remove("hidden");
    if (past.length && !state.job) $("#job-progress").classList.add("hidden");
  }

  // ------------------------------------------------------- autosave
  let saveTimer = null;
  function collectState() {
    return {
      tab: $(".tab.active")?.dataset.tab, url: $("#url-input").value,
      start: $("#start").value, end: $("#end").value,
      platforms: selectedPlatforms(), quality: radio("quality"), framing: radio("framing"),
      crop_position: $("#crop-pos").value, preset: $("#preset").value, zoom_by_mode: state.zoomByMode,
      cap_on: capsOn(), cap_style: radio("cap-style"), highlight: state.highlight,
      cap_position: $("#cap-position").value, cap_language: $("#cap-language").value, cap_model: $("#cap-model").value,
      caps: state.caps ? { chunks: state.caps.chunks, clipStart: state.caps.clipStart, clipEnd: state.caps.clipEnd,
                           language: state.caps.language, valid: capsReady() } : null,
      clips: state.clips.map(({ exists, ...c }) => c),
    };
  }

  function setSaveStatus(text, cls = "") {
    const el = $("#save-status");
    el.textContent = text;
    el.className = `save-status ${cls}`;
  }

  function scheduleSave() {
    if (state.restoring || !state.source) return;
    clearTimeout(saveTimer);
    setSaveStatus("Saving…");
    saveTimer = setTimeout(saveNow, 700);
  }

  async function saveNow() {
    clearTimeout(saveTimer);
    if (state.restoring || !state.source) return;
    try {
      if (!state.projectId) state.projectId = (await api("/api/projects/new", {})).id;
      const body = { name: state.source.name, state: collectState() };
      if (state.source.type === "file") body.source_id = state.source.sourceId; else body.url = state.source.url;
      if (state.source.type === "file" && !state.source.sourceId) return; // still uploading
      await fetch(`/api/projects/${state.projectId}`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      }).then((r) => { if (!r.ok) throw new Error(); });
      setSaveStatus(`Saved ✓ ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`, "ok");
    } catch {
      setSaveStatus("Not saved, will retry", "bad");
      saveTimer = setTimeout(saveNow, 5000);
    }
  }
  // Any edit anywhere in the page (times, settings, caption text) autosaves.
  document.addEventListener("input", (e) => { if (!e.target.closest("dialog")) scheduleSave(); }, true);
  document.addEventListener("change", (e) => { if (!e.target.closest("dialog")) scheduleSave(); }, true);
  window.addEventListener("beforeunload", () => { if (saveTimer) saveNow(); });

  // ---------------------------------------------------- open project
  async function openProject(id) {
    state.restoring = true;
    try {
      const res = await api(`/api/projects/${id}/open`, {});
      state.projectId = id;
      const st = res.project.state || {};
      // settings
      $$("input[name=platform]").forEach((i) => (i.checked = (st.platforms || ["tiktok", "instagram"]).includes(i.value)));
      const setRadio = (name, v) => { const el = v && $(`input[name=${name}][value="${v}"]`); if (el) el.checked = true; };
      setRadio("quality", st.quality); setRadio("framing", st.framing); setRadio("cap-style", st.cap_style);
      if (st.crop_position) $("#crop-pos").value = st.crop_position;
      if (st.zoom_by_mode) state.zoomByMode = { ...state.zoomByMode, ...st.zoom_by_mode };
      if (st.preset) $("#preset").value = st.preset;
      if (st.cap_position) $("#cap-position").value = st.cap_position;
      if (st.cap_language !== undefined) $("#cap-language").value = st.cap_language;
      if (st.cap_model) $("#cap-model").value = st.cap_model;
      if (st.highlight) { state.highlight = st.highlight; $$(".swatch").forEach((x) => x.classList.toggle("active", x.dataset.hl === st.highlight)); }
      if (st.cap_on === false) { $("#cap-on").checked = false; }
      $("#cap-on").dispatchEvent(new Event("change"));
      $("#hl-field").classList.toggle("disabled", radio("cap-style") !== "pop");

      // source
      if (res.source) {
        resetSource();
        showVideoPlayer();
        state.source = { type: "file", sourceId: res.source.source_id, name: res.source.name, info: res.source.source };
        video.src = res.source.media_url;
        afterSourceReady(res.source.source);
      } else if (res.url) {
        $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === "url"));
        $$(".tabpanel").forEach((p) => p.classList.toggle("hidden", p.dataset.panel !== "url"));
        $("#url-input").value = res.url;
        await loadUrl(res.url);
      } else if (res.source_missing) {
        $("#step-source h2").insertAdjacentHTML("afterend",
          `<div class="notice" id="source-missing">Couldn't find “${esc(res.missing_name)}”. It may have been moved or deleted. Add the video again; your times, captions and settings are kept.</div>`);
      }
      $("#start").value = st.start ?? $("#start").value;
      $("#end").value = st.end ?? $("#end").value;

      // captions (re-linked to the re-opened video if they matched it when saved)
      if (st.caps?.chunks) {
        state.caps = { ...st.caps, key: st.caps.valid && state.source ? sourceKey() : "stale" };
        renderCaptionList();
      }
      state.clips = st.clips || [];
      renderClipHistory();
      updateFramingControls();
      setSaveStatus(`Opened “${res.project.name}”`, "ok");
    } catch (e) {
      setSaveStatus("Couldn't open that project", "bad");
    }
    state.restoring = false;
    updateReady();
  }

  // ---------------------------------------------------- projects dialog
  const dlg = $("#projects-dialog");
  $("#projects-btn").addEventListener("click", async () => {
    await saveNow();
    const { projects } = await api("/api/projects");
    const list = $("#project-list");
    list.innerHTML = projects.length ? "" : `<li class="muted">No saved projects yet. Add a video and it saves automatically.</li>`;
    for (const p of projects) {
      const li = document.createElement("li");
      li.className = p.id === state.projectId ? "current" : "";
      const when = new Date(p.updated * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
      li.innerHTML = `<button class="proj-open"><b>${esc(p.name || "Untitled")}</b><small>${p.source_kind === "url" ? "YouTube" : "Video file"} · ${esc(p.start || "0")}–${esc(p.end || "")} · ${p.clips} clip${p.clips === 1 ? "" : "s"} · ${esc(when)}</small></button><button class="btn ghost small proj-del" title="Delete project">Delete</button>`;
      $(".proj-open", li).addEventListener("click", () => { location.href = `/?project=${p.id}`; });
      $(".proj-del", li).addEventListener("click", async () => {
        if (!confirm(`Delete the project “${p.name}”? Your exported clips are not deleted.`)) return;
        await fetch(`/api/projects/${p.id}`, { method: "DELETE" });
        li.remove();
        if (p.id === state.projectId) state.projectId = null;
      });
      list.append(li);
    }
    dlg.showModal();
  });
  $("#projects-close").addEventListener("click", () => dlg.close());
  $("#new-project").addEventListener("click", async () => { await saveNow(); location.href = "/?new=1"; });

  // ---------------------------------------------------------- updates
  let updatePoll = null;
  async function refreshUpdate() {
    let u;
    try { u = await api("/api/update"); } catch { return; }
    const banner = $("#update-banner");
    const txt = $("#update-text");
    const btn = $("#update-restart");
    $("#update-status").textContent = {
      checking: "Checking…", uptodate: "You're up to date.", error: u.error, downloading: "Downloading update…",
      ready: `Version ${u.latest} ready.`, available: `Version ${u.latest} available.`,
    }[u.state] || "";
    if (u.state === "downloading") {
      banner.classList.remove("hidden"); btn.classList.add("hidden");
      txt.textContent = `Downloading GucciClips ${u.latest}… ${Math.round(u.progress * 100)}%`;
    } else if (u.state === "ready") {
      banner.classList.remove("hidden"); btn.classList.remove("hidden");
      txt.textContent = `GucciClips ${u.latest} is ready. Restart now, or it installs when you close the app. Your work is saved.`;
    } else banner.classList.add("hidden");
    clearTimeout(updatePoll);
    updatePoll = setTimeout(refreshUpdate, ["checking", "downloading"].includes(u.state) ? 1500 : 60000);
  }
  $("#update-restart").addEventListener("click", async () => {
    $("#update-restart").disabled = true;
    $("#update-text").textContent = "Saving your work and installing…";
    await saveNow();
    try { await api("/api/update/restart", {}); } catch (e) { $("#update-text").textContent = e.message; $("#update-restart").disabled = false; }
  });
  $("#check-updates").addEventListener("click", async (e) => {
    e.preventDefault();
    await api("/api/update/check", {});
    refreshUpdate();
  });

  // ------------------------------------------------------------- boot
  $("#open-folder").addEventListener("click", () => window.pywebview?.api.open_export_folder());

  function enableDesktop() {
    if (state.desktop || !window.pywebview?.api?.pick_video) return;
    state.desktop = true;
    fileInput.disabled = true;   // clicks go to the native picker
    $$(".desktop-only").forEach((el) => el.classList.remove("hidden"));
    renderClipHistory();
  }
  window.addEventListener("pywebviewready", enableDesktop);

  (async () => {
    try {
      const cfg = await api("/api/config");
      state.config = cfg;
      setupCaptionControls(cfg);
      $("#app-version").textContent = `v${cfg.version}`;
      if (!cfg.captions.can_burn) {
        $("#cap-body").insertAdjacentHTML("afterbegin", `<div class="notice">This ffmpeg can't draw captions onto video, so they'll be saved as an .srt file you can upload with the clip.</div>`);
      }
      if (cfg.desktop) enableDesktop();
      updateFramingControls();
      const upd = await api("/api/update");
      if (upd.enabled) { $("#update-links").classList.remove("hidden"); refreshUpdate(); }

      // Re-open your work: ?project=…, or else the most recent project.
      const params = new URLSearchParams(location.search);
      history.replaceState(null, "", "/");
      if (!params.has("new")) {
        const id = params.get("project") || (await api("/api/projects")).projects[0]?.id;
        if (id) await openProject(id);
      }
    } catch (e) { console.warn(e); }
    updateReady();
  })();
})();
