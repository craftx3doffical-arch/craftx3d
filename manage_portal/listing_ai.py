"""Seller Hub → Add with AI.

A person gives a 3D file (for example an STL downloaded from MakerWorld) and a name.
In the background we measure the model (size, filament, print time, weight), draw two
grey preview pictures of its shape, and ask Claude to write the product listing:
title, category, short description, description, highlights, specifications,
know-before-you-buy points and search words.

The listing is only a draft. A person checks and edits it, then adds it with the normal
product form, so staff additions still go to the owner for approval.
"""
import base64
import json
import logging
import threading

from django.conf import settings
from django.db import connections
from django.utils import timezone

log = logging.getLogger(__name__)

MODEL = 'claude-opus-5-6'
KEEP_TRIANGLES = 60000          # enough detail for the preview pictures
RUN_IN_BACKGROUND = True        # tests run the work straight away
_slots = threading.BoundedSemaphore(2)   # at most two models are worked on at once

SYSTEM = """You write product listings for CraftX3D, an Indian online store that sells 3D-printed home decor, gifts and useful items.

You receive the seller's product name, their notes, facts measured from the 3D file, the store's categories, and two grey preview renders of the 3D model. The renders only show the shape. They do not show colour, finish or real size, and they are not product photos.

Write a listing that a shopper can trust:
- State only what the name, the notes, the measured facts or the pictures support. If something is not known, leave it out.
- Mention a colour only if the notes give one.
- Never claim certifications, waterproof, food-safe, dishwasher-safe, microwave-safe, outdoor or UV resistance, load capacity, child-safe, eco-friendly or handmade unless the notes say so.
- Do not mention prices, discounts, offers, delivery times, the designer, MakerWorld, STL files, slicing or AI.
- Use the measured size (in cm, width x depth x height) and the estimated weight in the specifications. The material is the filament given.
- Simple Indian English. Plain text only: no markdown, no emojis, no ALL CAPS, no exclamation marks.
- title: a clear product name a shopper would search for, at most 80 characters.
- looks_like: one short sentence on what you see in the renders, so the seller can confirm you recognised the object.
- short_description: two or three sentences for the top of the product page.
- description: two to four short paragraphs separated by a blank line.
- highlights: four to six lines, each under 110 characters, each with the best matching icon.
- specs: five to ten rows such as Material, Dimensions, Weight, Finish, Colour (only when known), Ideal for, Care.
- know_points: two to four honest points, for example that it is printed layer by layer so fine lines can show, that it is made to order, and care that suits the material (PLA softens in strong heat, so keep it out of hot cars and long direct sun).
- keywords: five to twelve lowercase words or short phrases shoppers in India might search for, not repeating the title.
- category: the store category that fits best, or an empty string when none fits."""


class Failed(Exception):
    """Why the listing could not be written, in words for the person."""


def enabled():
    return bool(getattr(settings, 'ANTHROPIC_API_KEY', ''))


def _schema(categories, icons):
    row = lambda *names: {'type': 'object', 'additionalProperties': False, 'required': list(names),
                          'properties': {n: {'type': 'string'} for n in names}}
    highlight = {'type': 'object', 'additionalProperties': False, 'required': ['icon', 'text'],
                 'properties': {'icon': {'type': 'string', 'enum': icons}, 'text': {'type': 'string'}}}
    category = {'type': 'string', 'enum': [''] + categories} if categories else {'type': 'string'}
    return {
        'type': 'object', 'additionalProperties': False,
        'required': ['title', 'looks_like', 'category', 'short_description', 'description', 'highlights', 'specs', 'know_points', 'keywords'],
        'properties': {
            'title': {'type': 'string'},
            'looks_like': {'type': 'string'},
            'category': category,
            'short_description': {'type': 'string'},
            'description': {'type': 'string'},
            'highlights': {'type': 'array', 'items': highlight},
            'specs': {'type': 'array', 'items': row('label', 'value')},
            'know_points': {'type': 'array', 'items': row('title', 'text')},
            'keywords': {'type': 'array', 'items': {'type': 'string'}},
        },
    }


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
    return '\n'.join(lines)


def clean(raw, categories, icons):
    """Keep the AI's answer within what the product form accepts."""
    def text(v, n):
        return ' '.join(str(v or '').split())[:n]

    paragraphs = [' '.join(p.split()) for p in str(raw.get('description') or '').replace('\r', '').split('\n\n')]
    cat = text(raw.get('category'), 100)
    words, seen = [], set()
    for w in raw.get('keywords') or []:
        w = text(w, 40).lower().strip(' ,')
        if w and w not in seen and len(', '.join(words + [w])) <= 300:
            seen.add(w)
            words.append(w)
    return {
        'title': text(raw.get('title'), 200),
        'looks_like': text(raw.get('looks_like'), 200),
        'category': cat if cat in categories else '',
        'short_description': text(raw.get('short_description'), 600),
        'description': '\n\n'.join(p for p in paragraphs if p)[:4000],
        'highlights': [{'icon': h.get('icon') if h.get('icon') in icons else 'check-circle', 'text': text(h.get('text'), 160)}
                       for h in (raw.get('highlights') or [])[:8] if isinstance(h, dict) and text(h.get('text'), 160)],
        'specs': [{'label': text(r.get('label'), 80), 'value': text(r.get('value'), 300)}
                  for r in (raw.get('specs') or [])[:15] if isinstance(r, dict) and text(r.get('label'), 80) and text(r.get('value'), 300)],
        'know_points': [{'title': text(k.get('title'), 80), 'text': text(k.get('text'), 300)}
                        for k in (raw.get('know_points') or [])[:6] if isinstance(k, dict) and (text(k.get('title'), 80) or text(k.get('text'), 300))],
        'keywords': ', '.join(words),
    }


