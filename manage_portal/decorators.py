from functools import wraps
from django.shortcuts import redirect

SESSION_KEYS = ['staff_logged_in', 'staff_id', 'staff_username', 'staff_role', 'staff_session_id', 'staff_seen_at', 'staff_key']


def staff_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.session.get('staff_logged_in'):
            return redirect('manage:login')

        # Re-verify against the database on every request (not just at login)
        # so a deactivated/deleted staff account, or one whose password was
        # changed, loses access immediately.
        from .middleware import current_staff
        if current_staff(request) is None:
            for key in SESSION_KEYS:
                request.session.pop(key, None)
            return redirect('manage:login')

        return view_func(request, *args, **kwargs)
    return wrapper


def admin_required(view_func):
    """Pages that need more than "view": checked against the person's access
    for this page's section (Owners always pass). The access middleware checks
    this as well; this keeps the rule even if the view is reached another way."""
    @staff_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from . import access
        from .middleware import current_staff
        staff = current_staff(request)
        match = getattr(request, 'resolver_match', None)
        url_name = match.url_name if match else ''
        section = access.section_for(url_name)
        needed = access.needed_level(url_name, request.method)
        if not access.allows(access.level_for(staff, section), needed):
            from django.contrib import messages
            messages.error(request, "You don't have permission to do that.")
            return redirect('manage:dashboard')
        return view_func(request, *args, **kwargs)
    return wrapper


def owner_required(view_func):
    """Team pages: owners only."""
    @staff_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from .middleware import current_staff
        staff = current_staff(request)
        if not staff or not staff.is_owner:
            from django.shortcuts import render
            return render(request, 'manage/no_access.html',
                          {'section_label': 'Team', 'message': 'Only the owner can manage the team.'}, status=403)
        return view_func(request, *args, **kwargs)
    return wrapper
