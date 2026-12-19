from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialAccount
from django.contrib import messages
from django.contrib.auth.models import User
from django.shortcuts import redirect


def prove_email(user):
    """Remember that this person really controls the account's email address."""
    if not EmailAddress.objects.filter(user=user, email__iexact=user.email).update(verified=True):
        if not EmailAddress.objects.filter(email__iexact=user.email, verified=True).exists():
            EmailAddress.objects.create(user=user, email=user.email.lower(), verified=True, primary=True)


def email_is_proven(user):
    return EmailAddress.objects.filter(user=user, email__iexact=user.email, verified=True).exists()


class CustomAccountAdapter(DefaultAccountAdapter):
    """
    DefaultAccountAdapter.save_user() sets user.username from the signup
    form's 'username' field — but our social signup form has no such field
    (ACCOUNT_USERNAME_REQUIRED=False), so it would otherwise save a BLANK
    username. Force it to the email address here instead, consistent with
    how the site's own registration view creates accounts.
    """

    def save_user(self, request, user, form, commit=True):
        user = super().save_user(request, user, form, commit=False)
        email = (user.email or '').strip()
        if email:
            user.username = email
        if commit:
            user.save()
        return user


class CustomSocialAccountAdapter(DefaultSocialAccountAdapter):
    """
    Makes Google sign-in behave exactly like the site's own registration
    flow: the account's username is set to their email address, so no
    separate "choose a username" form is ever shown to the customer.
    """

    def populate_user(self, request, sociallogin, data):
        user = super().populate_user(request, sociallogin, data)
        email = data.get('email') or (user.email or '')
        if email:
            user.username = email
            user.email = email
        return user

    def pre_social_login(self, request, sociallogin):
        """
        If someone already has an account with this email (e.g. they signed
        up the normal way first), connect their Google login to that same
        account instead of erroring out with "email already in use" or
        creating a confusing duplicate. This is what makes "I already have
        an account, I just want to sign in with Google" work seamlessly.

        Sign-up does not check that an email really belongs to the person, so
        someone could register a stranger's address and wait. Google does
        check, so when the real owner arrives, whatever was set up before them
        (password, linked Google account, signed-in devices) stops working.
        """
        if sociallogin.is_existing:
            return  # already linked to a social account, nothing to do

        email = (sociallogin.user.email or '').strip()
        if not email:
            return

        try:
            existing_user = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            return
        except User.MultipleObjectsReturned:
            return

        if existing_user.is_staff or existing_user.is_superuser:
            messages.error(request, 'This account signs in with its password, not with Google.')
            raise ImmediateHttpResponse(redirect('store:login'))
        if not any(e.verified and e.email.lower() == email.lower() for e in sociallogin.email_addresses):
            messages.error(request, 'Google has not confirmed this email address. Please sign in with your password.')
            raise ImmediateHttpResponse(redirect('store:login'))
        if not email_is_proven(existing_user):
            SocialAccount.objects.filter(user=existing_user).delete()
            if existing_user.has_usable_password():
                existing_user.set_unusable_password()
                existing_user.save(update_fields=['password'])
                messages.info(request, 'You now sign in with Google. To use a password too, choose "Forgot password" on the sign-in page.')
            prove_email(existing_user)

        sociallogin.connect(request, existing_user)
