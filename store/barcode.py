"""Code 128 barcodes as SVG, the kind courier scanners read. No outside library needed."""
from django.utils.html import escape
from django.utils.safestring import mark_safe

_PATTERNS = (
    '212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 '
    '123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 '
    '232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 '
    '313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 '
    '111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 '
    '111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 '
    '114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 2331112').split()
_START_B, _START_C, _STOP = 104, 105, 106


def _codes(text):
    if len(text) >= 4 and len(text) % 2 == 0 and text.isascii() and text.isdigit():
        data = [_START_C] + [int(text[i:i + 2]) for i in range(0, len(text), 2)]      # digits in pairs: half as wide
    else:
        data = [_START_B] + [ord(c) - 32 for c in text]
    check = (data[0] + sum(i * c for i, c in enumerate(data[1:], 1))) % 103
    return data + [check, _STOP]


def svg(text, height=50):
    """The barcode, or '' when the text can't be a barcode (empty, too long or not plain letters)."""
    text = (text or '').strip()
    if not text or len(text) > 32 or any(not 32 <= ord(c) <= 126 for c in text):
        return ''
    x, bars = 10, []                                    # 10 modules of white on each side, as the standard asks
    for code in _codes(text):
        for i, w in enumerate(_PATTERNS[code]):
            if i % 2 == 0:
                bars.append(f'M{x} 0h{w}v{height}h-{w}z')
            x += int(w)
    return mark_safe(f'<svg class="barcode" viewBox="0 0 {x + 10} {height}" preserveAspectRatio="none" shape-rendering="crispEdges" '
                     f'role="img" aria-label="Barcode {escape(text)}"><path d="{"".join(bars)}" fill="#000"/></svg>')
