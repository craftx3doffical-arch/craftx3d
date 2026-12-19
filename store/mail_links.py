"""Where the links inside customer emails lead."""
from urllib.parse import urlencode

from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .models import CustomerEmail, UserProfile


def email_go(request, token):
    """Note that the link was opened, then go to the review form or the product."""
    row = get_object_or_404(CustomerEmail.objects.select_related('order', 'boost__product'), token=token)
    CustomerEmail.objects.filter(pk=row.pk, clicked_at__isnull=True).update(clicked_at=timezone.now())
    if row.kind == CustomerEmail.BOOST:
        p = row.boost.product if row.boost else None
        return redirect('store:product_detail', slug=p.slug) if p and p.is_active else redirect('store:products')
    pick = {'product': request.GET.get('p', ''), 'rating': request.GET.get('r', '')}
    pick = {k: v for k, v in pick.items() if v.isdecimal()}
    return redirect(reverse('store:write_review') + (f'?{urlencode(pick)}' if pick else ''))


@csrf_exempt   # mail apps send the one-click unsubscribe themselves; the token is the proof
def email_stop(request, token):
    """Stop (or restart) offer emails. Opening the page changes nothing; the button does."""
    row = get_object_or_404(CustomerEmail.objects.select_related('user'), token=token)
    profile = UserProfile.objects.get_or_create(user=row.user)[0] if row.user else None
    if request.method == 'POST' and profile:
        profile.no_offers = request.POST.get('do') != 'start'
        profile.save(update_fields=['no_offers'])
    return render(request, 'store/email_stop.html', {'stopped': bool(profile and profile.no_offers), 'mail_to': row.to_email, 'known': bool(profile)})
