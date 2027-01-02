/**
 * CraftX3D — Field Customization Builder v2
 * Fixed: event listener accumulation, class field compatibility
 */
(function() {
'use strict';

// ── CSS ──────────────────────────────────────────────────
var style = document.createElement('style');
style.textContent = [
'.cb-wrap{display:flex;flex-direction:column;gap:12px}',
'.cb-card{background:#fff;border:1.5px solid var(--m-border,#E5E7EB);border-radius:12px;overflow:hidden}',
'.cb-header-card{padding:20px}',
'.cb-section-card{transition:box-shadow 0.2s;cursor:grab}',
'.cb-section-card.cb-dragging{opacity:0.5;box-shadow:0 0 0 2px var(--m-accent,#F5A623)}',
'.cb-section-card.cb-drag-over{box-shadow:0 0 0 3px var(--m-accent,#F5A623)}',
'.cb-section-header{display:flex;align-items:center;gap:10px;padding:14px 16px;user-select:none}',
'.cb-drag-handle{color:#9CA3AF;font-size:1rem;flex-shrink:0}',
'.cb-section-label{font-weight:700;font-size:0.88rem;flex:1}',
'.cb-expand-btn{background:#F3F4F6;border:1.5px solid #E5E7EB;border-radius:6px;padding:3px 8px;cursor:pointer;font-size:0.72rem;color:#6B7280}',
'.cb-section-body{display:none;padding:16px 20px;border-top:1px solid #E5E7EB;flex-direction:column;gap:14px}',
'.cb-section-body.cb-open{display:flex}',
'.cb-field-row{display:flex;flex-direction:column;gap:6px}',
'.cb-label{font-size:0.82rem;font-weight:600;color:#1C1C2E}',
'.cb-label-sm{font-size:0.75rem;font-weight:600;color:#6B7280;margin-bottom:4px;display:block}',
'.cb-row{display:flex;gap:16px;align-items:flex-start}',
'.cb-order-hint{font-size:0.75rem;color:#9CA3AF;margin-top:12px;background:#F9FAFB;border-radius:6px;padding:8px 10px}',
'.cb-item-row{display:flex;align-items:flex-start;gap:10px;padding:10px 12px;background:#F9FAFB;border-radius:8px;margin-bottom:8px}',
'.cb-item-header{font-weight:700;font-size:0.82rem;margin-bottom:10px;display:flex;align-items:center;justify-content:space-between}',
'.cb-item-num{min-width:22px;height:22px;background:#6B7280;color:#fff;border-radius:50%;font-size:0.65rem;font-weight:800;display:flex;align-items:center;justify-content:center;flex-shrink:0;margin-top:8px}',
'.cb-remove-btn{background:none;border:none;color:#EF4444;cursor:pointer;font-size:0.9rem;padding:4px 6px;flex-shrink:0;margin-top:4px}',
'.cb-remove-btn-inline{background:#EF4444;color:#fff;border:none;border-radius:4px;padding:2px 8px;cursor:pointer;font-size:0.7rem}',
'.cb-add-btn{padding:8px 14px;background:#F9FAFB;border:2px dashed #E5E7EB;border-radius:8px;font-size:0.8rem;color:#9CA3AF;cursor:pointer;transition:all 0.2s;margin-top:4px;width:auto;display:inline-block}',
'.cb-add-btn:hover{border-color:#F5A623;color:#F5A623}',
'.cb-add-btn-sm{padding:5px 10px;background:#F9FAFB;border:1.5px dashed #E5E7EB;border-radius:6px;font-size:0.75rem;color:#9CA3AF;cursor:pointer;margin-top:6px;display:inline-block}',
'.cb-add-btn-sm:hover{border-color:#F5A623;color:#F5A623}',
'.cb-field-grid{display:grid;grid-template-columns:1fr 110px 1fr auto;gap:8px;flex:1}',
'.cb-field-grid-4{display:grid;grid-template-columns:1fr 80px 90px 80px;gap:8px;flex:1}',
'.cb-combo-field-grid{display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:10px;flex:1}',
'.cb-inline-label{display:flex;align-items:center;gap:6px;font-size:0.82rem;white-space:nowrap;margin-top:8px}',
'.cb-color-input{width:36px;height:32px;border:1.5px solid #E5E7EB;border-radius:6px;cursor:pointer;padding:2px}',
'.cb-color-preview{width:26px;height:26px;border-radius:6px;border:1.5px solid #E5E7EB;flex-shrink:0;display:inline-block;margin-left:4px;vertical-align:middle}',
'.cb-tc-slot{border:1px solid #E5E7EB;border-radius:8px;padding:14px;margin-bottom:10px}',
'.cb-tc-header{font-weight:700;font-size:0.85rem;margin-bottom:10px;color:#1C1C2E}',
'.cb-info-box{background:#FFF7ED;border-left:3px solid #F5A623;border-radius:0 8px 8px 0;padding:10px 14px;font-size:0.78rem;color:#92400E}',
'.cb-radio{display:flex;align-items:center;gap:6px;font-size:0.85rem;cursor:pointer}',
'.cb-slots-list{display:flex;flex-direction:column}',
'.cb-combo-row{align-items:flex-start;flex-direction:column}',
'.cb-img-pick{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}',
'.cb-img-opt{width:46px;height:46px;border-radius:8px;border:2px solid #E5E7EB;overflow:hidden;cursor:pointer;padding:0;background:#fff;position:relative;display:flex;align-items:center;justify-content:center;font-size:0.62rem;color:#6B7280;font-weight:700}',
'.cb-img-opt img{width:100%;height:100%;object-fit:cover;display:block}',
'.cb-img-opt.cb-sel{border-color:#1A9B77;box-shadow:0 0 0 2px rgba(26,155,119,.25)}',
'.cb-size-grid{display:grid;grid-template-columns:1fr 120px 120px;gap:8px;flex:1;align-items:end}',
'@media(max-width:640px){.cb-size-grid{grid-template-columns:1fr 1fr}.cb-field-grid{grid-template-columns:1fr}.cb-field-grid-4{grid-template-columns:1fr 1fr}.cb-combo-field-grid{grid-template-columns:1fr}}',
'/* ── pro look ── */',
'.cb-wrap{gap:10px}',
'.cb-card{border:1px solid #E3E6EA;border-radius:12px;box-shadow:0 1px 2px rgba(16,24,40,.04)}',
'.cb-header-card{padding:16px 18px;background:#fff}',
'.cb-row{align-items:flex-end;gap:14px}',
'.cb-label{display:block;font-size:.8rem;font-weight:700;color:#1F2937;margin-bottom:6px}',
'.cb-muted{font-weight:500;color:#9CA3AF;margin-left:4px}',
'.cb-head-sw{flex:none;padding-bottom:9px}',
'.cb-order-hint{display:flex;gap:8px;align-items:flex-start;margin-top:12px;padding:10px 12px;border-radius:9px;background:#F5F8FF;color:#3B4A6B;font-size:.78rem;line-height:1.45}',
'.cb-order-hint>svg{flex:none;color:#2A55E5;margin-top:1px;width:16px;height:16px}',
'.cb-order-hint b{color:#111}',
'.cb-grip-mini{display:inline-flex;vertical-align:-3px;color:#6B7280}',
'.cb-grip-mini svg{width:14px;height:14px}',
'#cbOrderList{display:flex;flex-direction:column;gap:8px}',
'.cb-section-card{cursor:default;background:#fff}',
'.cb-section-card.cb-on{border-color:#C9D6F8}',
'.cb-section-card.cb-dragging{opacity:.55}',
'.cb-section-card.cb-drag-over{box-shadow:0 0 0 2px #2A55E5}',
'.cb-section-header{gap:10px;padding:10px 12px}',
'.cb-drag-handle{cursor:grab;color:#B0B6BE;display:flex;padding:4px 2px;border-radius:6px}',
'.cb-drag-handle:hover{color:#4B5563;background:#F3F4F6}',
'.cb-step-n{width:20px;height:20px;border-radius:50%;background:#F1F2F4;color:#6B7280;font-size:.68rem;font-weight:800;display:flex;align-items:center;justify-content:center;flex:none}',
'.cb-on .cb-step-n{background:#2A55E5;color:#fff}',
'.cb-sec-ico{width:34px;height:34px;border-radius:9px;background:#F3F4F6;color:#6B7280;display:flex;align-items:center;justify-content:center;flex:none}',
'.cb-on .cb-sec-ico{background:#EEF3FF;color:#2A55E5}',
'.cb-sec-title{flex:1 1 auto;min-width:0;display:flex;flex-direction:column;align-items:flex-start;gap:1px;border:0;background:none;padding:0;text-align:left;cursor:pointer;font:inherit}',
'.cb-section-label{font-size:.88rem;font-weight:700;color:#111}',
'.cb-sec-desc{font-size:.75rem;color:#6B7280;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}',
'.cb-sec-sum{flex:none;font-size:.72rem;font-weight:700;color:#2A55E5;background:#EEF3FF;border-radius:999px;padding:3px 9px}',
'.cb-sec-sum:empty{display:none}',
'.cb-move{display:inline-flex;gap:0;flex:none}',
'.cb-mv{width:28px;height:30px;border:0;border-radius:7px;background:none;color:#6B7280;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0}',
'.cb-mv:hover:not(:disabled){background:#F1F2F4;color:#111}',
'.cb-mv:disabled{opacity:.3;cursor:default}',
'.cb-mv svg{width:16px;height:16px}',
'.cb-sw{flex:none}',
'.cb-sw .sc-switch-label{min-width:24px}',
'.cb-expand-btn{width:32px;height:32px;border-radius:8px;border:1px solid #E3E6EA;background:#fff;padding:0;display:flex;align-items:center;justify-content:center;color:#4B5563;flex:none}',
'.cb-expand-btn svg{transition:transform .2s}',
'.cb-expand-btn.is-open svg{transform:rotate(180deg)}',
'.cb-section-body{padding:14px 16px 16px;background:#FAFBFC;border-top:1px solid #EEF0F2;gap:12px}',
'.cb-sec-inner{display:flex;flex-direction:column;gap:12px}',
'.cb-label-sm{font-size:.72rem;font-weight:700;color:#4B5563;text-transform:none;margin-bottom:4px}',
'.cb-item-row{background:#fff;border:1px solid #E6E8EB;border-radius:10px;padding:10px 12px;margin-bottom:8px;align-items:center}',
'.cb-item-num{background:#EEF3FF;color:#2A55E5;margin-top:0}',
'.cb-item-header{font-size:.8rem;color:#111}',
'.cb-remove-btn,.cb-remove-btn-inline{width:32px;height:32px;margin:0;padding:0;border:0;border-radius:8px;background:none;color:#9CA3AF;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;flex:none}',
'.cb-remove-btn:hover,.cb-remove-btn-inline:hover{background:#FDECEC;color:#C62828}',
'.cb-remove-btn svg,.cb-remove-btn-inline svg{width:16px;height:16px}',
'.cb-add-btn,.cb-add-btn-sm{align-self:flex-start;background:#fff;border:1px solid #C9D6F8;color:#2A55E5;font-weight:700;border-radius:8px;padding:7px 12px;font-size:.78rem;margin-top:2px}',
'.cb-add-btn:hover,.cb-add-btn-sm:hover{border-color:#2A55E5;color:#1E40AF;background:#F5F8FF}',
'.cb-info-box{background:#F5F8FF;border-left:3px solid #2A55E5;color:#3B4A6B}',
'.cb-tc-slot{background:#fff;border-color:#E6E8EB;border-radius:10px}',
'.cb-tc-controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap}',
'.cb-tc-modes{display:inline-flex;align-items:center;padding:3px;background:#F3F4F6;border:1px solid #E5E7EB;border-radius:9px;gap:2px}',
'.cb-tc-mode{border:0;border-radius:6px;padding:5px 8px;background:transparent;color:#6B7280;font-size:.7rem;font-weight:700;cursor:pointer;white-space:nowrap}',
'.cb-tc-mode:hover{color:#1F2937;background:#fff}',
'.cb-tc-mode.is-active{background:#fff;color:#2A55E5;box-shadow:0 1px 3px rgba(16,24,40,.12)}',
'.cb-tc-swatches{display:flex;align-items:center;gap:4px}',
'.cb-color-input{width:38px;height:34px;border-radius:8px}',
'.cb-img-opt.cb-sel{border-color:#2A55E5;box-shadow:0 0 0 2px rgba(42,85,229,.2)}',
'@media(max-width:640px){.cb-sec-desc,.cb-sec-sum,.cb-step-n{display:none}.cb-section-header{flex-wrap:wrap}.cb-row{flex-wrap:wrap}}',
'.cb-titles{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:10px 14px;padding:12px 14px;margin:0 0 14px;background:#F8FAFC;border:1px solid #E6E8EB;border-radius:10px}',
'.cb-titles-f{display:flex;flex-direction:column;gap:5px;min-width:0}',
'.cb-titles-f .m-field{margin:0;background:#fff}',
'.cb-titles-hint{grid-column:1/-1;font-size:.74rem;color:#6B7280}',
'.cb-label-gap{display:block;margin-top:12px}',
'@media(max-width:640px){.cb-titles{grid-template-columns:1fr}}',
'/* ── letters step ── */',
'.cb-lt-opts{display:grid;grid-template-columns:1fr 1fr;gap:8px}',
'.cb-lt-opt{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;background:#fff;border:1px solid #E3E6EA;border-radius:10px;cursor:pointer}',
'.cb-lt-opt input{margin-top:3px;accent-color:#2A55E5}',
'.cb-lt-opt b{display:block;font-size:.82rem;color:#111}',
'.cb-lt-opt small{display:block;font-size:.74rem;color:#6B7280;line-height:1.35;margin-top:2px}',
'.cb-lt-opt:has(input:checked){border-color:#2A55E5;background:#F5F8FF;box-shadow:0 0 0 1px #2A55E5}',
'.cb-lt-row{flex-direction:column;align-items:stretch;gap:10px}',
'.cb-lt-top{display:flex;align-items:center;gap:10px}',
'.cb-lt-grid{display:grid;grid-template-columns:minmax(0,1.5fr) 110px 90px 90px;gap:8px;flex:1}',
'.cb-lt-grid2{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:center}',
'.cb-lt-ex{display:inline-flex;align-items:center;gap:6px;align-self:flex-start;font-size:.76rem;font-weight:600;color:#1B7F2E;background:#E9F7EE;border-radius:999px;padding:4px 10px}',
'.cb-lt-ex.is-zero{color:#B45309;background:#FFF4E5}',
'.cb-lt-empty{font-size:.8rem;color:#6B7280;background:#fff;border:1px dashed #D5DAE1;border-radius:10px;padding:12px;text-align:center}',
'@media(max-width:640px){.cb-lt-opts,.cb-lt-grid{grid-template-columns:1fr 1fr}.cb-lt-grid>div:first-child{grid-column:1/-1}}'
].join('');
document.head.appendChild(style);

// ── SECTION META ─────────────────────────────────────────
var _SV = function (d) { return '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + d + '</svg>'; };
var ICON = {
  photo:     _SV('<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>'),
  text:      _SV('<polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/><line x1="12" y1="4" x2="12" y2="20"/>'),
  list:      _SV('<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><circle cx="3.5" cy="6" r="1"/><circle cx="3.5" cy="12" r="1"/><circle cx="3.5" cy="18" r="1"/>'),
  palette:   _SV('<circle cx="13.5" cy="6.5" r="1"/><circle cx="17.5" cy="10.5" r="1"/><circle cx="8.5" cy="7.5" r="1"/><circle cx="6.5" cy="12.5" r="1"/><path d="M12 2a10 10 0 0 0 0 20c.9 0 1.6-.7 1.6-1.6 0-.4-.2-.8-.4-1.1-.3-.3-.4-.7-.4-1.1 0-.9.7-1.6 1.6-1.6H16a6 6 0 0 0 6-6c0-4.4-4.5-8.6-10-8.6z"/>'),
  pen:       _SV('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>'),
  ruler:     _SV('<path d="M21.3 8.7 8.7 21.3a1 1 0 0 1-1.4 0l-4.6-4.6a1 1 0 0 1 0-1.4L15.3 2.7a1 1 0 0 1 1.4 0l4.6 4.6a1 1 0 0 1 0 1.4z"/><path d="m7.5 10.5 2 2M10.5 7.5l2 2M13.5 4.5l2 2"/>'),
  box:       _SV('<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/>'),
  chat:      _SV('<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'),
  letters:   _SV('<path d="M4 20 9 4h2l5 16"/><path d="M6.5 14h7"/><path d="M17 11h4M19 9v4"/>'),
  sparkle:   _SV('<path d="M12 3l1.9 5.6 5.6 1.9-5.6 1.9L12 18l-1.9-5.6-5.6-1.9 5.6-1.9z"/>'),
  grip:      '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><circle cx="9" cy="6" r="1.6"/><circle cx="15" cy="6" r="1.6"/><circle cx="9" cy="12" r="1.6"/><circle cx="15" cy="12" r="1.6"/><circle cx="9" cy="18" r="1.6"/><circle cx="15" cy="18" r="1.6"/></svg>',
  chev:      _SV('<polyline points="6 9 12 15 18 9"/>'),
  up:        _SV('<polyline points="18 15 12 9 6 15"/>'),
  down:      _SV('<polyline points="6 9 12 15 18 9"/>'),
  trash:     _SV('<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/><path d="M9 6V4h6v2"/>'),
  info:      _SV('<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>')
};
var SECTION_META = {
  photo:          { icon: ICON.photo,   label: 'Photo upload',        desc: 'Customers upload one or more photos' },
  text_fields:    { icon: ICON.text,    label: 'Text input fields',   desc: 'Boxes for a name, date or message' },
  select_model:   { icon: ICON.list,    label: 'Select the model',    desc: 'A dropdown of models or designs' },
  colour_combos:  { icon: ICON.palette, label: 'Colour combos',       desc: 'Two-colour choices — can switch the product photo' },
  text_colours:   { icon: ICON.pen,     label: 'Text colour',         desc: 'Colour choices for the printed text' },
  size_options:   { icon: ICON.ruler,   label: 'Size options',        desc: 'Sizes, each with its own price and M.R.P.' },
  pack_options:   { icon: ICON.box,     label: 'Pack size options',   desc: 'Buy more, pay less per piece' },
  suggestion_box: { icon: ICON.chat,    label: 'Suggestion box',      desc: 'A free-text note from the customer' },
  personalisation:{ icon: ICON.sparkle, label: 'Personalisation',     desc: 'Add text or a logo, with fonts and sizes' },
  letters:        { icon: ICON.letters, label: 'Letters', desc: 'A price for each letter the customer types' },
};

// ── BUILDER CLASS ─────────────────────────────────────────
function CustomizationBuilder(containerId, hiddenInputId, initialData) {
  this.container = document.getElementById(containerId);
  this.hiddenInput = document.getElementById(hiddenInputId);
  // Robustly merge initialData with defaults — prevents crash when {} or partial data passed
  this.state = this._mergeWithDefaults(initialData);
  this._listeners = [];
  if (this.container) {
    this.render();
    this._sync();
  }
}

CustomizationBuilder.prototype._mergeWithDefaults = function(initialData) {
  var def = this._defaultState();
  // Guard: if no data, or not an object, or missing critical keys → use defaults
  if (!initialData || typeof initialData !== 'object') return def;
  if (!initialData.sections || typeof initialData.sections !== 'object') return def;
  if (!Array.isArray(initialData.section_order) || initialData.section_order.length === 0) return def;

  var merged = {
    card_title:    initialData.card_title    !== undefined ? initialData.card_title    : def.card_title,
    show_header:   initialData.show_header   !== undefined ? initialData.show_header   : def.show_header,
    card_subtitle: initialData.card_subtitle || '',
    section_order: initialData.section_order.filter(function (k) { return def.sections[k]; }),
    sections: {}
  };
  // Steps added after this product was saved go at the end, switched off
  def.section_order.forEach(function (k) { if (merged.section_order.indexOf(k) < 0) merged.section_order.push(k); });

  // For each section, merge saved data over defaults so nothing is undefined
  def.section_order.forEach(function(key) {
    var saved = initialData.sections[key];
    var dflt  = def.sections[key];
    if (saved && typeof saved === 'object') {
      // Shallow merge: saved values win, but defaults fill in any missing keys
      merged.sections[key] = Object.assign({}, dflt, saved);
    } else {
      merged.sections[key] = dflt;
    }
  });

  return merged;
};

CustomizationBuilder.prototype._defaultState = function() {
  return {
    card_title: 'Customise Your Order',
    card_subtitle: '',
    show_header: true,
    section_order: ['photo','text_fields','select_model','colour_combos','text_colours','size_options','pack_options','suggestion_box','personalisation','letters'],
    sections: {
      photo:          { enabled: false, title: 'Upload Your Photos', slots: [] },
      text_fields:    { enabled: false, title: 'A Few Details', fields: [] },
      select_model:   { enabled: false, title: 'Select the Model', options: [] },
      colour_combos:  { enabled: false, title: 'Choose the Colour', combos: [] },
      text_colours:   { enabled: false, title: 'Text Colour', slots: this._makeTextColourSlots() },
      size_options:   { enabled: false, title: 'Select Size', sizes: [] },
      pack_options:   { enabled: false, title: 'Pack Size', packs: [] },
      suggestion_box: { enabled: false, title: 'Special Instructions', max_chars: 500 },
      personalisation:{ enabled: false, title: 'Personalise', pricing:'free', extra_price:0, fonts:[], sizes:[], max_chars_per_line:20, max_lines:3 },
      letters:        { enabled: false, title: 'Your Letters', charge: 'add', letters_only: true, lines: [] },
    }
  };
};

CustomizationBuilder.prototype._makeTextColourSlots = function() {
  var slots = [];
  for (var i = 0; i < 6; i++) slots.push({ title: 'Text Colour ' + (i+1), colours: [] });
  return slots;
};

CustomizationBuilder.prototype._sync = function() {
  if (this.hiddenInput) this.hiddenInput.value = JSON.stringify(this.state);
};

CustomizationBuilder.prototype._esc = function(str) {
  return String(str || '').replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
};

// ── RENDER ────────────────────────────────────────────────
CustomizationBuilder.prototype.render = function() {
  if (!this.container) return;
  // Clear all old listeners
  this._listeners.forEach(function(l) {
    if (l.el && l.el.removeEventListener) l.el.removeEventListener(l.type, l.fn);
  });
  this._listeners = [];

  var s = this.state;
  var html = '<div class="cb-wrap">';
  // Header card
  var onCount = s.section_order.filter(function (k) { return s.sections[k] && s.sections[k].enabled; }).length;
  html += '<div class="cb-card cb-header-card">';
  html += '<div class="cb-row">';
  html += '<div style="flex:1"><label class="cb-label" for="cbCardTitle">Card title <span class="cb-muted">shown to the customer</span></label>';
  html += '<input type="text" class="m-field" id="cbCardTitle" maxlength="80" value="' + this._esc(s.card_title) + '" placeholder="e.g. Customise Your Order">';
  html += '<label class="cb-label cb-label-gap" for="cbCardSub">Card subtitle <span class="cb-muted">optional — one line under the card title</span></label>';
  html += '<input type="text" class="m-field" id="cbCardSub" maxlength="160" value="' + this._esc(s.card_subtitle || '') + '" placeholder="e.g. Takes about a minute. We print exactly what you choose."></div>';
  html += '<label class="sc-switch cb-head-sw"><input type="checkbox" id="cbShowHeader"' + (s.show_header ? ' checked' : '') + '><span class="sc-switch-track"></span><span class="sc-switch-label">' + (s.show_header ? 'Header shown' : 'Header hidden') + '</span></label></div>';
  html += '<div class="cb-order-hint">' + ICON.info + '<span><b id="cbOnCount">' + onCount + ' of ' + s.section_order.length + '</b> steps on. Switch a step on to set it up. Drag the <span class="cb-grip-mini">' + ICON.grip + '</span> handle or use the arrows to change the order customers see.</span></div></div>';

  // Section cards
  html += '<div id="cbOrderList">';
  var self = this;
  s.section_order.forEach(function(key) {
    html += self._renderSection(key);
  });
  html += '</div></div>';

  this.container.innerHTML = html;
  this._decorate(this.container);
  this._attachEvents();
  this._initDrag();
};

// Trash icons on remove buttons (keeps their data-action untouched)
CustomizationBuilder.prototype._decorate = function(root) {
  root.querySelectorAll('.cb-remove-btn, .cb-remove-btn-inline').forEach(function (b) {
    if (b.dataset.dec) return;
    b.dataset.dec = '1'; b.innerHTML = ICON.trash;
    b.setAttribute('title', 'Remove'); b.setAttribute('aria-label', 'Remove');
  });
};

CustomizationBuilder.prototype._refreshHead = function() {
  var s = this.state, c = this.container;
  var on = s.section_order.filter(function (k) { return s.sections[k] && s.sections[k].enabled; }).length;
  var el = c.querySelector('#cbOnCount'); if (el) el.textContent = on + ' of ' + s.section_order.length;
  var self = this;
  s.section_order.forEach(function (k) {
    var sum = c.querySelector('#cbSum-' + k); if (sum) sum.textContent = s.sections[k].enabled ? self._summary(k) : '';
  });
};

CustomizationBuilder.prototype._summary = function(key) {
  var sec = this.state.sections[key] || {};
  var n = function (a, one, many) { a = a || []; return a.length + ' ' + (a.length === 1 ? one : many); };
  switch (key) {
    case 'photo': return n(sec.slots, 'photo slot', 'photo slots');
    case 'text_fields': return n(sec.fields, 'field', 'fields');
    case 'select_model': return n(sec.options, 'option', 'options');
    case 'colour_combos': return n(sec.combos, 'combo', 'combos');
    case 'text_colours': var c = 0; (sec.slots || []).forEach(function (sl) { c += (sl.colours || []).length; }); return c + ' colour' + (c === 1 ? '' : 's');
    case 'size_options': return n(sec.sizes, 'size', 'sizes');
    case 'pack_options': return n(sec.packs, 'pack', 'packs');
    case 'suggestion_box': return 'Up to ' + (sec.max_chars || 500) + ' characters';
    case 'personalisation': return (sec.pricing === 'extra' ? '+₹' + (sec.extra_price || 0) : 'Free') + ' · ' + n(sec.fonts, 'font', 'fonts');
    case 'letters':
      var ls = sec.lines || [];
      if (!ls.length) return 'No letter box yet';
      var ps = ls.map(function (l) { return parseFloat(l.price_per_letter) || 0; });
      var lo = Math.min.apply(null, ps), hi = Math.max.apply(null, ps);
      return '₹' + _cbMoney(lo) + (hi !== lo ? '–₹' + _cbMoney(hi) : '') + ' per letter · ' + n(ls, 'box', 'boxes');
  }
  return '';
};

// What the customer sees when a step title is left empty, and hint text for the subtitle
var STEP_TITLE_DEFAULT = {
  photo: 'Upload Your Photos', text_fields: 'A Few Details', select_model: 'Select the Model',
  colour_combos: 'Choose the Colour', text_colours: 'Text Colour', size_options: 'Select Size',
  pack_options: 'Pack Size', suggestion_box: 'Special Instructions', personalisation: 'Personalise',
  letters: 'Your Letters'
};
var STEP_SUB_HINT = {
  photo: 'e.g. A clear, well-lit photo works best', text_fields: 'e.g. We print these exactly as typed',
  select_model: 'e.g. Pick the shape you like', colour_combos: 'e.g. Choose the base and glow colour',
  text_colours: 'e.g. Colour of the printed text', size_options: 'e.g. Height of the finished piece',
  pack_options: 'e.g. Save more when you buy more', suggestion_box: 'e.g. Anything else we should know?',
  personalisation: 'e.g. Add a name or message',
  letters: 'e.g. Type your name — ₹20 for each letter'
};
function _cbMoney(v) { v = Number(v) || 0; return Math.abs(v - Math.round(v)) < 0.005 ? String(Math.round(v)) : v.toFixed(2); }

CustomizationBuilder.prototype._renderSection = function(key) {
  var meta = SECTION_META[key];
  var sec = this.state.sections[key];
  var isOn = sec.enabled;
  var idx = this.state.section_order.indexOf(key), last = this.state.section_order.length - 1;
  return '<div class="cb-card cb-section-card' + (isOn ? ' cb-on' : '') + '" data-key="' + key + '">' +
    '<div class="cb-section-header">' +
      '<span class="cb-drag-handle" title="Drag to reorder" aria-hidden="true">' + ICON.grip + '</span>' +
      '<span class="cb-step-n">' + (idx + 1) + '</span>' +
      '<span class="cb-sec-ico">' + meta.icon + '</span>' +
      '<button type="button" class="cb-sec-title" data-toggle-open="' + key + '"><b class="cb-section-label">' + meta.label + '</b><span class="cb-sec-desc">' + meta.desc + '</span></button>' +
      '<span class="cb-sec-sum" id="cbSum-' + key + '">' + (isOn ? this._summary(key) : '') + '</span>' +
      '<span class="cb-move">' +
        '<button type="button" class="cb-mv" data-move="up" data-key="' + key + '" title="Move up" aria-label="Move ' + meta.label + ' up"' + (idx === 0 ? ' disabled' : '') + '>' + ICON.up + '</button>' +
        '<button type="button" class="cb-mv" data-move="down" data-key="' + key + '" title="Move down" aria-label="Move ' + meta.label + ' down"' + (idx === last ? ' disabled' : '') + '>' + ICON.down + '</button>' +
      '</span>' +
      '<label class="sc-switch cb-sw" title="Show this step to customers"><input type="checkbox" class="cb-section-toggle" id="cbTog-' + key + '" data-key="' + key + '"' + (isOn ? ' checked' : '') + '><span class="sc-switch-track"></span><span class="sc-switch-label">' + (isOn ? 'On' : 'Off') + '</span></label>' +
      '<button type="button" class="cb-expand-btn' + (isOn ? ' is-open' : '') + '" data-key="' + key + '" aria-label="Show or hide settings">' + ICON.chev + '</button>' +
    '</div>' +
    '<div class="cb-section-body' + (isOn ? ' cb-open' : '') + '" id="cbBody-' + key + '">' +
      '<div class="cb-titles">' +
        '<div class="cb-titles-f"><label class="cb-label-sm">Step title <span class="cb-muted">shown to the customer</span></label>' +
        '<input type="text" class="m-field" maxlength="60" data-bind="' + key + '.title" value="' + this._esc(sec.title || '') + '" placeholder="' + this._esc(STEP_TITLE_DEFAULT[key] || meta.label) + '"></div>' +
        '<div class="cb-titles-f"><label class="cb-label-sm">Step subtitle <span class="cb-muted">optional</span></label>' +
        '<input type="text" class="m-field" maxlength="160" data-bind="' + key + '.subtitle" value="' + this._esc(sec.subtitle || '') + '" placeholder="' + this._esc(STEP_SUB_HINT[key] || 'One short line under the title') + '"></div>' +
        '<div class="cb-titles-hint">Leave the title empty to use <b>' + this._esc(STEP_TITLE_DEFAULT[key] || meta.label) + '</b>.</div>' +
      '</div>' +
      '<div class="cb-sec-inner" id="cbInner-' + key + '">' + this._renderSectionBody(key) + '</div>' +
    '</div>' +
  '</div>';
};

CustomizationBuilder.prototype._renderSectionBody = function(key) {
  var s = this.state.sections;
  switch(key) {
    case 'photo': return this._renderPhoto(s.photo);
    case 'text_fields': return this._renderTextFields(s.text_fields);
    case 'select_model': return this._renderSelectModel(s.select_model);
    case 'colour_combos': return this._renderColourCombos(s.colour_combos);
    case 'text_colours': return this._renderTextColours(s.text_colours);
    case 'size_options': return this._renderSizeOptions(s.size_options);
    case 'pack_options': return this._renderPackOptions(s.pack_options);
    case 'suggestion_box': return this._renderSuggestionBox(s.suggestion_box);
    case 'personalisation': return this._renderPersonalisation(s.personalisation);
    case 'letters': return this._renderLetters(s.letters);
    default: return '';
  }
};

// ── SECTION RENDERERS ──────────────────────────────────────
CustomizationBuilder.prototype._renderPhoto = function(s) {
  var rows = (s.slots||[]).map(function(sl,i) {
    return '<div class="cb-item-row"><span class="cb-item-num">'+(i+1)+'</span>' +
      '<div style="flex:1;display:grid;grid-template-columns:1fr auto;gap:8px;align-items:center">' +
        '<input type="text" class="m-field" data-bind="photo.slots.'+i+'.label" value="' + this._esc(sl.label) + '" placeholder="Slot label (e.g. Front photo)">' +
        '<label class="cb-inline-label" style="margin:0"><input type="checkbox" data-bind="photo.slots.'+i+'.required"' + (sl.required?' checked':'') + '> Required</label>' +
      '</div>' +
      '<button type="button" class="cb-remove-btn" data-action="remove-photo-slot" data-idx="'+i+'">✕</button></div>';
  }, this).join('');
  return rows + '<button type="button" class="cb-add-btn" data-action="add-photo-slot">+ Add Slot</button>';
};

CustomizationBuilder.prototype._renderTextFields = function(s) {
  var rows = (s.fields||[]).map(function(f,i) {
    return '<div class="cb-item-row" style="flex-wrap:nowrap"><span class="cb-item-num">'+(i+1)+'</span>' +
      '<div class="cb-field-grid" style="flex:1">' +
        '<div><label class="cb-label-sm">Field Label *</label><input type="text" class="m-field" data-bind="text_fields.fields.'+i+'.label" value="' + this._esc(f.label||'') + '" placeholder="e.g. Name"></div>' +
        '<div><label class="cb-label-sm">Max Chars</label><input type="number" class="m-field" data-bind="text_fields.fields.'+i+'.max_chars" value="' + (f.max_chars||50) + '" min="1"></div>' +
        '<div><label class="cb-label-sm">Placeholder</label><input type="text" class="m-field" data-bind="text_fields.fields.'+i+'.placeholder" value="' + this._esc(f.placeholder||'') + '" placeholder="Example shown to customer"></div>' +
        '<div style="padding-top:20px"><label class="cb-inline-label" style="margin:0"><input type="checkbox" data-bind="text_fields.fields.'+i+'.required"' + (f.required?' checked':'') + '> Required</label></div>' +
      '</div>' +
      '<button type="button" class="cb-remove-btn" data-action="remove-text-field" data-idx="'+i+'">✕</button></div>';
  }, this).join('');
  return rows + '<button type="button" class="cb-add-btn" data-action="add-text-field">+ Add Field</button>';
};

CustomizationBuilder.prototype._renderSelectModel = function(s) {
  var rows = (s.options||[]).map(function(o,i) {
    return '<div class="cb-item-row"><span class="cb-item-num">'+(i+1)+'</span>' +
      '<input type="text" class="m-field" data-bind="select_model.options.'+i+'" value="' + this._esc(o||'') + '" placeholder="e.g. Flower">' +
      '<button type="button" class="cb-remove-btn" data-action="remove-model-option" data-idx="'+i+'">✕</button></div>';
  }, this).join('');
  return rows + '<button type="button" class="cb-add-btn" data-action="add-model-option">+ Add Option</button>';
};

CustomizationBuilder.prototype._renderColourCombos = function(s) {
  var rows = (s.combos||[]).map(function(c,i) {
    return '<div class="cb-item-row cb-combo-row">' +
      '<div style="flex:1"><div class="cb-item-header">Combo '+(i+1)+' <button type="button" class="cb-remove-btn-inline" data-action="remove-colour-combo" data-idx="'+i+'">✕</button></div>' +
      '<div class="cb-combo-field-grid">' +
        '<div><label class="cb-label-sm">Colour 1 *</label><div style="display:flex;align-items:center;gap:4px"><input type="color" class="cb-color-input" data-bind="colour_combos.combos.'+i+'.color1" value="' + (c.color1||'#FF6600') + '"><span class="cb-color-preview" style="background:' + (c.color1||'#FF6600') + '"></span><input type="text" class="m-field" data-bind="colour_combos.combos.'+i+'.color1_name" value="' + this._esc(c.color1_name||'') + '" placeholder="e.g. Orange"></div></div>' +
        '<div><label class="cb-label-sm">Colour 2 *</label><div style="display:flex;align-items:center;gap:4px"><input type="color" class="cb-color-input" data-bind="colour_combos.combos.'+i+'.color2" value="' + (c.color2||'#000000') + '"><span class="cb-color-preview" style="background:' + (c.color2||'#000000') + '"></span><input type="text" class="m-field" data-bind="colour_combos.combos.'+i+'.color2_name" value="' + this._esc(c.color2_name||'') + '" placeholder="e.g. Black"></div></div>' +
        '<div><label class="cb-label-sm">Description</label><input type="text" class="m-field" data-bind="colour_combos.combos.'+i+'.description" value="' + this._esc(c.description||'') + '" placeholder="optional"></div>' +
        '<div style="font-size:.72rem;color:#9CA3AF;align-self:end;padding-bottom:8px;">Shown as: <strong>' + this._esc((c.color1_name||'Colour 1') + ' / ' + (c.color2_name||'Colour 2')) + '</strong></div>' +
      '</div>' + this._renderComboImagePicker(c, i) + '</div></div>';
  }, this).join('');
  return rows + '<button type="button" class="cb-add-btn" data-action="add-colour-combo">+ Add Combo</button>';
};

// Lets staff link a colour to one of the product's own photos — when a customer
// picks that colour on the product page, the gallery switches to this photo.
CustomizationBuilder.prototype._renderComboImagePicker = function(c, i) {
  return this._imagePicker(c.image_id, 'set-combo-image', 'data-idx="' + i + '"');
};

CustomizationBuilder.prototype._imagePicker = function(curId, action, attrs) {
  var imgs = window.CB_PRODUCT_IMAGES || [];
  var html = '<div style="margin-top:8px;flex-basis:100%;width:100%"><label class="cb-label-sm">Product photo for this colour <span style="font-weight:400;color:#9CA3AF">(optional — shown when the customer picks it)</span></label>';
  if (!imgs.length) {
    return html + '<div style="font-size:.74rem;color:#9CA3AF">Save the product with its photos first, then edit it to link a photo to each colour.</div></div>';
  }
  var cur = String(curId || '');
  html += '<div class="cb-img-pick">';
  html += '<button type="button" class="cb-img-opt' + (cur ? '' : ' cb-sel') + '" data-action="' + action + '" ' + attrs + ' data-img="" title="No linked photo">None</button>';
  imgs.forEach(function(im, n) {
    html += '<button type="button" class="cb-img-opt' + (cur === String(im.id) ? ' cb-sel' : '') + '" data-action="' + action + '" ' + attrs + ' data-img="' + im.id + '" title="Photo ' + (n + 1) + '"><img src="' + im.url + '" alt="Photo ' + (n + 1) + '"></button>';
  });
  return html + '</div></div>';
};

CustomizationBuilder.prototype._renderTextColours = function(s) {
  var slots = s.slots || this._makeTextColourSlots();
  var html = '';
  slots.forEach(function(sl,i) {
    html += '<div class="cb-tc-slot">';
    html += '<div class="cb-tc-header">🖊️ Text Colour ' + (i+1) + '</div>';
    html += '<div class="cb-field-row"><label class="cb-label-sm">Title for this colour slot</label>';
    html += '<input type="text" class="m-field" data-bind="text_colours.slots.'+i+'.title" value="' + this._esc(sl.title||'') + '" placeholder="e.g. Main Text Colour"></div>';
    (sl.colours||[]).forEach(function(col,j) {
      var base = 'text_colours.slots.'+i+'.colours.'+j;
      var mode = col.tri ? 'tri' : col.dual ? 'dual' : 'single';
      var dual = mode !== 'single';
      html += '<div style="flex-wrap:wrap" class="cb-item-row cb-tc-row' + (dual ? ' cb-tc-dual' : '') + '">' +
        '<input type="text" class="m-field" data-bind="'+base+'.name" value="' + this._esc(col.name||'') + '" placeholder="' + (mode === 'tri' ? 'Tri-colour name, e.g. Red, Gold & Blue' : dual ? 'Dual colour name, e.g. Red & Gold' : 'Colour name') + '">' +
        '<div class="cb-tc-controls"><div class="cb-tc-modes" role="group" aria-label="Colour setup">' +
          '<button type="button" class="cb-tc-mode' + (mode === 'single' ? ' is-active' : '') + '" data-action="set-tc-mode" data-mode="single" data-slot="'+i+'" data-idx="'+j+'" aria-pressed="' + (mode === 'single') + '">Single</button>' +
          '<button type="button" class="cb-tc-mode' + (mode === 'dual' ? ' is-active' : '') + '" data-action="set-tc-mode" data-mode="dual" data-slot="'+i+'" data-idx="'+j+'" aria-pressed="' + (mode === 'dual') + '">Dual</button>' +
          '<button type="button" class="cb-tc-mode' + (mode === 'tri' ? ' is-active' : '') + '" data-action="set-tc-mode" data-mode="tri" data-slot="'+i+'" data-idx="'+j+'" aria-pressed="' + (mode === 'tri') + '">Tri-colour</button>' +
        '</div><div class="cb-tc-swatches"><input type="color" class="cb-color-input" data-bind="'+base+'.hex" value="' + (col.hex||'#000000') + '"><span class="cb-color-preview" style="background:' + (col.hex||'#000000') + '"></span>' +
        (dual ? '<span style="font-size:0.8rem;color:#9CA3AF">+</span><input type="color" class="cb-color-input" data-bind="'+base+'.hex2" value="' + (col.hex2||'#FFFFFF') + '"><span class="cb-color-preview" style="background:' + (col.hex2||'#FFFFFF') + '"></span>' : '') +
        (mode === 'tri' ? '<span style="font-size:0.8rem;color:#9CA3AF">+</span><input type="color" class="cb-color-input" data-bind="'+base+'.hex3" value="' + (col.hex3||'#2A55E5') + '"><span class="cb-color-preview" style="background:' + (col.hex3||'#2A55E5') + '"></span>' : '') + '</div></div>' +
        '<button type="button" class="cb-remove-btn" data-action="remove-tc-colour" data-slot="'+i+'" data-idx="'+j+'">✕</button>' +
        this._imagePicker(col.image_id, 'set-tc-image', 'data-slot="'+i+'" data-idx="'+j+'"') + '</div>';
    }, this);
    html += '<button type="button" class="cb-add-btn-sm" data-action="add-tc-colour" data-slot="'+i+'">+ Add Colour</button> ' +
            '<button type="button" class="cb-add-btn-sm" data-action="add-tc-dual-colour" data-slot="'+i+'">+ Add Dual Colour</button> ' +
            '<button type="button" class="cb-add-btn-sm" data-action="add-tc-tri-colour" data-slot="'+i+'">+ Add Tri-colour</button></div>';
  }, this);
  return html;
};

CustomizationBuilder.prototype._renderSizeOptions = function(s) {
  var rows = (s.sizes||[]).map(function(sz,i) {
    var legacy = (!sz.price && sz.extra_price) ? '<div style="font-size:.7rem;color:#B45309;margin-top:4px">Old setup: base price + ₹' + sz.extra_price + '. Enter a total price to replace it.</div>' : '';
    return '<div class="cb-item-row"><span class="cb-item-num">'+(i+1)+'</span>' +
      '<div style="flex:1"><div class="cb-size-grid">' +
        '<div><label class="cb-label-sm">Size label</label><input type="text" class="m-field" data-bind="size_options.sizes.'+i+'.label" value="' + this._esc(sz.label||'') + '" placeholder="e.g. 4 inch"></div>' +
        '<div><label class="cb-label-sm">Price ₹ (total)</label><input type="number" class="m-field" data-bind="size_options.sizes.'+i+'.price" value="' + (sz.price||'') + '" min="0" placeholder="399"></div>' +
        '<div><label class="cb-label-sm">M.R.P. ₹ (compare)</label><input type="number" class="m-field" data-bind="size_options.sizes.'+i+'.compare_price" value="' + (sz.compare_price||'') + '" min="0" placeholder="699"></div>' +
      '</div>' + legacy + '</div>' +
      '<button type="button" class="cb-remove-btn" data-action="remove-size" data-idx="'+i+'">✕</button></div>';
  }, this).join('');
  return '<div class="cb-info-box">ℹ️ Set the <strong>total price</strong> and <strong>M.R.P.</strong> for each size. Customers only see the final price (no “+₹” add-ons); the price, M.R.P. and % off on the product page update when they pick a size.</div>' +
    rows + '<button type="button" class="cb-add-btn" data-action="add-size">+ Add Size</button>';
};

CustomizationBuilder.prototype._renderPackOptions = function(s) {
  var rows = (s.packs||[]).map(function(p,i) {
    return '<div class="cb-item-row cb-combo-row">' +
      '<div style="flex:1"><div class="cb-item-header">Pack '+(i+1)+' <button type="button" class="cb-remove-btn-inline" data-action="remove-pack" data-idx="'+i+'">✕</button></div>' +
      '<div class="cb-field-grid-4">' +
        '<div><label class="cb-label-sm">Label</label><input type="text" class="m-field" data-bind="pack_options.packs.'+i+'.label" value="' + this._esc(p.label||'') + '" placeholder="e.g. Buy 1"></div>' +
        '<div><label class="cb-label-sm">Min Qty</label><input type="number" class="m-field" data-bind="pack_options.packs.'+i+'.min_qty" value="' + (p.min_qty||1) + '" min="1"></div>' +
        '<div><label class="cb-label-sm">₹ Each</label><input type="number" class="m-field" data-bind="pack_options.packs.'+i+'.price" value="' + (p.price||'') + '" placeholder="299"></div>' +
        '<div><label class="cb-label-sm">% Off</label><input type="number" class="m-field" data-bind="pack_options.packs.'+i+'.discount_percent" value="' + (p.discount_percent||0) + '" min="0"></div>' +
      '</div></div></div>';
  }, this).join('');
  return rows + '<button type="button" class="cb-add-btn" data-action="add-pack">+ Add Pack</button>';
};

CustomizationBuilder.prototype._renderSuggestionBox = function(s) {
  return '<div class="cb-field-row"><label class="cb-label">Max characters</label>' +
    '<input type="number" class="m-field" style="max-width:120px" data-bind="suggestion_box.max_chars" value="' + (s.max_chars||500) + '"></div>';
};

CustomizationBuilder.prototype._renderPersonalisation = function(s) {
  var fonts = (s.fonts||[]).map(function(f,i) {
    return '<div class="cb-item-row"><span class="cb-item-num">'+(i+1)+'</span>' +
      '<input type="text" class="m-field" data-bind="personalisation.fonts.'+i+'" value="' + this._esc(f||'') + '" placeholder="e.g. Script">' +
      '<button type="button" class="cb-remove-btn" data-action="remove-font" data-idx="'+i+'">✕</button></div>';
  }, this).join('');
  var sizes = (s.sizes||[]).map(function(sz,i) {
    return '<div class="cb-item-row"><span class="cb-item-num">'+(i+1)+'</span>' +
      '<input type="text" class="m-field" style="flex:1" data-bind="personalisation.sizes.'+i+'.label" value="' + this._esc(sz.label||'') + '" placeholder="e.g. Medium">' +
      '<div style="display:flex;align-items:center;gap:4px"><input type="number" class="m-field" style="width:76px" data-bind="personalisation.sizes.'+i+'.px" value="' + (sz.px||16) + '" min="6" max="120"><span style="font-size:0.78rem;color:#9CA3AF">px</span></div>' +
      '<button type="button" class="cb-remove-btn" data-action="remove-pers-size" data-idx="'+i+'">✕</button></div>';
  }, this).join('');
  return '<div class="cb-field-row"><label class="cb-label">Pricing</label>' +
    '<div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:4px">' +
      '<label class="cb-radio"><input type="radio" name="persPricing" value="free"' + (s.pricing==='free'?' checked':'') + '> FREE</label>' +
      '<label class="cb-radio"><input type="radio" name="persPricing" value="extra"' + (s.pricing==='extra'?' checked':'') + '> Extra Price' +
        ' <input type="number" class="m-field" style="width:90px;margin-left:4px" data-bind="personalisation.extra_price" value="' + (s.extra_price||0) + '"' + (s.pricing!=='extra'?' disabled':'') + '>' +
      '</label>' +
    '</div></div>' +
    '<div class="cb-field-row"><label class="cb-label">Font Style Options</label>' +
    fonts + '<button type="button" class="cb-add-btn-sm" data-action="add-font">+ Add Font</button></div>' +
    '<div class="cb-field-row"><label class="cb-label">Font Size Options <span style="color:#9CA3AF;font-weight:400">(customer picks one — leave empty to hide)</span></label>' +
    sizes + '<button type="button" class="cb-add-btn-sm" data-action="add-pers-size">+ Add Size</button></div>' +
    '<div class="cb-field-row"><label class="cb-label">Text Line Settings</label>' +
    '<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;max-width:320px;margin-top:4px">' +
      '<div><label class="cb-label-sm">Max chars per line</label><input type="number" class="m-field" data-bind="personalisation.max_chars_per_line" value="' + (s.max_chars_per_line||20) + '"></div>' +
      '<div><label class="cb-label-sm">Max lines allowed</label><input type="number" class="m-field" data-bind="personalisation.max_lines" value="' + (s.max_lines||3) + '"></div>' +
    '</div></div>' +
    '<div class="cb-info-box">ℹ️ Customers see: Yes/No toggle → Text/Logo mode → per-line inputs with font & size choices → + Add Line button.</div>';
};

// Letters: the customer types letters; each box has its own price for one letter.
CustomizationBuilder.prototype._letterExample = function(l) {
  var price = parseFloat(l.price_per_letter) || 0, most = parseInt(l.max_letters, 10) || 10;
  var n = Math.max(1, Math.min(5, most));
  if (!price) return '<span class="cb-lt-ex is-zero">Set a price for one letter</span>';
  return '<span class="cb-lt-ex">Example: ' + n + ' letter' + (n === 1 ? '' : 's') + ' × ₹' + _cbMoney(price) + ' = ₹' + _cbMoney(n * price) + '</span>';
};

CustomizationBuilder.prototype._renderLetters = function(s) {
  var only = s.charge === 'only';
  var html = '<div class="cb-field-row"><label class="cb-label">How the letters are charged</label><div class="cb-lt-opts">' +
    '<label class="cb-lt-opt"><input type="radio" name="cbLettersCharge" value="add" data-bind="letters.charge"' + (only ? '' : ' checked') + '><span><b>Add to the product price</b><small>Product price + letters. e.g. ₹299 + 5 × ₹20 = ₹399</small></span></label>' +
    '<label class="cb-lt-opt"><input type="radio" name="cbLettersCharge" value="only" data-bind="letters.charge"' + (only ? ' checked' : '') + '><span><b>Letters are the full price</b><small>Only the letters are charged. e.g. 5 × ₹20 = ₹100</small></span></label>' +
    '</div></div>' +
    '<label class="cb-inline-label" style="margin:0"><input type="checkbox" data-bind="letters.letters_only"' + (s.letters_only !== false ? ' checked' : '') + '> Allow only letters and numbers <span class="cb-muted">(no symbols such as @ # ♥)</span></label>';
  var rows = (s.lines || []).map(function(l, i) {
    var b = 'letters.lines.' + i + '.';
    return '<div class="cb-item-row cb-lt-row"><div class="cb-lt-top"><span class="cb-item-num">' + (i + 1) + '</span>' +
      '<div class="cb-lt-grid">' +
        '<div><label class="cb-label-sm">Box label *</label><input type="text" class="m-field" maxlength="60" data-bind="' + b + 'label" value="' + this._esc(l.label || '') + '" placeholder="e.g. Name"></div>' +
        '<div><label class="cb-label-sm">₹ per letter *</label><input type="number" class="m-field" min="0" step="0.01" data-bind="' + b + 'price_per_letter" value="' + (l.price_per_letter || '') + '" placeholder="20"></div>' +
        '<div><label class="cb-label-sm">Fewest letters</label><input type="number" class="m-field" min="0" max="100" data-bind="' + b + 'min_letters" value="' + (l.min_letters || 0) + '"></div>' +
        '<div><label class="cb-label-sm">Most letters</label><input type="number" class="m-field" min="1" max="100" data-bind="' + b + 'max_letters" value="' + (l.max_letters || 10) + '"></div>' +
      '</div>' +
      '<button type="button" class="cb-remove-btn" data-action="remove-letter-line" data-idx="' + i + '">✕</button></div>' +
      '<div class="cb-lt-grid2"><div><label class="cb-label-sm">Placeholder <span class="cb-muted">example shown in the empty box</span></label><input type="text" class="m-field" maxlength="60" data-bind="' + b + 'placeholder" value="' + this._esc(l.placeholder || '') + '" placeholder="e.g. RIYA"></div>' +
      '<label class="cb-inline-label" style="margin-top:18px"><input type="checkbox" data-bind="' + b + 'required"' + (l.required ? ' checked' : '') + '> Required</label></div>' +
      '<span data-lt-ex="' + i + '">' + this._letterExample(l) + '</span></div>';
  }, this).join('');
  if (!rows) rows = '<div class="cb-lt-empty">No letter box yet. Add one so customers can type their letters.</div>';
  return html + '<div class="cb-field-row"><label class="cb-label">Letter boxes <span class="cb-muted">spaces are free — only letters are counted</span></label>' + rows +
    '<button type="button" class="cb-add-btn" data-action="add-letter-line">+ Add Letter Box</button></div>' +
    '<div class="cb-info-box">ℹ️ Customers see each box with a live total, e.g. <b>RIYA · 4 letters × ₹20 = ₹80</b>. The product price updates as they type, and the cart charges the same amount.</div>';
};

// ── EVENTS ────────────────────────────────────────────────
CustomizationBuilder.prototype._on = function(el, type, fn) {
  el.addEventListener(type, fn);
  this._listeners.push({ el: el, type: type, fn: fn });
};

CustomizationBuilder.prototype._attachEvents = function() {
  var self = this;
  var c = this.container;

  // Card title
  var titleInp = c.querySelector('#cbCardTitle');
  if (titleInp) this._on(titleInp, 'input', function(e) { self.state.card_title = e.target.value; self._sync(); });
  var subInp = c.querySelector('#cbCardSub');
  if (subInp) this._on(subInp, 'input', function(e) { self.state.card_subtitle = e.target.value; self._sync(); });

  // Show header
  var headerChk = c.querySelector('#cbShowHeader');
  if (headerChk) this._on(headerChk, 'change', function(e) {
    self.state.show_header = e.target.checked; self._sync();
    var l = headerChk.parentNode.querySelector('.sc-switch-label'); if (l) l.textContent = e.target.checked ? 'Header shown' : 'Header hidden';
  });

  // Clicking a step's name opens / closes its settings
  c.querySelectorAll('[data-toggle-open]').forEach(function (b) {
    self._on(b, 'click', function () {
      var btn = c.querySelector('.cb-expand-btn[data-key="' + b.dataset.toggleOpen + '"]'); if (btn) btn.click();
    });
  });
  // Up / down arrows reorder the steps
  c.querySelectorAll('[data-move]').forEach(function (b) {
    self._on(b, 'click', function () {
      var o = self.state.section_order, i = o.indexOf(b.dataset.key), j = b.dataset.move === 'up' ? i - 1 : i + 1;
      if (j < 0 || j >= o.length) return;
      o.splice(j, 0, o.splice(i, 1)[0]);
      var open = [].map.call(c.querySelectorAll('.cb-section-body.cb-open'), function (x) { return x.id; });
      self._sync(); self.render();
      open.forEach(function (id) { var x = document.getElementById(id); if (x) { x.classList.add('cb-open'); var k = id.replace('cbBody-', ''); var eb = c.querySelector('.cb-expand-btn[data-key="' + k + '"]'); if (eb) eb.classList.add('is-open'); } });
      var mv = c.querySelector('[data-move="' + b.dataset.move + '"][data-key="' + b.dataset.key + '"]'); if (mv && !mv.disabled) mv.focus();
    });
  });

  // Section toggles
  c.querySelectorAll('.cb-section-toggle').forEach(function(tog) {
    self._on(tog, 'change', function(e) {
      var key = e.target.dataset.key;
      self.state.sections[key].enabled = e.target.checked;
      var body = document.getElementById('cbBody-' + key);
      if (body) body.classList.toggle('cb-open', e.target.checked);
      var btn = c.querySelector('.cb-expand-btn[data-key="' + key + '"]');
      if (btn) btn.classList.toggle('is-open', e.target.checked);
      var card = e.target.closest('.cb-section-card'); if (card) card.classList.toggle('cb-on', e.target.checked);
      var lbl = e.target.parentNode.querySelector('.sc-switch-label'); if (lbl) lbl.textContent = e.target.checked ? 'On' : 'Off';
      self._sync(); self._refreshHead();
    });
  });

  // Expand buttons
  c.querySelectorAll('.cb-expand-btn').forEach(function(btn) {
    self._on(btn, 'click', function() {
      var key = btn.dataset.key;
      var body = document.getElementById('cbBody-' + key);
      if (body) {
        var open = body.classList.toggle('cb-open');
        btn.classList.toggle('is-open', open);
      }
    });
  });

  // data-bind inputs
  c.querySelectorAll('[data-bind]').forEach(function(inp) {
    var ev = (inp.type === 'checkbox' || inp.type === 'radio') ? 'change' : 'input';
    self._on(inp, ev, function() { self._handleBind(inp); });
    // Color preview
    if (inp.type === 'color') {
      self._on(inp, 'input', function() {
        var preview = inp.nextElementSibling;
        if (preview && preview.classList.contains('cb-color-preview')) preview.style.background = inp.value;
      });
    }
  });

  // Personalisation pricing radio
  c.querySelectorAll('input[name="persPricing"]').forEach(function(r) {
    self._on(r, 'change', function() {
      self.state.sections.personalisation.pricing = r.value;
      var extra = c.querySelector('[data-bind="personalisation.extra_price"]');
      if (extra) extra.disabled = (r.value !== 'extra');
      self._sync();
    });
  });

  // ADD/REMOVE action buttons (single delegated listener)
  var clickFn = function(e) {
    var btn = e.target.closest('[data-action]');
    if (!btn) return;
    e.preventDefault();
    self._handleAction(btn.dataset.action, btn.dataset);
  };
  self._on(c, 'click', clickFn);
};

CustomizationBuilder.prototype._handleBind = function(inp) {
  var path = inp.dataset.bind.split('.');
  var obj = this.state.sections;
  for (var i = 0; i < path.length - 1; i++) {
    var k = isNaN(path[i]) ? path[i] : parseInt(path[i]);
    obj = obj[k];
    if (!obj) return;
  }
  var last = isNaN(path[path.length-1]) ? path[path.length-1] : parseInt(path[path.length-1]);
  if (inp.type === 'checkbox') obj[last] = inp.checked;
  else if (inp.type === 'number') obj[last] = parseFloat(inp.value) || 0;
  else obj[last] = inp.value;
  this._sync();
  if (path[0] === 'letters') {
    var self = this;
    (this.state.sections.letters.lines || []).forEach(function (l, i) {
      var ex = self.container.querySelector('[data-lt-ex="' + i + '"]'); if (ex) ex.innerHTML = self._letterExample(l);
    });
    this._refreshHead();
  }
};

CustomizationBuilder.prototype._handleAction = function(action, data) {
  var s = this.state.sections;
  switch(action) {
    case 'add-photo-slot': s.photo.slots.push({label:'',required:true}); break;
    case 'remove-photo-slot': s.photo.slots.splice(parseInt(data.idx),1); break;
    case 'add-text-field': s.text_fields.fields.push({label:'',max_chars:50,placeholder:'',required:true}); break;
    case 'remove-text-field': s.text_fields.fields.splice(parseInt(data.idx),1); break;
    case 'add-model-option': s.select_model.options.push(''); break;
    case 'remove-model-option': s.select_model.options.splice(parseInt(data.idx),1); break;
    case 'add-colour-combo': s.colour_combos.combos.push({color1:'#FF6600',color1_name:'',color2:'#000000',color2_name:'',description:''}); break;
    case 'remove-colour-combo': s.colour_combos.combos.splice(parseInt(data.idx),1); break;
    case 'set-combo-image': { var cc = s.colour_combos.combos[parseInt(data.idx)]; if (cc) { if (data.img) cc.image_id = parseInt(data.img); else delete cc.image_id; } break; }
    case 'add-tc-colour': {
      var si = parseInt(data.slot);
      if (!s.text_colours.slots[si]) s.text_colours.slots[si] = {title:'Text Colour '+(si+1),colours:[]};
      s.text_colours.slots[si].colours.push({name:'',hex:'#000000'});
      break;
    }
    case 'add-tc-dual-colour': {
      var sd = parseInt(data.slot);
      if (!s.text_colours.slots[sd]) s.text_colours.slots[sd] = {title:'Text Colour '+(sd+1),colours:[]};
      s.text_colours.slots[sd].colours.push({name:'',hex:'#000000',dual:true,hex2:'#FFFFFF'});
      break;
    }
    case 'add-tc-tri-colour': {
      var st = parseInt(data.slot);
      if (!s.text_colours.slots[st]) s.text_colours.slots[st] = {title:'Text Colour '+(st+1),colours:[]};
      s.text_colours.slots[st].colours.push({name:'',hex:'#000000',dual:true,tri:true,hex2:'#FFFFFF',hex3:'#2A55E5'});
      break;
    }
    case 'set-tc-mode': {
      var modeColour = s.text_colours.slots[parseInt(data.slot)].colours[parseInt(data.idx)];
      modeColour.dual = data.mode !== 'single';
      modeColour.tri = data.mode === 'tri';
      if (modeColour.dual && !modeColour.hex2) modeColour.hex2 = '#FFFFFF';
      if (modeColour.tri && !modeColour.hex3) modeColour.hex3 = '#2A55E5';
      break;
    }
    case 'toggle-tc-dual': {
      var tc = s.text_colours.slots[parseInt(data.slot)].colours[parseInt(data.idx)];
      tc.dual = !tc.dual;
      tc.tri = false;
      if (tc.dual && !tc.hex2) tc.hex2 = '#FFFFFF';
      break;
    }
    case 'set-tc-image': { var tcc = s.text_colours.slots[parseInt(data.slot)].colours[parseInt(data.idx)]; if (tcc) { if (data.img) tcc.image_id = parseInt(data.img); else delete tcc.image_id; } break; }
    case 'remove-tc-colour': s.text_colours.slots[parseInt(data.slot)].colours.splice(parseInt(data.idx),1); break;
    case 'add-size': s.size_options.sizes.push({label:'',price:0,compare_price:0}); break;
    case 'remove-size': s.size_options.sizes.splice(parseInt(data.idx),1); break;
    case 'add-pack': s.pack_options.packs.push({label:'',min_qty:1,price:0,discount_percent:0}); break;
    case 'remove-pack': s.pack_options.packs.splice(parseInt(data.idx),1); break;
    case 'add-font': s.personalisation.fonts.push(''); break;
    case 'remove-font': s.personalisation.fonts.splice(parseInt(data.idx),1); break;
    case 'add-pers-size': if (!s.personalisation.sizes) s.personalisation.sizes = []; s.personalisation.sizes.push({label:'',px:16}); break;
    case 'remove-pers-size': s.personalisation.sizes.splice(parseInt(data.idx),1); break;
    case 'add-letter-line': if (!s.letters.lines) s.letters.lines = []; s.letters.lines.push({label: s.letters.lines.length ? '' : 'Name', price_per_letter: 20, min_letters: 1, max_letters: 10, placeholder: '', required: true}); break;
    case 'remove-letter-line': s.letters.lines.splice(parseInt(data.idx),1); break;
    default: return;
  }
  this._sync();
  // Only re-render the specific section body that changed
  var sectionKey = action.split('-').slice(1).join('_');
  var bodyMap = {
    'photo_slot': 'photo', 'text_field': 'text_fields', 'model_option': 'select_model',
    'colour_combo': 'colour_combos', 'tc_colour': 'text_colours', 'size': 'size_options',
    'pack': 'pack_options', 'font': 'personalisation'
  };
  // Find the section key from the action
  var actionToSection = {
    'add-photo-slot':'photo', 'remove-photo-slot':'photo',
    'add-text-field':'text_fields', 'remove-text-field':'text_fields',
    'add-model-option':'select_model', 'remove-model-option':'select_model',
    'add-colour-combo':'colour_combos', 'remove-colour-combo':'colour_combos', 'set-combo-image':'colour_combos',
    'add-tc-colour':'text_colours', 'remove-tc-colour':'text_colours',
    'add-tc-dual-colour':'text_colours', 'add-tc-tri-colour':'text_colours',
    'set-tc-mode':'text_colours', 'toggle-tc-dual':'text_colours', 'set-tc-image':'text_colours',
    'add-size':'size_options', 'remove-size':'size_options',
    'add-pack':'pack_options', 'remove-pack':'pack_options',
    'add-font':'personalisation', 'remove-font':'personalisation',
    'add-pers-size':'personalisation', 'remove-pers-size':'personalisation',
    'add-letter-line':'letters', 'remove-letter-line':'letters'
  };
  var targetKey = actionToSection[action];
  if (targetKey) {
    var bodyEl = document.getElementById('cbInner-' + targetKey);
    if (bodyEl) {
      bodyEl.innerHTML = this._renderSectionBody(targetKey);
      this._decorate(bodyEl);
      this._refreshHead();
      // Re-attach data-bind events for the updated section only
      var self = this;
      bodyEl.querySelectorAll('[data-bind]').forEach(function(inp) {
        var ev = (inp.type === 'checkbox' || inp.type === 'radio') ? 'change' : 'input';
        self._on(inp, ev, function() { self._handleBind(inp); });
        if (inp.type === 'color') {
          self._on(inp, 'input', function() {
            var prev = inp.nextElementSibling;
            if (prev && prev.classList.contains('cb-color-preview')) prev.style.background = inp.value;
          });
        }
      });
    }
  } else {
    this.render();
  }
};

// ── DRAG & DROP ───────────────────────────────────────────
CustomizationBuilder.prototype._initDrag = function() {
  var self = this;
  var list = this.container.querySelector('#cbOrderList');
  if (!list) return;
  var dragSrc = null;

  list.querySelectorAll('.cb-section-card').forEach(function(card) {
    var handle = card.querySelector('.cb-drag-handle');
    if (handle) {
      self._on(handle, 'mousedown', function () { card.draggable = true; });
      self._on(handle, 'touchstart', function () { card.draggable = true; });
    }
    self._on(card, 'dragstart', function(e) {
      dragSrc = card;
      e.dataTransfer.effectAllowed = 'move';
      card.classList.add('cb-dragging');
    });
    self._on(card, 'dragend', function() {
      card.draggable = false;
      card.classList.remove('cb-dragging');
      list.querySelectorAll('.cb-section-card').forEach(function(c) { c.classList.remove('cb-drag-over'); });
    });
    self._on(card, 'dragover', function(e) {
      e.preventDefault();
      if (card !== dragSrc) card.classList.add('cb-drag-over');
    });
    self._on(card, 'dragleave', function() { card.classList.remove('cb-drag-over'); });
    self._on(card, 'drop', function(e) {
      e.stopPropagation();
      if (!dragSrc || dragSrc === card) return;
      var cards = Array.from(list.querySelectorAll('.cb-section-card'));
      var fromIdx = cards.indexOf(dragSrc);
      var toIdx = cards.indexOf(card);
      var newOrder = self.state.section_order.slice();
      var moved = newOrder.splice(fromIdx, 1)[0];
      newOrder.splice(toIdx, 0, moved);
      self.state.section_order = newOrder;
      self._sync();
      self.render();
    });
  });
};

// ── EXPOSE ────────────────────────────────────────────────
window.CustomizationBuilder = CustomizationBuilder;

})();
