"""Custom HTML5 video player for the dashboard's "Project video" view.

The browser's default <video> controls are replaced with a styled control
bar: play/pause, 10-second skip, a seekable progress bar with hover time,
volume, playback speed, picture-in-picture, fullscreen and keyboard
shortcuts. The video file is read from ``dashboard/Assets`` and embedded in
the component as base64, then turned into a Blob URL in the browser so
seeking works without a separate static-file server.
"""

from __future__ import annotations

import base64
from pathlib import Path

import streamlit as st

ASSETS_DIR = Path(__file__).resolve().parent / "Assets"
PROJECT_VIDEO = ASSETS_DIR / "resilient_ai_adapter_sound.mp4"
PLAYER_HEIGHT_PX = 620


@st.cache_data(show_spinner=False, max_entries=2)
def _encode_video(path: str, modified: float) -> str:
    """Base64-encode the video once; ``modified`` refreshes the cache on edit."""
    return base64.b64encode(Path(path).read_bytes()).decode("ascii")


def render_video_player(
    video: Path = PROJECT_VIDEO,
    *,
    title: str,
    subtitle: str = "",
    height: int = PLAYER_HEIGHT_PX,
) -> bool:
    """Render the custom player. Returns False when the file is missing."""
    if not video.is_file():
        return False
    payload = _encode_video(str(video), video.stat().st_mtime)
    html = (
        _PLAYER_TEMPLATE.replace("__TITLE__", _escape(title))
        .replace("__SUBTITLE__", _escape(subtitle))
        .replace("__VIDEO_B64__", payload)
    )
    # The template is this project's own player; only escaped titles are
    # substituted into it, so it is trusted HTML.
    st.iframe(html, height=height)
    return True


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# The template uses __PLACEHOLDERS__ instead of str.format so the CSS and
# JavaScript braces need no escaping.
_PLAYER_TEMPLATE = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  :root {
    --accent: #ff4b4b;          /* Streamlit red, so the player matches the app */
    --accent-soft: rgba(255, 75, 75, .35);
    --bar-bg: rgba(255, 255, 255, .22);
    --text: #f5f6f8;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; height: 100%; background: transparent;
    font-family: "Source Sans Pro", "Segoe UI", system-ui, sans-serif;
    -webkit-font-smoothing: antialiased;
  }

  /* ---------- Player shell ---------- */
  .player {
    position: relative; width: 100%; height: 100%;
    background: #0b0d12; border-radius: 14px; overflow: hidden;
    box-shadow: 0 10px 30px rgba(0, 0, 0, .25);
    outline: none; user-select: none;
  }
  .player:focus-visible { box-shadow: 0 0 0 3px var(--accent-soft); }
  .player.hide-ui { cursor: none; }
  video {
    width: 100%; height: 100%; display: block;
    object-fit: contain; background: #000;
  }

  /* ---------- Title strip (top) ---------- */
  .top {
    position: absolute; inset: 0 0 auto 0; padding: 16px 20px 40px;
    background: linear-gradient(rgba(0,0,0,.70), transparent);
    color: var(--text); transition: opacity .25s ease; pointer-events: none;
  }
  .top h3 { margin: 0; font-size: 17px; font-weight: 600; letter-spacing: .2px; }
  .top p  { margin: 4px 0 0; font-size: 13px; opacity: .75; }

  /* ---------- Big centre button ---------- */
  .center {
    position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%);
    width: 84px; height: 84px; border-radius: 50%; border: none;
    background: rgba(255, 75, 75, .92); color: #fff; cursor: pointer;
    display: grid; place-items: center;
    box-shadow: 0 8px 28px rgba(255, 75, 75, .45);
    transition: transform .18s ease, opacity .25s ease;
  }
  .center:hover { transform: translate(-50%, -50%) scale(1.08); }
  .center svg { width: 38px; height: 38px; }
  .player.playing .center { opacity: 0; pointer-events: none; }

  /* ---------- Loading spinner ---------- */
  .spinner {
    position: absolute; top: 50%; left: 50%; width: 54px; height: 54px;
    margin: -27px 0 0 -27px; border-radius: 50%;
    border: 4px solid rgba(255,255,255,.2); border-top-color: var(--accent);
    animation: spin .8s linear infinite; display: none;
  }
  .player.loading .spinner { display: block; }
  @keyframes spin { to { transform: rotate(360deg); } }

  /* ---------- Action flash ("+10s", "1.5x", ...) ---------- */
  .flash {
    position: absolute; top: 22%; left: 50%; transform: translateX(-50%);
    padding: 8px 16px; border-radius: 999px; background: rgba(0,0,0,.65);
    color: #fff; font-size: 15px; font-weight: 600;
    opacity: 0; transition: opacity .2s ease; pointer-events: none;
  }
  .flash.show { opacity: 1; }

  /* ---------- Bottom control bar ---------- */
  .controls {
    position: absolute; inset: auto 0 0 0; padding: 34px 16px 12px;
    background: linear-gradient(transparent, rgba(0,0,0,.82));
    color: var(--text); transition: opacity .25s ease, transform .25s ease;
  }
  .player.hide-ui .controls { opacity: 0; transform: translateY(8px); pointer-events: none; }
  .player.hide-ui .top { opacity: 0; }

  /* Progress bar */
  .progress {
    position: relative; height: 18px; display: flex; align-items: center;
    cursor: pointer; margin-bottom: 6px;
  }
  .track {
    position: relative; width: 100%; height: 5px; border-radius: 99px;
    background: var(--bar-bg); transition: height .15s ease;
  }
  .progress:hover .track { height: 8px; }
  .buffered, .played {
    position: absolute; inset: 0 auto 0 0; width: 0; border-radius: 99px;
  }
  .buffered { background: rgba(255,255,255,.35); }
  .played   { background: var(--accent); }
  .thumb {
    position: absolute; top: 50%; left: 0; width: 15px; height: 15px;
    margin: -7.5px 0 0 -7.5px; border-radius: 50%; background: #fff;
    box-shadow: 0 0 0 4px var(--accent-soft);
    transform: scale(0); transition: transform .15s ease;
  }
  .progress:hover .thumb, .progress.dragging .thumb { transform: scale(1); }
  .hover-time {
    position: absolute; bottom: 22px; padding: 3px 8px; border-radius: 6px;
    background: rgba(0,0,0,.85); font-size: 12px; font-variant-numeric: tabular-nums;
    transform: translateX(-50%); opacity: 0; transition: opacity .12s ease;
    pointer-events: none; white-space: nowrap;
  }
  .progress:hover .hover-time { opacity: 1; }

  /* Button row */
  .row { display: flex; align-items: center; gap: 4px; }
  .spacer { flex: 1; }
  .btn {
    width: 40px; height: 40px; border: none; border-radius: 10px;
    background: transparent; color: var(--text); cursor: pointer;
    display: grid; place-items: center; transition: background .15s ease;
  }
  .btn:hover { background: rgba(255,255,255,.14); }
  .btn:focus-visible { outline: 2px solid var(--accent); }
  .btn svg { width: 22px; height: 22px; }
  .btn.skip svg { width: 27px; height: 27px; }
  .time {
    margin: 0 10px; font-size: 13.5px; font-variant-numeric: tabular-nums;
    opacity: .92; white-space: nowrap;
  }

  /* Volume: slider slides out on hover */
  .volume { display: flex; align-items: center; }
  .volume input {
    width: 0; opacity: 0; transition: width .2s ease, opacity .2s ease;
    -webkit-appearance: none; appearance: none; height: 5px; border-radius: 99px;
    background: linear-gradient(to right, #fff var(--vol, 100%), var(--bar-bg) var(--vol, 100%));
    cursor: pointer; margin: 0;
  }
  .volume:hover input, .volume input:focus { width: 84px; opacity: 1; margin: 0 8px 0 2px; }
  .volume input::-webkit-slider-thumb {
    -webkit-appearance: none; width: 13px; height: 13px; border-radius: 50%; background: #fff;
  }
  .volume input::-moz-range-thumb {
    width: 13px; height: 13px; border: none; border-radius: 50%; background: #fff;
  }

  /* Speed menu */
  .speed { position: relative; }
  .speed .btn { width: auto; padding: 0 10px; font-size: 13.5px; font-weight: 600; }
  .menu {
    position: absolute; bottom: 46px; right: 0; min-width: 110px; padding: 6px;
    border-radius: 10px; background: rgba(20,22,28,.96);
    box-shadow: 0 8px 24px rgba(0,0,0,.4); display: none;
  }
  .menu.open { display: block; }
  .menu button {
    display: block; width: 100%; padding: 7px 10px; border: none; border-radius: 7px;
    background: transparent; color: var(--text); font-size: 13.5px; text-align: left;
    cursor: pointer;
  }
  .menu button:hover { background: rgba(255,255,255,.12); }
  .menu button.active { color: var(--accent); font-weight: 700; }
</style>
</head>
<body>
<div class="player" id="player" tabindex="0" aria-label="Video player">
  <video id="video" preload="auto" playsinline></video>

  <div class="top">
    <h3>__TITLE__</h3>
    <p>__SUBTITLE__</p>
  </div>

  <div class="spinner"></div>
  <div class="flash" id="flash"></div>

  <button class="center" id="center" aria-label="Play">
    <svg viewBox="0 0 24 24" fill="currentColor" id="centerIcon"><path d="M8 5.5v13l11-6.5z"/></svg>
  </button>

  <div class="controls" id="controls">
    <div class="progress" id="progress" role="slider" aria-label="Seek"
         aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
      <div class="track">
        <div class="buffered" id="buffered"></div>
        <div class="played" id="played"></div>
        <div class="thumb" id="thumb"></div>
      </div>
      <div class="hover-time" id="hoverTime">0:00</div>
    </div>

    <div class="row">
      <button class="btn" id="playBtn" title="Play (Space)" aria-label="Play"></button>
      <button class="btn skip" id="backBtn" title="Back 10 seconds" aria-label="Back 10 seconds">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 12a8.5 8.5 0 1 0 2.8-6.3"/><path d="M3.5 4.2v4.6h4.6"/><text x="12.6" y="15.2" font-size="6.4" font-weight="700" text-anchor="middle" fill="currentColor" stroke="none" font-family="Segoe UI, sans-serif">10</text></svg>
      </button>
      <button class="btn skip" id="fwdBtn" title="Forward 10 seconds" aria-label="Forward 10 seconds">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M20.5 12a8.5 8.5 0 1 1-2.8-6.3"/><path d="M20.5 4.2v4.6h-4.6"/><text x="11.4" y="15.2" font-size="6.4" font-weight="700" text-anchor="middle" fill="currentColor" stroke="none" font-family="Segoe UI, sans-serif">10</text></svg>
      </button>
      <div class="volume">
        <button class="btn" id="muteBtn" title="Mute (M)" aria-label="Mute"></button>
        <input type="range" id="volume" min="0" max="1" step="0.05" value="1" aria-label="Volume">
      </div>
      <span class="time" id="time">0:00 / 0:00</span>
      <div class="spacer"></div>
      <div class="speed">
        <button class="btn" id="speedBtn" title="Playback speed" aria-label="Playback speed">1x</button>
        <div class="menu" id="speedMenu"></div>
      </div>
      <button class="btn" id="pipBtn" title="Picture in picture" aria-label="Picture in picture">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><rect x="2.5" y="4.5" width="19" height="15" rx="2"/><rect x="12" y="11" width="7" height="6" rx="1" fill="currentColor"/></svg>
      </button>
      <button class="btn" id="fsBtn" title="Fullscreen (F)" aria-label="Fullscreen"></button>
    </div>
  </div>
</div>

<script>
(function () {
  // ---------- Load the embedded video as a Blob URL (enables smooth seeking) ----------
  const b64 = "__VIDEO_B64__";
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const video = document.getElementById("video");
  video.src = URL.createObjectURL(new Blob([bytes], { type: "video/mp4" }));

  const $ = id => document.getElementById(id);
  const player = $("player"), center = $("center"), progress = $("progress");
  const played = $("played"), buffered = $("buffered"), thumb = $("thumb");
  const hoverTime = $("hoverTime"), timeLabel = $("time"), flash = $("flash");
  const playBtn = $("playBtn"), muteBtn = $("muteBtn"), volume = $("volume");
  const speedBtn = $("speedBtn"), speedMenu = $("speedMenu");
  const fsBtn = $("fsBtn"), pipBtn = $("pipBtn");

  // ---------- Icons ----------
  const ICON = {
    play:   '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.5v13l11-6.5z"/></svg>',
    pause:  '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>',
    replay: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg>',
    volHigh:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4z" fill="currentColor"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/></svg>',
    volLow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4z" fill="currentColor"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/></svg>',
    muted:  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4z" fill="currentColor"/><path d="m16 9 5 6M21 9l-5 6"/></svg>',
    fsOpen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>',
    fsExit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/></svg>'
  };

  const fmt = s => {
    if (!isFinite(s)) s = 0;
    const m = Math.floor(s / 60), sec = Math.floor(s % 60);
    return m + ":" + String(sec).padStart(2, "0");
  };

  // ---------- Short on-screen message after an action ----------
  let flashTimer;
  function showFlash(text) {
    flash.textContent = text;
    flash.classList.add("show");
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => flash.classList.remove("show"), 700);
  }

  // ---------- Play / pause ----------
  function togglePlay() {
    if (video.paused || video.ended) video.play(); else video.pause();
  }
  function syncPlayState() {
    const playing = !video.paused && !video.ended;
    player.classList.toggle("playing", playing);
    playBtn.innerHTML = playing ? ICON.pause : (video.ended ? ICON.replay : ICON.play);
    playBtn.title = playing ? "Pause (Space)" : "Play (Space)";
    center.innerHTML = video.ended ? ICON.replay : ICON.play;
    center.setAttribute("aria-label", video.ended ? "Replay" : "Play");
    if (!playing) showUi();
  }
  ["play", "pause", "ended"].forEach(e => video.addEventListener(e, syncPlayState));
  center.addEventListener("click", togglePlay);
  playBtn.addEventListener("click", togglePlay);
  video.addEventListener("click", togglePlay);
  video.addEventListener("dblclick", toggleFullscreen);

  // ---------- Loading spinner ----------
  video.addEventListener("waiting", () => player.classList.add("loading"));
  ["playing", "canplay", "seeked"].forEach(e =>
    video.addEventListener(e, () => player.classList.remove("loading")));

  // ---------- Skip ----------
  function skip(seconds) {
    video.currentTime = Math.min(Math.max(video.currentTime + seconds, 0), video.duration || 0);
    showFlash((seconds > 0 ? "+" : "") + seconds + "s");
  }
  $("backBtn").addEventListener("click", () => skip(-10));
  $("fwdBtn").addEventListener("click", () => skip(10));

  // ---------- Time + progress ----------
  function renderProgress() {
    const pct = video.duration ? (video.currentTime / video.duration) * 100 : 0;
    played.style.width = pct + "%";
    thumb.style.left = pct + "%";
    progress.setAttribute("aria-valuenow", Math.round(pct));
    timeLabel.textContent = fmt(video.currentTime) + " / " + fmt(video.duration);
  }
  ["timeupdate", "loadedmetadata", "seeking"].forEach(e =>
    video.addEventListener(e, renderProgress));
  video.addEventListener("progress", () => {
    if (video.buffered.length && video.duration) {
      const end = video.buffered.end(video.buffered.length - 1);
      buffered.style.width = (end / video.duration) * 100 + "%";
    }
  });

  // ---------- Seeking: click, drag, and hover preview time ----------
  const ratioAt = x => {
    const r = progress.getBoundingClientRect();
    return Math.min(Math.max((x - r.left) / r.width, 0), 1);
  };
  let dragging = false;
  function seekTo(x) {
    if (!video.duration) return;
    video.currentTime = ratioAt(x) * video.duration;
    renderProgress();
  }
  progress.addEventListener("pointerdown", e => {
    dragging = true;
    progress.classList.add("dragging");
    progress.setPointerCapture(e.pointerId);
    seekTo(e.clientX);
  });
  progress.addEventListener("pointermove", e => {
    const ratio = ratioAt(e.clientX);
    hoverTime.style.left = ratio * 100 + "%";
    hoverTime.textContent = fmt(ratio * (video.duration || 0));
    if (dragging) seekTo(e.clientX);
  });
  progress.addEventListener("pointerup", () => {
    dragging = false;
    progress.classList.remove("dragging");
  });

  // ---------- Volume ----------
  function syncVolume() {
    const level = video.muted ? 0 : video.volume;
    volume.value = level;
    volume.style.setProperty("--vol", level * 100 + "%");
    muteBtn.innerHTML = level === 0 ? ICON.muted : (level < 0.5 ? ICON.volLow : ICON.volHigh);
    muteBtn.title = level === 0 ? "Unmute (M)" : "Mute (M)";
  }
  volume.addEventListener("input", () => {
    video.volume = parseFloat(volume.value);
    video.muted = video.volume === 0;
  });
  muteBtn.addEventListener("click", () => {
    if (video.muted && video.volume === 0) video.volume = 0.6;
    video.muted = !video.muted;
  });
  video.addEventListener("volumechange", syncVolume);

  // ---------- Playback speed ----------
  const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2];
  function buildSpeedMenu() {
    speedMenu.innerHTML = "";
    SPEEDS.forEach(rate => {
      const b = document.createElement("button");
      b.textContent = rate === 1 ? "Normal" : rate + "x";
      b.className = rate === video.playbackRate ? "active" : "";
      b.addEventListener("click", ev => {
        ev.stopPropagation();
        video.playbackRate = rate;
        speedBtn.textContent = rate + "x";
        speedMenu.classList.remove("open");
        showFlash(rate === 1 ? "Normal speed" : rate + "x speed");
        buildSpeedMenu();
      });
      speedMenu.appendChild(b);
    });
  }
  speedBtn.addEventListener("click", ev => {
    ev.stopPropagation();
    speedMenu.classList.toggle("open");
  });
  document.addEventListener("click", () => speedMenu.classList.remove("open"));

  // ---------- Picture in picture ----------
  if (!document.pictureInPictureEnabled) pipBtn.style.display = "none";
  pipBtn.addEventListener("click", async () => {
    try {
      if (document.pictureInPictureElement) await document.exitPictureInPicture();
      else await video.requestPictureInPicture();
    } catch (err) { pipBtn.style.display = "none"; }
  });

  // ---------- Fullscreen ----------
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (player.requestFullscreen) player.requestFullscreen().catch(() => {});
  }
  if (!document.fullscreenEnabled) fsBtn.style.display = "none";
  fsBtn.addEventListener("click", toggleFullscreen);
  document.addEventListener("fullscreenchange", () => {
    fsBtn.innerHTML = document.fullscreenElement ? ICON.fsExit : ICON.fsOpen;
    fsBtn.title = document.fullscreenElement ? "Exit fullscreen (F)" : "Fullscreen (F)";
  });

  // ---------- Auto-hide controls while playing ----------
  let idleTimer;
  function showUi() {
    player.classList.remove("hide-ui");
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (!video.paused && !dragging && !speedMenu.classList.contains("open")) {
        player.classList.add("hide-ui");
      }
    }, 2500);
  }
  player.addEventListener("mousemove", showUi);
  player.addEventListener("mouseleave", () => { if (!video.paused) player.classList.add("hide-ui"); });

  // ---------- Keyboard shortcuts (click the player first) ----------
  player.addEventListener("keydown", e => {
    const key = e.key.toLowerCase();
    if (key === " " || key === "k") togglePlay();
    else if (key === "arrowleft" || key === "j") skip(-5);
    else if (key === "arrowright" || key === "l") skip(5);
    else if (key === "arrowup") { video.muted = false; video.volume = Math.min(video.volume + 0.1, 1); showFlash("Volume " + Math.round(video.volume * 100) + "%"); }
    else if (key === "arrowdown") { video.volume = Math.max(video.volume - 0.1, 0); showFlash("Volume " + Math.round(video.volume * 100) + "%"); }
    else if (key === "m") video.muted = !video.muted;
    else if (key === "f") toggleFullscreen();
    else if (/^[0-9]$/.test(key) && video.duration) video.currentTime = video.duration * (parseInt(key, 10) / 10);
    else return;
    e.preventDefault();
    showUi();
  });
  player.addEventListener("pointerdown", () => player.focus({ preventScroll: true }));

  // ---------- Initial state ----------
  playBtn.innerHTML = ICON.play;
  fsBtn.innerHTML = ICON.fsOpen;
  buildSpeedMenu();
  syncVolume();
  renderProgress();
})();
</script>
</body>
</html>
"""
