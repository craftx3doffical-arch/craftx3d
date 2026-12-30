"""Seller Hub → Add with AI.

A person gives a 3D file (for example an STL downloaded from MakerWorld) and a name.
In the background we measure the model (size, filament, print time, weight), draw two
grey preview pictures of its shape, and ask ChatGPT (OpenAI API) to write the product listing:
title, category, short description, description, highlights, specifications,
know-before-you-buy points and search words.

The listing is only a draft. A person checks and edits it, then adds it with the normal
product form, so staff additions still go to the owner for approval.
"""
import base64
import gc
import json
import logging
import os
import re
import threading
import time

from django.conf import settings
from django.db import connections
from django.utils import timezone

log = logging.getLogger(__name__)

KEEP_TRIANGLES = 60000          # enough detail for the preview pictures
RUN_IN_BACKGROUND = True        # tests run the work straight away
_slots = threading.BoundedSemaphore(1)   # one model is measured at a time: the free server has little memory
_ai_lock = threading.Lock()               # one AI request at a time: free plans allow only a few a minute
_sleep = time.sleep                       # tests swap this, so they do not wait
WAITS, MAX_WAIT = 3, 65                   # "too many requests": wait up to 3 times, at most 65 s each

SYSTEM = """You write product listings for CraftX3D, an Indian online store that sells 3D-printed home decor, gifts and useful items. Listings follow the style of Amazon India and Flipkart: a clear title, short key highlights, grouped specifications and honest notes.

You receive the seller's product name, their notes, facts measured from the 3D file, the store's categories and, when available, two grey preview renders of the 3D model. The renders only show the shape. They do not show colour, finish or real size, and they are not product photos.

The seller's notes come first. They are facts from the seller, written in any style or language. Use every detail in them (how many pieces are in a pack, colour, size, use, who it is for, what is included) in the title, highlights, specifications, In the Box and description, and never write something that disagrees with them. When the notes say a pack or set has several pieces, the title says so (e.g. "Pack of 4"), Sales Package says e.g. "4 x Coaster", the highlights and description mention it, and the measured size is the size of one piece.

Write a listing that a shopper can trust:
- State only what the name, the notes, the measured facts or the pictures support. If something is not known, leave it out.
- Mention a colour only if the notes give one.
- Never claim certifications, waterproof, food-safe, dishwasher-safe, microwave-safe, outdoor or UV resistance, load capacity, child-safe, eco-friendly or handmade unless the notes say so.
- Do not mention prices, discounts, offers, delivery times, the designer, MakerWorld, STL files, slicing or AI.
- The material is the filament given. Use the measured size and weight when you mention them.
- Simple Indian English. Plain text only: no markdown, no emojis, no ALL CAPS, no exclamation marks.

The fields:
- title: what it is, then its key detail (pack size from the notes, size, use), at most 80 characters, e.g. "Spiral Ribbed Flower Vase for Dry Flowers, 15 cm".
- looks_like: one short sentence on what you see in the renders (or "No pictures" when there are none), so the seller can confirm you recognised the object.
- category: the store category that fits best, or an empty string when none fits.
- short_description: two or three sentences shown next to the price.
- highlights: four to six lines, each under 110 characters, each with the best matching icon.
- spec_groups: specification groups with label and value rows, in this order:
  "General" with Model Name, Material, Colour (only when known), Finish, Shape or Type;
  "In the Box" with Sales Package: how many of what, from the notes or the parts (e.g. "1 x Flower Vase", "4 x Coaster");
  "Product Details" with Suitable For, Ideal Usage, Care Instructions, and other useful facts.
  Do not write Brand or a Dimensions group: they are added from the store and the measured file.
- generic_name: the plain kind of product, e.g. "Flower Vase", for the manufacturer details.
- know_points: two to four honest points, for example that it is printed layer by layer so fine lines can show, that it is made to order, and care that suits the material (PLA softens in strong heat, so keep it out of hot cars and long direct sun).
- sections: two or three fold-out sections for the product page, each with a title and text. Start with "Product description" (two or three short paragraphs separated by a blank line), then for example "Care instructions" or "Size guide". Lines in the text show as separate lines.
- keywords: five to twelve lowercase words or short phrases shoppers in India might search for, not repeating the title."""


class Failed(Exception):
    """Why the listing could not be written, in words for the person."""


def enabled():
    return bool(getattr(settings, 'AI_API_KEY', ''))


