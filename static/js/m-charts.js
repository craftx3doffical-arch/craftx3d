/* Seller Hub charts: single-series column chart with a hover/focus tooltip.
   MCharts.columns(host, labels, values, { height, money, aria, tip(i, x, y) })
   MCharts.tip(x, y, title, rows[{key,label,value}], focusKey) / MCharts.hideTip() */
(function () {
  var NS = 'http://www.w3.org/2000/svg';
  var tipEl = null;
  function el(tag, attrs) { var e = document.createElementNS(NS, tag); for (var a in attrs) e.setAttribute(a, attrs[a]); return e; }
  function nice(max) {
    var raw = Math.max(max, 1) / 4, p = Math.pow(10, Math.floor(Math.log10(raw))), n = raw / p;
    return Math.max(1, (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p) * 4;
  }
  function money(v) { return '₹' + Math.round(v).toLocaleString('en-IN'); }
  function ensureTip() {
    if (!tipEl) { tipEl = document.createElement('div'); tipEl.className = 'in-tip'; tipEl.setAttribute('role', 'status'); tipEl.hidden = true; document.body.appendChild(tipEl); }
    return tipEl;
  }
  function tip(x, y, title, rows, focus) {
    var t = ensureTip(); t.textContent = '';
    var h = document.createElement('div'); h.className = 'in-tip-h'; h.textContent = title; t.appendChild(h);
    rows.forEach(function (r) {
      var row = document.createElement('div'); row.className = 'in-tip-r' + (r.key === focus ? ' on' : '');
      var b = document.createElement('b'); b.textContent = r.value;
      var s = document.createElement('span'); s.textContent = r.label;
      row.appendChild(b); row.appendChild(s); t.appendChild(row);
    });
    t.hidden = false;
    var w = t.offsetWidth, hh = t.offsetHeight;
    var left = x + 14 + w > window.innerWidth - 8 ? Math.max(8, x - w - 14) : x + 14;
    t.style.left = left + 'px';
    t.style.top = Math.max(8, Math.min(y - hh / 2, window.innerHeight - hh - 8)) + 'px';
  }
  function hideTip() { if (tipEl) tipEl.hidden = true; }
  function columns(host, labels, values, opts) {
    opts = opts || {};
    host.textContent = '';
    var W = host.clientWidth || 600, H = opts.height || 240, padL = opts.money ? 54 : 40, padR = 6, padT = 10, padB = 26;
    var svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img', 'aria-label': opts.aria || '' });
    var max = nice(Math.max.apply(null, values.concat([0])));
    var plotW = W - padL - padR, plotH = H - padT - padB, n = values.length;
    var step = plotW / Math.max(n, 1), bw = Math.max(2, Math.min(opts.maxBar || 40, step - 2));
    for (var t = 0; t <= 4; t++) {
      var v = max * t / 4, y = padT + plotH - plotH * t / 4;
      svg.appendChild(el('line', { x1: padL, x2: W - padR, y1: y, y2: y, class: t === 0 ? 'in-axis' : 'in-grid' }));
      var tx = el('text', { x: padL - 8, y: y + 4, class: 'in-tick', 'text-anchor': 'end' });
      tx.textContent = opts.money ? '₹' + (v >= 1000 ? (+(v / 1000).toFixed(1)) + 'k' : Math.round(v)) : Math.round(v).toLocaleString('en-IN');
      svg.appendChild(tx);
    }
    var every = Math.ceil(n / Math.max(1, Math.floor(plotW / 60)));
    var hover = el('rect', { class: 'in-hover', y: padT, height: plotH, width: step, x: -999 });
    svg.appendChild(hover);
    values.forEach(function (val, i) {
      var x = padL + step * i + (step - bw) / 2, h = max ? plotH * val / max : 0, y = padT + plotH - h;
      if (h > 0) {
        var r = Math.min(4, bw / 2, h);
        svg.appendChild(el('path', { class: 'in-col' + (opts.highlight === i ? ' in-col-hi' : ''), d: 'M' + x + ',' + (padT + plotH) + 'V' + (y + r) + 'Q' + x + ',' + y + ' ' + (x + r) + ',' + y + 'H' + (x + bw - r) + 'Q' + (x + bw) + ',' + y + ' ' + (x + bw) + ',' + (y + r) + 'V' + (padT + plotH) + 'Z' }));
      }
      if ((n - 1 - i) % every === 0) {  // counted from the newest day, so it always has a label
        var lx = el('text', { x: padL + step * i + step / 2, y: H - 7, class: 'in-tick', 'text-anchor': 'middle' });
        lx.textContent = labels[i]; svg.appendChild(lx);
      }
      var hit = el('rect', { class: 'in-hit', x: padL + step * i, y: padT, width: step, height: plotH + padB, tabindex: 0 });
      function on(ev) {
        hover.setAttribute('x', padL + step * i);
        var bb = hit.getBoundingClientRect();
        if (opts.tip) opts.tip(i, ev && ev.clientX != null ? ev.clientX : bb.left + bb.width / 2, ev && ev.clientY != null ? ev.clientY : bb.top + 40);
      }
      function off() { hover.setAttribute('x', -999); hideTip(); }
      hit.addEventListener('pointermove', on); hit.addEventListener('focus', function () { on(null); });
      hit.addEventListener('pointerleave', off); hit.addEventListener('blur', off);
      svg.appendChild(hit);
    });
    host.appendChild(svg);
  }
  window.MCharts = { columns: columns, tip: tip, hideTip: hideTip, money: money };
})();
