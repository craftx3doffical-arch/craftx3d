"""Where the links inside customer emails lead."""
from urllib.parse import urlencode

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .models import Cart, CustomerEmail, UserProfile


def _give_offer(request, row):
    """Put the boost's offer code in the customer's cart (and this browser's cart when signed out)."""
    offer = row.boost.live_offer if row.boost else None
    if not offer or not row.user_id or offer.used_by(row.user):
        return
    if request.user.is_authenticated and request.user.pk != row.user_id:
        return                       # someone else's email: they can still type the code
    carts = [Cart.objects.get_or_create(user=row.user)[0]]
    if not request.user.is_authenticated:
        from .views import get_or_create_cart
        carts.append(get_or_create_cart(request))
    put = False
    for cart in carts:
        if cart.coupon_id == offer.pk:
            put = True
        elif not cart.coupon or not cart.coupon.is_valid()[0]:
            Cart.objects.filter(pk=cart.pk).update(coupon=offer)
            put = True
    end = timezone.localtime(offer.valid_until).strftime('%d %b, %I:%M %p') if offer.valid_until else ''
    if put:
        messages.success(request, f'Offer code {offer.code} is in your cart. It takes money off “{row.boost.product.name}”' + (f' until {end}.' if end else '.'))
    else:
        messages.info(request, f'Your cart already has a coupon. To use this offer instead, enter code {offer.code} in your cart.')


def email_go(request, token):
    """Note that the link was opened, then go to the review form or the product."""
    row = get_object_or_404(CustomerEmail.objects.select_related('order', 'boost__product'), token=token)
    CustomerEmail.objects.filter(pk=row.pk, clicked_at__isnull=True).update(clicked_at=timezone.now())
    if row.kind == CustomerEmail.BOOST:
        p = row.boost.product if row.boost else None
        if p and p.is_active:
            _give_offer(request, row)
            return redirect('store:product_detail', slug=p.slug)
        return redirect('store:products')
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
