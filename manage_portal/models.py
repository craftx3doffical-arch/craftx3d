from decimal import Decimal

from django.db import models
from django.contrib.auth.hashers import make_password, check_password
from django.utils.crypto import salted_hmac
from django.utils import timezone


class StaffUser(models.Model):
    ROLE_OWNER = 'owner'
    ROLE_MANAGER = 'manager'
    ROLE_STAFF = 'staff'
    ROLE_ADMIN = 'admin'   # older accounts: treated exactly like Owner
    ROLE_CHOICES = [
        (ROLE_OWNER, 'Owner'),
        (ROLE_MANAGER, 'Manager'),
        (ROLE_STAFF, 'Staff'),
        (ROLE_ADMIN, 'Owner (legacy admin)'),
    ]

    username = models.CharField(max_length=100, unique=True)
    full_name = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    job_title = models.CharField(max_length=80, blank=True, help_text='e.g. Packing, Customer support')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_STAFF)
    # {section_key: 'view' | 'edit' | 'full'} — see manage_portal/access.py.
    # Owners ignore this and can do everything.
    permissions = models.JSONField(default=dict, blank=True)
    password_hash = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    total_logins = models.IntegerField(default=0)
    last_login = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    def set_password(self, raw_password):
        self.password_hash = make_password(raw_password)

    def check_password(self, raw_password):
        return check_password(raw_password, self.password_hash)

    @property
    def session_key(self):
        """Kept in the session at sign-in. It changes with the password, so a new
        password signs every other device out."""
        return salted_hmac('manage_portal.staff', self.password_hash).hexdigest()[:32]

    @property
    def is_owner(self):
        return self.role in (self.ROLE_OWNER, self.ROLE_ADMIN)

    @property
    def login_role(self):
        """The tab this person signs in on: owner / manager / staff."""
        return 'owner' if self.is_owner else self.role

    @property
    def role_label(self):
        return 'Owner' if self.is_owner else self.get_role_display()

    @property
    def display_name(self):
        return self.full_name or self.username

    @property
    def initials(self):
        parts = (self.full_name or self.username).split()
        return ''.join(p[0] for p in parts[:2]).upper() or '?'

    @property
    def access_list(self):
        """[(section label, level, level label)] in sidebar order — what this person can open."""
        from .access import SECTIONS, LEVEL_LABELS
        perms = self.permissions or {}
        return [(label, perms[key], LEVEL_LABELS[perms[key]]) for key, label, _d, _i in SECTIONS if perms.get(key)]

    def __str__(self):
        return f"@{self.username} ({self.role_label})"


class StaffSession(models.Model):
    """One check-in → check-out: created when someone signs in to Seller Hub."""
    END_LOGOUT = 'logout'
    END_CHECKOUT = 'checkout'
    END_AUTO = 'auto'
    END_CHOICES = [
        (END_LOGOUT, 'Signed out'),
        (END_CHECKOUT, 'Checked out'),
        (END_AUTO, 'Closed automatically'),
    ]
    staff = models.ForeignKey(StaffUser, on_delete=models.CASCADE, related_name='sessions')
    check_in = models.DateTimeField(default=timezone.now)
    check_out = models.DateTimeField(null=True, blank=True)
    last_seen = models.DateTimeField(default=timezone.now)
    end_reason = models.CharField(max_length=12, choices=END_CHOICES, blank=True)
    ip_address = models.CharField(max_length=45, blank=True)
    device = models.CharField(max_length=120, blank=True)

    # A session with no check-out counts as "still checked in" only while the
    # person is actually using Seller Hub; after this long it is shown as ended
    # at the last time they were seen.
    IDLE_MINUTES = 30

    class Meta:
        ordering = ['-check_in']

    @property
    def is_live(self):
        return self.check_out is None and (timezone.now() - self.last_seen).total_seconds() < self.IDLE_MINUTES * 60

    @property
    def ended_at(self):
        if self.check_out:
            return self.check_out
        return None if self.is_live else self.last_seen

    @property
    def duration_seconds(self):
        end = self.check_out or (timezone.now() if self.is_live else self.last_seen)
        return max(0, int((end - self.check_in).total_seconds()))

    @property
    def duration_label(self):
        sec = int(self.duration_seconds or 0)
        h, m = sec // 3600, (sec % 3600) // 60
        return f'{h}h {m:02d}m' if h else f'{m}m'

    def __str__(self):
        return f"{self.staff.username} {self.check_in:%d %b %H:%M}"


