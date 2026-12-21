"""Unblock an address from the server, e.g. if you blocked a connection you use:
    python manage.py unblock_ip 41.218.208.43"""
from django.core.management.base import BaseCommand, CommandError

from manage_portal.blocking import clean_ip, unblock


class Command(BaseCommand):
    help = 'Unblock an internet address that was blocked in Seller Hub → Security.'

    def add_arguments(self, parser):
        parser.add_argument('ip')

    def handle(self, *args, **opts):
        ip = clean_ip(opts['ip'])
        if not ip:
            raise CommandError('That is not a valid IP address.')
        n = unblock(ip)
        self.stdout.write(f'{ip} is unblocked.' if n else f'{ip} was not blocked.')
