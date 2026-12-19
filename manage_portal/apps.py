from django.apps import AppConfig


class ManagePortalConfig(AppConfig):
    name = 'manage_portal'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # Field-level change tracking for the staff activity log
        from . import audit  # noqa: F401
        # Owner approval: lets a save be rehearsed without touching stored files
        from . import approvals
        approvals.install()
