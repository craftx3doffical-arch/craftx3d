// ═══════════════════════════════════════════════════════
//  CRAFTIX 3D — Customer Portal JS  (v2)
// ═══════════════════════════════════════════════════════
'use strict';

const CSRF = () => document.cookie.split('; ').find(r => r.startsWith('csrftoken='))?.split('=')[1] || '';

// ── TOAST ─────────────────────────────────────────────
function showToast(msg, type, dur) {
  type = type || 'info';
  msg = String(msg == null ? '' : msg)
    // drop leading emoji from older call sites — the toast draws its own icon
    .replace(/^[\s\u2600-\u27BF\uFE0F\u200D]+|^(?:\uD83C[\uDC00-\uDFFF]|\uD83D[\uDC00-\uDFFF]|\uD83E[\uDC00-\uDFFF])+\uFE0F?\s*/g, '')
    .replace(/^[\s\u2600-\u27BF\uFE0F]+/, '').trim();
  var isCart = /added to cart/i.test(msg);
  if (isCart) { type = 'success'; msg = msg.replace(/!+$/, ''); }
  dur = dur || (type === 'error' ? 5000 : 3500);

  var box = document.getElementById('toastContainer');
  if (!box) { box = document.createElement('div'); box.id = 'toastContainer'; box.className = 'toast-container'; document.body.appendChild(box); }
  box.setAttribute('aria-live', 'polite');
  // one toast at a time, like shopping apps — replace the previous one
  while (box.children.length > 1) box.removeChild(box.firstChild);

  var paths = {
    success: '<polyline points="20 6 9 17 4 12"/>',
    error:   '<line x1="12" y1="8" x2="12" y2="13"/><line x1="12" y1="16.5" x2="12.01" y2="16.5"/>',
    info:    '<line x1="12" y1="11" x2="12" y2="16"/><line x1="12" y1="7.5" x2="12.01" y2="7.5"/>'
  };
  var kind = paths[type] ? type : 'info';
  var esc = function (x) { var d = document.createElement('div'); d.textContent = x; return d.innerHTML; };

  var t = document.createElement('div');
  t.className = 'toast toast-' + kind + ' ' + kind;
  t.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  t.style.setProperty('--toast-dur', dur + 'ms');
  t.innerHTML =
    '<span class="toast-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + paths[kind] + '</svg></span>' +
    '<span class="toast-msg">' + esc(msg) + '</span>' +
    (isCart ? '<a class="toast-action" href="/cart/">View Cart</a>' : '') +
    '<button type="button" class="toast-close" aria-label="Dismiss">' +
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button>' +
    '<span class="toast-bar" aria-hidden="true"></span>';
  box.appendChild(t);

  var gone = false;
  var hide = function () {
    if (gone) return; gone = true;
    t.classList.add('toast-out');
    setTimeout(function () { t.remove(); }, 250);
  };
  var timer = setTimeout(hide, dur);
  t.querySelector('.toast-close').addEventListener('click', hide);
  // pause while hovered so people can read / click View Cart
  t.addEventListener('mouseenter', function () { clearTimeout(timer); t.classList.add('toast-paused'); });
  t.addEventListener('mouseleave', function () { t.classList.remove('toast-paused'); timer = setTimeout(hide, 1500); });
}

