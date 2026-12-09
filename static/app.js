/* ClipShift front end: no build step, no dependencies. */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  const state = {
    source: null,      // {type:'file', uploadId, name, info} | {type:'url', url, videoId, name}
    uploading: false,
    ytPlayer: null,
    thumb: null,       // Image for YouTube framing preview
    job: null,
    pollTimer: null,
    previewStop: null,
  };
  const video = $("#video");
  const canvas = $("#frame-preview");
  const ctx = canvas.getContext("2d");

  // ------------------------------------------------------------ time utils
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
  const bytes = (n) => (n > 1e9 ? `${(n / 1e9).toFixed(2)} GB` : `${(n / 1e6).toFixed(1)} MB`);

  // ---------------------------------------------------------- player API
  const player = {
    now() {
      if (state.source?.type === "url" && state.ytPlayer?.getCurrentTime) return state.ytPlayer.getCurrentTime();
      return video.currentTime || 0;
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

  // ---------------------------------------------------------- file upload
  const dz = $("#dropzone");
  const fileInput = $("#file-input");
  ["dragenter", "dragover"].forEach((e) => dz.addEventListener(e, (ev) => { ev.preventDefault(); dz.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((e) => dz.addEventListener(e, (ev) => { ev.preventDefault(); dz.classList.remove("drag"); }));
  dz.addEventListener("drop", (ev) => ev.dataTransfer.files[0] && handleFile(ev.dataTransfer.files[0]));
  fileInput.addEventListener("change", () => fileInput.files[0] && handleFile(fileInput.files[0]));

  function handleFile(file) {
    resetSource();
    state.source = { type: "file", name: file.name.replace(/\.[^.]+$/, ""), info: null, uploadId: null };
    // Preview locally straight away; upload in the background.
    $("#yt-player").classList.add("hidden");
    video.classList.remove("hidden");
    video.src = URL.createObjectURL(file);
    $("#player-wrap").classList.remove("hidden");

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
      $("span", prog).textContent = pct >= 100 ? "Checking video…" : `Uploading… ${pct.toFixed(0)}%`;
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
        state.source.uploadId = data.upload_id;
        state.source.info = data.source;
        showSourceMeta(data.source);
        if (parseTime($("#end").value) > data.source.duration) $("#end").value = fmt(Math.min(30, data.source.duration));
      }
      updateReady();
    };
    xhr.onerror = () => { state.uploading = false; $("span", prog).textContent = "Upload failed: is ClipShift still running?"; updateReady(); };
    xhr.send(form);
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

  $("#url-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const url = $("#url-input").value;
    const id = ytId(url);
    if (!id || !/^[\w-]{11}$/.test(id)) { alert("That doesn't look like a YouTube video link."); return; }
    resetSource();
    state.source = { type: "url", url, videoId: id, name: `youtube-${id}` };
    video.classList.add("hidden");
    $("#player-wrap").classList.remove("hidden");
    // Use the thumbnail for the framing preview.
    state.thumb = new Image();
    state.thumb.src = `https://i.ytimg.com/vi/${id}/hqdefault.jpg`;
    state.thumb.onload = drawPreview;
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
      $("#source-meta").innerHTML = `<span class="pill warn">${err.message} You can still type start/end times.</span>`;
      $("#source-meta").classList.remove("hidden");
    }
    updateReady();
  });

  function resetSource() {
    if (state.ytPlayer?.destroy) state.ytPlayer.destroy();
    state.ytPlayer = null;
    state.thumb = null;
    if (video.src) URL.revokeObjectURL(video.src);
    video.removeAttribute("src");
    video.load();
    $("#source-meta").classList.add("hidden");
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

  function selectedPlatforms() { return $$("input[name=platform]:checked").map((i) => i.value); }
  const radio = (name) => $(`input[name=${name}]:checked`).value;

  function updateReady() {
    const start = parseTime($("#start").value);
    const end = parseTime($("#end").value);
    const dur = player.duration();
    const len = end - start;
    let problem = "";
    if (!state.source) problem = "Add a source video to get started.";
    else if (state.uploading) problem = "Waiting for upload to finish…";
    else if (state.source.type === "file" && !state.source.uploadId) problem = "Upload failed. Try the file again.";
    else if (Number.isNaN(start) || Number.isNaN(end) || start === null || end === null) problem = "Enter valid start and end times.";
    else if (len < 1) problem = "End time must be at least 1 second after the start.";
    else if (dur && start >= dur) problem = `Start is past the end of the video (${short(dur)}).`;
    else if (!selectedPlatforms().length) problem = "Choose at least one platform.";

    $("#clip-length").textContent = len > 0 ? short(len) : "—";
    $("#preview-clip").disabled = !state.source || !(len > 0);

    const badges = [];
    if (len > 0) {
      const tk = len <= 600 ? ["good", "TikTok ✓"] : len <= 3600 ? ["warn", "TikTok: desktop upload only (over 10 min)"] : ["bad", "TikTok: over 60 min"];
      const ig = len <= 90 ? ["good", "Reels ✓"] : len <= 180 ? ["good", "Reels ✓ (under 3 min)"] : len <= 1200 ? ["warn", "Reels: over 3 min, not recommended to new viewers"] : ["bad", "Reels: over 20 min"];
      if (selectedPlatforms().includes("tiktok")) badges.push(tk);
      if (selectedPlatforms().includes("instagram")) badges.push(ig);
    }
    $("#fit-badges").innerHTML = badges.map(([c, t]) => `<span class="pill ${c}">${t}</span>`).join("");

    $("#render-btn").disabled = !!problem || state.job?.status === "running";
    const q = radio("quality") === "4k" ? "4K (2160×3840)" : "1080p (1080×1920)";
    $("#render-hint").textContent = problem || `Renders one ${q} MP4 per platform, ${short(len)} long.`;
  }

  // ------------------------------------------------------ format controls
  $$("input[name=platform], input[name=quality]").forEach((i) => i.addEventListener("change", updateReady));
  $$("input[name=framing]").forEach((i) => i.addEventListener("change", () => {
    $("#crop-pos-wrap").classList.toggle("hidden", radio("framing") !== "crop");
    drawPreview();
  }));
  $("#crop-pos").addEventListener("input", () => {
    const v = parseFloat($("#crop-pos").value);
    $("#crop-pos-label").textContent = v < 0.4 ? "Left" : v > 0.6 ? "Right" : "Center";
    drawPreview();
  });

  // Live 9:16 preview, drawn with the same geometry ffmpeg uses.
  function drawPreview() {
    const W = canvas.width, H = canvas.height;
    let src = null, sw = 16, sh = 9;
    if (state.source?.type === "file" && video.videoWidth) { src = video; sw = video.videoWidth; sh = video.videoHeight; }
    else if (state.thumb?.complete && state.thumb.naturalWidth) {
      src = state.thumb; sw = state.thumb.naturalWidth; sh = state.thumb.naturalHeight;
    }
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, W, H);
    const draw = (x, y, w, h) => {
      if (src) {
        // hqdefault thumbnails are 4:3 with letterbox bars; trim them to 16:9.
        if (src === state.thumb) { const nh = src.naturalHeight, ch = sw * 9 / 16; ctx.drawImage(src, 0, (nh - ch) / 2, sw, ch, x, y, w, h); }
        else ctx.drawImage(src, x, y, w, h);
      } else {
        const g = ctx.createLinearGradient(x, y, x + w, y + h);
        g.addColorStop(0, "#7C5CFF"); g.addColorStop(1, "#FF5C8A");
        ctx.fillStyle = g; ctx.fillRect(x, y, w, h);
        ctx.fillStyle = "rgba(255,255,255,.85)"; ctx.font = "bold 14px sans-serif"; ctx.textAlign = "center";
        ctx.fillText("16:9 source", x + w / 2, y + h / 2 + 5);
      }
    };
    if (src === state.thumb && src) sh = sw * 9 / 16;
    const framing = radio("framing");
    if (framing === "crop") {
      const s = Math.max(W / sw, H / sh), w = sw * s, h = sh * s;
      const pos = parseFloat($("#crop-pos").value);
      draw(-(w - W) * pos, -(h - H) / 2, w, h);
    } else {
      const s = Math.min(W / sw, H / sh), w = sw * s, h = sh * s;
      if (framing === "blur") {
        const bs = Math.max(W / sw, H / sh);
        ctx.save(); ctx.filter = "blur(10px) brightness(0.85) saturate(1.15)";
        draw(-(sw * bs - W) / 2, -(sh * bs - H) / 2, sw * bs, sh * bs);
        ctx.restore();
      }
      draw((W - w) / 2, (H - h) / 2, w, h);
    }
  }
  (function loop() {
    if (state.source?.type === "file" && !video.paused) drawPreview();
    requestAnimationFrame(loop);
  })();
  video.addEventListener("loadeddata", drawPreview);
  video.addEventListener("seeked", drawPreview);
  drawPreview();

  // ------------------------------------------------------------- render
  $("#render-btn").addEventListener("click", async () => {
    const body = {
      start: $("#start").value, end: $("#end").value,
      platforms: selectedPlatforms(), quality: radio("quality"), framing: radio("framing"),
      crop_position: parseFloat($("#crop-pos").value), preset: $("#preset").value,
      name: state.source.name,
    };
    if (state.source.type === "file") body.upload_id = state.source.uploadId; else body.url = state.source.url;

    const out = $("#step-output");
    out.classList.remove("hidden");
    $("#job-progress").classList.remove("error", "hidden");
    $("#job-warnings").innerHTML = "";
    $("#outputs").innerHTML = "";
    setProgress(0, "Starting…");
    $("#cancel-btn").classList.remove("hidden");
    out.scrollIntoView({ behavior: "smooth", block: "start" });

    const res = await fetch("/api/jobs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return showError(data.detail || "Couldn't start the render.");
    state.job = { id: data.id, status: "running" };
    updateReady();
    poll();
  });

  $("#cancel-btn").addEventListener("click", () => state.job && fetch(`/api/jobs/${state.job.id}/cancel`, { method: "POST" }));

  function setProgress(frac, msg) {
    $("#job-progress .bar i").style.width = `${Math.round(frac * 100)}%`;
    $("#job-message").textContent = msg;
  }
  function showError(msg) {
    $("#job-progress").classList.add("error");
    setProgress(1, msg);
    $("#cancel-btn").classList.add("hidden");
    if (state.job) state.job.status = "error";
    updateReady();
  }

  async function poll() {
    clearTimeout(state.pollTimer);
    const res = await fetch(`/api/jobs/${state.job.id}`).catch(() => null);
    if (!res?.ok) return showError("Lost contact with ClipShift. Is it still running?");
    const job = await res.json();
    setProgress(job.progress, job.message);
    $("#job-warnings").innerHTML = job.warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
    if (job.status === "error") return showError(job.message);
    if (job.status === "done") {
      state.job.status = "done";
      $("#cancel-btn").classList.add("hidden");
      renderOutputs(job.outputs);
      updateReady();
      return;
    }
    state.pollTimer = setTimeout(poll, 800);
  }

  function renderOutputs(outputs) {
    const tpl = $("#output-tpl");
    $("#outputs").innerHTML = "";
    for (const o of outputs) {
      const node = tpl.content.cloneNode(true);
      $("video", node).src = o.url;
      $("h3", node).textContent = o.label;
      $(".meta", node).textContent = `${o.width}×${o.height} · ${o.fps} fps · ${short(o.duration)} · ${bytes(o.bytes)}`;
      $(".warnings", node).innerHTML = o.warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
      const a = $("a", node);
      a.href = o.url;
      a.setAttribute("download", o.file);
      a.textContent = `Download for ${o.label}`;
      $("#outputs").append(node);
    }
  }

  function escapeHtml(s) { return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]); }

  updateReady();
})();