def _schema(categories, icons):
    row = lambda *names: {'type': 'object', 'additionalProperties': False, 'required': list(names),
                          'properties': {n: {'type': 'string'} for n in names}}
    highlight = {'type': 'object', 'additionalProperties': False, 'required': ['icon', 'text'],
                 'properties': {'icon': {'type': 'string', 'enum': icons}, 'text': {'type': 'string'}}}
    group = {'type': 'object', 'additionalProperties': False, 'required': ['title', 'rows'],
             'properties': {'title': {'type': 'string'}, 'rows': {'type': 'array', 'items': row('label', 'value')}}}
    category = {'type': 'string', 'enum': [''] + categories} if categories else {'type': 'string'}
    fields = {
        'title': {'type': 'string'},
        'looks_like': {'type': 'string'},
        'category': category,
        'short_description': {'type': 'string'},
        'highlights': {'type': 'array', 'items': highlight},
        'spec_groups': {'type': 'array', 'items': group},
        'generic_name': {'type': 'string'},
        'know_points': {'type': 'array', 'items': row('title', 'text')},
        'sections': {'type': 'array', 'items': row('title', 'text')},
        'keywords': {'type': 'array', 'items': {'type': 'string'}},
    }
    return {'type': 'object', 'additionalProperties': False, 'required': list(fields), 'properties': fields}


def facts(draft):
    """What we tell the AI about the model, in plain lines."""
    e = draft.estimate
    lines = [f'Product name from the seller: {draft.given_name}']
    if draft.notes:
        lines.append(f'Seller notes: {draft.notes}')
    if e:
        if e.size_x is not None:
            lines.append(f'Size: {e.size_x / 10:.1f} x {e.size_y / 10:.1f} x {e.size_z / 10:.1f} cm (width x depth x height)')
        if e.weight_g:
            lines.append(f'Estimated weight of the finished piece: about {e.weight_g} g')
        if e.filament_name:
            lines.append(f'Material (filament): {e.filament_name}')
        lines.append(f'Print time: {e.time_text}')
    if len(draft.parts or []) > 1:
        lines.append(f'The product is made of {len(draft.parts)} printed parts that go together (list them under In the Box):')
        lines += [f'- {p["name"]}' + (f' ({p["size"]})' if p.get('size') else '') for p in draft.parts]
        lines.append('The size above is the largest part along each side; the weight is all parts together.')
    if not draft.previews:
        lines.append('No pictures of the model are available, so go by the name, the notes and the size.')
    return '\n'.join(lines)


def clean(raw, categories, icons):
    """Keep the AI's answer within what the product form accepts."""
    def text(v, n):
        return ' '.join(str(v or '').split())[:n]

    def lines(v, n):
        out = '\n'.join(' '.join(l.split()) for l in str(v or '').replace('\r', '').split('\n'))
        while '\n\n\n' in out:
            out = out.replace('\n\n\n', '\n\n')
        return out.strip()[:n]

    def rows(items, a, b, la, lb, most, both=True):
        out = []
        for r in (items or [])[:most]:
            if isinstance(r, dict):
                x, y = text(r.get(a), la), text(r.get(b), lb)
                if (x and y) if both else (x or y):
                    out.append({a: x, b: y})
        return out

    cat = text(raw.get('category'), 100)
    words, seen = [], set()
    for w in raw.get('keywords') or []:
        w = text(w, 40).lower().strip(' ,')
        if w and w not in seen and len(', '.join(words + [w])) <= 300:
            seen.add(w)
            words.append(w)
    groups = []
    for g in (raw.get('spec_groups') or [])[:6]:
        if not isinstance(g, dict):
            continue
        title = text(g.get('title'), 80)
        if title.lower() in ('dimensions', 'brand'):
            continue                                  # we add these from the measured file and the store
        r = [x for x in rows(g.get('rows'), 'label', 'value', 80, 300, 15) if x['label'].lower() != 'brand']
        if r:
            groups.append({'title': title, 'rows': r})
    sections = []
    for x in (raw.get('sections') or [])[:5]:
        if isinstance(x, dict) and text(x.get('title'), 100) and lines(x.get('text'), 2000):
            sections.append({'title': text(x.get('title'), 100), 'text': lines(x.get('text'), 2000)})
    return {
        'title': text(raw.get('title'), 200),
        'looks_like': text(raw.get('looks_like'), 200),
        'category': cat if cat in categories else '',
        'short_description': text(raw.get('short_description'), 600),
        'highlights': [{'icon': h.get('icon') if h.get('icon') in icons else 'check-circle', 'text': text(h.get('text'), 160)}
                       for h in (raw.get('highlights') or [])[:8] if isinstance(h, dict) and text(h.get('text'), 160)],
        'spec_groups': groups,
        'generic_name': text(raw.get('generic_name'), 100),
        'know_points': rows(raw.get('know_points'), 'title', 'text', 80, 300, 6, both=False),
        'sections': sections,
        'keywords': ', '.join(words),
    }