def ask(draft, categories, icons, client=None):
    """Ask Claude for the listing. Returns the cleaned listing or raises Failed."""
    import anthropic
    client = client or anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=180, max_retries=2)
    content = []
    for p in draft.previews:
        content.append({'type': 'text', 'text': f"{p['label']} view of the 3D model:"})
        content.append({'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': p['jpg']}})
    content.append({'type': 'text', 'text': facts(draft) + '\n\nStore categories: ' + (', '.join(categories) or 'none yet') +
                    '\n\nWrite the product listing.'})
    schema = _schema(categories, icons)
    for attempt in range(2):
        try:
            resp = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                betas=['server-side-fallback-2026-07-01'],
                fallbacks='default',
                system=SYSTEM,
                output_config={'effort': 'medium', 'format': {'type': 'json_schema', 'schema': schema}},
                messages=[{'role': 'user', 'content': content}],
            )
        except anthropic.AuthenticationError:
            raise Failed('The AI key is not valid. Ask the owner to check ANTHROPIC_API_KEY.')
        except anthropic.PermissionDeniedError:
            raise Failed('The AI account does not allow this. Ask the owner to check the Claude Console account.')
        except anthropic.RateLimitError:
            raise Failed('The AI is busy right now. Try again in a minute.')
        except anthropic.BadRequestError as e:
            log.warning('Add with AI: request refused: %s', e)
            raise Failed('The AI could not read this request. Try again, or write the listing yourself.')
        except anthropic.APIConnectionError:
            raise Failed('The AI could not be reached. Check the internet connection and try again.')
        except anthropic.APIStatusError as e:
            log.warning('Add with AI: API error %s', e.status_code)
            raise Failed('The AI had a problem. Try again in a minute.')
        if resp.stop_reason == 'schema_enforcement_failed':
            continue                       # the answer did not match the form: ask once more
        if resp.stop_reason == 'refusal':
            raise Failed('The AI would not write a listing for this. Please write it yourself.')
        if resp.stop_reason != 'end_turn':
            raise Failed('The AI did not finish the listing. Try again.')
        text = ''.join(b.text for b in resp.content if getattr(b, 'type', '') == 'text')
        try:
            raw = json.loads(text)
        except ValueError:
            raise Failed('The AI answer could not be read. Try again.')
        listing = clean(raw if isinstance(raw, dict) else {}, categories, icons)
        if not listing['title'] or not listing['description']:
            raise Failed('The AI answer was empty. Try again.')
        return listing
    raise Failed('The AI answer did not fit the form. Try again.')


# ── The background work ──────────────────────────────────────────────────────
def start(draft_id, file_name=None, data=None, filament_id=None):
    """Measure (when a file is given) and write the listing, without making the person wait."""
    if RUN_IN_BACKGROUND:
        threading.Thread(target=_work, args=(draft_id, file_name, data, filament_id), daemon=True).start()
    else:
        _work(draft_id, file_name, data, filament_id)


def _set(draft, **fields):
    for k, v in fields.items():
        setattr(draft, k, v)
    draft.save(update_fields=list(fields))


def _work(draft_id, file_name, data, filament_id):
    from store.models import Category, HIGHLIGHT_ICONS
    from . import model3d, render3d
    from .costing_views import make_estimate, _default_filament
    from .models import Filament, PrintCosts, ProductDraft
    with _slots:
        try:
            draft = ProductDraft.objects.get(pk=draft_id)
            if data is not None:
                _set(draft, step='Measuring the model')
                try:
                    info = model3d.read(file_name, data, keep=KEEP_TRIANGLES)
                    filament = Filament.objects.filter(pk=filament_id or 0, is_active=True).first() or _default_filament()
                    estimate = make_estimate(info, file_name, len(data), draft.given_name, filament, PrintCosts.current(), draft.created_by)
                except model3d.Unreadable as e:
                    raise Failed(f'“{file_name[:80]}” could not be read. {e}')
                data = None
                _set(draft, step='Drawing the model', estimate=estimate)
                pics = render3d.previews(info.get('tris') or [])
                info = None
                if not pics:
                    raise Failed('This file has no 3D shape to look at (for example, G-code only). Upload the STL, 3MF or OBJ.')
                _set(draft, previews=[{'label': label, 'jpg': base64.b64encode(jpg).decode()} for label, jpg in pics])
            if not enabled():
                raise Failed('Add with AI is not turned on. The owner needs to add ANTHROPIC_API_KEY.')
            _set(draft, step='Writing the listing')
            categories = list(Category.objects.filter(is_active=True).order_by('name').values_list('name', flat=True))
            listing = ask(draft, categories, [k for k, _ in HIGHLIGHT_ICONS])
            _set(draft, result=listing, status=ProductDraft.READY, step='', error='', finished_at=timezone.now())
        except Failed as e:
            ProductDraft.objects.filter(pk=draft_id).update(status=ProductDraft.FAILED, step='', error=str(e)[:400], finished_at=timezone.now())
        except Exception:
            log.exception('Add with AI failed')
            ProductDraft.objects.filter(pk=draft_id).update(status=ProductDraft.FAILED, step='', finished_at=timezone.now(),
                                                            error='Something went wrong while writing the listing. Try again.')
        finally:
            if RUN_IN_BACKGROUND:
                connections.close_all()           # this thread's own database connection
