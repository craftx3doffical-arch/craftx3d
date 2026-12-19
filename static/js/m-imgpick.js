/* Seller Hub image picker: add several images, preview, reorder, pick the cover, remove.
   Markup:
     <div class="ip" data-imgpick data-max="12" data-start="0">
       <input type="file" name="images" multiple accept="image/*" class="ip-input">
       ... the script builds the drop zone and thumbnails ...
     </div>
   The chosen files are kept in the real <input>, in order, so a normal form
   submit and new FormData(form) both send them. The first file is the cover.
   data-start = images already saved (they come first, so new ones follow them). */
(function () {
  var MAX_MB = 8;
  var TYPES = /^image\/(jpeg|png|webp|gif|heic|heif)$/i;
  var EXT = /\.(jpe?g|png|webp|gif|heic|heif)$/i;

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function size(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }

  function ImgPick(root) {
    var input = root.querySelector('input[type=file]');
    var max = parseInt(root.dataset.max || '12', 10);
    var start = parseInt(root.dataset.start || '0', 10);
    var files = [], urls = [], dragFrom = null;

    input.classList.add('ip-input');
    var drop = el('label', 'ip-drop'); drop.htmlFor = input.id || (input.id = 'ip' + Math.random().toString(36).slice(2, 8));
    drop.innerHTML = '<span class="ip-drop-ico" aria-hidden="true"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg></span>';
    var dt = el('span', 'ip-drop-t');
    dt.appendChild(el('b', null, 'Drag images here or '));
    dt.querySelector('b').appendChild(el('u', null, 'browse'));
    dt.appendChild(el('small', null, 'JPG, PNG or WEBP · up to ' + MAX_MB + ' MB each · up to ' + max + ' images'));
    drop.appendChild(dt);
    var grid = el('ul', 'ip-grid'); grid.setAttribute('aria-label', 'Chosen images');
    var foot = el('div', 'ip-foot');
    var count = el('span', 'ip-count');
    var clear = el('button', 'ip-clear', 'Remove all'); clear.type = 'button';
    foot.appendChild(count); foot.appendChild(clear);
    var err = el('p', 'ip-err'); err.setAttribute('role', 'alert'); err.hidden = true;
    root.appendChild(drop); root.appendChild(err); root.appendChild(grid); root.appendChild(foot);

    function sync() {
      try { var d = new DataTransfer(); files.forEach(function (f) { d.items.add(f); }); input.files = d.files; } catch (e) { /* very old browser: input keeps the last pick */ }
      render();
      root.dispatchEvent(new CustomEvent('ip:change', { detail: { files: files.slice() } }));
    }
    function warn(msgs) { err.textContent = msgs.join(' '); err.hidden = !msgs.length; }

    function add(list) {
      var bad = [], room = max - start - files.length;
      [].forEach.call(list, function (f) {
        if (!(TYPES.test(f.type) || EXT.test(f.name))) { bad.push('“' + f.name + '” isn\'t an image.'); return; }
        if (f.size > MAX_MB * 1048576) { bad.push('“' + f.name + '” is ' + size(f.size) + ' — the limit is ' + MAX_MB + ' MB.'); return; }
        if (files.some(function (g) { return g.name === f.name && g.size === f.size; })) return;   // same file twice
        if (room <= 0) { if (bad.indexOf('max') < 0) bad.push('max'); return; }
        files.push(f); urls.push(URL.createObjectURL(f)); room--;
      });
      var i = bad.indexOf('max'); if (i >= 0) bad[i] = 'Only ' + max + ' images are allowed' + (start ? ' (' + start + ' already saved)' : '') + '.';
      warn(bad); sync();
    }
    function move(from, to) {
      if (to < 0 || to >= files.length || from === to) return;
      files.splice(to, 0, files.splice(from, 1)[0]); urls.splice(to, 0, urls.splice(from, 1)[0]); sync();
      var b = grid.children[to] && grid.children[to].querySelector('.ip-t-img'); if (b) b.focus();
    }
    function remove(i) { URL.revokeObjectURL(urls[i]); files.splice(i, 1); urls.splice(i, 1); warn([]); sync(); }

    function render() {
      grid.textContent = '';
      files.forEach(function (f, i) {
        var li = el('li', 'ip-t' + (i === 0 && !start ? ' ip-cover' : '')); li.draggable = true; li.dataset.i = i;
        var box = el('button', 'ip-t-img'); box.type = 'button';
        box.setAttribute('aria-label', 'Image ' + (start + i + 1) + ': ' + f.name + '. Use the left and right arrow keys to move it.');
        var img = el('img'); img.src = urls[i]; img.alt = ''; box.appendChild(img);
        li.appendChild(box);
        li.appendChild(el('span', 'ip-t-badge', i === 0 && !start ? 'Cover' : String(start + i + 1)));
        var x = el('button', 'ip-t-x', '✕'); x.type = 'button'; x.title = 'Remove'; x.setAttribute('aria-label', 'Remove ' + f.name);
        x.addEventListener('click', function () { remove(i); }); li.appendChild(x);
        var bar = el('div', 'ip-t-bar');
        var l = el('button', null, '‹'); l.type = 'button'; l.title = 'Move earlier'; l.setAttribute('aria-label', 'Move earlier'); l.disabled = i === 0;
        l.addEventListener('click', function () { move(i, i - 1); });
        var c = el('button', 'ip-t-cov', i === 0 && !start ? '★ Cover' : (start ? 'Move first' : 'Set cover')); c.type = 'button'; c.disabled = i === 0;
        c.addEventListener('click', function () { move(i, 0); });
        var r = el('button', null, '›'); r.type = 'button'; r.title = 'Move later'; r.setAttribute('aria-label', 'Move later'); r.disabled = i === files.length - 1;
        r.addEventListener('click', function () { move(i, i + 1); });
        bar.appendChild(l); bar.appendChild(c); bar.appendChild(r); li.appendChild(bar);
        li.appendChild(el('span', 'ip-t-name', f.name.length > 22 ? f.name.slice(0, 19) + '…' : f.name));
        li.appendChild(el('span', 'ip-t-size', size(f.size)));
        box.addEventListener('keydown', function (e) {
          if (e.key === 'ArrowLeft') { e.preventDefault(); move(i, i - 1); }
          else if (e.key === 'ArrowRight') { e.preventDefault(); move(i, i + 1); }
          else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); remove(i); }
        });
        li.addEventListener('dragstart', function (e) { dragFrom = i; li.classList.add('ip-drag'); e.dataTransfer.effectAllowed = 'move'; try { e.dataTransfer.setData('text/plain', String(i)); } catch (_) {} });
        li.addEventListener('dragend', function () { dragFrom = null; li.classList.remove('ip-drag'); });
        li.addEventListener('dragover', function (e) { if (dragFrom !== null) { e.preventDefault(); li.classList.add('ip-over'); } });
        li.addEventListener('dragleave', function () { li.classList.remove('ip-over'); });
        li.addEventListener('drop', function (e) { if (dragFrom === null) return; e.preventDefault(); e.stopPropagation(); li.classList.remove('ip-over'); move(dragFrom, i); });
        grid.appendChild(li);
      });
      var n = files.length;
      root.classList.toggle('ip-has', n > 0);
      foot.hidden = !n;
      count.textContent = n + ' image' + (n === 1 ? '' : 's') + ' chosen' + (start ? ' · added after the ' + start + ' already saved' : ' · the first is the cover') + '. Drag to reorder.';
      drop.classList.toggle('ip-full', start + n >= max);
    }

    // A new pick only holds the newly chosen files; add() merges them with the earlier ones.
    input.addEventListener('change', function () { if (input.files.length) add([].slice.call(input.files)); });
    ['dragenter', 'dragover'].forEach(function (t) { drop.addEventListener(t, function (e) { if (dragFrom !== null) return; e.preventDefault(); drop.classList.add('ip-hot'); }); });
    ['dragleave', 'drop'].forEach(function (t) { drop.addEventListener(t, function () { drop.classList.remove('ip-hot'); }); });
    drop.addEventListener('drop', function (e) { if (dragFrom !== null) return; e.preventDefault(); if (e.dataTransfer && e.dataTransfer.files.length) add(e.dataTransfer.files); });
    clear.addEventListener('click', function () { urls.forEach(URL.revokeObjectURL); files = []; urls = []; warn([]); sync(); });

    render();
    return {
      files: function () { return files.slice(); },
      reset: function () { urls.forEach(URL.revokeObjectURL); files = []; urls = []; warn([]); sync(); },
      setStart: function (n) { start = n; render(); }
    };
  }

  window.MImgPick = { init: function (root) { if (!root._ip) root._ip = ImgPick(root); return root._ip; } };
  document.querySelectorAll('[data-imgpick]').forEach(function (r) { window.MImgPick.init(r); });
})();