def with_store_facts(listing, estimate, brand, parts=None):
    """Brand from the store and the measured size and weight, so these are never guessed."""
    groups = [dict(g, rows=list(g['rows'])) for g in listing.get('spec_groups', [])]
    general = next((g for g in groups if g['title'].lower() == 'general'), None)
    if not general:
        general = {'title': 'General', 'rows': []}
        groups.insert(0, general)
    general['rows'].insert(0, {'label': 'Brand', 'value': brand})
    if estimate:
        dims = []
        if estimate.size_x is not None:
            cm = lambda v: f'{v / 10:.1f} cm'
            dims += [{'label': 'Width', 'value': cm(estimate.size_x)}, {'label': 'Depth', 'value': cm(estimate.size_y)},
                     {'label': 'Height', 'value': cm(estimate.size_z)}]
        if len(parts or []) > 1:
            dims = [{'label': p['name'][:60], 'value': p['size']} for p in parts[:10] if p.get('size')]
        if estimate.weight_g:
            dims.append({'label': 'Weight' if len(parts or []) < 2 else 'Total weight', 'value': f'About {estimate.weight_g} g'})
        if dims:
            groups.insert(groups.index(general) + 1, {'title': 'Dimensions', 'rows': dims})
    return dict(listing, spec_groups=groups)


def _json(text):
    """The listing from the answer, also when it came wrapped in ```json fences."""
    t = (text or '').strip()
    if t.startswith('```'):
        t = t.split('\n', 1)[1] if '\n' in t else ''
        t = t.rsplit('```', 1)[0]
    return json.loads(t)


_picked = {}          # model name the service said it does not have → the one used instead
_formats = {}         # (service, model) → the first answer format that worked, so failing ones are not asked again
_tired = {}           # model → time its daily free limit was used up (tried again after an hour)


def limit_info(e):
    """From a "too many requests" error: seconds to wait (or None), and whether it is the limit for the day."""
    bits = [getattr(e, 'body', None), getattr(e, 'message', None), str(e)]
    resp = getattr(e, 'response', None)
    after = None
    try:
        after = float(resp.headers.get('retry-after')) if resp is not None and resp.headers.get('retry-after') else None
    except (TypeError, ValueError, AttributeError):
        pass
    text = ' '.join(json.dumps(b) if isinstance(b, (dict, list)) else str(b) for b in bits if b)
    m = re.search(r'retryDelay\W*(\d+(?:\.\d+)?)s', text) or re.search(r'retry in (\d+(?:\.\d+)?) ?s', text, re.I)
    daily = bool(re.search(r'per ?day', text, re.I))
    return (float(m.group(1)) if m else after), daily


def pick_model(names, gone):
    """The best model to use instead of one the service has retired: the newest plain "flash"
    (fast, can see pictures) model, else any other usable chat model. None when nothing fits."""
    import re
    skip = ('embed', 'image', 'tts', 'audio', 'live', 'aqa', 'learnlm', 'gemma', 'veo', 'imagen', 'robotics', 'computer', 'native')
    names = [n.split('/', 1)[-1] for n in names]
    usable = [n for n in names if n != gone and 'gemini' in n and not any(k in n for k in skip)]

    def version(n):
        m = re.search(r'gemini-(\d+(?:\.\d+)?)', n)
        return float(m.group(1)) if m else 0

    for want in (lambda n: 'flash' in n and 'lite' not in n and 'preview' not in n and 'exp' not in n,
                 lambda n: 'flash' in n and 'preview' not in n and 'exp' not in n,
                 lambda n: 'flash' in n,
                 lambda n: True):
        hits = [n for n in usable if want(n)]
        if hits:
            return max(hits, key=lambda n: (version(n), 'latest' not in n, -len(n)))
    return None


