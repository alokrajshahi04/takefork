// Deliberately static: no Gemini client, API calls, analytics or uploads.
(() => {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const all = (s) => [...document.querySelectorAll(s)];
  const a = $('#a'), b = $('#b'), player = $('.player'), slider = $('#slider');
  const segments = [
    { video: a, clock: $('#clock-a'), label: 'A / Failed', anchor: 5, source: 8 },
    { video: b, clock: $('#clock-b'), label: 'B / Worked', anchor: 8, source: 26 }
  ];
  let mode = 'both', seconds = 2, run = 0, playing = false, playedToDifference = false;
  let monitor = 0, started = false;
  const active = () => mode === 'both' ? segments : [segments[mode === 'demo' ? 1 : 0]];
  const message = (s) => { $('#status').textContent = s; };
  const clock = (t) => '00:' + String(Math.floor(t + .0001)).padStart(2,'0');
  const limit = (s) => Math.min(+slider.max, Math.max(+slider.min, s));
  function display(s) {
    seconds = limit(s);
    slider.value = seconds;
    $('#offset').textContent = (seconds > 0 ? '+' : '') + seconds.toFixed(1) + 's';
    const text = Math.abs(seconds).toFixed(2) + ' seconds ' + (seconds < 0 ? 'before' : 'after') + ' submit';
    slider.setAttribute('aria-valuetext', Math.abs(seconds) < .01 ? 'Submit action' : text);
    for (const part of active()) part.clock.textContent = clock(part.source + seconds);
  }
  function controls(play) {
    playing = play;
    $('#play').setAttribute('aria-label', play ? 'Pause' : 'Play');
    $('#play-icon').setAttribute('d', play ? 'M5 4H10V20H5Z M14 4H19V20H14Z' : 'M6 3L21 12L6 21Z');
  }
  function stop() {
    run++;
    cancelAnimationFrame(monitor);
    segments.forEach(({video}) => video.pause());
    controls(false);
  }
  function waitFor(video, event, timeout = 9000) {
    return new Promise((resolve, reject) => {
      let timer;
      function clear() {
        clearTimeout(timer);
        video.removeEventListener(event, ready);
        video.removeEventListener('error', fail);
      }
      function ready() { clear(); resolve(); }
      function fail() { clear(); reject(new Error('Clip not available')); }
      timer = setTimeout(fail, timeout);
      video.addEventListener(event, ready, { once:true });
      video.addEventListener('error', fail, { once:true });
    });
  }
  // Fetch these two tiny, same-origin MP4s on demand. Blobs stay seekable even
  // on hosts (including python -m http.server) that ignore Range requests.
  async function clipURL(part) {
    const path = part.video.dataset.src;
    if (location.protocol === 'file:') return path;
    if (!part.blob) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 15000);
      part.blob = fetch(path, {mode:'same-origin', signal:controller.signal})
        .then(response => {
          if (!response.ok || +response.headers.get('content-length') > 1024 * 1024) {
            throw new Error('Invalid demo response');
          }
          return response.blob();
        })
        .then(blob => {
          if (!blob.size || blob.size > 1024 * 1024) throw new Error('Invalid demo size');
          return URL.createObjectURL(new Blob([blob], {type:'video/mp4'}));
        })
        .catch(error => { part.blob = null; throw error; })
        .finally(() => clearTimeout(timeout));
    }
    return part.blob;
  }
  async function seek(part, target, id) {
    const v = part.video;
    if (!v.hasAttribute('src') || v.error) {
      const url = await clipURL(part);
      if (id !== run) return;
      const metadata = waitFor(v,'loadedmetadata');
      v.src = url;
      v.load();
      await metadata;
    } else if (v.readyState < 1) await waitFor(v, 'loadedmetadata');
    if (id !== run) return;
    const time = Math.min(part.anchor + target, v.duration - .0001);
    if (Math.abs(v.currentTime - time) > .0001 || v.readyState < 2 || v.seeking) {
      const complete = waitFor(v,'seeked');
      v.currentTime = time;
      await complete;
    }
  }
  function unavailable() {
    stop();
    for (const { video } of segments) {
      video.removeAttribute('src');
      video.load();
    }
    setMode('both');
    display(2);
    message('Couldn’t play the sample. Posters and transcript remain available.');
    $('#read').hidden = false;
    $('#read').textContent = 'Read transcript';
  }
  function setMode(next) {
    mode = next;
    player.dataset.mode = next;
    $('.strip').dataset.mode = next;
    all('[data-mode][aria-pressed]').forEach(btn => btn.setAttribute('aria-pressed', String(btn.dataset.mode === next)));
    $('#restore').hidden = next !== 'demo';
    $('#read').hidden = next !== 'bug';
    $('#read').textContent = 'Read sample report';
    slider.min = next === 'demo' ? -8 : -5;
    slider.max = next === 'demo' ? 6 : 5;
  }
  function visible() {
    const rect = $('#proof').getBoundingClientRect();
    if (rect.top < 0 || rect.bottom > window.innerHeight + 1) $('#proof').scrollIntoView({block:'center'});
  }
  function explain(s) {
    if (mode === 'demo') return 'B · 00:18–00:32';
    if (mode === 'bug') return 'A · 00:03–00:13';
    return s >= 2 ? 'A couldn’t join. B is on the list.' : 'Aligned by the same submit action.';
  }
  function tick(id) {
    if (id !== run || !playing) return;
    const [first, second] = active();
    const t = first.video.currentTime - first.anchor;
    if (mode === 'both' && !playedToDifference && t >= 2) {
      playedToDifference = true;
      $('#compare span').textContent = 'Replay both';
      playAt(2, false);
      return;
    }
    if (t >= +slider.max - .001 || active().some(x => x.video.ended)) {
      stop();
      display(+slider.max);
      message('End of the selected footage.');
      return;
    }
    if (second && Math.abs(t - (second.video.currentTime - second.anchor)) > .1) {
      second.video.currentTime = second.anchor + t;
    }
    display(t);
    monitor = requestAnimationFrame(() => tick(id));
  }
  async function playAt(s, autoplay = true) {
    stop();
    const id = run, target = limit(s), parts = active();
    display(target);
    const delay = setTimeout(() => { if (id === run) message('Loading staged clips…'); }, 250);
    try {
      await Promise.all(parts.map(p => seek(p,target,id)));
      if (id !== run) return;
      started = true;
      message(explain(target));
      if (autoplay) {
        await Promise.all(parts.map(p => p.video.play()));
        if (id !== run) return;
        controls(true);
        monitor = requestAnimationFrame(() => tick(id));
      }
    } catch (err) {
      if (id === run) unavailable();
    } finally { clearTimeout(delay); }
  }
  function switchMode(next, autoplay = true) {
    stop();
    setMode(next);
    playedToDifference = false;
    visible();
    playAt(next === 'both' ? -1 : +slider.min, autoplay);
  }
  $('#compare').addEventListener('click', () => switchMode('both'));
  $('#restore').addEventListener('click', () => {
    switchMode('both');
    $('#play').focus({preventScroll:true});
  });
  all('[data-mode][aria-pressed]').forEach(btn => btn.addEventListener('click', () => switchMode(btn.dataset.mode)));
  all('[data-watch]').forEach(btn => btn.addEventListener('click', () => switchMode(btn.dataset.watch)));
  slider.addEventListener('input', () => {
    const t = +slider.value;
    playedToDifference = t >= 2;
    playAt(t, false);
  });
  $('#play').addEventListener('click', () => {
    if (playing) stop();
    else if (!started || seconds >= +slider.max - .01) switchMode(mode);
    else playAt(seconds);
  });
  for (const part of segments) {
    part.video.addEventListener('waiting', () => {
      if (!playing || !active().includes(part)) return;
      const pos = seconds;
      stop();
      const id = run;
      message('Buffering staged footage…');
      waitFor(part.video, 'canplay').then(() => {
        if (id === run) playAt(pos);
      }).catch(() => { if (id === run) unavailable(); });
    });
  }
  $('#read').addEventListener('click', () => { $('#report').open = true; });
  $('#show-error').addEventListener('click', (event) => {
    event.preventDefault();
    setMode('both');
    playedToDifference = true;
    playAt(2, false);
    visible();
    $('#play').focus({preventScroll:true});
  });
  $('#inspect').addEventListener('click', () => {
    stop();
    const box = $('#captures');
    box.replaceChildren();
    for (const {video, clock, label} of active()) {
      const title = document.createElement('p');
      title.textContent = label + ' · ' + clock.textContent;
      box.appendChild(title);
      if (video.readyState >= 2) {
        const canvas = document.createElement('canvas');
        canvas.width = video.videoWidth; canvas.height = video.videoHeight;
        canvas.getContext('2d').drawImage(video,0,0);
        canvas.setAttribute('role','img');
        canvas.setAttribute('aria-label',title.textContent + ' · full video frame');
        box.appendChild(canvas);
      } else {
        const poster = new Image();
        poster.src = video.poster; poster.alt = video.getAttribute('aria-label');
        box.appendChild(poster);
      }
    }
    $('#frames').showModal();
  });
  $('#close').addEventListener('click', () => $('#frames').close());
  function platform(name) {
    $('#unix').hidden = name !== 'unix';
    $('#win').hidden = name !== 'win';
    all('[data-install]').forEach(btn => btn.setAttribute('aria-pressed',String(btn.dataset.install === name)));
  }
  all('[data-install]').forEach(btn => btn.addEventListener('click', () => platform(btn.dataset.install)));
  all('[data-copy]').forEach(btn => btn.addEventListener('click', async () => {
    const code = document.getElementById(btn.dataset.copy);
    try {
      await navigator.clipboard.writeText(code.textContent);
      btn.textContent = 'Copied';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
      btn.textContent = 'Select & copy';
    }
    setTimeout(() => { btn.textContent = 'Copy'; },2200);
  }));
  if (location.hash === '#report') $('#report').open = true;
  platform('unix');
  document.documentElement.classList.add('js');
})();
