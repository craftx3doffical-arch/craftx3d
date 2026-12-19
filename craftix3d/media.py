"""Uploaded files on the local development server.

Same job as django.conf.urls.static, plus byte ranges: iPhones refuse to play a
video without them, and other browsers can't skip forward or back."""
import re

from django.conf import settings
from django.http import FileResponse, HttpResponse, StreamingHttpResponse
from django.urls import re_path
from django.views.static import serve


def _part(f, left, size=64 * 1024):
    with f:
        while left > 0:
            data = f.read(min(size, left))
            if not data:
                return
            left -= len(data)
            yield data


def serve_media(request, path):
    response = serve(request, path, document_root=settings.MEDIA_ROOT)
    if not isinstance(response, FileResponse):
        return response
    response['Accept-Ranges'] = 'bytes'
    m = re.fullmatch(r'bytes=(\d*)-(\d*)', request.headers.get('Range', ''))
    if not m or not any(m.groups()):
        return response
    total = int(response['Content-Length'])
    if m[1]:
        first, last = int(m[1]), min(int(m[2]) if m[2] else total - 1, total - 1)
    else:
        first, last = max(total - int(m[2]), 0), total - 1
    if first > last:
        response.close()
        return HttpResponse(status=416, headers={'Content-Range': f'bytes */{total}'})
    f = open(response.file_to_stream.name, 'rb')
    response.close()
    f.seek(first)
    part = StreamingHttpResponse(_part(f, last - first + 1), status=206, content_type=response['Content-Type'])
    part['Content-Range'] = f'bytes {first}-{last}/{total}'
    part['Content-Length'] = str(last - first + 1)
    part['Accept-Ranges'] = 'bytes'
    return part


def media_urls():
    """Development only, like static(): in production files come from Cloudinary."""
    root = getattr(settings, 'MEDIA_ROOT', '')
    if not settings.DEBUG or not root:
        return []
    return [re_path(r'^%s(?P<path>.*)$' % re.escape(settings.MEDIA_URL.lstrip('/')), serve_media)]