def _other_model(client, model):
    """Another model to use while this one's daily limit is used up, or None."""
    try:
        names = [m.id for m in client.models.list()]
    except Exception:
        log.warning('Add with AI: could not list the models')
        return None
    names = [n for n in names if n.split('/', 1)[-1] not in _tired]
    return pick_model(names, model)


def ask(draft, categories, icons, client=None):
    """Ask the AI (Gemini, OpenAI…) for the listing. Returns the cleaned listing or raises Failed."""
    import openai
    who, model = settings.AI_PROVIDER, settings.AI_MODEL
    model = _picked.get(model, model)
    client = client or openai.OpenAI(api_key=settings.AI_API_KEY, base_url=settings.AI_BASE_URL, timeout=120, max_retries=1)
    content = []
    for p in draft.previews:
        content.append({'type': 'text', 'text': f"{p['label']} view of the 3D model:"})
        content.append({'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + p['jpg']}})
    schema = _schema(categories, icons)
    ask_text = facts(draft) + '\n\nStore categories: ' + (', '.join(categories) or 'none yet') + '\n\nWrite the product listing.'
    if draft.notes:
        ask_text += f' Follow the seller notes exactly: {draft.notes}'
    # Strict JSON first; a service that does not take it gets plain JSON, then the schema as words.
    formats = [{'type': 'json_schema', 'json_schema': {'name': 'product_listing', 'strict': True, 'schema': schema}},
               {'type': 'json_object'}, None]
    limit = {'max_completion_tokens': 8000} if who == 'OpenAI' else {'max_tokens': 8000}
    known = _formats.get((who, model))
    resp, swapped, overloaded, waits, queue = None, False, False, 0, list(formats[known:] if known else formats)
    rested = [m for m, t in _tired.items() if time.time() - t > 3600]
    for m in rested:
        _tired.pop(m, None)
    if model in _tired:
        model = _other_model(client, model) or model
    while queue:
        fmt = queue.pop(0)
        text = ask_text if fmt and fmt['type'] == 'json_schema' else (
            ask_text + '\n\nAnswer with only one JSON object, no other text, that follows this JSON Schema:\n' + json.dumps(schema))
        extra = {'response_format': fmt} if fmt else {}
        try:
            with _ai_lock:
                resp = client.chat.completions.create(
                    model=model, **limit, **extra,
                    messages=[{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': content + [{'type': 'text', 'text': text}]}],
                )
            _formats[(who, model)] = formats.index(fmt)
            break
        except openai.BadRequestError as e:
            log.warning('Add with AI: %s refused the request (%s): %s', who, fmt and fmt['type'], e)
            if fmt is None:
                raise Failed('The AI could not read this request. Try again, or write the listing yourself.')
        except openai.AuthenticationError:
            raise Failed(f'The {who} key is not valid. Ask the owner to check the AI key in the server settings.')
        except openai.PermissionDeniedError:
            raise Failed(f'The {who} account does not allow this. Ask the owner to check the account.')
        except openai.NotFoundError:
            other = None
            if not swapped:
                try:
                    other = pick_model([m.id for m in client.models.list()], model)
                except Exception:
                    log.warning('Add with AI: could not list the %s models', who)
            if not other:
                raise Failed(f'The AI model “{model}” is not available on {who}. Ask the owner to set AI_MODEL to a model the account has.')
            log.warning('Add with AI: %s has no model %s, using %s instead. Set AI_MODEL to keep it.', who, model, other)
            _picked[settings.AI_MODEL], model, swapped = other, other, True
            queue.insert(0, fmt)                                 # ask again in the same way, with the new model
        except openai.RateLimitError as e:
            if getattr(e, 'code', None) == 'insufficient_quota' or getattr(e, 'type', None) == 'insufficient_quota':
                raise Failed(f'The {who} account has no credit. Add credit, or use a free Gemini key (GEMINI_API_KEY), then click Try again.')
            wait, daily = limit_info(e)
            if daily:
                _tired[model] = time.time()
                other = _other_model(client, model)
                if other:
                    log.warning('Add with AI: the daily limit of %s is used up, using %s for now', model, other)
                    model = other
                    queue.insert(0, fmt)
                    continue
                raise Failed(f'The {"free " if who == "Gemini" else ""}{who} limit for today is used up. It starts again at midnight California time '
                             '(1:30 PM India time, or 12:30 PM from March to early November). Try again then, or turn on billing for the key to get higher limits.')
            if waits < WAITS:
                waits += 1
                secs = min(MAX_WAIT, max(5, int(wait or 30) + 1))
                _set(draft, step=f'Waiting {secs} s for the AI (free plan limit), then trying again')
                _sleep(secs)
                _set(draft, step='Writing the listing')
                queue.insert(0, fmt)
                continue
            raise Failed(f'The AI is busy right now (too many requests{", free plan limit" if who == "Gemini" else ""}). Wait a few minutes, then click Try again.')
        except openai.APITimeoutError:                           # the client already asked twice
            raise Failed(f'{who} took too long to answer. Try again in a few minutes.')
        except openai.APIConnectionError:
            raise Failed('The AI could not be reached. Check the internet connection and try again.')
        except openai.APIStatusError as e:
            code = getattr(e, 'status_code', None) or 0
            log.warning('Add with AI: %s error %s with %s: %s', who, code, model, str(getattr(e, 'body', '') or e)[:500])
            if code >= 500 or code == 408:                       # busy or overloaded: wait, then try another model
                if waits < WAITS:
                    waits += 1
                    secs = 10 * waits
                    _set(draft, step=f'{who} is busy. Waiting {secs} s, then trying again')
                    _sleep(secs)
                    _set(draft, step='Writing the listing')
                    queue.insert(0, fmt)
                    continue
                other = None if overloaded else _other_model(client, model)
                if other:
                    log.warning('Add with AI: %s keeps failing, using %s for this listing', model, other)
                    model, overloaded, waits = other, True, WAITS - 1
                    queue.insert(0, fmt)
                    continue
                raise Failed(f'{who} is overloaded right now (error {code}). This is on their side. Try again in a few minutes.')
            raise Failed(f'The AI had a problem ({who} error {code}). Try again in a minute. If it keeps happening, tell the developer this number.')
    choice = resp.choices[0] if resp.choices else None
    if not choice:
        raise Failed('The AI answer was empty. Try again.')
    if getattr(choice.message, 'refusal', None):
        raise Failed('The AI would not write a listing for this. Please write it yourself.')
    end = (choice.finish_reason or 'stop').lower()
    if end == 'content_filter':
        raise Failed('The AI would not write a listing for this. Please write it yourself.')
    if end != 'stop':
        raise Failed('The AI did not finish the listing. Try again.')
    try:
        raw = _json(choice.message.content)
    except ValueError:
        raise Failed('The AI answer could not be read. Try again.')
    listing = clean(raw if isinstance(raw, dict) else {}, categories, icons)
    if not listing['title'] or not (listing['highlights'] or listing['sections']):
        raise Failed('The AI answer was empty. Try again.')
    return listing


# ── The background work ──────────────────────────────────────────────────────
def start(draft_id, files=None, filament_id=None):
    """Measure (when files are given) and write the listing, without making the person wait.
    files: [(file name, path of a temporary copy or the bytes)], one per printed part of the product.
    Temporary copies are deleted when the work is done."""
    if RUN_IN_BACKGROUND:
        threading.Thread(target=_work, args=(draft_id, files, filament_id), daemon=True).start()
    else:
        _work(draft_id, files, filament_id)


def _set(draft, **fields):
    for k, v in fields.items():
        setattr(draft, k, v)
    draft.save(update_fields=list(fields))


def _load(data):
    if isinstance(data, (bytes, bytearray)):
        return data
    with open(data, 'rb') as f:
        return f.read()


def _remove(files):
    for _, data in files or []:
        if isinstance(data, str):
            try:
                os.remove(data)
            except OSError:
                pass


def start_previews(estimate_id, tris):
    """Print costs upload: draw the preview pictures afterwards from the shape kept while measuring,
    so Fill with AI can look at the model later."""
    if tris:
        if RUN_IN_BACKGROUND:
            threading.Thread(target=_previews, args=(estimate_id, tris), daemon=True).start()
        else:
            _previews(estimate_id, tris)


def _previews(estimate_id, tris):
    from . import render3d
    from .models import ModelEstimate
    try:
        with _slots:
            pics = render3d.previews(tris)
        tris = None
        if pics:
            ModelEstimate.objects.filter(pk=estimate_id).update(
                previews=[{'label': label, 'jpg': base64.b64encode(jpg).decode()} for label, jpg in pics])
    except Exception:
        log.exception('Preview pictures failed')
    finally:
        gc.collect()
        if RUN_IN_BACKGROUND:
            connections.close_all()


MAX_PICTURES = 5


def _measure(draft, files, filament_id):
    """Measure every part and draw the pictures. Holds the one measuring slot, so only one model is in memory."""
    from . import model3d, render3d
    from .costing_views import make_estimate_parts, part_name, _default_filament
    from .models import Filament, PrintCosts
    if not _slots.acquire(blocking=False):
        _set(draft, step='Waiting for another model to finish measuring')
        _slots.acquire()
    try:
        _set(draft, step='Measuring the model' if len(files) == 1 else f'Measuring {len(files)} parts')
        parts, shots, many = [], [], len(files) > 1
        for i, (file_name, data) in enumerate(files):
            data = _load(data)
            try:
                info = model3d.read(file_name, data, keep=KEEP_TRIANGLES if len(shots) < MAX_PICTURES else 0)
            except model3d.Unreadable as e:
                raise Failed(f'“{file_name[:80]}” could not be read. {e}')
            tris = info.pop('tris', None) or []
            parts.append((file_name, len(data), info))
            data = None
            if tris and len(shots) < MAX_PICTURES:          # draw now, so only one part's shape is in memory
                pics = render3d.previews(tris)
                name = (part_name(file_name) or file_name)[:40]
                if many and i:
                    pics = [(f'Part {i + 1}: {name}', jpg) for _, jpg in pics[:1]]
                elif many:
                    pics = [(f'Part 1: {name} ({label.lower()})', jpg) for label, jpg in pics]
                shots += [{'label': label, 'jpg': base64.b64encode(jpg).decode()} for label, jpg in pics]
            tris = None
            gc.collect()
    finally:
        _slots.release()
    filament = Filament.objects.filter(pk=filament_id or 0, is_active=True).first() or _default_filament()
    try:
        estimate = make_estimate_parts(parts, draft.given_name, filament, PrintCosts.current(), draft.created_by)
    except model3d.Unreadable as e:
        raise Failed(f'“{parts[0][0][:80]}” could not be read. {e}' if not many else f'A part could not be read. {e}')
    sizes = []
    if many:
        for file_name, _, info in parts:
            d = info['size']
            sizes.append({'name': (part_name(file_name) or file_name)[:80],
                          'size': f'{d[0] / 10:.1f} x {d[1] / 10:.1f} x {d[2] / 10:.1f} cm' if d else ''})
    _set(draft, step='Drawing the model', estimate=estimate, parts=sizes)
    shots = shots[:MAX_PICTURES]
    if not shots:
        raise Failed('This file has no 3D shape to look at (for example, G-code only). Upload the STL, 3MF or OBJ.')
    _set(draft, previews=shots)
    type(estimate).objects.filter(pk=estimate.pk).update(previews=shots)


def _work(draft_id, files, filament_id):
    from store.models import Category, HIGHLIGHT_ICONS
    from .models import ProductDraft
    try:
        draft = ProductDraft.objects.get(pk=draft_id)
        if files:
            _measure(draft, files, filament_id)
            _remove(files)
        elif not draft.previews and draft.estimate and draft.estimate.previews:
            _set(draft, previews=draft.estimate.previews)          # drawn when it was measured in Print costs
        if not enabled():
            raise Failed('Add with AI is not turned on. The owner needs to add GEMINI_API_KEY (free) or OPENAI_API_KEY.')
        _set(draft, step='Writing the listing')
        categories = list(Category.objects.filter(is_active=True).order_by('name').values_list('name', flat=True))
        from .views import _store_brand
        listing = with_store_facts(ask(draft, categories, [k for k, _ in HIGHLIGHT_ICONS]), draft.estimate, _store_brand(), draft.parts)
        _set(draft, result=listing, status=ProductDraft.READY, step='', error='', finished_at=timezone.now())
    except Failed as e:
        ProductDraft.objects.filter(pk=draft_id).update(status=ProductDraft.FAILED, step='', error=str(e)[:400], finished_at=timezone.now())
    except Exception:
        log.exception('Add with AI failed')
        ProductDraft.objects.filter(pk=draft_id).update(status=ProductDraft.FAILED, step='', finished_at=timezone.now(),
                                                        error='Something went wrong while writing the listing. Try again.')
    finally:
        _remove(files)                        # temporary copies of the uploads
        gc.collect()
        if RUN_IN_BACKGROUND:
            connections.close_all()           # this thread's own database connection