// ── CART POPUP ────────────────────────────────────────
function showCartPopup(data) {
  var popup = document.getElementById('cartAddedPopup');
  if (!popup) {
    popup = document.createElement('div');
    popup.id = 'cartAddedPopup';
    popup.innerHTML = '<div class="cap-inner"><div class="cap-header"><span class="cap-title">Added to Cart</span><button class="cap-close" onclick="document.getElementById(\'cartAddedPopup\').classList.remove(\'show\')">✕</button></div><div class="cap-product" id="capProduct"></div><div class="cap-totals" id="capTotals"></div><div class="cap-actions"><a href="/cart/" class="cap-btn-primary">View Cart</a><button class="cap-btn-ghost" onclick="document.getElementById(\'cartAddedPopup\').classList.remove(\'show\')">Continue Shopping</button></div></div>';
    document.body.appendChild(popup);
    var s = document.createElement('style');
    s.textContent = '#cartAddedPopup{position:fixed;inset:0;z-index:8000;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(0,0,0,0.45);opacity:0;pointer-events:none;transition:opacity 0.3s}#cartAddedPopup.show{opacity:1;pointer-events:all}.cap-inner{background:#fff;border-radius:20px;padding:28px;max-width:400px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,0.2);transform:translateY(16px);transition:transform 0.3s}#cartAddedPopup.show .cap-inner{transform:translateY(0)}.cap-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:18px}.cap-title{font-weight:800;font-size:1.05rem}.cap-close{background:none;border:none;font-size:1.2rem;cursor:pointer;color:#999;padding:4px}.cap-product{display:flex;gap:14px;align-items:center;padding:14px;background:#ffffff;border:1px solid #e4e4e4;border-radius:12px;margin-bottom:14px}.cap-product img{width:64px;height:64px;object-fit:contain;border-radius:8px;background:#fff;padding:4px}.cap-product-name{font-weight:700;font-size:0.95rem;margin-bottom:3px}.cap-product-price{color:#6B6B6B;font-size:0.85rem}.cap-totals{display:flex;justify-content:space-between;font-size:0.88rem;color:#6B6B6B;margin-bottom:18px}.cap-actions{display:flex;gap:10px;flex-direction:column}.cap-btn-primary{display:block;text-align:center;padding:13px;background:#1C1C1E;color:#fff;border-radius:10px;font-weight:700;text-decoration:none}.cap-btn-ghost{background:none;border:1.5px solid #E8E0CC;border-radius:10px;padding:11px;font-weight:600;cursor:pointer;font-family:inherit;font-size:0.9rem}';
    document.head.appendChild(s);
  }
  var img = data.image_url ? '<img src="'+data.image_url+'" alt="">' : '<div style="width:64px;height:64px;background:#eee;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:1.8rem"></div>';
  document.getElementById('capProduct').innerHTML = img + '<div><div class="cap-product-name">'+String(data.product_name).replace(/[&<>"]/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; })+'</div><div class="cap-product-price">₹'+parseFloat(data.product_price).toFixed(2)+'</div></div>';
  document.getElementById('capTotals').innerHTML = '<span>Cart subtotal</span><strong>₹'+parseFloat(data.cart_subtotal).toFixed(2)+'</strong>';
  popup.classList.add('show');
  updateCartBadge(data.cart_count);
}

// ── CART BADGE ────────────────────────────────────────
function updateCartBadge(count) {
  var badge = document.querySelector('.cart-badge');
  var btn = document.querySelector('.btn-cart');
  if (!btn) return;
  if (!badge) { badge = document.createElement('span'); badge.className = 'cart-badge'; btn.appendChild(badge); }
  badge.textContent = count; badge.style.display = count > 0 ? 'flex' : 'none';
}

// ── AJAX ADD TO CART — comprehensive version with inline field validation ──
function initAddToCart() {
  var form = document.getElementById('addToCartForm');
  if (!form) return;
  var addBtn = document.getElementById('addCartBtn') || form.querySelector('[type="submit"]');

  // ── Helpers ──────────────────────────────────────────────────────────────
  function isFieldValid(f) {
    if (f.type === 'file') return !!(f.files && f.files.length > 0);
    if (f.type === 'radio') return true; // radio groups validated separately
    return f.value.trim() !== '';
  }

  function errEl(f) { return f.id ? document.getElementById('err_' + f.id) : null; }
  function zoneEl(f) { return f.id ? document.getElementById(f.id + '_zone') : null; } // photo upload label wrapper

  function showFieldError(f) {
    var err = errEl(f); if (err) err.classList.add('show');
    f.classList.add('field-invalid');
    var z = zoneEl(f); if (z) z.classList.add('field-invalid');
  }
  function clearFieldError(f) {
    var err = errEl(f); if (err) err.classList.remove('show');
    f.classList.remove('field-invalid');
    var z = zoneEl(f); if (z) z.classList.remove('field-invalid');
  }

  // ── Required-field checker — drives both the button state AND inline errors ──
  function checkRequired(opts) {
    opts = opts || {};
    var allRequired = Array.from(form.querySelectorAll('[required]'));
    var radioGroups = {};
    var ok = true;

    allRequired.forEach(function(f) {
      if (f.type === 'radio') {
        radioGroups[f.name] = radioGroups[f.name] || [];
        radioGroups[f.name].push(f);
        return;
      }
      var valid = isFieldValid(f);
      if (!valid) ok = false;
      // Only reveal an inline error once the customer has touched that field,
      // or when we're forcing every error visible (a real submit attempt).
      if (opts.forceShowAll || f.dataset.touched === '1') {
        if (valid) clearFieldError(f); else showFieldError(f);
      }
    });

    var radioOk = true;
    Object.keys(radioGroups).forEach(function(name) {
      var picked = !!form.querySelector('input[type="radio"][name="' + name + '"]:checked');
      if (!picked) radioOk = false;
      var rErr = document.getElementById('err_' + name);
      if (rErr && opts.forceShowAll) rErr.classList.toggle('show', !picked);
    });
    if (!radioOk) ok = false;

    if (addBtn) {
      addBtn.classList.toggle('btn-locked', !ok);
      addBtn.title = ok ? '' : 'Please complete the customization fields above first';
    }
    return ok;
  }
  // Expose globally so dynamically-toggled required fields (e.g. personalisation
  // text becoming required when the customer selects "Yes") can trigger an
  // immediate re-check instead of waiting for the next input/change event.
  window._recheckAddToCartGate = checkRequired;

  function markTouchedAndCheck(f) { f.dataset.touched = '1'; checkRequired(); }

  // Listen on fields — guarded so repeated re-renders never double-bind the
  // same element (which previously caused listener counts to grow unbounded).
  function attachListeners() {
    form.querySelectorAll('input, textarea, select').forEach(function(f) {
      if (f.dataset.gateBound === '1') return;
      f.dataset.gateBound = '1';
      f.addEventListener('input', function() { checkRequired(); });
      f.addEventListener('change', function() { markTouchedAndCheck(f); });
      f.addEventListener('blur', function() { markTouchedAndCheck(f); });
    });
  }
  attachListeners();

  // Re-check after the customization renderer adds dynamic fields
  var _recheckTimer = null;
  function scheduleRecheck() {
    clearTimeout(_recheckTimer);
    _recheckTimer = setTimeout(function() { attachListeners(); checkRequired(); }, 150);
  }
  var cfContainer = document.getElementById('customizationFields');
  if (cfContainer && window.MutationObserver) {
    new MutationObserver(scheduleRecheck).observe(cfContainer, { childList: true, subtree: true });
  }
  setTimeout(function() { attachListeners(); checkRequired(); }, 600);

  // ── Buy Now: runs the exact same validation + AJAX add, then goes to checkout ──
  var buyNowMode = false;
  var buyBtn = document.getElementById('buyNowBtn');
  if (buyBtn) {
    buyBtn.addEventListener('click', function() {
      buyNowMode = true;
      if (form.requestSubmit) form.requestSubmit(); else form.dispatchEvent(new Event('submit', { cancelable: true }));
    });
  }

  // ── Form submit ──
  form.addEventListener('submit', function(e) {
    e.preventDefault();
    var goCheckout = buyNowMode; buyNowMode = false;

    // 1. Validate ALL required customization fields, revealing every error at once
    if (!checkRequired({ forceShowAll: true })) {
      var firstEmpty = Array.from(form.querySelectorAll('[required]')).find(function(f) {
        if (f.type === 'radio') return false;
        return !isFieldValid(f);
      });
      if (firstEmpty) {
        var scrollTarget = zoneEl(firstEmpty) || firstEmpty;
        scrollTarget.scrollIntoView({ behavior: 'smooth', block: 'center' });
        if (typeof firstEmpty.focus === 'function' && firstEmpty.type !== 'file') firstEmpty.focus();
      } else {
        var shownErr = form.querySelector('.field-err.show');
        if (shownErr) shownErr.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
      var missingPhoto = Array.from(form.querySelectorAll('input[type="file"][required]')).some(function(f) {
        return !isFieldValid(f);
      });
      if (missingPhoto) {
        showToast('📸 Please upload the photo before adding to cart or buying.', 'error');
      } else {
        showToast('⚠️ Please fill the required field(s) highlighted below before adding to cart.', 'error');
      }
      return;
    }

    // 1b. Letters: fewest / most letters, allowed characters, and something typed when letters are the price
    var ltBad = null;
    form.querySelectorAll('input.cz-letters').forEach(function(inp) {
      var p = czLetterProblem(inp), err = document.getElementById('err_' + inp.id);
      if (p) { if (err) { err.textContent = p; err.classList.add('show'); } inp.classList.add('field-invalid'); ltBad = ltBad || inp; }
    });
    var ltWrap = form.querySelector('[data-lt-charge="only"]');
    if (!ltBad && ltWrap && !(czLettersCost() || {}).cost) {
      ltBad = ltWrap.querySelector('input.cz-letters');
      var ltErr = ltBad && document.getElementById('err_' + ltBad.id);
      if (ltErr) { ltErr.textContent = 'Please type your letters'; ltErr.classList.add('show'); }
    }
    if (ltBad) {
      ltBad.scrollIntoView({ behavior: 'smooth', block: 'center' });
      ltBad.focus();
      showToast('⚠️ Please check the letters highlighted below.', 'error');
      return;
    }

    // 2. Stock quantity check (client-side)
    var qtyInput = document.getElementById('qty');
    if (qtyInput) {
      var qty = parseInt(qtyInput.value) || 1;
      var maxQty = parseInt(qtyInput.getAttribute('max') || '9999');
      if (qty > maxQty) {
        showToast('⚠️ You can order a maximum of ' + maxQty + ' of this product at a time.', 'error');
        qtyInput.value = maxQty;
        qtyInput.focus();
        return;
      }
      if (qty < 1) {
        qtyInput.value = 1;
        return;
      }
    }

    // 3. Submit via AJAX
    syncSizePrice();
    if (addBtn && !goCheckout) { addBtn.classList.add('btn-locked'); addBtn.textContent = 'Adding…'; }
    var formData = new FormData(form);
    if (goCheckout) formData.set('buy_now', '1');   // buy only THIS product — never touches the cart
    var _buyBtnEl = document.getElementById('buyNowBtn');
    var _buyBtnHTML = _buyBtnEl ? _buyBtnEl.innerHTML : '';
    if (goCheckout && _buyBtnEl) { _buyBtnEl.dataset.orig = _buyBtnHTML; _buyBtnEl.disabled = true; _buyBtnEl.textContent = 'Please wait…'; }
    function _restoreBuyBtn() { if (_buyBtnEl) { _buyBtnEl.disabled = false; _buyBtnEl.innerHTML = _buyBtnHTML; if (window.refreshBuyTotal) window.refreshBuyTotal(); } }

    // Include dynamically created customization file inputs
    document.querySelectorAll('#customizationFields input[type="file"]').forEach(function(inp) {
      if (inp.files && inp.files.length > 0) {
        for (var i = 0; i < inp.files.length; i++) {
          if (!formData.has(inp.name)) formData.append(inp.name, inp.files[i]);
        }
      }
    });

    fetch(form.action, {
      method: 'POST',
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
      body: formData
    }).then(function(r) {
      if (r.status === 401) {
        return r.json().then(function(d) {
          window.location.href = d.redirect || '/accounts/login/';
        });
      }
      return r.json().then(function(data) {
        if (addBtn) { addBtn.innerHTML = 'Add to Cart'; checkRequired(); }
        if (data.success && goCheckout && data.checkout_url) {
          window.location.href = data.checkout_url;   // straight to checkout/payment; button stays locked while the page loads
          return;
        }
        if (goCheckout) _restoreBuyBtn();
        if (data.success) {
          var badge = document.getElementById('cartBadgeNav');
          if (badge) { badge.textContent = data.cart_count; badge.style.display = 'flex'; }
          var countLabel = document.getElementById('cartCountLabel');
          if (countLabel) countLabel.textContent = data.cart_count;
          showToast('Added to cart!', 'success');
          // Just add it — stay exactly where the customer is. Don't open the
          // drawer or navigate anywhere. Refresh the drawer's contents silently
          // in the background so it's up to date when they choose to open it.
          if (typeof refreshCartDrawer === 'function') refreshCartDrawer();
          // Clear the customization the customer just added (uploaded photo
          // previews, text fields, chosen options) so it doesn't linger on the
          // page looking like it's still pending — it's now safely in the cart.
          if (typeof resetCustomizationForm === 'function') resetCustomizationForm(form);
        } else if (data.error === 'out_of_stock') {
          showToast('❌ ' + (data.message || 'Out of stock'), 'error');
          // Update max on qty input
          if (qtyInput) { qtyInput.max = 0; qtyInput.value = 0; }
        } else if (data.need_login) {
          window.location.href = data.redirect || '/accounts/login/';
        } else {
          showToast('❌ ' + (data.message || 'Could not add to cart'), 'error');
        }
      });
    }).catch(function() {
      // Do NOT fall back to a native form.submit() here — that navigates the
      // browser to the cart page (a plain POST response), which is exactly the
      // "add to cart jumps to the cart page" behaviour reported on mobile when
      // the network hiccups. Instead, re-enable the button and let them retry.
      if (addBtn) { addBtn.classList.remove('btn-locked'); addBtn.innerHTML = 'Add to Cart'; }
      _restoreBuyBtn();
      showToast('⚠️ Network issue — please try again.', 'error');
    });
  });
}

// ── INTERACTIVE STAR RATING ───────────────────────────
function initStarRating() {
  var container = document.getElementById('starRating');
  if (!container) return;
  var stars = Array.from(container.querySelectorAll('.star-btn'));
  var hiddenInput = document.getElementById('ratingValue');
  var selected = parseInt(hiddenInput ? hiddenInput.value : 0) || 0;
  var labels = ['','Poor','Fair','Good','Great','Excellent!'];

  function paint(val) {
    stars.forEach(function(s,i){ s.textContent = i < val ? '★' : '☆'; s.style.color = i < val ? '#FFB800' : '#ccc'; });
  }
  stars.forEach(function(star, i) {
    star.addEventListener('mouseenter', function(){ paint(i+1); });
    star.addEventListener('mouseleave', function(){ paint(selected); });
    star.addEventListener('click', function(){
      selected = i+1;
      if (hiddenInput) hiddenInput.value = selected;
      paint(selected);
      var lbl = document.getElementById('ratingLabel');
      if (lbl) { lbl.textContent = labels[selected]; lbl.style.opacity='1'; }
    });
  });
  paint(selected);
}

// ── HELP FORM VALIDATION ──────────────────────────────
function initHelpForm() {
  var form = document.getElementById('helpForm');
  var btn = document.getElementById('helpSubmitBtn');
  if (!form || !btn) return;
  function check() {
    var ok = Array.from(form.querySelectorAll('[required]')).every(function(f){ return f.value.trim() !== ''; });
    btn.disabled = !ok; btn.style.opacity = ok ? '1' : '0.45'; btn.style.cursor = ok ? 'pointer' : 'not-allowed';
  }
  form.querySelectorAll('input,textarea,select').forEach(function(f){ f.addEventListener('input', check); });
  check();
  // Prevent multiple submissions — disable button immediately on first valid submit
  var _submitting = false;
  form.addEventListener('submit', function(e) {
    if (_submitting) { e.preventDefault(); return; }
    _submitting = true;
    btn.disabled = true;
    btn.textContent = 'Sending…';
    btn.style.opacity = '0.65';
    btn.style.cursor = 'not-allowed';
  });
}

// ── FAQ ACCORDION ─────────────────────────────────────
function initFaqs() {
  document.querySelectorAll('.faq-question').forEach(function(btn) {
    btn.addEventListener('click', function(){
      var item = btn.closest('.faq-item');
      var isOpen = item.classList.contains('open');
      document.querySelectorAll('.faq-item.open').forEach(function(i){ i.classList.remove('open'); });
      if (!isOpen) item.classList.add('open');
    });
  });
}

// ── CART UPDATE ───────────────────────────────────────
function updateCart(itemId, action) {
  fetch('/cart/update/'+itemId+'/', { method:'POST', headers:{'X-CSRFToken':CSRF(),'X-Requested-With':'XMLHttpRequest','Content-Type':'application/x-www-form-urlencoded'}, body:'action='+action })
    .then(function(r){ return r.json(); })
    .then(function(data) {
      if (!data.success) return;
      if (data.limit_message) showToast('⚠️ ' + data.limit_message, 'error');
      if (action === 'remove') {
        var el = document.getElementById('cart-item-'+itemId);
        if (el) { el.style.cssText += 'opacity:0;transition:opacity 0.3s'; setTimeout(function(){ el.remove(); }, 300); }
        showToast('Item removed','info');
      } else {
        var q = document.getElementById('qty-'+itemId); var t = document.getElementById('item-total-'+itemId);
        if(q) q.textContent = data.quantity; if(t) t.textContent = '₹'+parseFloat(data.item_total).toFixed(2);
      }
      var sub = document.getElementById('cart-subtotal'); var tot = document.getElementById('cart-total');
      if(sub) sub.textContent = '₹'+parseFloat(data.cart_subtotal).toFixed(2);
      if(tot) tot.textContent = '₹'+parseFloat(data.cart_total).toFixed(2);
      var parcelRow = document.getElementById('parcelChargeRow'); var parcelEl = document.getElementById('cart-parcel-charge');
      if(parcelEl) parcelEl.textContent = '₹'+parseFloat(data.cart_parcel_charge || 0).toFixed(2);
      if(parcelRow) parcelRow.style.display = (data.cart_parcel_charge > 0) ? '' : 'none';
      updateCartBadge(data.cart_count);
    });
}

function toggleCouponInput() {
  var s = document.getElementById('couponInputSection');
  if (!s) return;
  var isOpen = s.getAttribute('data-open') === 'true';
  s.setAttribute('data-open', isOpen ? 'false' : 'true');
  s.style.display = isOpen ? 'none' : 'block';
  var arrow = document.getElementById('couponArrow');
  if (arrow) arrow.style.transform = isOpen ? 'rotate(0deg)' : 'rotate(180deg)';
}

function applyCoupon() {
  var code = (document.getElementById('couponCode')||{}).value; if(!code) return;
  fetch('/cart/coupon/', {method:'POST',headers:{'X-CSRFToken':CSRF(),'Content-Type':'application/x-www-form-urlencoded'},body:'coupon_code='+encodeURIComponent(code.trim().toUpperCase())})
    .then(function(r){return r.json();}).then(function(data){
      var msg = document.getElementById('couponMessage');
      if(msg){ msg.textContent=data.message; msg.style.color=data.success?'var(--teal)':'var(--red)'; }
      if(data.success){ var t=document.getElementById('cart-total'); if(t) t.textContent='₹'+parseFloat(data.total).toFixed(2); }
      showToast(data.message, data.success?'success':'error');
    });
}

var _giftWrapBusy = false;
function toggleGiftWrap() {
  var cb = document.getElementById('giftWrap');
  if (_giftWrapBusy) { if (cb) cb.checked = !cb.checked; return; } // revert visual if busy
  _giftWrapBusy = true;
  fetch('/cart/gift-wrap/',{method:'POST',headers:{'X-CSRFToken':CSRF()}})
    .then(function(r){return r.json();})
    .then(function(data){
      // Sync checkbox to actual server state — prevents visual/state mismatch
      if (cb) cb.checked = !!data.gift_wrap;
      var t=document.getElementById('cart-total');
      if(t&&data.total!==undefined) t.textContent='₹'+parseFloat(data.total).toFixed(2);
    })
    .catch(function(){ if(cb) cb.checked=!cb.checked; }) // revert on error
    .finally(function(){ _giftWrapBusy=false; });
}

// ── PRODUCT GALLERY ───────────────────────────────────
function switchImage(url, el) {
  var main = document.getElementById('mainImg');
  if(main){ main.style.opacity='0.5'; main.src=url; main.onload=function(){ main.style.opacity='1'; }; }
  document.querySelectorAll('.product-thumb').forEach(function(t){ t.classList.remove('active'); });
  if(el) el.classList.add('active');
}
function toggleAccord(id) {
  var item = document.getElementById(id); if(!item) return;
  var isOpen = item.classList.contains('open');
  document.querySelectorAll('.accordion-item.open').forEach(function(i){ i.classList.remove('open'); });
  if(!isOpen) item.classList.add('open');
}

// ── CUSTOMIZATION RENDERER ────────────────────────────

function _cbwFallbackTitle(key) {
  var map = {
    photo: 'Upload Your Photos', text_fields: 'A Few Details', select_model: 'Select the Model',
    colour_combos: 'Choose the Colour', text_colours: 'Text Colour', size_options: 'Select Size',
    pack_options: 'Pack Size', suggestion_box: 'Special Instructions', personalisation: 'Personalise',
    letters: 'Your Letters'
  };
  return map[key] || 'Customise';
}

/* Small helpers for the customer customization card */
var CZ_MAX_MB = 8;   // keep in step with MAX_UPLOAD_SIZE in store/views.py
var CZ_IMG_EXT = /\.(jpe?g|png|webp|gif|heic|heif)$/i;
var CZ_ICON = {
  cam: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>',
  img: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>',
  tick: '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>'
};
function _cxEsc(v) {
  return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
// "Select the Height" / "📐 Choose Colour" → "Height" / "Colour" for the summary
// and error texts. Falls back when the title has nothing left.
function _cxSelKey(title, fallback) {
  var t = String(title || '').replace(/[^\p{L}\p{M}\p{N}\s&/'-]/gu, ' ')
    .replace(/^\s*(please\s+)?(select|choose|pick)\s+(the\s+|your\s+|a\s+|an\s+)?/i, '')
    .replace(/\s+/g, ' ').trim();
  if (!t) return fallback;
  return t.charAt(0).toUpperCase() + t.slice(1);
}
function _czMoney(n) {
  n = Number(n) || 0;
  return '₹' + n.toLocaleString('en-IN', { maximumFractionDigits: 2 });
}
function _czErr(id, text) { return '<div class="field-err" id="err_' + id + '" data-for="' + id + '" role="alert">' + _cxEsc(text) + '</div>'; }
function _czLabel(text, required, forId) {
  var tag = forId ? 'label' : 'div';
  return '<' + tag + ' class="cz-lbl"' + (forId ? ' for="' + forId + '"' : '') + '>' + _cxEsc(text) +
         (required ? ' <span class="cz-req" aria-hidden="true">*</span>' : ' <small>(optional)</small>') + '</' + tag + '>';
}
// One colour option: the product photo linked in Seller Hub, or the colour
// swatch when no photo is linked, with the colour name below it.
// A colour choice: its photo when there is one, with the real colour as a chip on it and a dot by the name.
function _cxTile(name, label, imageId, swatch, selected, desc, required) {
  var url = (imageId && typeof _IMG_BY_ID !== 'undefined') ? _IMG_BY_ID[String(imageId)] : '';
  var sw = swatch ? _cxEsc(swatch) : '';
  return '<label class="cz-tile' + (url && sw ? ' has-photo' : '') + '"' + (imageId ? ' data-img="' + _cxEsc(imageId) + '"' : '') + ' title="' + _cxEsc(label + (desc ? ' — ' + desc : '')) + '">' +
    '<input type="radio" name="' + name + '" value="' + _cxEsc(label) + '"' + (sw ? ' data-sw="' + sw + '"' : '') + (selected ? ' checked' : '') + (required ? ' required' : '') + '>' +
    '<span class="cz-face"><span class="cz-tile-img">' + (url
      ? '<img src="' + _cxEsc(url) + '" alt="" loading="lazy">' + (sw ? '<span class="cz-tile-chip" style="background:' + sw + '" aria-hidden="true"></span>' : '')
      : '<span class="cz-tile-sw" style="background:' + (sw || '#E5E7EB') + '"></span>') + '</span>' +
    '<span class="cz-tile-name">' + (url && sw ? '<i class="cz-tile-dot" style="background:' + sw + '" aria-hidden="true"></i>' : '') + _cxEsc(label) + '</span></span></label>';
}
// A text-style option box (model, size, pack, font size); `extra` is ready HTML.
function _czOpt(name, value, extra, checked, attrs) {
  return '<label class="cz-opt"><input type="radio" name="' + name + '" value="' + _cxEsc(value) + '"' + (checked ? ' checked' : '') + (attrs || '') + '>' +
    '<span class="cz-face"><b>' + _cxEsc(value) + '</b>' + (extra || '') + '</span></label>';
}
function _cxCount(inp) {
  var c = document.querySelector('[data-count-for="' + inp.id + '"]');
  if (c) c.textContent = inp.value.length + '/' + inp.maxLength;
}
function _czUpload(o) {   // o: id, name, text, hint, accept, icon, required, attrs
  return '<label for="' + o.id + '" id="' + o.id + '_zone" class="cz-drop" data-cz-drop>' +
    '<input type="file" class="cz-file" id="' + o.id + '" name="' + o.name + '" accept="' + o.accept + '"' + (o.required ? ' required' : '') + o.attrs + '>' +
    '<span class="cz-drop-ic" data-cz-thumb>' + o.icon + '</span>' +
    '<span class="cz-drop-txt"><b data-cz-name>' + _cxEsc(o.text) + '</b><small data-cz-info>' + _cxEsc(o.hint) + '</small></span>' +
    '<span class="cz-drop-btn" data-cz-btn>Upload</span>' +
    '<button type="button" class="cz-drop-rm" data-cz-rm hidden>Remove</button></label>';
}

// ── CUSTOMIZATION CARD ────────────────────────────────
// One card, every enabled section stacked inside it. Each head shows the
// section name, what is picked, and whether it is required / done.
function _buildWizardShell(steps, cfg) {
  var html = '<section class="cz" aria-label="Customise this product">';
  html += '<header class="cz-head">';
  if (cfg.show_header !== false) {
    html += '<h2>' + _cxEsc(cfg.card_title || 'Customise Your Order') + '</h2>';
    if (cfg.card_subtitle) html += '<p>' + _cxEsc(cfg.card_subtitle) + '</p>';
  }
  html += '<div class="cz-prog" id="czProg" hidden><span class="cz-prog-bar"><i id="czBar"></i></span><span id="czProgTxt" aria-live="polite"></span></div></header>';
  steps.forEach(function(st, i) {
    // Drop a leading emoji ("📸 Upload Your Photos") for a cleaner heading
    var label = String(st.title || '').replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\s]+/u, '') || _cbwFallbackTitle(st.key);
    html += '<div class="cz-sec" data-key="' + _cxEsc(st.key) + '">';
    html += '<div class="cz-sec-h"><span class="cz-num"><em>' + (i + 1) + '</em>' + CZ_ICON.tick + '</span>';
    html += '<h3>' + _cxEsc(label) + (st.sel ? '<span class="cz-val" data-sel-for="' + st.sel + '"></span>' : '') + '</h3>' + (st.badge || '');
    html += '<span class="cz-tag"></span></div>';
    if (st.subtitle) html += '<p class="cz-sub">' + _cxEsc(st.subtitle) + '</p>';
    html += '<div class="cz-sec-b">' + st.body + '</div></div>';
  });
  html += '<div class="cz-sum" id="czSum" hidden><h3>Your selection</h3><dl id="czSumList"></dl></div>';
  return html + '</section>';
}

// What the customer has chosen so far: [[name, value], …]
function _czChoices(box) {
  var out = [];
  box.querySelectorAll('[data-cz-sum]').forEach(function(g) {
    var v = '', any = g.querySelector('input[type="radio"]'), r = g.querySelector('input[type="radio"]:checked'), f = g.querySelector('input[type="file"]');
    if (any) v = r ? r.value : '';
    else if (f) v = f.files && f.files[0] ? 'Photo added' : '';
    else { var t = g.querySelector('input, textarea'); v = t ? t.value.trim() : ''; }
    if (v) out.push([g.dataset.czSum, v]);
  });
  var yes = box.querySelector('input[name="personalisation"][value="yes"]');
  if (yes && yes.checked) {
    var lines = Array.prototype.map.call(box.querySelectorAll('.pers-line-input'), function(i) { return i.value.trim(); }).filter(Boolean);
    if (lines.length) out.push(['Personalised text', lines.join(' | ')]);
  }
  return out;
}

// ── LETTERS (a price for each letter) ─────────────────
// Spaces are free, and vowel signs / accents belong to the letter before them —
// the same count the server uses (store/models.py letters_count).
function _czLtCount(v) { return Array.from(String(v || '')).filter(function(c) { return !/[\s\p{M}]/u.test(c); }).length; }
function czLetterProblem(inp) {
  var v = inp.value.replace(/\s+/g, ' ').trim(), n = _czLtCount(v);
  var least = parseInt(inp.dataset.ltMin, 10) || 0, most = parseInt(inp.dataset.ltMax, 10) || 10;
  if (!n) return inp.required ? 'Please type: ' + inp.dataset.ltLabel : '';
  if (inp.dataset.ltOnly === '1' && !/^[\p{L}\p{M}\p{N}\s]*$/u.test(v)) return 'Please use only letters and numbers';
  if (n < least) return 'Please type at least ' + least + ' letters';
  if (n > most) return 'Please type ' + most + ' letters or fewer';
  return '';
}
// { cost: ₹ for every letter typed, only: true when the letters are the whole price }
function czLettersCost() {
  var wrap = document.querySelector('#customizationFields [data-lt-charge]');
  if (!wrap) return null;
  var cost = 0;
  wrap.querySelectorAll('input.cz-letters').forEach(function(inp) { cost += (parseFloat(inp.dataset.ltPrice) || 0) * _czLtCount(inp.value); });
  cost = Math.round(cost * 100) / 100;
  return { cost: cost, only: wrap.dataset.ltCharge === 'only' && cost > 0 };
}
function _czLettersTick(box) {
  var wrap = box.querySelector('[data-lt-charge]');
  if (!wrap) return;
  wrap.querySelectorAll('input.cz-letters').forEach(function(inp) {
    var v = inp.value.replace(/\s+/g, ' ').trim(), n = _czLtCount(v), most = parseInt(inp.dataset.ltMax, 10) || 10;
    var price = parseFloat(inp.dataset.ltPrice) || 0, least = parseInt(inp.dataset.ltMin, 10) || 0;
    var cnt = box.querySelector('[data-lt-count="' + inp.id + '"]'), calc = box.querySelector('[data-lt-calc="' + inp.id + '"]');
    if (cnt) { cnt.textContent = n + '/' + most; cnt.classList.toggle('is-over', n > most); }
    if (calc) {
      calc.className = 'cz-lt' + (n ? ' is-on' : '');
      calc.innerHTML = n
        ? '<b>' + _cxEsc(v) + '</b><span>' + n + ' letter' + (n === 1 ? '' : 's') + ' × ' + _czMoney(price) + '</span><strong>' + _czMoney(Math.round(n * price * 100) / 100) + '</strong>'
        : '<span>' + (price ? _czMoney(price) + ' for each letter · spaces are free' : 'Spaces are free') + (least > 1 ? ' · at least ' + least + ' letters' : '') + '</span>';
    }
    // Wrong characters or too many letters show straight away; too few waits for Add to Cart.
    var p = czLetterProblem(inp), live = p && (n > most || /letters and numbers/.test(p));
    var err = document.getElementById('err_' + inp.id);
    if (live && err) { err.textContent = p; err.classList.add('show'); inp.classList.add('field-invalid'); }
    else if (!p && err && err.classList.contains('show')) { err.classList.remove('show'); inp.classList.remove('field-invalid'); }
  });
  if (typeof refreshLettersPrice === 'function') refreshLettersPrice();
}

// Bring every label, tick, the progress bar and the summary in step with the form.
function czRefresh() {
  var box = document.getElementById('customizationFields');
  if (!box || !box.querySelector('.cz')) return;
  _czLettersTick(box);
  box.querySelectorAll('[data-sel-for]').forEach(function(el) {
    var r = box.querySelector('input[name="' + el.dataset.selFor + '"]:checked');
    el.textContent = r ? r.value : '';
    if (r && r.dataset.sw) {                       // the chosen colour, before its name
      var dot = document.createElement('i');
      dot.className = 'cz-val-dot'; dot.setAttribute('aria-hidden', 'true'); dot.style.background = r.dataset.sw;
      el.insertBefore(dot, el.firstChild);
    }
  });
  var need = 0, have = 0;
  box.querySelectorAll('.cz-sec').forEach(function(sec) {
    var groups = {}, req = 0, ok = 0;
    sec.querySelectorAll('[required]').forEach(function(f) {
      if (f.type === 'radio') { groups[f.name] = groups[f.name] || f.checked; return; }
      req++; if (f.type === 'file' ? (f.files && f.files.length) : f.value.trim()) ok++;
    });
    Object.keys(groups).forEach(function(g) { req++; if (groups[g]) ok++; });
    var filled = !!sec.querySelector('input[type="radio"]:checked') ||
      Array.prototype.some.call(sec.querySelectorAll('input[type="text"], textarea, input[type="file"]'), function(f) { return f.type === 'file' ? f.files.length : f.value.trim(); });
    if (sec.dataset.key === 'personalisation' && !req) filled = false;   // "No, thanks" is not a step done
    need += req; have += ok;
    var done = req ? ok === req : filled, tag = sec.querySelector('.cz-tag');
    sec.classList.toggle('is-done', done);
    tag.className = 'cz-tag' + (req && !done ? ' is-req' : '');
    tag.textContent = done ? '' : (req ? (req > 1 ? (ok ? (req - ok) + ' more needed' : 'Required') : 'Required') : 'Optional');
  });
  var prog = document.getElementById('czProg');
  prog.hidden = !need;
  if (need) {
    document.getElementById('czBar').style.width = Math.round(have / need * 100) + '%';
    document.getElementById('czProgTxt').textContent = have === need ? 'All required details added' : have + ' of ' + need + ' required details added';
    prog.classList.toggle('is-full', have === need);
  }
  var list = _czChoices(box), dl = document.getElementById('czSumList');
  dl.textContent = '';
  list.forEach(function(p) {
    var d = document.createElement('div'), a = document.createElement('dt'), b = document.createElement('dd');
    a.textContent = p[0]; b.textContent = p[1]; d.appendChild(a); d.appendChild(b); dl.appendChild(d);
  });
  document.getElementById('czSum').hidden = list.length < 2;
}

function initCustomizationRenderer() {
  var dataEl = document.getElementById('customizationJsonData');
  var container = document.getElementById('customizationFields');
  if (!dataEl || !container) return;
  var cfg;
  try { cfg = JSON.parse(dataEl.textContent); } catch(e) { console.warn('Customization parse error:', e); return; }
  if (!cfg || !cfg.sections) return;
  var s = cfg.sections, steps = [];
  function sumAttr(n) { return ' data-cz-sum="' + _cxEsc(n) + '"'; }

  (cfg.section_order || []).forEach(function(key) {
    var sec = s[key]; if (!sec || !sec.enabled) return;
    var html = '', sel = '', badge = '';

    if (key === 'photo') {
      if (!sec.slots || sec.slots.length === 0) return;
      html += '<div class="cz-fields">';
      sec.slots.forEach(function(sl, i) {
        var id = 'cu_p' + i, label = sl.label || ('Photo ' + (i + 1));
        // The file input sits inside the label, so a tap anywhere opens the
        // normal picker (no forced 'capture': phones offer Camera or Gallery).
        html += '<div class="cz-field"' + sumAttr(label) + '>' + _czLabel(label, sl.required) +
          _czUpload({ id: id, name: 'custom_photo_' + i, accept: 'image/*', icon: CZ_ICON.cam, required: sl.required,
                      text: 'Add your photo', hint: 'JPG, PNG or WEBP, up to ' + CZ_MAX_MB + ' MB', attrs: ' onchange="previewCustomPhoto(this)"' }) +
          _czErr(id, 'Please add this photo: ' + label) + '</div>';
      });
      html += '</div>';
    }

    else if (key === 'text_fields') {
      if (!sec.fields || sec.fields.length === 0) return;
      html += '<div class="cz-fields">';
      sec.fields.forEach(function(f, i) {
        var id = 'custom_field_' + i, label = f.label || ('Field ' + (i + 1)), max = parseInt(f.max_chars, 10) || 200;
        html += '<div class="cz-field"' + sumAttr(label) + '>' + _czLabel(label, f.required, id) +
          '<div class="cz-in"><input type="text" id="' + id + '" name="' + id + '" placeholder="' + _cxEsc(f.placeholder || ('Enter ' + label.toLowerCase())) + '" maxlength="' + max + '"' + (f.required ? ' required' : '') + ' oninput="_cxCount(this)" autocomplete="off">' +
          '<span class="cz-count" data-count-for="' + id + '">0/' + max + '</span></div>' +
          (f.required ? _czErr(id, 'Please enter: ' + label) : '') + '</div>';
      });
      html += '</div>';
    }

    else if (key === 'select_model') {
      var seen = {}, opts = (sec.options || []).filter(function(o) { var k = String(o).trim().toLowerCase(); if (!k || seen[k]) return false; seen[k] = 1; return true; });
      if (!opts.length) return;
      var mKey = _cxSelKey(sec.title, 'Model'); sel = 'custom_model';
      html += '<div class="cz-opts" role="radiogroup" aria-label="' + _cxEsc(mKey) + '"' + sumAttr(mKey) + '>';
      opts.forEach(function(o, i) { html += _czOpt('custom_model', o, '', false, ' required' + (i === 0 ? ' id="custom_model"' : '')); });
      html += '</div>' + _czErr('custom_model', 'Please choose one option');
    }

    else if (key === 'colour_combos') {
      if (!sec.combos || sec.combos.length === 0) return;
      var cKey = _cxSelKey(sec.title, 'Colour'); sel = 'custom_colour_combo';
      html += '<div class="cz-tiles" role="radiogroup" aria-label="' + _cxEsc(cKey) + '"' + sumAttr(cKey) + '>';
      sec.combos.forEach(function(c, i) {
        var n1 = (c.color1_name || '').trim(), n2 = (c.color2_name || '').trim();
        // Backward-compatible with older combos saved with one freeform "name" field.
        var label = c.name ? c.name : (n1 && n2) ? (n1 + ' / ' + n2) : (n1 || n2 || ('Option ' + (i + 1)));
        var single = !n2 && (!c.color2 || c.color2 === c.color1);
        html += _cxTile('custom_colour_combo', label, c.image_id, single ? (c.color1 || '') : 'linear-gradient(135deg,' + c.color1 + ' 50%,' + c.color2 + ' 50%)', i === 0, c.description);
      });
      html += '</div>';
    }

    else if (key === 'text_colours') {
      // Keep each slot's own position: the server reads custom_tc_<position>.
      var slots = (sec.slots || []).map(function(sl, i) { return { sl: sl, i: i }; }).filter(function(x) { return x.sl.colours && x.sl.colours.length; });
      if (!slots.length) return;
      slots.forEach(function(x) {
        var nm = 'custom_tc_' + x.i, tKey = _cxSelKey(slots.length === 1 ? (sec.title || x.sl.title) : x.sl.title, 'Text Colour');
        if (slots.length === 1) sel = nm;
        html += '<div class="cz-group">' + (slots.length > 1 ? '<div class="cz-lbl">' + _cxEsc(tKey) + '<span class="cz-val" data-sel-for="' + nm + '"></span></div>' : '');
        html += '<div class="cz-tiles" role="radiogroup" aria-label="' + _cxEsc(tKey) + '"' + sumAttr(tKey) + '>';
        x.sl.colours.forEach(function(col, ci) {
          var colourSwatch = col.tri && col.hex2 && col.hex3
            ? 'linear-gradient(135deg,' + col.hex + ' 0 33.33%,' + col.hex2 + ' 33.33% 66.66%,' + col.hex3 + ' 66.66% 100%)'
            : (col.dual && col.hex2) ? 'linear-gradient(135deg,' + col.hex + ' 50%,' + col.hex2 + ' 50%)' : (col.hex || '');
          html += _cxTile(nm, col.name, col.image_id, colourSwatch, false, '', true);
        });
        html += '</div>' + _czErr(nm, 'Please choose a colour') + '</div>';
      });
    }

    else if (key === 'size_options') {
      if (!sec.sizes || sec.sizes.length === 0) return;
      var sKey = _cxSelKey(sec.title, 'Size'); sel = 'custom_size';
      html += '<div class="cz-opts cz-opts-price" role="radiogroup" aria-label="' + _cxEsc(sKey) + '"' + sumAttr(sKey) + '>';
      sec.sizes.forEach(function(sz, i) {
        // Staff fix a TOTAL price (+ optional M.R.P.) per size. Older products only
        // have an "extra" amount, so fall back to base price + extra for those.
        var total = parseFloat(sz.price) || 0, extra = parseFloat(sz.extra_price) || 0, mrp = parseFloat(sz.compare_price) || 0;
        var show = total > 0 ? total : (typeof _BASE_PRICE !== 'undefined' ? Number(_BASE_PRICE) + extra : 0);
        var price = show ? '<span class="cz-price">' + _czMoney(show) + '</span>' + (total > 0 && mrp > total ? '<span class="cz-off"><s>' + _czMoney(mrp) + '</s> ' + Math.round((mrp - total) / mrp * 100) + '% off</span>' : '') : '';
        html += _czOpt('custom_size', sz.label, price, i === 0, ' data-price="' + total + '" data-mrp="' + mrp + '" data-extra="' + extra + '" onchange="syncSizePrice()"');
      });
      html += '</div>';
    }

    else if (key === 'pack_options') {
      if (!sec.packs || sec.packs.length === 0) return;
      sel = 'custom_pack';
      html += '<div class="cz-opts cz-opts-price" role="radiogroup" aria-label="Pack size"' + sumAttr('Pack size') + '>';
      sec.packs.forEach(function(p, i) {
        html += _czOpt('custom_pack', p.label, (parseFloat(p.price) > 0 ? '<span class="cz-price">' + _czMoney(p.price) + '</span>' : '') +
          (p.discount_percent > 0 ? '<span class="cz-off">' + (parseFloat(p.discount_percent) || 0) + '% off</span>' : ''), i === 0);
      });
      html += '</div>';
    }

    else if (key === 'suggestion_box') {
      var sMax = parseInt(sec.max_chars, 10) || 500;
      html += '<div class="cz-in cz-in-area"' + sumAttr('Note') + '><textarea id="custom_suggestion" name="custom_suggestion" rows="3" maxlength="' + sMax + '" placeholder="Anything we should know while making this?" aria-label="' + _cxEsc(sec.title || 'Special instructions') + '" oninput="_cxCount(this)"></textarea>' +
        '<span class="cz-count" data-count-for="custom_suggestion">0/' + sMax + '</span></div>';
    }

    else if (key === 'letters') {
      var lts = (sec.lines || []).map(function(l, i) { return { l: l, i: i }; }).filter(function(x) { return x.l && typeof x.l === 'object'; });
      if (!lts.length) return;
      var lPrices = [];
      html += '<div class="cz-fields" data-lt-charge="' + (sec.charge === 'only' ? 'only' : 'add') + '">';
      lts.forEach(function(x) {
        var l = x.l, id = 'custom_letters_' + x.i, label = String(l.label || '').trim() || ('Letters ' + (x.i + 1));
        var price = Math.max(0, parseFloat(l.price_per_letter) || 0);
        var most = Math.max(1, Math.min(100, parseInt(l.max_letters, 10) || 10));
        var least = Math.max(0, Math.min(parseInt(l.min_letters, 10) || 0, most));
        if (l.required) least = Math.max(least, 1);
        lPrices.push(price);
        html += '<div class="cz-field"' + sumAttr(label) + '>' + _czLabel(label, l.required, id) +
          '<div class="cz-in"><input type="text" class="cz-letters" id="' + id + '" name="' + id + '" maxlength="' + (most * 2) + '"' +
          ' data-lt-price="' + price + '" data-lt-min="' + least + '" data-lt-max="' + most + '" data-lt-only="' + (sec.letters_only === false ? '0' : '1') + '" data-lt-label="' + _cxEsc(label) + '"' +
          ' placeholder="' + _cxEsc(l.placeholder || ('Type your ' + label.toLowerCase())) + '"' + (l.required ? ' required' : '') + ' autocomplete="off" spellcheck="false">' +
          '<span class="cz-count" data-lt-count="' + id + '">0/' + most + '</span></div>' +
          '<div class="cz-lt" data-lt-calc="' + id + '"></div>' +
          _czErr(id, 'Please type: ' + label) + '</div>';
      });
      html += '</div>';
      var lo = Math.min.apply(null, lPrices), hi = Math.max.apply(null, lPrices);
      badge = hi > 0 ? '<span class="cz-badge">' + _czMoney(lo) + (hi !== lo ? '–' + _czMoney(hi) : '') + ' / letter</span>' : '';
    }

    else if (key === 'personalisation') {
      badge = (sec.pricing === 'extra' && sec.extra_price > 0) ? '<span class="cz-badge">+' + _czMoney(sec.extra_price) + '</span>' : '<span class="cz-badge is-free">Free</span>';
      html += _czPersonalise(sec);
    }

    if (html) steps.push({ key: key, title: sec.title, subtitle: sec.subtitle, body: html, sel: sel, badge: badge });
  });

  if (!steps.length) return;
  _persLines = 1;
  container.innerHTML = _buildWizardShell(steps, cfg);

  // One set of listeners on the container, so re-drawing the card never doubles them.
  if (!container.dataset.czBound) {
    container.dataset.czBound = '1';
    container.addEventListener('input', czRefresh);
    container.addEventListener('change', function(e) {
      var r = e.target;
      if (r.type === 'radio') {
        var err = document.getElementById('err_' + r.name); if (err) err.classList.remove('show');
        // Colour linked to a product photo → show that photo in the gallery
        var tile = r.closest('.cz-tile');
        if (tile && tile.dataset.img && typeof showColourImage === 'function') showColourImage(tile.dataset.img);
      }
      czRefresh();
    });
    container.addEventListener('click', function(e) {
      var rm = e.target.closest('[data-cz-rm]'); if (!rm) return;
      e.preventDefault();   // the button sits inside the upload label
      var inp = rm.closest('[data-cz-drop]').querySelector('input[type="file"]');
      inp.value = ''; inp.dispatchEvent(new Event('change', { bubbles: true }));
    });
    ['dragenter', 'dragover', 'dragleave', 'drop'].forEach(function(ev) {
      container.addEventListener(ev, function(e) {
        var z = e.target.closest('[data-cz-drop]'); if (!z) return;
        e.preventDefault();
        z.classList.toggle('is-over', ev === 'dragenter' || ev === 'dragover');
        if (ev === 'drop' && e.dataTransfer && e.dataTransfer.files.length) {
          var one = new DataTransfer(), inp = z.querySelector('input[type="file"]');
          one.items.add(e.dataTransfer.files[0]);
          inp.files = one.files; inp.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
    });
  }
  // Pre-selected (first) colour: show its photo straight away, and keep the
  // gallery from auto-rotating away from the chosen colour.
  var first = container.querySelector('.cz-tile[data-img] input:checked');
  if (first && typeof showColourImage === 'function') showColourImage(first.closest('.cz-tile').dataset.img);
  try { syncSizePrice(); } catch (e) {}   // the first size's fixed price
  czRefresh();
}

// Clears everything the customer filled into the customization area after the
// item is added to the cart, so the previews/selections don't linger.

/* Keep the displayed price + highlighted pill in step with the size radio that is
   actually checked. Runs after the form is (re)built or reset, when the browser
   restores a form (back button), and again right before Add to Cart, so the price
   on screen always matches what is sent to the cart. */
function syncSizePrice() {
  var r = document.querySelector('#addToCartForm input[name="custom_size"]:checked') ||
          document.querySelector('#addToCartForm input[name="selected_size"]:checked');
  if (!r) return;
  if (r.name === 'custom_size' && typeof applyPrice === 'function' && typeof _BASE_PRICE !== 'undefined') {
    var total = parseFloat(r.getAttribute('data-price')) || 0;
    var mrp   = parseFloat(r.getAttribute('data-mrp')) || 0;
    if (total > 0) {
      applyPrice(total, mrp);                       // staff-fixed total price + M.R.P.
    } else {
      var extra = parseFloat(r.getAttribute('data-extra')) || 0;
      applyPrice(_BASE_PRICE + extra, typeof _BASE_MRP !== 'undefined' ? _BASE_MRP : 0);
    }
  } else if (typeof updateSizePrice === 'function') {
    var m = (r.getAttribute('onchange') || '').match(/updateSizePrice\(([-0-9.]+)\)/);
    updateSizePrice(m ? parseFloat(m[1]) : 0);
  }
  var pill = r.closest('.size-pill');
  if (pill) {
    document.querySelectorAll('#addToCartForm .size-pill').forEach(function(p) { p.classList.remove('active'); });
    pill.classList.add('active');
  }
}
// The browser may restore a half-filled form (back button): redraw what depends on it.
window.addEventListener('pageshow', function() {
  setTimeout(function() {
    syncSizePrice();
    var yes = document.querySelector('#customizationFields input[name="personalisation"][value="yes"]');
    if (yes && yes.checked) togglePers(true);
    document.querySelectorAll('#customizationFields .cz-file').forEach(function(f) { if (f.files.length) f.dispatchEvent(new Event('change', { bubbles: true })); });
    if (typeof czRefresh === 'function') czRefresh();
  }, 50);
});

function resetCustomizationForm(form) {
  // 1) JSON-builder fields: re-render them from scratch (regenerates every
  //    photo slot, text field, dropdown, etc. in their pristine state).
  if (typeof initCustomizationRenderer === 'function' && document.getElementById('customizationFields')) {
    try { initCustomizationRenderer(); } catch (e) {}
  }
  // 2) Simple built-in photo upload (customization_type 'photo'/'miniature').
  var photoInput = document.getElementById('photoUpload') || document.getElementById('miniPhotoUpload');
  if (photoInput) photoInput.value = '';
  var photoPreview = document.getElementById('photoPreview');
  if (photoPreview) photoPreview.innerHTML = '<div class="file-upload-icon">📸</div><div class="file-upload-text">Click or drag to upload your photo</div>';
  // 3) Any leftover free-text / instruction inputs inside the form.
  if (form) {
    form.querySelectorAll('input[type="text"], textarea').forEach(function(el) { el.value = ''; });
  }
  // 4) Reset quantity back to 1.
  var qty = document.getElementById('qty');
  if (qty) qty.value = 1;
  if (typeof czRefresh === 'function') czRefresh();
  // 5) The form is back on the first size — put the price back to match it.
  syncSizePrice();
}

/* Upload boxes: checks the file, then shows its thumbnail, name and size in the
   box with Change / Remove. Returns the file's preview address ('' when empty). */
function _czShowFile(input, types) {
  var z = input.closest('[data-cz-drop]'), err = document.getElementById('err_' + input.id);
  if (!z) return '';
  var part = function(n) { return z.querySelector('[data-cz-' + n + ']'); };
  var f = input.files && input.files[0], bad = '';
  if (!z._czEmpty) z._czEmpty = [part('thumb').innerHTML, part('name').textContent, part('info').textContent];
  if (f && !types.test(f.name)) bad = 'That file type isn’t supported. Please use a JPG, PNG or WEBP image.';
  else if (f && f.size > CZ_MAX_MB * 1048576) bad = 'That photo is ' + (f.size / 1048576).toFixed(1) + ' MB. Please use one under ' + CZ_MAX_MB + ' MB.';
  if (bad) { input.value = ''; f = null; }
  if (z._czUrl) { URL.revokeObjectURL(z._czUrl); z._czUrl = ''; }
  z.classList.toggle('is-set', !!f);
  part('rm').hidden = !f;
  part('btn').textContent = f ? 'Change' : 'Upload';
  if (f) {
    z._czUrl = URL.createObjectURL(f);
    var im = document.createElement('img'); im.alt = '';
    im.onerror = function() { if (im.isConnected) part('thumb').innerHTML = z._czEmpty[0]; };   // e.g. iPhone HEIC: valid, but most browsers can't show it
    im.src = z._czUrl;
    part('thumb').textContent = ''; part('thumb').appendChild(im);
    part('name').textContent = f.name;
    part('info').textContent = (f.size >= 1048576 ? (f.size / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(f.size / 1024)) + ' KB') + ' · Added';
  } else {
    part('thumb').innerHTML = z._czEmpty[0]; part('name').textContent = z._czEmpty[1]; part('info').textContent = z._czEmpty[2];
  }
  if (err) {
    if (!err.dataset.text) err.dataset.text = err.textContent;
    err.textContent = bad || err.dataset.text;
    err.classList.toggle('show', !!bad);
  }
  return z._czUrl || '';
}
function previewCustomPhoto(input) { _czShowFile(input, CZ_IMG_EXT); }

// ── PERSONALISATION ───────────────────────────────────
var CZ_FONTS = ['Inter', 'Pacifico', 'Oleo Script', 'Bungee', 'Playfair Display', 'Dancing Script', 'Cinzel', 'Great Vibes'];
function _czLine(i, max) {
  var id = 'pers_line_' + i;
  return '<div class="cz-field"><label class="cz-lbl" for="' + id + '">Line ' + (i + 1) + (i ? ' <small>(optional)</small>' : ' <span class="cz-req" aria-hidden="true">*</span>') + '</label>' +
    '<div class="cz-in"><input type="text" id="' + id + '" name="' + id + '" class="pers-line-input" maxlength="' + max + '" placeholder="' + (i ? 'Add more text' : 'e.g. a name or a date') + '" autocomplete="off" oninput="_cxCount(this);updatePersPreview()">' +
    '<span class="cz-count" data-count-for="' + id + '">0/' + max + '</span></div>' + (i ? '' : _czErr(id, 'Please enter the text to print')) + '</div>';
}
function _czPersonalise(sec) {
  var max = parseInt(sec.max_chars_per_line, 10) || 20, maxLines = parseInt(sec.max_lines, 10) || 3;
  var cost = (sec.pricing === 'extra' && sec.extra_price > 0) ? '+' + _czMoney(sec.extra_price) : 'No extra cost';
  var h = '<div class="cz-opts cz-opts-2" role="radiogroup" aria-label="Personalise">';
  h += '<label class="cz-opt"><input type="radio" name="personalisation" value="no" checked onchange="togglePers(false)"><span class="cz-face"><b>No, thanks</b><small>Keep it as shown</small></span></label>';
  h += '<label class="cz-opt"><input type="radio" name="personalisation" value="yes" onchange="togglePers(true)"><span class="cz-face"><b>Yes, personalise it</b><small>' + _cxEsc(cost) + '</small></span></label></div>';

  h += '<div id="persFields" class="cz-pers" hidden><input type="hidden" name="pers_type" value="both">';
  h += '<div class="cz-pv"><span class="cz-pv-k">Preview</span><img id="persLogoPreviewImg" alt="" hidden><div id="persPreviewText" class="is-empty">Your text shows here</div></div>';
  h += '<div class="cz-fields" id="persLines">' + _czLine(0, max) + '</div>';
  if (maxLines > 1) h += '<button type="button" class="cz-link" id="persAddLine" onclick="addPersLine(' + max + ',' + maxLines + ')">+ Add another line</button>';

  var fonts = (sec.fonts || []).filter(function(f) { return f && f.enabled !== false; }).map(function(f) { return f.name || f; });
  if (!fonts.length) fonts = CZ_FONTS;
  h += '<div class="cz-lbl cz-lbl-gap">Font<span class="cz-val" data-sel-for="pers_font"></span></div><div class="cz-fonts" role="radiogroup" aria-label="Font">';
  fonts.forEach(function(f, i) {
    h += '<label class="cz-opt cz-font"><input type="radio" name="pers_font" value="' + _cxEsc(f) + '"' + (i === 0 ? ' checked' : '') + ' onchange="updatePersPreview()">' +
         '<span class="cz-face"><b style="font-family:&quot;' + _cxEsc(String(f).replace(/["\\;]/g, '')) + '&quot;,sans-serif">Aa</b><small>' + _cxEsc(f) + '</small></span></label>';
  });
  h += '</div>';

  // Font sizes: only when staff added them in Seller Hub
  var sizes = (sec.sizes || []).filter(function(z) { return z && (z.label || z.px); });
  if (sizes.length) {
    h += '<div class="cz-lbl cz-lbl-gap">Text size</div><div class="cz-opts" role="radiogroup" aria-label="Text size">';
    sizes.forEach(function(z, i) {
      var px = parseInt(z.px, 10) || 16, label = z.label || (px + 'px');
      h += '<label class="cz-opt"><input type="radio" name="pers_size" data-px="' + px + '" value="' + _cxEsc(label + ' (' + px + 'px)') + '"' + (i === 0 ? ' checked' : '') + ' onchange="updatePersPreview()"><span class="cz-face"><b>' + _cxEsc(label) + '</b></span></label>';
    });
    h += '</div>';
  }
  h += '<div class="cz-field cz-lbl-gap">' + _czLabel('Your logo', false) +
    _czUpload({ id: 'pers_logo_upload', name: 'pers_logo', accept: 'image/*', icon: CZ_ICON.img, required: false,
                text: 'Add a logo', hint: 'PNG with a clear background works best, up to ' + CZ_MAX_MB + ' MB', attrs: ' onchange="previewPersLogo(this)"' }) +
    _czErr('pers_logo_upload', '') + '</div>';
  return h + '</div>';
}
function togglePers(show) {
  var box = document.getElementById('persFields'), line = document.getElementById('pers_line_0');
  if (box) box.hidden = !show;
  // Once the customer opts in, line 1 must be filled before Add to Cart works;
  // opting out lifts that again.
  if (line) {
    line.required = !!show;
    if (!show) {
      line.classList.remove('field-invalid');
      var err = document.getElementById('err_pers_line_0'); if (err) err.classList.remove('show');
    }
  }
  if (show) document.querySelectorAll('input[name="pers_font"]').forEach(function(f) { loadGoogleFont(f.value); });   // only fetched when needed
  updatePersPreview();
  if (typeof _recheckAddToCartGate === 'function') _recheckAddToCartGate();
}
function updatePersPreview() {
  var out = document.getElementById('persPreviewText'); if (!out) return;
  var lines = Array.prototype.map.call(document.querySelectorAll('.pers-line-input'), function(i) { return i.value.trim(); }).filter(Boolean);
  var size = document.querySelector('input[name="pers_size"]:checked'), font = document.querySelector('input[name="pers_font"]:checked');
  out.textContent = lines.length ? lines.join('\n') : 'Your text shows here';
  out.classList.toggle('is-empty', !lines.length);
  out.style.fontSize = size ? size.dataset.px + 'px' : '';
  out.style.fontFamily = font ? '"' + font.value.replace(/["\\]/g, '') + '", sans-serif' : '';
}
function previewPersLogo(input) {
  var url = _czShowFile(input, CZ_IMG_EXT), img = document.getElementById('persLogoPreviewImg');
  if (img) { img.hidden = !url; img.onerror = function() { img.hidden = true; }; if (url) img.src = url; else img.removeAttribute('src'); }
}
function loadGoogleFont(fontName) {
  if (!fontName || fontName === 'Inter') return;
  var id = 'gf-' + fontName.toLowerCase().replace(/\s+/g, '-');
  if (document.getElementById(id)) return;
  var link = document.createElement('link');
  link.id = id; link.rel = 'stylesheet';
  link.href = 'https://fonts.googleapis.com/css2?family=' + encodeURIComponent(fontName) + '&display=swap';
  document.head.appendChild(link);
}
var _persLines = 1;
function addPersLine(maxC, maxL) {
  var box = document.getElementById('persLines');
  if (!box || _persLines >= maxL) return;
  box.insertAdjacentHTML('beforeend', _czLine(_persLines, maxC));
  _persLines++;
  box.lastElementChild.querySelector('input').focus();
  var btn = document.getElementById('persAddLine'); if (btn) btn.hidden = _persLines >= maxL;
}

function initNavbar() {
  var toggle = document.getElementById('navToggle');
  var nav = document.getElementById('mainNav');
  if(toggle) toggle.addEventListener('click', function(){ nav&&nav.classList.toggle('open'); });
  document.addEventListener('click', function(e){ if(!e.target.closest('.navbar')) nav&&nav.classList.remove('open'); });
  // NOTE: profile dropdown click handling lives in an inline <script> in
  // base.html (not here) so it keeps working even if this file is served
  // stale from cache. Do not re-add a profileTrigger listener here — having
  // two independent toggle handlers on the same button cancels itself out.
}

// ── INIT ──────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', function() {
  initNavbar(); initAddToCart(); initStarRating(); initHelpForm(); initFaqs();
  initCustomizationRenderer();
  initProductImageCycling();
  if(document.getElementById('descAccord')) toggleAccord('descAccord');
  setTimeout(function(){ document.querySelectorAll('.alert').forEach(function(el){ el.style.cssText+='opacity:0;transition:opacity 0.5s'; setTimeout(function(){ el.remove(); },500); }); }, 4000);
});

// ══════════════════════════════════════════════════════
//  CART DRAWER — Professional slide-in panel
// ══════════════════════════════════════════════════════
var CSRF_TOKEN = document.cookie.match(/csrftoken=([^;]+)/);
CSRF_TOKEN = CSRF_TOKEN ? CSRF_TOKEN[1] : '';

function openCartDrawer() {
  document.getElementById('cartDrawer').classList.add('open');
  document.getElementById('cartOverlay').style.display = 'block';
  document.body.style.overflow = 'hidden';
}
// Quick "Add to Cart" straight from a product grid/home card — only used for
// simple, non-customizable products (customizable ones link to View Details
// instead, since they need configuration first).
// Toggle a product's favorite/wishlist state — heart icon on product
// cards and the product detail page.
function toggleFavorite(productId, btn, event) {
  if (event) event.preventDefault();
  var wasFavorited = btn.classList.contains('is-favorited');
  btn.disabled = true;

  fetch('/favorites/toggle/' + productId + '/', {
    method: 'POST',
    headers: { 'X-CSRFToken': CSRF(), 'X-Requested-With': 'XMLHttpRequest' }
  }).then(function (r) {
    if (r.status === 302 || r.redirected) {
      // Not logged in — redirected to login page
      window.location.href = '/accounts/login/?next=' + window.location.pathname;
      throw new Error('redirect');
    }
    return r.json();
  }).then(function (data) {
    btn.disabled = false;
    if (data.need_login) { window.location.href = data.redirect || '/accounts/login/'; return; }
    if (data.success) {
      btn.classList.toggle('is-favorited', data.is_favorited);
      btn.setAttribute('aria-pressed', data.is_favorited ? 'true' : 'false');
      btn.setAttribute('aria-label', data.is_favorited ? 'Remove from favorites' : 'Add to favorites');
      // Little heart-pulse animation on state change
      btn.classList.remove('heart-pulse');
      void btn.offsetWidth; // restart animation
      btn.classList.add('heart-pulse');
      showToast(data.is_favorited ? '❤️ Added to favorites' : 'Removed from favorites', 'success');
      // Update any favorites-count badge in the nav
      var badge = document.getElementById('favBadgeNav');
      if (badge) {
        badge.textContent = data.favorite_count;
        badge.style.display = data.favorite_count > 0 ? 'flex' : 'none';
      }
      // If we're on the My Favorites page, remove the card when unfavorited
      if (!data.is_favorited && document.body.dataset.page === 'favorites') {
        var card = btn.closest('[data-fav-card]');
        if (card) {
          card.style.transition = 'opacity 0.25s, transform 0.25s';
          card.style.opacity = '0';
          card.style.transform = 'scale(0.92)';
          setTimeout(function () { card.remove(); }, 250);
        }
      }
    }
  }).catch(function (err) {
    btn.disabled = false;
    if (err.message !== 'redirect') {
      showToast('⚠️ Could not update favorites right now.', 'error');
    }
  });
}

function quickAddToCart(productId, btn) {
  var originalHTML = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = 'Adding…';

  fetch('/cart/add/' + productId + '/', {
    method: 'POST',
    headers: { 'X-CSRFToken': CSRF(), 'X-Requested-With': 'XMLHttpRequest' },
    body: new URLSearchParams({ quantity: 1 })
  }).then(function (r) { return r.json(); }).then(function (data) {
    btn.disabled = false;
    btn.innerHTML = originalHTML;
    if (data.success) {
      var badge = document.getElementById('cartBadgeNav');
      if (badge) { badge.textContent = data.cart_count; badge.style.display = 'flex'; }
      showToast('Added to cart!', 'success');
      if (typeof refreshCartDrawer === 'function') refreshCartDrawer();
    } else if (data.need_login) {
      window.location.href = data.redirect || '/accounts/login/';
    } else {
      showToast(data.message || 'Could not add to cart.', 'error');
    }
  }).catch(function () {
    btn.disabled = false;
    btn.innerHTML = originalHTML;
    showToast('⚠️ Network issue — please try again.', 'error');
  });
}

function refreshCartDrawer(callback) {
  fetch('/cart/drawer/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
    .then(function(r) { return r.text(); })
    .then(function(html) {
      var drawer = document.getElementById('cartDrawer');
      if (drawer) drawer.innerHTML = html;
      if (typeof callback === 'function') callback();
    })
    .catch(function() {
      // If this fails, the drawer just keeps its last known content — still
      // open it so the customer isn't left with no feedback at all.
      if (typeof callback === 'function') callback();
    });
}
function closeCartDrawer() {
  document.getElementById('cartDrawer').classList.remove('open');
  document.getElementById('cartOverlay').style.display = 'none';
  document.body.style.overflow = '';
}

var _cartBusy = {};
function _cartCsrf() {
  var m = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
  if (m) return decodeURIComponent(m[1]);
  return (typeof CSRF_TOKEN !== 'undefined') ? CSRF_TOKEN : '';
}
function _cdMoney(n) {
  n = parseFloat(n) || 0;
  return Math.abs(n - Math.round(n)) < 0.005 ? String(Math.round(n)) : n.toFixed(2);
}
function drawerUpdateCart(itemId, action) {
  if (_cartBusy[itemId]) return;           // ignore double-taps while a request is running
  _cartBusy[itemId] = true;
  var rowEl = document.getElementById('drawer-item-' + itemId);
  if (rowEl) rowEl.style.opacity = '0.55';
  fetch('/cart/update/' + itemId + '/', {
    method: 'POST',
    headers: { 'X-CSRFToken': _cartCsrf(), 'X-Requested-With': 'XMLHttpRequest', 'Content-Type': 'application/x-www-form-urlencoded' },
    body: 'action=' + action
  }).then(function(r) {
    if (!r.ok) throw new Error('http ' + r.status);
    return r.json();
  }).then(function(data) {
    _cartBusy[itemId] = false;
    if (!data.success) throw new Error('not ok');
    if (data.limit_message) showToast('⚠️ ' + data.limit_message, 'error');
    if (action === 'remove' || data.removed || data.already_removed) {
      var el = document.getElementById('drawer-item-' + itemId);
      if (el) el.remove();
      var items = document.querySelectorAll('.cart-drawer-item');
      // Last item gone: reload the drawer so it shows the empty state (and no checkout bar)
      if (items.length === 0 && typeof refreshCartDrawer === 'function') refreshCartDrawer();
    } else {
      if (rowEl) rowEl.style.opacity = '';
      var qEl = document.getElementById('drawer-qty-' + itemId);
      if (qEl) qEl.textContent = data.quantity;
      var pEl = document.getElementById('drawer-price-' + itemId);
      if (pEl) pEl.textContent = '₹' + parseFloat(data.item_total || 0).toFixed(2);
    }
    // Update totals
    var totalEl = document.getElementById('drawerTotal');
    if (totalEl) totalEl.textContent = '₹' + parseFloat(data.cart_total || 0).toFixed(2);
    var subEl = document.getElementById('drawerSubtotal');
    if (subEl) subEl.textContent = '₹' + parseFloat(data.cart_subtotal || 0).toFixed(2);
    var dParcelRow = document.getElementById('drawerParcelChargeRow');
    var dParcelEl = document.getElementById('drawerParcelCharge');
    if (dParcelEl) dParcelEl.textContent = '₹' + parseFloat(data.cart_parcel_charge || 0).toFixed(2);
    if (dParcelRow) dParcelRow.style.display = (data.cart_parcel_charge > 0) ? 'flex' : 'none';
    // Update nav badge
    var badge = document.getElementById('cartBadgeNav');
    if (badge) {
      var count = data.cart_count || 0;
      badge.textContent = count;
      badge.style.display = count > 0 ? 'flex' : 'none';
    }
    var countLabel = document.getElementById('cartCountLabel');
    if (countLabel) countLabel.textContent = data.cart_count || 0;
    var _n = data.cart_count || 0, _w = _n === 1 ? 'item' : 'items';
    document.querySelectorAll('#cartDrawer [data-cd-items]').forEach(function (e) { e.textContent = _n + ' ' + _w; });
    document.querySelectorAll('#cartDrawer [data-cd-word]').forEach(function (e) { e.textContent = _w; });
    if (pEl && data.item_total !== undefined) pEl.textContent = '₹' + _cdMoney(data.item_total);
    if (totalEl) totalEl.textContent = '₹' + _cdMoney(data.cart_total);
    if (subEl) subEl.textContent = '₹' + _cdMoney(data.cart_subtotal);
  }).catch(function() {
    // Anything went wrong (expired session, network, stale page): never fail
    // silently — tell the customer and reload the cart from the server.
    _cartBusy[itemId] = false;
    if (typeof showToast === 'function') showToast('Cart refreshed — please try again.', 'info');
    if (typeof refreshCartDrawer === 'function') refreshCartDrawer();
  });
}

function toggleDrawerCoupon() {
  var s = document.getElementById('drawerCouponSection');
  if (s) s.style.display = s.style.display === 'none' ? 'block' : 'none';
}
function toggleDrawerNotes() {
  var s = document.getElementById('drawerNotesArea');
  if (s) s.style.display = s.style.display === 'none' ? 'block' : 'none';
}
function applyThisCoupon(code) {
  var input = document.getElementById('drawerCouponInput');
  if (input) { input.value = code; applyDrawerCoupon(); }
}
function applyDrawerCoupon() {
  var code = (document.getElementById('drawerCouponInput') || {}).value || '';
  if (!code.trim()) return;
  fetch('/cart/coupon/', {
    method: 'POST',
    headers: { 'X-CSRFToken': CSRF_TOKEN, 'Content-Type': 'application/x-www-form-urlencoded' },
    body: 'coupon_code=' + encodeURIComponent(code.trim())
  }).then(function(r) { return r.json(); }).then(function(data) {
    var msg = document.getElementById('drawerCouponMsg');
    if (data.success) {
      if (msg) { msg.textContent = ''; }
      var totalEl = document.getElementById('drawerTotal');
      if (totalEl) totalEl.textContent = '₹' + parseFloat(data.total).toFixed(2);
      var codeEl = document.getElementById('drawerAppliedCode');
      if (codeEl) codeEl.textContent = code.trim().toUpperCase();
      var savingEl = document.getElementById('drawerAppliedSaving');
      if (savingEl) savingEl.textContent = Math.round(parseFloat(data.discount_amount || 0));
      var badge = document.getElementById('drawerAppliedCouponBadge');
      if (badge) badge.style.display = 'flex';
      var formRow = document.getElementById('drawerCouponFormRow');
      if (formRow) formRow.style.display = 'none';
      var avail = document.getElementById('drawerAvailableCoupons');
      if (avail) avail.style.display = 'none';
    } else {
      if (msg) { msg.textContent = data.message; msg.style.color = 'var(--red)'; }
    }
  });
}
function removeDrawerCoupon() {
  fetch('/cart/remove-coupon/', {
    method: 'POST',
    headers: { 'X-CSRFToken': CSRF_TOKEN }
  }).then(function(r) { return r.json(); }).then(function(data) {
    var totalEl = document.getElementById('drawerTotal');
    if (totalEl && data.total !== undefined) totalEl.textContent = '₹' + parseFloat(data.total).toFixed(2);
    var badge = document.getElementById('drawerAppliedCouponBadge');
    if (badge) badge.style.display = 'none';
    var formRow = document.getElementById('drawerCouponFormRow');
    if (formRow) formRow.style.display = 'block';
    var avail = document.getElementById('drawerAvailableCoupons');
    if (avail) avail.style.display = 'block';
    var input = document.getElementById('drawerCouponInput');
    if (input) input.value = '';
    var msg = document.getElementById('drawerCouponMsg');
    if (msg) msg.textContent = '';
  });
}
var _drawerGiftWrapBusy = false;
function toggleDrawerGiftWrap() {
  var cb = document.getElementById('drawerGiftWrap');
  if (_drawerGiftWrapBusy) { if(cb) cb.checked=!cb.checked; return; }
  _drawerGiftWrapBusy = true;
  fetch('/cart/gift-wrap/', {
    method: 'POST',
    headers: { 'X-CSRFToken': CSRF_TOKEN }
  }).then(function(r) { return r.json(); }).then(function(data) {
    if (cb) cb.checked = !!data.gift_wrap;
    var totalEl = document.getElementById('drawerTotal');
    if (totalEl && data.total !== undefined) totalEl.textContent = '₹' + parseFloat(data.total).toFixed(2);
  }).catch(function(){ if(cb) cb.checked=!cb.checked; })
    .finally(function(){ _drawerGiftWrapBusy=false; });
}



/* ── Long-press / hover product image cycling ─────────────────────────────
   Mobile: hold finger ≥500ms → images cycle every 700ms. Release → revert.
   Desktop: hover card → images cycle. Mouse-leave → revert.
   ───────────────────────────────────────────────────────────────────────── */
function initProductImageCycling() {
  document.querySelectorAll('.product-img-wrap[data-images]').forEach(function(wrap) {
    var rawUrls = (wrap.getAttribute('data-images') || '').split('|').filter(Boolean);
    if (rawUrls.length <= 1) return;
    var imgEl = wrap.querySelector('.prod-cycle-img');
    if (!imgEl) return;
    var origSrc = imgEl.src;
    var idx = 0;
    var holdTimer = null;
    var cycleTimer = null;
    function startCycle() {
      idx = 0;
      cycleTimer = setInterval(function() {
        idx = (idx + 1) % rawUrls.length;
        imgEl.src = rawUrls[idx];
      }, 700);
    }
    function stopCycle() {
      clearTimeout(holdTimer); clearInterval(cycleTimer);
      holdTimer = cycleTimer = null;
      imgEl.src = origSrc; idx = 0;
    }
    wrap.addEventListener('touchstart',  function() { holdTimer = setTimeout(startCycle, 500); }, {passive:true});
    wrap.addEventListener('touchend',    stopCycle, {passive:true});
    wrap.addEventListener('touchcancel', stopCycle, {passive:true});
    wrap.addEventListener('mouseenter', startCycle);
    wrap.addEventListener('mouseleave', stopCycle);
  });
}
/* ══════════════════════════════════════════════════════════════════════════
   SCROLL REVEAL — product cards & sections animate in as the user scrolls
══════════════════════════════════════════════════════════════════════════ */
function initScrollReveal() {
  if (!('IntersectionObserver' in window)) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  var selectors = '.product-card, .yml-card, .find-piece-grid .fp-card, .review-card, .rvs-item';
  var els = Array.prototype.slice.call(document.querySelectorAll(selectors));
  if (!els.length) return;

  // Stagger siblings inside the same grid so each row cascades left-to-right
  els.forEach(function (el) {
    var siblings = el.parentElement ? Array.prototype.filter.call(el.parentElement.children, function (c) {
      return c.classList && (c.classList.contains('product-card') || c.classList.contains('yml-card') ||
             c.classList.contains('fp-card') || c.classList.contains('review-card') ||
             c.classList.contains('rvs-item'));
    }) : [el];
    var idx = siblings.indexOf(el);
    el.style.setProperty('--sr-delay', ((idx % 4) * 90) + 'ms');
    el.classList.add('sr-item');
  });

  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (entry) {
      if (entry.isIntersecting) {
        entry.target.classList.add('sr-in');
        io.unobserve(entry.target);
      }
    });
  }, { threshold: 0.1, rootMargin: '0px 0px -5% 0px' });

  els.forEach(function (el) { io.observe(el); });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initScrollReveal);
} else {
  initScrollReveal();
}


// ── Whole product card is clickable (image, name, price, empty space) ──
document.addEventListener('click', function (e) {
  var card = e.target.closest('.product-card[data-href]');
  if (!card) return;
  if (e.target.closest('a, button, input, select, textarea, label')) return;
  window.location.href = card.getAttribute('data-href');
});


// Coming back to the product page with the browser's Back button restores the
// page exactly as it was left — including the Buy button stuck on "Please wait…".
// Put the buttons back to normal whenever the page is shown again.
window.addEventListener('pageshow', function () {
  var b = document.getElementById('buyNowBtn');
  if (b && b.dataset.orig) {
    b.disabled = false;
    b.innerHTML = b.dataset.orig;
    delete b.dataset.orig;
    if (window.refreshBuyTotal) window.refreshBuyTotal();
  }
  var a = document.getElementById('addCartBtn');
  if (a && a.textContent.trim() === 'Adding…') { a.innerHTML = 'Add to Cart'; a.classList.remove('btn-locked'); }
});


/* ══════════════════════════════════════════════════════════════════════════
   CATEGORY MARQUEE — single row, auto-scrolls right → left, endless loop.
   Pauses on hover/touch/drag; user can still swipe or drag manually.
══════════════════════════════════════════════════════════════════════════ */
(function initCategoryMarquee() {
  function setup() {
    var box = document.getElementById('fpMarquee');
    if (!box) return;
    var track = box.querySelector('.fp-marquee-track');
    var originals = Array.prototype.slice.call(track.children);
    if (!originals.length) return;

    var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var loopW = 0, pos = 0, paused = false, dragging = false, resumeT = null;
    var SPEED = 40; // px per second

    function build() {
      Array.prototype.slice.call(track.querySelectorAll('[data-clone]')).forEach(function (n) { n.remove(); });
      var gap = parseFloat(getComputedStyle(track).columnGap || getComputedStyle(track).gap) || 0;
      var setW = originals.reduce(function (s, el) { return s + el.offsetWidth + gap; }, 0);
      if (!setW) return;
      loopW = setW;
      var copies = Math.ceil(box.clientWidth / setW) + 1;
      for (var c = 0; c < copies; c++) {
        originals.forEach(function (el) {
          var cl = el.cloneNode(true);
          cl.setAttribute('data-clone', '1');
          cl.setAttribute('aria-hidden', 'true');
          cl.setAttribute('tabindex', '-1');
          track.appendChild(cl);
        });
      }
    }

    function pauseBriefly() {
      paused = true;
      clearTimeout(resumeT);
      resumeT = setTimeout(function () { paused = false; }, 1800);
    }

    build();
    if (reduce) return; // keep it a normal swipeable row

    var last = performance.now();
    function tick(now) {
      var dt = Math.min(now - last, 64) / 1000;
      last = now;
      if (!paused && !dragging && loopW) {
        pos += SPEED * dt;
        if (pos >= loopW) pos -= loopW;
        box.scrollLeft = pos;
      }
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);

    // keep position in sync when the user scrolls manually, and wrap seamlessly
    box.addEventListener('scroll', function () {
      if (!paused && !dragging) return;
      pos = box.scrollLeft;
      if (pos >= loopW) { pos -= loopW; box.scrollLeft = pos; }
      else if (pos <= 0 && loopW) { pos += loopW; box.scrollLeft = pos; }
    }, { passive: true });

    box.addEventListener('mouseenter', function () { paused = true; });
    box.addEventListener('mouseleave', function () { if (!dragging) paused = false; });
    box.addEventListener('touchstart', function () { paused = true; clearTimeout(resumeT); }, { passive: true });
    box.addEventListener('touchend', pauseBriefly, { passive: true });
    box.addEventListener('touchcancel', pauseBriefly, { passive: true });
    box.addEventListener('wheel', pauseBriefly, { passive: true });

    // mouse drag (desktop)
    var startX = 0, startS = 0, moved = false;
    box.addEventListener('mousedown', function (e) {
      dragging = true; moved = false; startX = e.pageX; startS = box.scrollLeft;
      box.classList.add('is-dragging');
    });
    window.addEventListener('mousemove', function (e) {
      if (!dragging) return;
      var dx = e.pageX - startX;
      if (Math.abs(dx) > 4) moved = true;
      box.scrollLeft = startS - dx;
    });
    window.addEventListener('mouseup', function () {
      if (!dragging) return;
      dragging = false; box.classList.remove('is-dragging');
      pos = box.scrollLeft;
    });
    box.addEventListener('click', function (e) { if (moved) { e.preventDefault(); moved = false; } }, true);
    box.addEventListener('dragstart', function (e) { e.preventDefault(); });

    var rt;
    window.addEventListener('resize', function () {
      clearTimeout(rt);
      rt = setTimeout(function () { pos = 0; box.scrollLeft = 0; build(); }, 200);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup);
  else setup();
})();


/* ══════════════════════════════════════════════════════════════════════════
   QUICK ADD — the yellow "+" on product photos (home page, product lists).
   First tap puts 1 in the cart and the button opens into  🗑 1 + .
   Every card for the same product on the page stays in step.
══════════════════════════════════════════════════════════════════════════ */
(function initQuickAdd() {
  var lines = {};                       // product id -> [cart item id, quantity]
  try { lines = JSON.parse((document.getElementById('cartLinesData') || {}).textContent || '{}') || {}; } catch (e) { lines = {}; }
  var busy = {};

  function boxes(pid) { return document.querySelectorAll('.qa[data-qa="' + pid + '"]'); }
  function render(pid) {
    var l = lines[pid], qty = l ? l[1] : 0;
    boxes(pid).forEach(function (q) {
      var name = q.getAttribute('data-name') || 'this item';
      q.classList.toggle('is-on', qty > 0);
      q.classList.toggle('is-multi', qty > 1);
      q.querySelector('.qa-n').textContent = qty > 0 ? qty : '';
      var dec = q.querySelector('.qa-dec'), inc = q.querySelector('.qa-inc');
      dec.tabIndex = qty > 0 ? 0 : -1;
      dec.setAttribute('aria-label', qty > 1 ? 'Remove one ' + name : 'Remove ' + name + ' from cart');
      inc.setAttribute('aria-label', qty > 0 ? 'Add one more ' + name + ' (' + qty + ' in cart)' : 'Add ' + name + ' to cart');
    });
  }
  function setBusy(pid, on) { busy[pid] = on; boxes(pid).forEach(function (q) { q.classList.toggle('is-busy', on); }); }

  function setBadge(count) {
    var badge = document.getElementById('cartBadgeNav');
    if (badge) { badge.textContent = count; badge.style.display = count > 0 ? 'flex' : 'none'; }
    var label = document.getElementById('cartCountLabel');
    if (label) label.textContent = count;
    var btn = document.getElementById('cartToggleBtn');
    if (btn) btn.setAttribute('aria-label', 'Cart (' + count + ' items)');
  }
  function visible(el) {
    if (!el) return null;
    var r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight) ? el : null;
  }
  function cartTarget() {
    var bn = document.querySelector('.bn-item[href$="/cart/"] .bn-ico-wrap');
    return visible(bn) || visible(document.getElementById('cartToggleBtn'));
  }
  function bump() {
    [document.getElementById('cartBadgeNav'), document.getElementById('bnCartCount'), cartTarget()].forEach(function (el) {
      if (!el) return;
      el.classList.remove('cart-bump'); void el.offsetWidth; el.classList.add('cart-bump');
    });
  }
  function pop(box) {
    box.classList.add('is-pop');
    clearTimeout(box._popT);
    box._popT = setTimeout(function () { box.classList.remove('is-pop'); }, 1400);
  }
  function syncDrawer() { if (typeof refreshCartDrawer === 'function') refreshCartDrawer(); }
  function post(url, body) {
    return fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'X-CSRFToken': _cartCsrf(), 'X-Requested-With': 'XMLHttpRequest', 'Content-Type': 'application/x-www-form-urlencoded' },
      body: body
    }).then(function (r) { return r.json().catch(function () { throw new Error('bad'); }); });
  }

  function add(pid, box) {
    setBusy(pid, true);
    post('/cart/add/' + pid + '/', 'quantity=1').then(function (d) {
      setBusy(pid, false);
      if (d.need_login) { window.location.href = (d.redirect || '/accounts/login/').split('?')[0] + '?next=' + encodeURIComponent(location.pathname + location.search); return; }
      if (!d.success) { showToast(d.message || 'Could not add this item.', 'error'); return; }
      lines[pid] = [d.item_id, d.quantity || 1];
      render(pid); pop(box); bump(); setBadge(d.cart_count || 0); syncDrawer();
    }).catch(function () { setBusy(pid, false); showToast('Network issue — please try again.', 'error'); });
  }
  function change(pid, box, action) {
    var l = lines[pid]; if (!l) return;
    setBusy(pid, true);
    post('/cart/update/' + l[0] + '/', 'action=' + action).then(function (d) {
      setBusy(pid, false);
      if (!d.success) throw new Error('not ok');
      if (d.limit_message) showToast(d.limit_message, 'error');
      if (d.removed || d.already_removed || !d.quantity) delete lines[pid];
      else lines[pid] = [l[0], d.quantity];
      render(pid); setBadge(d.cart_count || 0); syncDrawer();
      if (action === 'increase' && !d.limit_message) bump();
      if (!lines[pid]) showToast('Removed from cart', 'info');
    }).catch(function () { setBusy(pid, false); showToast('Could not update your cart — please try again.', 'error'); });
  }

  document.addEventListener('click', function (e) {
    var btn = e.target.closest('.qa [data-qa-inc], .qa [data-qa-dec]');
    if (!btn) return;
    var box = btn.closest('.qa'), pid = box.getAttribute('data-qa');
    e.preventDefault(); e.stopPropagation();
    if (busy[pid]) return;
    if (btn.hasAttribute('data-qa-dec')) change(pid, box, 'decrease');
    else if (lines[pid]) change(pid, box, 'increase');
    else add(pid, box);
  });

  function start() {
    var seen = {};
    document.querySelectorAll('.qa[data-qa]').forEach(function (q) { seen[q.getAttribute('data-qa')] = 1; });
    Object.keys(seen).forEach(render);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
