import secrets

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from manage_portal.models import StaffUser


class Command(BaseCommand):
    """Used by the setup scripts on a new computer: creates the first Seller Hub
    owner and Django admin, each only when there is none yet, with a random password
    that is shown once. Never changes an account that exists."""
    help = 'Create the first owner and Django admin logins with a random password.'

    def handle(self, *args, **options):
        if not StaffUser.objects.exists():
            password = secrets.token_urlsafe(12)
            s = StaffUser(username='admin', full_name='Admin', role='owner', is_active=True)
            s.set_password(password)
            s.save()
            self.stdout.write(f'  Seller Hub login (/manage/):  admin  /  {password}')
        else:
            self.stdout.write('  Seller Hub login already exists')
        if not User.objects.filter(is_superuser=True).exists() and not User.objects.filter(username='admin').exists():
            password = secrets.token_urlsafe(12)
            User.objects.create_superuser('admin', '', password)
            self.stdout.write(f'  Django admin login (/admin/): admin  /  {password}')
        else:
            self.stdout.write('  Django admin login already exists')
        self.stdout.write('  Write new passwords down now. They are not shown again.')