class StaffActivity(models.Model):
    """Everything a Seller Hub user did: sign-ins and every change they saved,
    with the old and new value of each field that changed."""
    ACTION_LOGIN = 'login'
    ACTION_LOGOUT = 'logout'
    ACTION_CREATE = 'create'
    ACTION_UPDATE = 'update'
    ACTION_DELETE = 'delete'
    ACTION_DENIED = 'denied'
    ACTION_REQUEST = 'request'
    ACTION_REJECT = 'reject'
    ACTION_APPROVE = 'approve'
    ACTION_CHOICES = [
        (ACTION_LOGIN, 'Signed in'),
        (ACTION_LOGOUT, 'Signed out'),
        (ACTION_CREATE, 'Added'),
        (ACTION_UPDATE, 'Edited'),
        (ACTION_DELETE, 'Deleted'),
        (ACTION_DENIED, 'Blocked'),
        (ACTION_REQUEST, 'Sent for approval'),
        (ACTION_REJECT, 'Declined'),
        (ACTION_APPROVE, 'Approved'),
    ]
    staff = models.ForeignKey(StaffUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='activities')
    staff_name = models.CharField(max_length=200)          # kept even if the account is deleted later
    staff_role = models.CharField(max_length=20, blank=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    section = models.CharField(max_length=30, blank=True)
    summary = models.CharField(max_length=255)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    object_repr = models.CharField(max_length=200, blank=True)
    # [{model, object_id, object, op: created|updated|deleted, fields: [{label, old, new}]}]
    changes = models.JSONField(default=list, blank=True)
    path = models.CharField(max_length=255, blank=True)
    ip_address = models.CharField(max_length=45, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def section_label(self):
        from .access import SECTION_LABELS
        return SECTION_LABELS.get(self.section, '')

    @property
    def field_count(self):
        return sum(len(c.get('fields') or []) for c in (self.changes or []))

    def __str__(self):
        return f"{self.staff_name}: {self.summary}"


class ApprovalRequest(models.Model):
    """A change by a manager or staff member that waits for the owner.
    See manage_portal/approvals.py for how it is recorded and carried out."""
    # waiting → (owner approves) ready → (sender clicks OK) approved, which means live
    PENDING, READY, APPROVED, REJECTED, WITHDRAWN = 'pending', 'ready', 'approved', 'rejected', 'withdrawn'
    STATUS_CHOICES = [(PENDING, 'Waiting'), (READY, 'Approved'), (APPROVED, 'Live'), (REJECTED, 'Declined'), (WITHDRAWN, 'Withdrawn')]
    ACTION_CHOICES = [('create', 'Add'), ('update', 'Edit'), ('delete', 'Delete')]

    staff = models.ForeignKey(StaffUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='approval_requests')
    staff_name = models.CharField(max_length=200)
    staff_role = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    section = models.CharField(max_length=30)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    title = models.CharField(max_length=255)
    object_name = models.CharField(max_length=200, blank=True)
    object_pk = models.CharField(max_length=40, blank=True)
    # The save itself, replayed when the owner approves
    url_name = models.CharField(max_length=60)
    path = models.CharField(max_length=255)
    post_data = models.JSONField(default=list, blank=True)      # [[name, [values]], …]
    is_ajax = models.BooleanField(default=False)
    changes = models.JSONField(default=list, blank=True)        # what it changes, for people to read
    touched = models.JSONField(default=dict, blank=True)        # {"store.product:9": ["base_price"]}
    signature = models.CharField(max_length=64, blank=True)
    # The decision
    owner_note = models.CharField(max_length=500, blank=True)
    decided_by = models.CharField(max_length=200, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    seen = models.BooleanField(default=True, help_text='The sender has seen the decision')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_pending(self):
        return self.status == self.PENDING

    @property
    def is_ready(self):
        return self.status == self.READY

    @property
    def summary_line(self):
        """The first few things it changes, e.g. 'Base price 399 → 449'."""
        bits = []
        if self.action == 'update':
            for c in self.changes or []:
                for f in c.get('fields') or []:
                    if c['op'] == 'updated':
                        old, new = (f['old'] or 'empty'), (f['new'] or 'empty')
                        bits.append(f"{f['label']} {old} → {new}" if len(old) + len(new) < 40 else f['label'])
                if c['op'] == 'created':
                    bits.append(f"new {c['model'].lower()}")
        if not bits:
            return ''
        return ', '.join(bits[:2]) + (f' and {len(bits) - 2} more' if len(bits) > 2 else '')

    def __str__(self):
        return f'{self.staff_name}: {self.title}'


class ApprovalFileManager(models.Manager):
    """Never loads the file contents unless asked: requests can carry large photos."""
    def get_queryset(self):
        return super().get_queryset().defer('data')


class ApprovalFile(models.Model):
    """An uploaded file waiting with its request. Removed once the request is decided."""
    request = models.ForeignKey(ApprovalRequest, on_delete=models.CASCADE, related_name='files')
    field = models.CharField(max_length=100)
    name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveIntegerField(default=0)
    data = models.BinaryField()
    objects = ApprovalFileManager()

    class Meta:
        ordering = ['pk']

    @property
    def is_image(self):
        return self.content_type in ('image/jpeg', 'image/png', 'image/webp', 'image/gif')

    @property
    def is_video(self):
        return self.content_type in ('video/mp4', 'video/webm')


class SecurityEvent(models.Model):
    """A refused attempt to get into Seller Hub or Django admin (manage_portal/security.py).
    Repeats within an hour add to `count`. The password typed is never kept."""
    PASSWORD, LOCKED, TAB, AFTER = 'password', 'locked', 'tab', 'after'
    NO_LOGIN, ACCESS, ADMIN, INJECT, SCAN = 'no_login', 'access', 'admin', 'inject', 'scan'
    OPENED = 'opened'
    KIND_CHOICES = [
        (PASSWORD, 'Wrong username or password'),
        (LOCKED, 'Kept trying while locked out'),
        (TAB, 'Right password, wrong sign-in tab'),
        (AFTER, 'Signed in after several wrong passwords'),
        (NO_LOGIN, 'Opened a private page without signing in'),
        (ACCESS, 'Team member opened a section they don’t have'),
        (ADMIN, 'Wrong sign-in to Django admin'),
        (INJECT, 'Database or page attack'),
        (SCAN, 'Looked for secret files'),
        (OPENED, 'Opened the database admin'),
    ]
    REFUSED, WENT_IN, FAILED = 'no', 'yes', 'error'                # what the site really answered
    # Words in an address that mean someone was after the database
    DB_WORDS = ('.sql', 'phpmyadmin', '/pma', 'adminer', 'backup', 'dump', '/database', '/db.')
    LOW, MEDIUM, HIGH = 1, 2, 3
    SEVERITY_CHOICES = [(HIGH, 'High'), (MEDIUM, 'Medium'), (LOW, 'Low')]
    _WORDS = {   # kind: (what it means, what to do)
        PASSWORD: ('Someone tried to sign in to Seller Hub and the username or password was wrong.',
                   'If this was not you or your team, make sure every account has a long password that is not used anywhere else.'),
        LOCKED: ('After 5 wrong passwords, sign-in for this username stops for 15 minutes. They kept trying during that time.',
                 'Ask the person who owns this username if it was them. If not, give that account a new, long password.'),
        TAB: ('The username and password were right, but they picked the wrong Owner, Manager or Staff tab. Usually a simple mistake.',
              'Nothing to do if this was your team member. If they say it was not them, change their password.'),
        AFTER: ('Someone signed in, but only after several wrong passwords. It may be a person who forgot theirs, or a password that was guessed.',
                'Ask this person if it was them. If not, switch their account off and set a new password now.'),
        NO_LOGIN: ('Someone opened the address of a private page without being signed in. They were sent to the sign-in page and saw no data.',
                   'Nothing to do for one or two tries. It is often a team member whose sign-in ended, or an old bookmark.'),
        ACCESS: ('A signed-in team member tried to open or change a section you have not given them. They were stopped.',
                 'If they need this section for their work, give them access. If not, ask them why they tried.'),
        ADMIN: ('Someone tried to sign in to the Django admin page, which can reach the database, and was refused.',
                'If this was not you, use a long password for your admin account that is not used anywhere else.'),
        INJECT: ('The address they opened contained text used to attack databases or web pages. No normal customer sends this.',
                 'The store treats this text as plain words, so it cannot run. If it keeps coming, block the address with the button above.'),
        SCAN: ('They looked for backup, password or database files, or for other software such as WordPress. Automatic programs do this to most websites.',
               'Nothing to do for a few tries. If it keeps coming, block the address with the button above.'),
        OPENED: ('Someone signed in to the Django admin with a correct username and password. That page can see and change your database.',
                 'If this was you, press “This was me”. If not, change the Django admin password now, then block the address.'),
    }
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    outcome = models.CharField(max_length=5, blank=True)          # REFUSED, WENT_IN or FAILED; empty: older than this field
    confirmed = models.BooleanField(default=False)                # the owner said an OPENED record was them
    severity = models.PositiveSmallIntegerField(choices=SEVERITY_CHOICES, default=LOW)
    username = models.CharField(max_length=100, blank=True)       # as typed
    staff = models.ForeignKey(StaffUser, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    staff_name = models.CharField(max_length=200, blank=True)
    section = models.CharField(max_length=30, blank=True)
    detail = models.CharField(max_length=255, blank=True)
    path = models.CharField(max_length=255, blank=True)
    method = models.CharField(max_length=8, blank=True)
    ip_address = models.CharField(max_length=45, blank=True, db_index=True)
    device = models.CharField(max_length=120, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)
    count = models.PositiveIntegerField(default=1)
    seen = models.BooleanField(default=False)                     # shown to an owner
    first_at = models.DateTimeField(default=timezone.now)
    last_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-last_at']

    @property
    def by_staff(self):
        """True when the team member did this themselves. With a wrong password
        `staff` is only the account that was tried: anyone can type a username."""
        return bool(self.staff_name) and self.kind in (self.TAB, self.AFTER, self.ACCESS)

    @property
    def other_pages(self):
        """For a scan or an opened admin: (other pages tried, whether there were more than listed)."""
        if self.kind not in (self.SCAN, self.OPENED) or not self.detail:
            return [], False
        more = self.detail.endswith(' …')
        return [p for p in self.detail.removesuffix(' …').split(' ') if p], more

    @property
    def on_database(self):
        """True when they were after the database: Django admin, a database attack or a database file."""
        if self.kind in (self.ADMIN, self.INJECT, self.OPENED) or self.path.startswith('/admin/'):
            return True
        text = f'{self.path} {self.detail}'.lower()
        return self.kind == self.SCAN and any(w in text for w in self.DB_WORDS)

    @classmethod
    def database_q(cls):
        """The same rule as on_database, for a query."""
        words = models.Q()
        for w in cls.DB_WORDS:
            words |= models.Q(path__icontains=w) | models.Q(detail__icontains=w)
        return (models.Q(kind__in=(cls.ADMIN, cls.INJECT, cls.OPENED)) | models.Q(path__startswith='/admin/')
                | (models.Q(kind=cls.SCAN) & words))

    @classmethod
    def opened_q(cls):
        return models.Q(kind=cls.OPENED) | models.Q(outcome__in=(cls.WENT_IN, cls.FAILED))

    @property
    def needs_check(self):
        """The site let something through and the owner has not said it was them."""
        if self.kind == self.OPENED:
            return self.severity == self.HIGH and not self.confirmed
        return self.outcome in (self.WENT_IN, self.FAILED)

    @property
    def result(self):
        """What came of it: {tone, label, text}."""
        out = lambda tone, label, text: {'tone': tone, 'label': label, 'text': text}
        if self.kind == self.OPENED:
            if self.confirmed:
                return out('ok', 'Opened by you', 'The database admin was opened, and you said it was you.')
            if self.severity < self.HIGH:
                return out('ok', 'Opened by your team', 'The database admin was opened from an address you or your team use.')
            return out('bad', 'Database opened', 'The database admin was opened from an address nobody in your team has used. Check this now.')
        if self.kind == self.AFTER:
            return out('wait', 'Signed in', 'They signed in to Seller Hub. Make sure it was your team member.')
        if self.outcome == self.WENT_IN:
            return out('bad', 'Page opened', 'Your site answered this request with a page instead of refusing it. Check this now.')
        if self.outcome == self.FAILED:
            return out('wait', 'Page failed', 'The page stopped with an error. Nothing shows that data was seen, but ask your developer to look at it.')
        if not self.outcome and self.kind in (self.SCAN, self.INJECT):
            return out('', 'Older record', 'This was saved before Security started keeping results, so the result is not known here.')
        if self.kind == self.INJECT:
            return out('ok', 'Database not opened', 'The attack text was treated as plain words, so it never ran on your database.')
        if self.kind == self.SCAN:
            return out('ok', 'Database not opened' if self.on_database else 'Not opened', 'Your site refused every page they tried. No file or data was shown.')
        if self.on_database:
            return out('ok', 'Database not opened', 'They did not get past the sign-in page and saw no data.')
        if self.kind in (self.PASSWORD, self.LOCKED, self.TAB):
            return out('ok', 'Not signed in', 'They did not get in to Seller Hub and saw no data.')
        return out('ok', 'Not opened', 'They were stopped before the page opened and saw no data.')

    @property
    def explain(self):
        return self._WORDS.get(self.kind, ('', ''))[0]

    @property
    def advice(self):
        return self._WORDS.get(self.kind, ('', ''))[1]

    def __str__(self):
        return f'{self.get_kind_display()} from {self.ip_address}'


class BlockedAddress(models.Model):
    """An internet address the owner blocked in Seller Hub → Security (manage_portal/blocking.py)."""
    ip_address = models.CharField(max_length=45, unique=True)
    reason = models.CharField(max_length=200, blank=True)
    auto = models.BooleanField(default=False)                     # blocked by the automatic rule
    created_by = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    until = models.DateTimeField(null=True, blank=True)           # empty: until the owner unblocks it
    hits = models.PositiveIntegerField(default=0)                 # requests stopped since
    last_hit_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_live(self):
        return self.until is None or self.until > timezone.now()

    def __str__(self):
        return self.ip_address


class SecurityOptions(models.Model):
    """One row: whether addresses that scan or attack are blocked automatically, and since
    when opening the database admin is recorded (nothing is claimed about earlier days)."""
    auto_block = models.BooleanField(default=False)
    auto_days = models.PositiveSmallIntegerField(default=7)
    watching_since = models.DateTimeField(default=timezone.now)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


# ── Print costs: what a 3D print costs you, and the price that keeps your profit ──
class PrintCosts(models.Model):
    """One row, set by the owner on Print costs → Cost settings. Never shown to customers."""
    ROUND_CHOICES = [(1, 'Nearest ₹1'), (5, 'Up to ₹5'), (10, 'Up to ₹10'), (9, 'End in 9 (₹249, ₹299)'), (50, 'Up to ₹50')]
    electricity_rate = models.DecimalField('Electricity per unit (₹ per kWh)', max_digits=6, decimal_places=2, default=8)
    printer_watts = models.PositiveIntegerField('Printer power (watts)', default=150)
    machine_per_hour = models.DecimalField('Machine wear per hour (₹)', max_digits=7, decimal_places=2, default=0)
    waste_percent = models.DecimalField('Extra filament for waste (%)', max_digits=5, decimal_places=2, default=5)
    packaging_cost = models.DecimalField('Packaging per order (₹)', max_digits=8, decimal_places=2, default=0)
    shipping_cost = models.DecimalField('Shipping you pay per order (₹)', max_digits=8, decimal_places=2, default=0)
    payment_fee_percent = models.DecimalField('Payment fee (%)', max_digits=5, decimal_places=2, default=Decimal('2.36'))
    margin_percent = models.DecimalField('Profit margin (%)', max_digits=6, decimal_places=2, default=40)
    round_to = models.PositiveSmallIntegerField('Round the price', choices=ROUND_CHOICES, default=9)
    # Used only when a plain model (not a sliced file) is uploaded
    wall_mm = models.DecimalField('Wall thickness (mm)', max_digits=4, decimal_places=2, default=Decimal('0.80'))
    infill_percent = models.PositiveSmallIntegerField('Infill (%)', default=15)
    grams_per_hour = models.DecimalField('Printer speed (grams per hour)', max_digits=6, decimal_places=1, default=15)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.CharField(max_length=200, blank=True)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Filament(models.Model):
    name = models.CharField(max_length=60)                      # e.g. PLA, PLA Silk, PETG
    price_per_kg = models.DecimalField(max_digits=8, decimal_places=2)
    density = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('1.24'))   # g/cm³
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', 'name']

    def __str__(self):
        return self.name


class ModelEstimate(models.Model):
    """One uploaded 3D file and what it takes to print. The file itself is not kept."""
    SOURCE_CHOICES = [('sliced', 'From your slicer'), ('model', 'Estimated from the model')]
    name = models.CharField(max_length=200)
    file_name = models.CharField(max_length=255)
    file_kind = models.CharField(max_length=10)                 # stl, 3mf, obj, gcode
    file_size = models.PositiveIntegerField(default=0)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES)
    slicer = models.CharField(max_length=40, blank=True)
    size_x = models.FloatField(null=True, blank=True)           # mm
    size_y = models.FloatField(null=True, blank=True)
    size_z = models.FloatField(null=True, blank=True)
    volume_cm3 = models.FloatField(null=True, blank=True)
    area_cm2 = models.FloatField(null=True, blank=True)
    triangles = models.PositiveIntegerField(default=0)
    closed = models.BooleanField(null=True, blank=True)         # every edge shared by two faces
    filament = models.ForeignKey(Filament, null=True, blank=True, on_delete=models.SET_NULL, related_name='estimates')
    filament_name = models.CharField(max_length=60, blank=True)
    grams = models.DecimalField(max_digits=9, decimal_places=2)            # filament used
    minutes = models.PositiveIntegerField(default=0)                       # print time
    weight_g = models.PositiveIntegerField(null=True, blank=True)          # finished piece, shown to customers
    previews = models.JSONField(default=list, blank=True)                  # grey pictures of the shape, for Fill with AI
    note = models.CharField(max_length=300, blank=True)
    product = models.ForeignKey('store.Product', null=True, blank=True, on_delete=models.SET_NULL, related_name='print_estimates')
    created_by = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    @property
    def size_text(self):
        if self.size_x is None:
            return ''
        return ' × '.join(f'{v:g}' for v in (round(self.size_x, 1), round(self.size_y, 1), round(self.size_z, 1))) + ' mm'

    @property
    def time_text(self):
        h, m = divmod(self.minutes or 0, 60)
        return (f'{h} h {m} min' if m else f'{h} h') if h else f'{m} min'


class ProductDraft(models.Model):
    """Add with AI: a 3D file and a name become a ready-to-check product listing.
    Nothing reaches the store until someone adds it as a product (staff: after the owner approves)."""
    WORKING, READY, FAILED, USED = 'working', 'ready', 'failed', 'used'
    STATUS_CHOICES = [(WORKING, 'Writing'), (READY, 'Ready to check'), (FAILED, 'Could not finish'), (USED, 'Added as product')]
    given_name = models.CharField(max_length=200)
    notes = models.CharField(max_length=600, blank=True)          # what the person told the AI (colour, use, size…)
    file_name = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=WORKING, db_index=True)
    step = models.CharField(max_length=80, blank=True)            # what it is doing now, for the waiting screen
    error = models.CharField(max_length=400, blank=True)
    result = models.JSONField(default=dict, blank=True)           # the listing the AI wrote
    previews = models.JSONField(default=list, blank=True)         # [{"label": "Front", "jpg": base64}]
    parts = models.JSONField(default=list, blank=True)            # printed in parts: [{"name": "Base", "size": "9.6 x 9.6 x 4.0 cm"}]
    estimate = models.ForeignKey(ModelEstimate, null=True, blank=True, on_delete=models.SET_NULL, related_name='drafts')
    product = models.ForeignKey('store.Product', null=True, blank=True, on_delete=models.SET_NULL, related_name='ai_drafts')
    created_by = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.given_name

    @property
    def can_retry(self):
        """The model was measured, so the listing can be written again without the file."""
        return bool(self.estimate_id)

    @property
    def stuck(self):
        """Still 'writing' long after it should have finished (for example, the server restarted)."""
        return self.status == self.WORKING and self.started_at < timezone.now() - timezone.timedelta(minutes=6)
